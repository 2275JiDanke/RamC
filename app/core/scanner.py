"""
scanner.py - Agent 识别与状态扫描（纯逻辑，不依赖 Qt）

识别策略：
  对每个进程都读取命令行，并用「进程名精确匹配」或「命令行关键字匹配」判断归属
  （匹配规则本身在 core/matcher.py，本模块只负责枚举与采集）。
  为避免每轮都做昂贵的 cmdline 系统调用，按 (PID, 进程名) 做命令行缓存：
  同一进程在存活期间只读取一次命令行，后续扫描直接复用；进程退出后缓存自动清理。

归属规则：同一进程命中多条规则时只归属第一条（按规则顺序），避免重复计数。

内存分级：
  每个进程记录「工作集（Working Set，可被 EmptyWorkingSet 回收）」与
  「私有提交（Private Bytes，进程独占）」两个维度，供界面展开查看。
  同时标记「是否可安全清理」与「命中原因」，便于用户理解归属来源。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import psutil

from . import i18n
from .config import Config
from .file_version import read_company_name
from .ignore_rules import parse_entries
from .matcher import IGNORED_PROCESS_NAMES, classify_process, first_match, ordered_rules
from .winpath import normalize_local_exe_path

# Toolhelp 快照与 ctypes WinDLL 在多线程同时调用时出现过 0xC0000005：
# 正常 GUI 只有一条扫描线程，但测试/多实例会并发。这里把 Win32 枚举串行化，
# 单次快照只有几毫秒，代价远小于偶发崩溃。
_WIN32_LOCK = threading.Lock()

MB = 1024 * 1024

# 未识别进程的最低工作集。低于这个值的进程数量多、收益低，全部列出来只会淹没有效信息。
UNMATCHED_MIN_MB = 400.0
# 卡片只展示最靠前的几个；更多候选留给用户去规则页自己排查。
UNMATCHED_LIMIT = 5
# 未识别进程的内存探测要遍历所有进程，比命中规则的采集贵得多。
# 每 30 秒刷新一次，平均到每轮扫描只有几毫秒；规则一变则立即重算。
UNMATCHED_REFRESH_SEC = 30.0
# 命令行缓存上限：正常机器只有几百个进程，超过上限说明有异常（例如遍历了大量
# 短命子进程），按最近使用时间淘汰，避免长时间驻留无限增长。
CMDLINE_CACHE_MAX = 2000
# 连续多少轮未再被访问就淘汰。seen_pids 已经会清死进程，这一层兜住异常路径。
CMDLINE_CACHE_MAX_AGE = 12
# AP93：缓存命中时每 3 轮核验一次 PID 创建时间（5 秒轮询约 15 秒内识别 PID 复用），
# 其余轮次跳过 Win32 创建时间调用，降低后台驻留 CPU。
CMDLINE_VALIDATE_EVERY = 3


@dataclass(frozen=True)
class ScanTimings:
    """一次扫描的分阶段耗时，单位毫秒。

    各阶段按实际执行顺序拆分，互不重叠；`total_ms` 是整轮墙钟时间，
    因此会略大于各阶段之和（函数调用、快照整理等零碎开销）。
    这些数字只用于诊断，不参与调度决策。
    """

    enumerate_ms: float = 0.0  # 枚举 pid/name/ppid
    cmdline_ms: float = 0.0  # 命令行缓存命中与读取
    match_ms: float = 0.0  # 规则匹配 + 未识别候选廉价过滤
    memory_ms: float = 0.0  # 命中规则后的内存/CPU 采集
    children_ms: float = 0.0  # 子进程继承（含其命令行与内存采集）
    unmatched_ms: float = 0.0  # 未识别候选内存探测（仅窗口到期时）
    summarize_ms: float = 0.0  # 汇总、排序与缓存清理
    total_ms: float = 0.0
    processes: int = 0  # 本轮需要检查的进程数（已排除全局忽略）
    matched_processes: int = 0  # 归属到 Agent 的进程数
    rules: int = 0
    running_agents: int = 0
    unmatched_reused: bool = False
    cache_entries: int = 0  # 本轮结束后命令行缓存的条数
    cache_removed: int = 0  # 本轮淘汰的缓存条数（死进程 / 过期 / 超上限）
    cache_max: int = CMDLINE_CACHE_MAX

    def stages(self) -> List[Tuple[str, float]]:
        """按执行顺序返回 (阶段键, 毫秒)，供 UI/CLI 生成诊断信息。"""
        return [
            ("enumerate", self.enumerate_ms),
            ("cmdline", self.cmdline_ms),
            ("match", self.match_ms),
            ("memory", self.memory_ms),
            ("children", self.children_ms),
            ("unmatched", self.unmatched_ms),
            ("summarize", self.summarize_ms),
        ]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_ms": self.total_ms,
            "processes": self.processes,
            "matched_processes": self.matched_processes,
            "rules": self.rules,
            "running_agents": self.running_agents,
            "unmatched_reused": self.unmatched_reused,
            "cache": {
                "entries": self.cache_entries,
                "removed": self.cache_removed,
                "max": self.cache_max,
            },
            "stages": {key: value for key, value in self.stages()},
        }


# 这些进程即使没命中 Agent 规则，也不该出现在「未识别」里：
# 系统外壳、浏览器主进程本身内存就高，但它们不是待监控的 Agent。
UNMATCHED_IGNORED_NAMES = frozenset(
    {
        "explorer.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "textinputhost.exe",
        "applicationframehost.exe",
        "runtimebroker.exe",
        "dllhost.exe",
        "widgets.exe",
        "widgetservice.exe",
        "msmpeng.exe",
        "securityhealthservice.exe",
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "360se.exe",
        "qqbrowser.exe",
    }
)


def is_unmatched_candidate(name_lower: str, exe_hint: str) -> bool:
    """是否值得为「未识别进程」采集内存。

    只做廉价判断（进程名 + 命令行首段），不碰内存/CPU：
    - 系统目录里的程序一律跳过，避免把系统服务当成待收录 Agent；
    - 系统外壳与浏览器跳过，它们的高内存是正常现象；
    - 名字为空或已在全局忽略表里的跳过。
    """
    if not name_lower or name_lower in IGNORED_PROCESS_NAMES:
        return False
    if name_lower in UNMATCHED_IGNORED_NAMES:
        return False
    path = (exe_hint or "").strip().strip('"').lower()
    return not path.startswith("c:\\windows\\")


@dataclass
class ProcessMatch:
    pid: int
    name: str
    memory_mb: float  # 工作集 Working Set，EmptyWorkingSet 回收对象
    private_mb: float  # 私有提交 Private Bytes
    cpu_percent: float = 0.0
    cmdline: str = ""
    can_clean: bool = True  # 是否建议清理
    keep_hint: str = ""  # 不建议清理的原因
    match_reason: str = ""  # 归属原因，如「进程名 cursor.exe」「关键字 trae」
    exe_path: str = ""  # 命令行首段（镜像路径），用于「只忽略此路径」
    create_time: float = 0.0  # 扫描期进程创建时间；清理链路用于防止 PID 复用


@dataclass
class ProcessSample:
    """扫描到的单个进程工作集快照（仅在守护模式启用时采集）。"""

    pid: int
    name: str
    ppid: int = 0
    memory_mb: float = 0.0  # 工作集
    private_mb: float = 0.0
    exe_path: str = ""
    rule_id: str = ""  # 命中的受管应用规则；未命中为空
    category: str = ""
    can_clean: bool = True
    keep_hint: str = ""
    create_time: float = 0.0  # 创建时间，用于执行前校验 PID 身份


@dataclass
class AgentStatus:
    rule_id: str
    name: str
    vendor: str = ""
    color: str = "#00E5CC"
    enabled: bool = True
    builtin: bool = False
    running: bool = False
    processes: List[ProcessMatch] = field(default_factory=list)
    total_memory_mb: float = 0.0  # 工作集合计
    total_private_mb: float = 0.0  # 私有提交合计
    cpu_percent: float = 0.0  # 各进程 CPU% 之和（单核百分比，可 >100）
    idle_sec: float = 0.0  # CPU 持续低于告警空闲阈值的秒数
    last_seen: float = 0.0  # unix 时间戳，0 表示尚未观测到运行
    # v0.37.0：这条规则自己的限值（MB）。0 表示没单独设，跟随全局默认值。
    alert_mb: int = 0
    # v0.68.0（AP82）：自动清理保护标记（空串 / "generating"）。
    # 前台 Agent 正在生成时只标记、不自动清理；手动清理不受影响。
    cleanup_mark: str = ""
    # beta0.0.3：受管应用分类、规则优先级与应用级清理策略。
    category: str = "agent"
    priority: int = 0
    auto_trim: bool = False
    auto_trim_allowed: bool = True
    trim_skip_foreground: bool = True
    trim_idle_sustain_sec: int = 60

    @property
    def process_count(self) -> int:
        return len(self.processes)

    @property
    def cleanable_pids(self) -> List[int]:
        return [p.pid for p in self.processes if p.can_clean]

    @property
    def cleanable_targets(self) -> List[Tuple[int, float]]:
        """可清理进程的 (pid, create_time)；时间缺失时保留 0 交给清理层 fail-closed。"""
        return [
            (p.pid, float(getattr(p, "create_time", 0.0) or 0.0))
            for p in self.processes
            if p.can_clean
        ]

    def is_redundant(
        self, threshold_mb: float, idle_cpu_max: float, idle_sec_required: float = 0.0
    ) -> bool:
        """判定为『冗余』：占着内存却持续空闲。

        三个条件缺一不可：内存超阈值、CPU 合计不高于空闲阈值、
        且这种空闲已经持续了 idle_sec_required 秒（避免一次抖动就弹窗）。
        """
        return (
            self.running
            and self.total_memory_mb >= threshold_mb
            and self.cpu_percent <= idle_cpu_max
            and self.idle_sec >= idle_sec_required
        )

    def limit_mb(self, default_mb: float) -> float:
        """这条 Agent 生效的限值：单条规则优先，没设就跟随全局默认。"""
        return float(self.alert_mb) if self.alert_mb > 0 else float(default_mb)

    def is_over_limit(self, default_mb: float) -> bool:
        """只看内存：正在运行且占用超过自己的限值，不等它空闲。"""
        limit = self.limit_mb(default_mb)
        return self.running and limit > 0 and self.total_memory_mb >= limit


def _win32_process_basics() -> Optional[List[Tuple[int, str, int]]]:
    """用 Toolhelp 快照一次性取 (pid, name, ppid)。

    为什么不用 `psutil.process_iter(attrs=["pid", "name", "ppid"])`：
    在 Windows 上首次取 ppid 会构建全量父进程映射，实测冷启动能到
    0.9–11 秒（受安全软件影响），把「首个扫描」拖成十几秒。Toolhelp
    快照一次系统调用就能拿到全部字段，冷启动通常只有几毫秒。

    返回 None 表示当前平台不支持或调用失败，调用方回落到 psutil。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateToolhelp32Snapshot
        create.argtypes = [wintypes.DWORD, wintypes.DWORD]
        create.restype = ctypes.c_void_p
        first = kernel32.Process32FirstW
        first.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
        first.restype = wintypes.BOOL
        next_proc = kernel32.Process32NextW
        next_proc.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
        next_proc.restype = wintypes.BOOL
        close = kernel32.CloseHandle
        close.argtypes = [ctypes.c_void_p]
        close.restype = wintypes.BOOL

        TH32CS_SNAPPROCESS = 0x00000002
        invalid_handle = ctypes.c_void_p(-1).value
        with _WIN32_LOCK:
            snapshot = create(TH32CS_SNAPPROCESS, 0)
            if not snapshot or snapshot == invalid_handle:
                return None
            rows: List[Tuple[int, str, int]] = []
            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                ok = first(snapshot, ctypes.byref(entry))
                while ok:
                    rows.append(
                        (
                            int(entry.th32ProcessID),
                            str(entry.szExeFile or ""),
                            int(entry.th32ParentProcessID),
                        )
                    )
                    ok = next_proc(snapshot, ctypes.byref(entry))
            finally:
                close(snapshot)
        return rows
    except Exception:  # noqa: BLE001 - 系统调用不可用时静默回落，不阻断扫描
        return None


