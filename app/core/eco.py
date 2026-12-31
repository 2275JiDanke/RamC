"""持久省内存模式（实验，v0.53.0 / 路线图阶段 B 第 3 项）。

这不是「把内存腾出来」——要腾内存用清理（EmptyWorkingSet）。这里做的是让系统
**减少给后台程序的调度机会**，把 CPU 与内存页的优先权让给前台：

- EcoQoS（Windows 11）：`SetProcessInformation(ProcessPowerThrottling)`，
  打开 `PROCESS_POWER_THROTTLING_EXECUTION_SPEED`，CPU 调度降到「能效」档；
- 降低优先级类：`SetPriorityClass` → `BELOW_NORMAL_PRIORITY_CLASS`，先记下原值；
- 内存优先级：`SetProcessInformation(ProcessMemoryPriority)` → 2（正常 5），
  内存吃紧时系统优先换出它。

约束（写进代码也写进界面）：
- 只支持 Windows 11（build ≥ 22000），其它系统整个功能不显示；
- 默认关闭；跳过本程序自身、保护名单、前台窗口进程；
- 每次应用都记账（`eco.json`），关闭总开关与退出程序时按原值恢复；
- 措辞只讲「减少调度机会」，不承诺「减少内存占用」。
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import platform
import sys
import tempfile
import time
from ctypes import wintypes
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import psutil

from ..log import get_logger
from . import datadir, safe_fs
from .safe_json import parse_json_text

logger = get_logger("eco")

IS_WINDOWS = platform.system() == "Windows"

# ---------------- Win32 常量 ----------------
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100
PROCESS_ACCESS = PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA

ProcessMemoryPriority = 0
ProcessPowerThrottling = 4

PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
IDLE_PRIORITY_CLASS = 0x00000040
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080

# 只允许恢复常规优先级类；REALTIME（0x100）等危险值必须拒绝，避免被用户可写
# 账本驱动提权实例把系统 / 服务进程调到实时优先级。
ALLOWED_RESTORE_PRIORITIES = frozenset(
    {
        IDLE_PRIORITY_CLASS,
        NORMAL_PRIORITY_CLASS,
        BELOW_NORMAL_PRIORITY_CLASS,
        ABOVE_NORMAL_PRIORITY_CLASS,
        HIGH_PRIORITY_CLASS,
    }
)

MEMORY_PRIORITY_LOW = 2
MEMORY_PRIORITY_NORMAL = 5

MAX_RECORDS = 200


class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [
        ("Version", wintypes.ULONG),
        ("ControlMask", wintypes.ULONG),
        ("StateMask", wintypes.ULONG),
    ]


class PAGE_PRIORITY_INFORMATION(ctypes.Structure):
    _fields_ = [("PagePriority", wintypes.ULONG)]


_k32: Any = None
_user32: Any = None

if IS_WINDOWS:
    try:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _user32 = ctypes.WinDLL("user32", use_last_error=True)

        _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _k32.OpenProcess.restype = wintypes.HANDLE
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _k32.CloseHandle.restype = wintypes.BOOL
        _k32.GetPriorityClass.argtypes = [wintypes.HANDLE]
        _k32.GetPriorityClass.restype = wintypes.DWORD
        _k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        _k32.SetPriorityClass.restype = wintypes.BOOL
        _k32.SetProcessInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _k32.SetProcessInformation.restype = wintypes.BOOL

        _user32.GetForegroundWindow.argtypes = []
        _user32.GetForegroundWindow.restype = wintypes.HWND
        _user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    except Exception as exc:  # noqa: BLE001 - 绑定失败时功能自动不可用
        logger.warning("绑定省内存模式 Win32 API 失败：%s", exc)
        _k32 = None
        _user32 = None


# ---------------- 系统能力探测 ----------------
def windows_build() -> int:
    """当前 Windows 内部版本号；非 Windows 返回 0。"""
    if not IS_WINDOWS:
        return 0
    try:
        return int(getattr(sys.getwindowsversion(), "build", 0) or 0)
    except Exception:  # noqa: BLE001 - 拿不到版本按不支持处理
        return 0


def is_supported() -> Tuple[bool, str]:
    """省内存模式只在 Windows 11（build ≥ 22000）可用，返回 (可用, 原因)。"""
    build = windows_build()
    if build >= 22000:
        if _k32 is None:
            return False, "系统缺少 SetProcessInformation，无法使用省内存模式"
        return True, ""
    if build <= 0:
        return False, "省内存模式仅支持 Windows 11"
    return False, f"省内存模式仅支持 Windows 11（当前系统 build {build}）"


def foreground_pids() -> Set[int]:
    """当前前台窗口所属的进程 PID；拿不到返回空集合（宁可少跳过，不误伤）。"""
    if not IS_WINDOWS or _user32 is None:
        return set()
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return set()
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return {int(pid.value)} if pid.value else set()
    except Exception:  # noqa: BLE001
        return set()


def process_create_time(pid: int) -> Optional[float]:
    """进程创建时间；进程不存在 / 无权访问返回 None。用于防止 PID 复用误伤。"""
    try:
        return float(psutil.Process(int(pid)).create_time())
    except (
        psutil.NoSuchProcess,
        psutil.AccessDenied,
        psutil.ZombieProcess,
        OSError,
        ValueError,
    ):
        return None


def process_name(pid: int) -> Optional[str]:
    """当前进程映像名；用于恢复前二次核对，避免 PID 复用或伪造账本误改进程。"""
    try:
        return str(psutil.Process(int(pid)).name() or "").strip()
    except (
        psutil.NoSuchProcess,
        psutil.AccessDenied,
        psutil.ZombieProcess,
        OSError,
        ValueError,
    ):
        return None


def is_elevated() -> bool:
    """当前进程是否提权运行；非 Windows / 探测失败一律按未提权处理。"""
    if not IS_WINDOWS:
        return False
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.IsUserAnAdmin.restype = wintypes.BOOL
        return bool(shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


# ---------------- Win32 低层封装（测试可 monkeypatch） ----------------
def _open_process(pid: int) -> Optional[int]:
    if not IS_WINDOWS or _k32 is None:
        return None
    try:
        handle = _k32.OpenProcess(PROCESS_ACCESS, False, int(pid))
    except Exception:  # noqa: BLE001
        return None
    return int(handle) if handle else None


def _close_handle(handle: int) -> None:
    if not IS_WINDOWS or _k32 is None:
        return
    with contextlib.suppress(Exception):
        _k32.CloseHandle(handle)


def _get_priority(handle: int) -> int:
    if not IS_WINDOWS or _k32 is None:
        return 0
    try:
        return int(_k32.GetPriorityClass(handle) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _set_priority(handle: int, priority_class: int) -> bool:
    if not IS_WINDOWS or _k32 is None:
        return False
    try:
        return bool(_k32.SetPriorityClass(handle, int(priority_class)))
    except Exception:  # noqa: BLE001
        return False


def _set_qos(handle: int, enabled: bool) -> bool:
    if not IS_WINDOWS or _k32 is None:
        return False
    try:
        state = PROCESS_POWER_THROTTLING_STATE(
            PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED if enabled else 0,
        )
        return bool(
            _k32.SetProcessInformation(
                handle,
                ProcessPowerThrottling,
                ctypes.byref(state),
                ctypes.sizeof(state),
            )
        )
    except Exception:  # noqa: BLE001
        return False


def _set_memory_priority(handle: int, level: int) -> bool:
    if not IS_WINDOWS or _k32 is None:
        return False
    try:
        info = PAGE_PRIORITY_INFORMATION(int(level))
        return bool(
            _k32.SetProcessInformation(
                handle,
                ProcessMemoryPriority,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )
    except Exception:  # noqa: BLE001
        return False


# ---------------- 数据与账本 ----------------
@dataclass
class PlanItem:
    """一个待处理 / 已处理的进程。"""

    pid: int
    name: str
    rule_id: str = ""


@dataclass
class EcoEntry:
    """账本里的一条：某个进程被降了哪些调度项、原始值是什么。"""

    pid: int
    name: str
    rule_id: str = ""
    create_time: float = 0.0
    applied_ts: float = 0.0
    priority_changed: bool = False
    original_priority: int = 0
    memory_changed: bool = False
    qos_changed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pid": int(self.pid),
            "name": str(self.name),
            "rule_id": str(self.rule_id),
            "create_time": float(self.create_time),
            "applied_ts": float(self.applied_ts),
            "priority_changed": bool(self.priority_changed),
            "original_priority": int(self.original_priority),
            "memory_changed": bool(self.memory_changed),
            "qos_changed": bool(self.qos_changed),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["EcoEntry"]:
        if not isinstance(raw, dict):
            return None
        try:
            pid = int(raw.get("pid", 0))
            if pid <= 0:
                return None
            priority_changed = bool(raw.get("priority_changed", False))
            original_priority = int(raw.get("original_priority", 0) or 0)
            if priority_changed and original_priority not in ALLOWED_RESTORE_PRIORITIES:
                logger.warning(
                    "忽略省内存账本中的非法条目（pid=%s，原优先级=%s）",
                    pid,
                    original_priority,
                )
                return None
            return cls(
                pid=pid,
                name=str(raw.get("name", "") or ""),
                rule_id=str(raw.get("rule_id", "") or ""),
                create_time=float(raw.get("create_time", 0.0) or 0.0),
                applied_ts=float(raw.get("applied_ts", 0.0) or 0.0),
                priority_changed=priority_changed,
                original_priority=original_priority,
                memory_changed=bool(raw.get("memory_changed", False)),
                qos_changed=bool(raw.get("qos_changed", False)),
            )
        except (TypeError, ValueError):
            return None


class EcoStore:
    """`eco.json` 读写（原子写、坏档按空账本处理）。

    AP114：带文件 mtime/size/inode 校验的内存缓存，避免仪表盘每轮扫描都把
    eco.json 整份读一遍并重新解析。写入路径成功后主动更新缓存；文件在外部
    被改写时下一次 load 会因为 key 变化回退到安全读取路径。
    """

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = Path(path) if path else datadir.eco_path()
        self._cache_key: Optional[Tuple[str, int, int, int]] = None
        self._cache_entries: List[EcoEntry] = []

    def _file_cache_key(self) -> Optional[Tuple[str, int, int, int]]:
        try:
            candidate = safe_fs.absolute_local_path(self.path)
            if not safe_fs.is_plain_file_no_reparse(candidate):
                return None
            st = os.stat(candidate)
        except (OSError, ValueError):
            return None
        return (
            str(candidate),
            int(getattr(st, "st_mtime_ns", 0)),
            int(getattr(st, "st_size", 0)),
            int(getattr(st, "st_ino", 0)),
        )

    def _remember(self, entries: List[EcoEntry]) -> None:
        self._cache_entries = [replace(entry) for entry in entries]
        self._cache_key = self._file_cache_key()

    def _invalidate_cache(self) -> None:
        self._cache_key = None
        self._cache_entries = []

    def load(self) -> List[EcoEntry]:
        # AP106：提权实例绝不读取 / 探测用户可写的 eco.json（避免 UNC/链接触发 SMB）。
        if is_elevated():
            return []
        key = self._file_cache_key()
        if key is not None and key == self._cache_key:
            return [replace(entry) for entry in self._cache_entries]
        try:
            candidate = safe_fs.absolute_local_path(self.path)
            raw = safe_fs.read_bounded_no_follow(candidate, 1 * 1024 * 1024)
        except FileNotFoundError:
            self._invalidate_cache()
            return []
        except (OSError, ValueError) as exc:
            self._invalidate_cache()
            logger.warning("读取省内存账本失败，按空账本处理：%s", exc)
            return []
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            self._invalidate_cache()
            logger.warning("读取省内存账本失败，按空账本处理：%s", exc)
            return []
        data, error = parse_json_text(
            text,
            max_bytes=1 * 1024 * 1024,
            max_depth=8,
            prefix="读取省内存账本失败：",
        )
        if error:
            self._invalidate_cache()
            logger.warning("省内存账本读取失败，按空账本处理：%s", error)
            return []
        records = data.get("records", []) if isinstance(data, dict) else []
        entries: List[EcoEntry] = []
        seen: Set[int] = set()
        for item in records if isinstance(records, list) else []:
            entry = EcoEntry.from_dict(item)
            if entry is None or entry.pid in seen:
                continue
            seen.add(entry.pid)
            entries.append(entry)
        result = entries[-MAX_RECORDS:]
        self._remember(result)
        return [replace(entry) for entry in self._cache_entries]

    def save(self, entries: Iterable[EcoEntry]) -> bool:
        records = [entry.to_dict() for entry in list(entries)[-MAX_RECORDS:]]
        payload = {"version": 1, "records": records}
        tmp_path: Optional[str] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix="eco_", suffix=".tmp", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=1)
            os.replace(tmp_path, str(self.path))
            tmp_path = None
            # 写入后让下一次 load 走一次完整校验路径：save 允许调用方传入任意
            # entries，不能把未校验的对象直接留在缓存里改变原有过滤语义。
            self._invalidate_cache()
            return True
        except OSError as exc:
            logger.warning("写入省内存账本失败：%s", exc)
            return False
        finally:
            if tmp_path:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)

    def entries(self) -> List[EcoEntry]:
        return self.load()


# ---------------- 纯决策层 ----------------
def plan_targets(
    items: Sequence[PlanItem],
    *,
    foreground: Set[int],
    protected: Set[str],
    own_pid: int,
    skip_foreground: bool = True,
) -> Tuple[List[PlanItem], List[Tuple[PlanItem, str]]]:
    """筛掉不该动的进程，返回 (可处理, [(跳过项, 原因)])。不碰系统调用。"""
    eligible: List[PlanItem] = []
    skipped: List[Tuple[PlanItem, str]] = []
    seen: Set[int] = set()
    for item in items:
        pid = int(item.pid)
        name = str(item.name or "")
        if pid <= 0:
            skipped.append((item, "无效 PID"))
            continue
        if pid == own_pid:
            skipped.append((item, "本程序自身"))
            continue
        if name.strip().lower() in protected:
            skipped.append((item, "保护名单"))
            continue
        if skip_foreground and pid in foreground:
            skipped.append((item, "前台使用中"))
            continue
        if pid in seen:
            continue
        seen.add(pid)
        eligible.append(item)
    return eligible, skipped


def count_by_rule(entries: Iterable[EcoEntry]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for entry in entries:
        if entry.rule_id:
            counts[entry.rule_id] = counts.get(entry.rule_id, 0) + 1
    return counts


# ---------------- 应用 / 恢复 ----------------
@dataclass
class EcoApplyResult:
    applied: List[EcoEntry] = field(default_factory=list)
    skipped: List[Tuple[PlanItem, str]] = field(default_factory=list)
    failed: List[Tuple[PlanItem, str]] = field(default_factory=list)

    @property
    def applied_count(self) -> int:
        return len(self.applied)


@dataclass
class EcoRestoreResult:
    restored: List[EcoEntry] = field(default_factory=list)
    expired: List[EcoEntry] = field(default_factory=list)
    failed: List[Tuple[EcoEntry, str]] = field(default_factory=list)

    @property
    def restored_count(self) -> int:
        return len(self.restored)


def _same_process(
    entry: EcoEntry, ctime: Optional[float], current_name: Optional[str] = None
) -> bool:
    """账本条目是否仍指向同一个进程：创建时间必须有效且一致，名称也要吻合。"""
    if ctime is None or not math.isfinite(ctime):
        return False
    if entry.create_time <= 0 or not math.isfinite(entry.create_time):
        return False
    if abs(float(ctime) - entry.create_time) >= 0.5:
        return False
    if entry.name:
        if not current_name:
            return False
        if entry.name.strip().lower() != current_name.strip().lower():
            return False
    return True


def prune_dead(store: EcoStore) -> int:
    """清掉已经退出（或 PID 被复用）的账本条目，返回清掉的数量。"""
    entries = store.load()
    alive: List[EcoEntry] = []
    removed = 0
    for entry in entries:
        current_name = process_name(entry.pid)
        if _same_process(entry, process_create_time(entry.pid), current_name):
            alive.append(entry)
        else:
            removed += 1
    if removed:
        store.save(alive)
    return removed


def apply_to_processes(
    items: Sequence[PlanItem],
    store: EcoStore,
    *,
    use_qos: bool = True,
    lower_priority: bool = True,
    memory_priority: bool = True,
    foreground: Optional[Set[int]] = None,
    protected: Optional[Set[str]] = None,
    skip_foreground: bool = True,
    now: Optional[float] = None,
) -> EcoApplyResult:
    """对筛出来的进程降调度，并把生效项记账。调用方负责保证总开关已开。"""
    result = EcoApplyResult()
    if is_elevated():
        for item in items:
            result.skipped.append((item, "管理员实例不应用省内存降级（请以普通权限运行）"))
        logger.warning("当前为提权实例，拒绝按用户可写规则修改进程调度")
        return result
    if not (use_qos or lower_priority or memory_priority):
        for item in items:
            result.skipped.append((item, "未选择任何省内存手段"))
        return result
    supported, reason = is_supported()
    if not supported:
        for item in items:
            result.skipped.append((item, reason))
        return result

    fg = foreground if foreground is not None else foreground_pids()
    guard = set(protected or ())
    eligible, skipped = plan_targets(
        items,
        foreground=fg,
        protected=guard,
        own_pid=os.getpid(),
        skip_foreground=skip_foreground,
    )
    result.skipped.extend(skipped)

    existing = {entry.pid: entry for entry in store.load()}
    stamp = float(now) if now is not None else time.time()

    for item in eligible:
        ctime = process_create_time(item.pid)
        if ctime is None:
            result.skipped.append((item, "进程已退出或不可访问"))
            continue
        previous = existing.get(item.pid)
        same = previous is not None and _same_process(previous, ctime, item.name)
        entry = (
            previous
            if (same and previous is not None)
            else EcoEntry(
                pid=item.pid,
                name=item.name,
                rule_id=item.rule_id,
                create_time=ctime,
                applied_ts=stamp,
            )
        )
        entry.name = item.name or entry.name
        if item.rule_id:
            entry.rule_id = item.rule_id

        handle = _open_process(item.pid)
        if handle is None:
            result.failed.append((item, "无法打开进程（可能需要管理员权限）"))
            continue
        changed_any = False
        try:
            if use_qos and _set_qos(handle, True):
                entry.qos_changed = True
                changed_any = True
            if lower_priority:
                current = _get_priority(handle)
                # 原优先级不在白名单（例如系统/服务进程的 REALTIME）时不记录、
                # 也不降级，避免账本留下无法安全恢复的危险值。
                if current in ALLOWED_RESTORE_PRIORITIES:
                    if not entry.priority_changed:
                        entry.original_priority = int(current)
                    if _set_priority(handle, BELOW_NORMAL_PRIORITY_CLASS):
                        entry.priority_changed = True
                        changed_any = True
            if memory_priority and _set_memory_priority(handle, MEMORY_PRIORITY_LOW):
                entry.memory_changed = True
                changed_any = True
        finally:
            _close_handle(handle)

        if changed_any:
            entry.applied_ts = stamp
            existing[item.pid] = entry
            result.applied.append(entry)
        else:
            result.failed.append((item, "系统拒绝修改（权限不足或进程受保护）"))

    store.save(list(existing.values())[-MAX_RECORDS:])
    return result


def _protected_names(extra: Optional[Iterable[str]] = None) -> Set[str]:
    names: Set[str] = set()
    if extra:
        names.update(str(name or "").strip().lower() for name in extra if str(name or "").strip())
    try:
        from .memory import protected_names

        names.update(
            str(name or "").strip().lower() for name in protected_names() if str(name or "").strip()
        )
    except Exception:  # noqa: BLE001 - 保护名单源不可用时仍保留自身 PID / 身份校验
        logger.warning("读取系统保护名单失败，恢复时仅使用附加保护名单与自身 PID 过滤")
    return names


def _restore_entries(
    entries: Sequence[EcoEntry], *, protected: Optional[Iterable[str]] = None
) -> EcoRestoreResult:
    result = EcoRestoreResult()
    # 提权实例不能信任同用户普通进程可写的 eco.json：否则攻击者可伪造账本，
    # 诱使管理员实例修改任意系统 / 服务进程的调度优先级（confused deputy）。
    if is_elevated():
        for entry in entries:
            result.failed.append((entry, "提权实例拒绝恢复来自用户可写账本的条目"))
        logger.warning("当前为提权实例，拒绝从磁盘账本恢复 %d 个进程的调度设置", len(entries))
        return result
    guard = _protected_names(protected)
    own_pid = os.getpid()
    for entry in entries:
        if entry.pid <= 0 or entry.pid == own_pid:
            result.expired.append(entry)
            continue
        if entry.name and entry.name.strip().lower() in guard:
            result.expired.append(entry)
            continue
        if entry.priority_changed and entry.original_priority not in ALLOWED_RESTORE_PRIORITIES:
            logger.warning(
                "拒绝恢复非法原优先级记录：pid=%s 原优先级=%s", entry.pid, entry.original_priority
            )
            result.expired.append(entry)
            continue
        current_name = process_name(entry.pid)
        ctime = process_create_time(entry.pid)
        if not _same_process(entry, ctime, current_name):
            result.expired.append(entry)
            continue
        handle = _open_process(entry.pid)
        if handle is None:
            result.failed.append((entry, "无法打开进程（可能需要管理员权限）"))
            continue
        ok = True
        try:
            if entry.priority_changed and not _set_priority(handle, entry.original_priority):
                ok = False
            if entry.qos_changed and not _set_qos(handle, False):
                ok = False
            if entry.memory_changed and not _set_memory_priority(handle, MEMORY_PRIORITY_NORMAL):
                ok = False
        finally:
            _close_handle(handle)
        if ok:
            result.restored.append(entry)
        else:
            result.failed.append((entry, "系统拒绝恢复（权限不足或进程受保护）"))
    return result


def _elevated_restore_refusal() -> EcoRestoreResult:
    logger.warning("当前为提权实例，拒绝读取或改写用户可写的省内存账本")
    return EcoRestoreResult()


def restore_all(store: EcoStore, *, protected: Optional[Iterable[str]] = None) -> EcoRestoreResult:
    """恢复所有仍在运行的已记账进程；进程已退出则直接销账。"""
    if is_elevated():
        return _elevated_restore_refusal()
    entries = store.load()
    result = _restore_entries(entries, protected=protected)
    keep = {entry.pid for entry, _reason in result.failed}
    remaining = [entry for entry in entries if entry.pid in keep]
    store.save(remaining)
    return result


def restore_by_pid(
    store: EcoStore, pid: int, *, protected: Optional[Iterable[str]] = None
) -> EcoRestoreResult:
    if is_elevated():
        return _elevated_restore_refusal()
    entries = store.load()
    matched = [entry for entry in entries if entry.pid == int(pid)]
    others = [entry for entry in entries if entry.pid != int(pid)]
    result = _restore_entries(matched, protected=protected)
    keep = [entry for entry, _reason in result.failed]
    store.save(others + keep)
    return result


def restore_by_rule(
    store: EcoStore, rule_id: str, *, protected: Optional[Iterable[str]] = None
) -> EcoRestoreResult:
    if is_elevated():
        return _elevated_restore_refusal()
    entries = store.load()
    matched = [entry for entry in entries if entry.rule_id == rule_id]
    others = [entry for entry in entries if entry.rule_id != rule_id]
    result = _restore_entries(matched, protected=protected)
    keep = [entry for entry, _reason in result.failed]
    store.save(others + keep)
    return result


def apply_items_from_statuses(statuses: Sequence[Any], rule_id: str) -> List[PlanItem]:
    """从控制台的 AgentStatus 里抽出某个 Agent 当前运行的进程。"""
    items: List[PlanItem] = []
    for status in statuses:
        if getattr(status, "rule_id", "") != rule_id or not getattr(status, "running", False):
            continue
        for proc in getattr(status, "processes", []) or []:
            items.append(
                PlanItem(
                    pid=int(getattr(proc, "pid", 0) or 0),
                    name=str(getattr(proc, "name", "") or ""),
                    rule_id=rule_id,
                )
            )
    return items


def status_summary(store: EcoStore) -> str:
    """给界面用的一句话状态：作用于几个 Agent、几个进程。"""
    entries = store.load()
    if not entries:
        return "尚未作用于任何进程"
    rules = len(count_by_rule(entries))
    return f"已作用于 {rules} 个 Agent · {len(entries)} 个进程（减少调度机会，不减少内存占用）"