def _win32_process_created(pid: int) -> float:
    """用 GetProcessTimes 低成本读取进程创建时间（Unix 秒）。

    为什么不直接 `psutil.Process.create_time()`：
    在 Windows 上它要为每个进程打开句柄并做安全检查，冷启动实测 150 个进程
    约 240–330 ms，是首轮扫描最大的一笔开销；同样的信息用
    OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + GetProcessTimes
    只需要约 0.5 ms。失败时返回 0，调用方仍可用命令行缓存，只是无法识别
    PID 复用；下一次能读到时间时会自动校正。
    """
    if sys.platform != "win32":
        return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        with _WIN32_LOCK:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            open_process.restype = ctypes.c_void_p
            get_times = kernel32.GetProcessTimes
            get_times.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            get_times.restype = wintypes.BOOL
            close = kernel32.CloseHandle
            close.argtypes = [ctypes.c_void_p]
            close.restype = wintypes.BOOL

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle or handle == ctypes.c_void_p(-1).value:
                return 0.0
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            try:
                if not get_times(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    return 0.0
            finally:
                close(handle)
            ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
            return ticks / 10_000_000 - 11_644_473_600
    except Exception:  # noqa: BLE001 - 权限不足或系统调用不可用时回落
        return 0.0


class AgentScanner:
    """Agent 扫描器。维护命令行缓存与最后活跃时间。"""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._last_seen: Dict[str, float] = {}
        self._idle_since: Dict[str, float] = {}  # rule_id -> 开始空闲的时间戳
        # pid -> (进程名, 创建时间, 命令行, exe 提示)：带创建时间才能识别 PID 复用
        self._cmdline_cache: Dict[int, Tuple[str, float, str, str]] = {}
        # pid -> 最近一次命中的扫描代次；用于清理长期没再出现的条目
        self._cmdline_touched: Dict[int, int] = {}
        # pid -> 最近一次核验创建时间的扫描代次（AP93：每 3 轮核验一次 PID 复用，
        # 其余轮次直接命中缓存，减少每 5 秒一次的全量 Win32 创建时间调用）
        self._cmdline_checked: Dict[int, int] = {}
        self._scan_generation = 0
        self._self_pid = os.getpid()
        self.last_scan_ms = 0.0
        self.last_timings = ScanTimings()
        # 最近一次扫描里「没命中任何规则、但工作集很高」的进程。
        # 只在 scan(collect_unmatched=True) 时填充；CLI 默认关闭，保持扫描开销不变。
        self.last_unmatched: List[ProcessMatch] = []
        # beta0.0.3：仅守护启用（collect_all_processes=True）时填充的全进程工作集快照。
        self.last_process_samples: List[ProcessSample] = []
        self._unmatched_next_at = 0.0
        self._unmatched_rules_sig: Tuple[Any, ...] = ()

    # ---------- 低层读取 ----------
    def _read_cmdline(self, proc: psutil.Process) -> Tuple[str, str]:
        """返回 (完整命令行, 本地可执行文件路径提示)。

        exe 提示优先取 `psutil.Process.exe()`；不再无条件信任命令行首段，
        `argv[0]` 仅在它是本地磁盘绝对路径（非 UNC / 设备命名空间 / 相对路径）
        时作为兜底。这样恶意命令行不能诱使扫描器读取远程共享触发 SMB 认证。
        """
        exe_path = ""
        try:
            getter = getattr(proc, "exe", None)
            if callable(getter):
                exe_path = normalize_local_exe_path(getter()).lower()
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
            exe_path = ""
        except Exception:  # noqa: BLE001
            exe_path = ""

        try:
            parts = proc.cmdline()
            if not parts:
                return "", exe_path
            text = " ".join(str(p) for p in parts).lower()
            if not exe_path:
                exe_path = normalize_local_exe_path(parts[0]).lower()
            return text, exe_path
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            return "", exe_path
        except Exception:  # noqa: BLE001
            return "", exe_path

    def _cmdline_cached(self, proc: psutil.Process, pid: int, name_lower: str) -> Tuple[str, str]:
        """命令行缓存：进程存活期间只读取一次，大幅降低后台开销。

        缓存键包含创建时间：Windows 会复用 PID，只比 PID + 进程名时，
        新进程会沿用旧进程的命令行，导致归属错误。
        """
        cached = self._cmdline_cache.get(pid)
        current = self._scan_generation
        created = 0.0
        if cached is not None and cached[0] == name_lower and cached[1] > 0:
            checked = self._cmdline_checked.get(pid, -(10**9))
            if current - checked < CMDLINE_VALIDATE_EVERY:
                self._cmdline_touched[pid] = current
                return cached[2], cached[3]
            created = _win32_process_created(pid)
            # AP137：创建时间取不到（0）时无法证明还是同一进程，绝不复用缓存
            if created > 0 and abs(cached[1] - created) < 0.01:
                self._cmdline_checked[pid] = current
                self._cmdline_touched[pid] = current
                return cached[2], cached[3]
        if created <= 0:
            created = _win32_process_created(pid)
        cmdline, exe_hint = self._read_cmdline(proc)
        self._cmdline_cache[pid] = (name_lower, created, cmdline, exe_hint)
        self._cmdline_touched[pid] = current
        self._cmdline_checked[pid] = current
        return cmdline, exe_hint

    def _prune_cmdline_cache(self, seen_pids: Set[int]) -> int:
        """按代次清理命令行缓存：先删死进程，再删太久没命中的，最后兜上限。

        只靠 `seen_pids` 不够稳：扫描中途抛异常、或子进程枚举漏掉 pid 时，
        条目会一直留着。代次是第二道保险；上限是第三道。
        """
        removed = 0
        for pid in set(self._cmdline_cache) - seen_pids:
            self._cmdline_cache.pop(pid, None)
            self._cmdline_touched.pop(pid, None)
            self._cmdline_checked.pop(pid, None)
            removed += 1

        current = self._scan_generation
        for pid in list(self._cmdline_cache):
            touched = self._cmdline_touched.get(pid, 0)
            if current - touched > CMDLINE_CACHE_MAX_AGE:
                self._cmdline_cache.pop(pid, None)
                self._cmdline_touched.pop(pid, None)
                self._cmdline_checked.pop(pid, None)
                removed += 1

        overflow = len(self._cmdline_cache) - CMDLINE_CACHE_MAX
        if overflow > 0:
            oldest = sorted(self._cmdline_touched.items(), key=lambda item: item[1])[:overflow]
            for pid, _touched in oldest:
                self._cmdline_cache.pop(pid, None)
                self._cmdline_touched.pop(pid, None)
                self._cmdline_checked.pop(pid, None)
                removed += 1
        self._cmdline_checked = {
            pid: gen for pid, gen in self._cmdline_checked.items() if pid in self._cmdline_cache
        }
        return removed

    def _cpu_of(self, proc: psutil.Process) -> float:
        """非阻塞 CPU 采样：psutil 用上一次调用值计算增量，首次为 0。"""
        try:
            return proc.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    # ---------- 扫描 ----------
    def _baseline_processes(self) -> List[Tuple[int, str, int, psutil.Process]]:
        """返回本轮需要检查的 (pid, name, ppid, process)。

        优先走 Windows Toolhelp 快照；失败或非 Windows 时回落到 psutil。
        两条路径都在这里过滤自身与全局忽略进程，主循环只处理候选。
        """
        rows = _win32_process_basics()
        result: List[Tuple[int, str, int, psutil.Process]] = []
        if rows is not None:
            # 快照只提供 ppid；pid/name 交给 psutil.process_iter 取，
            # 这样能复用 psutil 的进程对象缓存（create_time 已缓存），
            # 后续命令行缓存校验不会每轮重新调用一次 create_time。
            ppid_map = {row_pid: row_ppid for row_pid, _name, row_ppid in rows}
            try:
                for proc in psutil.process_iter(attrs=["pid", "name"], ad_value=None):
                    try:
                        info = proc.info
                        raw_pid = info.get("pid")
                        name = info.get("name") or ""
                        if not raw_pid or raw_pid == self._self_pid:
                            continue
                        pid = int(raw_pid)
                        if name.lower() in IGNORED_PROCESS_NAMES:
                            continue
                        result.append((pid, name, int(ppid_map.get(pid, 0)), proc))
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue
                    except Exception:  # noqa: BLE001
                        continue
            except Exception:  # noqa: BLE001
                pass
            return result

        try:
            for proc in psutil.process_iter(attrs=["pid", "name", "ppid"], ad_value=None):
                try:
                    info = proc.info
                    raw_pid = info.get("pid")
                    name = info.get("name") or ""
                    if not raw_pid or raw_pid == self._self_pid:
                        continue
                    if name.lower() in IGNORED_PROCESS_NAMES:
                        continue
                    result.append((int(raw_pid), name, int(info.get("ppid") or 0), proc))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        return result

    def scan(
        self,
        rules: Optional[List[Dict[str, Any]]] = None,
        idle_cpu_max: Optional[float] = None,
        collect_unmatched: bool = False,
        unmatched_ignore: Optional[List[str]] = None,
        collect_all_processes: bool = False,
    ) -> List[AgentStatus]:
        """扫描一次，返回所有规则（含未运行的）的当前状态。

        rules / idle_cpu_max / unmatched_ignore 由调用方（GUI 线程）传入快照，
        避免后台线程直接读 Config：设置页改配置时可能正写到一半，读到半更新的值
        会得到一次诡异结果。idle_cpu_max 为 None 时才回落到自读配置（CLI 这类
        单线程调用方）。

        collect_unmatched=True 时额外产出 last_unmatched：未命中任何规则、
        工作集超过 UNMATCHED_MIN_MB 的进程。默认关闭，CLI 与旧调用方不受影响。
        unmatched_ignore 是忽略条目列表，支持 name: / path: / cmdline: 三种范围
        （旧裸进程名按 name 处理）；匹配大小写不敏感，路径按 normcase 比较。
        """
        started = time.perf_counter()
        self._scan_generation += 1
        rules = list(rules) if rules is not None else self.config.enabled_rules()
        ignore_rules = parse_entries(unmatched_ignore or [])
        matched: Dict[str, List[ProcessMatch]] = {r["id"]: [] for r in rules}
        seen_pids: Set[int] = set()
        if not collect_unmatched:
            self.last_unmatched = []
        if not collect_all_processes:
            self.last_process_samples = []
        samples_by_pid: Dict[int, ProcessSample] = {}
        # pid -> (name, cmdline, exe_hint)：未命中规则的候选，等子进程归属算完再采内存
        unmatched: Dict[int, Tuple[str, str, str]] = {}

        # 进程树信息：用于把 Agent 派生的子进程（渲染器、辅助服务）归到同一个 Agent。
        # 豆包这类 Chromium 应用里，主进程叫 Doubao.exe，子进程却可能是
        # file_utils_host.exe / aha_doctor.exe，只按名字匹配会漏掉一大半内存。
        proc_index: Dict[int, Tuple[str, int]] = {}  # pid -> (name, ppid)
        children: Dict[int, List[int]] = {}
        handles: Dict[int, psutil.Process] = {}

        enumerate_started = time.perf_counter()
        try:
            # 第一阶段只枚举 pid/name/ppid（廉价）。命令行与内存都留到第二阶段，
            # 这样「进程枚举」的耗时不会被后续系统调用混进来。
            for pid, name, ppid, proc in self._baseline_processes():
                seen_pids.add(pid)
                proc_index[pid] = (name, ppid)
                handles[pid] = proc
                if ppid:
                    children.setdefault(ppid, []).append(pid)
        except Exception:  # noqa: BLE001
            pass
        enumerate_ms = (time.perf_counter() - enumerate_started) * 1000

        cmdline_ms = 0.0
        match_ms = 0.0
        memory_ms = 0.0
        # 发布者（CompanyName）读取要走版本资源，比较贵：只有在存在带 publishers
        # 的规则时才查，并按 exe 路径缓存；没有这类规则时本轮扫描零额外开销。
        needs_publisher = any(
            bool(r.get("publishers")) or bool(r.get("signature_publishers")) for r in rules
        )
        publisher_cache: Dict[str, str] = {}
        for pid, (name, ppid) in proc_index.items():
            handle = handles.get(pid)
            if handle is None:
                continue
            name_l = name.lower()
            try:
                tick = time.perf_counter()
                cmdline, exe_hint = self._cmdline_cached(handle, pid, name_l)
                cmdline_ms += (time.perf_counter() - tick) * 1000

                tick = time.perf_counter()
                parent_name_l = proc_index.get(ppid, ("", 0))[0].lower() if ppid else ""
                publisher = ""
                if needs_publisher and exe_hint:
                    cache_key = exe_hint.strip('"')
                    if cache_key not in publisher_cache:
                        publisher_cache[cache_key] = read_company_name(cache_key)
                    publisher = publisher_cache[cache_key]
                memory_for_all: Optional[Tuple[float, float]] = None
                created_for_all = 0.0
                if collect_all_processes:
                    memory_for_all = self._memory_of(handle)
                    created_for_all = self._create_time_of(handle)
                    memory_ms += (time.perf_counter() - tick) * 1000
                # 先判断是否命中任一规则，未命中则按需采集内存与 CPU，降低开销
                hit_rule, reason = first_match(
                    rules, name_l, cmdline, exe_hint, parent_name_l, publisher
                )
                if hit_rule is None:
                    if collect_all_processes and memory_for_all is not None:
                        can_clean, keep_hint = classify_process(name_l)
                        samples_by_pid[pid] = ProcessSample(
                            pid=pid,
                            name=name,
                            ppid=ppid,
                            memory_mb=memory_for_all[0],
                            private_mb=memory_for_all[1],
                            exe_path=(exe_hint or "")[:300],
                            can_clean=can_clean,
                            keep_hint=keep_hint,
                            create_time=created_for_all,
                        )
                    if (
                        collect_unmatched
                        and is_unmatched_candidate(name_l, exe_hint)
                        and not any(
                            rule.matches(name_l, exe_hint, cmdline) for rule in ignore_rules
                        )
                    ):
                        unmatched[pid] = (name, cmdline, exe_hint)
                    match_ms += (time.perf_counter() - tick) * 1000
                    continue
                match_ms += (time.perf_counter() - tick) * 1000

                tick = time.perf_counter()
                match = self._make_match(
                    handle,
                    pid,
                    name,
                    cmdline,
                    reason,
                    memory=memory_for_all,
                    exe_path=exe_hint,
                )
                memory_ms += (time.perf_counter() - tick) * 1000
                if match is not None:
                    self._mark_protected(hit_rule, match)
                    matched[hit_rule["id"]].append(match)
                    if collect_all_processes:
                        samples_by_pid[pid] = ProcessSample(
                            pid=pid,
                            name=name,
                            ppid=ppid,
                            memory_mb=match.memory_mb,
                            private_mb=match.private_mb,
                            exe_path=match.exe_path,
                            rule_id=str(hit_rule.get("id", "")),
                            category=str(hit_rule.get("category", "agent") or "agent"),
                            can_clean=match.can_clean,
                            keep_hint=match.keep_hint,
                            create_time=created_for_all,
                        )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:  # noqa: BLE001
                continue

        children_started = time.perf_counter()
        self._inherit_children(rules, matched, children, proc_index, handles)
        children_ms = (time.perf_counter() - children_started) * 1000

        unmatched_ms = 0.0
        unmatched_reused = False
        if collect_unmatched:
            signature = (
                tuple(
                    (
                        r.get("id"),
                        tuple(r.get("process_names", []) or []),
                        tuple(r.get("exe_keywords", []) or []),
                        tuple(r.get("cmdline_keywords", []) or []),
                        tuple(r.get("exclude_keywords", []) or []),
                        tuple(r.get("cmdline_patterns", []) or []),
                        tuple(r.get("parent_names", []) or []),
                        tuple(r.get("publishers", []) or []),
                        bool(r.get("mcp", False)),
                        bool(r.get("include_children", True)),
                    )
                    for r in rules
                ),
                tuple(rule.entry for rule in ignore_rules),
            )
            now_mono = time.monotonic()
            if signature != self._unmatched_rules_sig or now_mono >= self._unmatched_next_at:
                assigned = {match.pid for items in matched.values() for match in items}
                probe_started = time.perf_counter()
                self.last_unmatched = self._collect_unmatched(unmatched, assigned, handles)
                unmatched_ms = (time.perf_counter() - probe_started) * 1000
                self._unmatched_rules_sig = signature
                self._unmatched_next_at = now_mono + UNMATCHED_REFRESH_SEC
            else:
                # 30 秒节流窗口内直接复用上一轮结果；诊断页要明确标出来，
                # 否则 0 ms 会被误读成「未识别探测已经优化到不花时间」。
                unmatched_reused = True

        summarize_started = time.perf_counter()
        # 清理已退出 / 太久没再出现的命令行缓存，防止长时间驻留后缓存膨胀
        cache_removed = self._prune_cmdline_cache(seen_pids)
        cache_entries = len(self._cmdline_cache)

        now = time.time()
        idle_cpu_max = (
            float(idle_cpu_max)
            if idle_cpu_max is not None
            else float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0)
        )
        statuses: List[AgentStatus] = []
        for rule in rules:
            procs = matched.get(rule["id"], [])
            total = round(sum(p.memory_mb for p in procs), 1)
            total_private = round(sum(p.private_mb for p in procs), 1)
            # 求和而不是求平均：CPU% 是单核百分比，跨进程取平均会让
            # 「20 个空闲子进程 + 1 个满载子进程」看起来像空闲。
            cpu_total = round(sum(p.cpu_percent for p in procs), 1)
            running = bool(procs)
            if running:
                self._last_seen[rule["id"]] = now
            if running and cpu_total <= idle_cpu_max:
                idle_since = self._idle_since.setdefault(rule["id"], now)
                idle_sec = round(now - idle_since, 1)
            else:
                self._idle_since.pop(rule["id"], None)
                idle_sec = 0.0
            statuses.append(
                AgentStatus(
                    rule_id=rule["id"],
                    name=rule.get("name", rule["id"]),
                    vendor=rule.get("vendor", ""),
                    color=rule.get("color", "#00E5CC"),
                    enabled=rule.get("enabled", True),
                    builtin=bool(rule.get("builtin", False)),
                    running=running,
                    processes=procs,
                    total_memory_mb=total,
                    total_private_mb=total_private,
                    cpu_percent=cpu_total,
                    idle_sec=idle_sec,
                    last_seen=self._last_seen.get(rule["id"], 0.0),
                    alert_mb=int(rule.get("alert_mb", 0) or 0),
                    category=str(rule.get("category", "agent") or "agent"),
                    priority=int(rule.get("priority", 0) or 0),
                    auto_trim=bool(rule.get("auto_trim", False)),
                    auto_trim_allowed=bool(rule.get("auto_trim_allowed", True)),
                    trim_skip_foreground=bool(rule.get("trim_skip_foreground", True)),
                    trim_idle_sustain_sec=int(rule.get("trim_idle_sustain_sec", 60) or 60),
                )
            )

        if collect_all_processes:
            for rule in rules:
                for match in matched.get(rule["id"], []):
                    sample = samples_by_pid.get(match.pid)
                    if sample is None:
                        continue
                    sample.rule_id = str(rule.get("id", ""))
                    sample.category = str(rule.get("category", "agent") or "agent")
                    sample.memory_mb = match.memory_mb
                    sample.private_mb = match.private_mb
                    sample.can_clean = match.can_clean
                    sample.keep_hint = match.keep_hint
            self.last_process_samples = sorted(
                samples_by_pid.values(),
                key=lambda item: (-item.memory_mb, item.name.lower(), item.pid),
            )

        # 运行中的按内存降序，便于优先关注高占用项
        statuses.sort(key=lambda s: (not s.running, -s.total_memory_mb, s.name))
        summarize_ms = (time.perf_counter() - summarize_started) * 1000
        total_ms = (time.perf_counter() - started) * 1000
        self.last_timings = ScanTimings(
            enumerate_ms=round(enumerate_ms, 1),
            cmdline_ms=round(cmdline_ms, 1),
            match_ms=round(match_ms, 1),
            memory_ms=round(memory_ms, 1),
            children_ms=round(children_ms, 1),
            unmatched_ms=round(unmatched_ms, 1),
            summarize_ms=round(summarize_ms, 1),
            total_ms=round(total_ms, 1),
            processes=len(seen_pids),
            matched_processes=sum(len(items) for items in matched.values()),
            rules=len(rules),
            running_agents=sum(1 for status in statuses if status.running),
            unmatched_reused=unmatched_reused,
            cache_entries=cache_entries,
            cache_removed=cache_removed,
            cache_max=CMDLINE_CACHE_MAX,
        )
        self.last_scan_ms = self.last_timings.total_ms
        return statuses

    def _collect_unmatched(
        self,
        candidates: Dict[int, Tuple[str, str, str]],
        assigned: Set[int],
        handles: Dict[int, psutil.Process],
    ) -> List[ProcessMatch]:
        """为未识别候选采集内存，保留工作集超过阈值的前 UNMATCHED_LIMIT 个。

        内存读取放在这里而不是枚举循环里：先排除系统路径/浏览器/已归属进程，
        真正需要 probe 的数量通常只有几十个，避免每轮为几百个进程多付系统调用。
        只读 memory_info，不读 CPU；CPU 等确认入选后再由 _make_match 采集。
        """
        picked: List[Tuple[int, ProcessMatch]] = []
        for pid, (name, cmdline, exe_hint) in candidates.items():
            if pid in assigned:
                continue
            handle = handles.get(pid)
            if handle is None:
                continue
            memory = self._memory_of(handle)
            if memory is None:
                continue
            rss_mb, private_mb = memory
            if rss_mb < UNMATCHED_MIN_MB:
                continue
            match = self._make_match(
                handle, pid, name, cmdline, "", memory=memory, exe_path=exe_hint
            )
            if match is not None:
                picked.append((pid, match))
        picked.sort(key=lambda item: (-item[1].memory_mb, item[1].name.lower(), item[0]))
        return [match for _pid, match in picked[:UNMATCHED_LIMIT]]

    def _create_time_of(self, proc: psutil.Process) -> float:
        try:
            return round(float(proc.create_time()), 3)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def _memory_of(self, proc: psutil.Process) -> Optional[Tuple[float, float]]:
        """读取 (工作集 MB, 私有提交 MB)；进程退出或没权限时返回 None。"""
        try:
            mem = proc.memory_info()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return None
        except Exception:  # noqa: BLE001
            return None
        if mem is None:
            return None
        return (
            round(mem.rss / MB, 1),
            round(getattr(mem, "private", 0) / MB, 1),
        )

    def _make_match(
        self,
        proc: psutil.Process,
        pid: int,
        name: str,
        cmdline: str,
        reason: str,
        memory: Optional[Tuple[float, float]] = None,
        exe_path: str = "",
    ) -> Optional[ProcessMatch]:
        """采集单个进程的内存 / CPU 并打包成 ProcessMatch；进程已退出返回 None。"""
        if memory is None:
            memory = self._memory_of(proc)
        if memory is None:
            return None
        memory_mb, private_mb = memory
        name_l = name.lower()
        can_clean, keep_hint = classify_process(name_l)
        return ProcessMatch(
            pid=pid,
            name=name,
            memory_mb=memory_mb,
            private_mb=private_mb,
            cpu_percent=round(self._cpu_of(proc), 1),
            cmdline=cmdline[:300],
            can_clean=can_clean,
            keep_hint=keep_hint,
            match_reason=reason,
            exe_path=(exe_path or "")[:300],
            create_time=self._create_time_of(proc),
        )

    @staticmethod
    def _mark_protected(rule: Dict[str, Any], match: ProcessMatch) -> None:
        """档案声明的受保护子进程照常归组，但始终不可清理。"""
        protected = {
            str(item).strip().lower()
            for item in (rule.get("protected_children", []) or [])
            if str(item).strip()
        }
        if protected and match.name.lower() in protected:
            match.can_clean = False
            match.keep_hint = i18n.tr("受保护子进程，不自动清理")

    def _inherit_children(
        self,
        rules: List[Dict[str, Any]],
        matched: Dict[str, List[ProcessMatch]],
        children: Dict[int, List[int]],
        proc_index: Dict[int, Tuple[str, int]],
        handles: Dict[int, psutil.Process],
    ) -> None:
        """把 Agent 主进程派生出的子进程并入同一 Agent。

        规则可用 `include_children: false` 关闭。逐层下钻最多 6 层、每个 Agent
        最多补 200 个节点，避免异常进程树把扫描拖死。
        """
        if not children:
            return
        assigned = {match.pid for items in matched.values() for match in items}
        for rule in ordered_rules(rules):
            if not rule.get("include_children", True):
                continue
            seeds = [match.pid for match in matched.get(rule["id"], [])]
            if not seeds:
                continue
            queue: List[Tuple[int, int]] = [(pid, 0) for pid in seeds]
            seen = set(seeds)
            added = 0
            while queue and added < 200:
                parent_pid, depth = queue.pop(0)
                if depth >= 6:
                    continue
                parent_name = proc_index.get(parent_pid, ("", 0))[0]
                for child_pid in children.get(parent_pid, []):
                    if child_pid in seen or child_pid in assigned:
                        continue
                    seen.add(child_pid)
                    info = proc_index.get(child_pid)
                    handle = handles.get(child_pid)
                    if info is None or handle is None:
                        continue
                    if info[0].lower() in IGNORED_PROCESS_NAMES:
                        continue
                    cmdline, exe_hint = self._cmdline_cached(handle, child_pid, info[0].lower())
                    match = self._make_match(
                        handle,
                        child_pid,
                        info[0],
                        cmdline,
                        f"父进程 {parent_name}",
                        exe_path=exe_hint,
                    )
                    if match is None:
                        continue
                    self._mark_protected(rule, match)
                    matched[rule["id"]].append(match)
                    assigned.add(child_pid)
                    queue.append((child_pid, depth + 1))
                    added += 1

    def find_redundant(self, statuses: List[AgentStatus]) -> List[AgentStatus]:
        """按配置筛选冗余 Agent（内存超阈值 + CPU 持续空闲）。"""
        threshold = float(self.config.get("monitor.alert_threshold_mb", 800))
        idle_cpu = float(self.config.get("monitor.alert_idle_cpu_max", 5.0))
        sustain = float(self.config.get("monitor.alert_sustain_sec", 60) or 0)
        return [s for s in statuses if s.is_redundant(threshold, idle_cpu, sustain)]
