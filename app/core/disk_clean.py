"""disk_clean.py - 磁盘空间清理核心（v0.57.0，阶段 C2）。

只处理「白名单类别」里的文件：用户临时文件、浏览器缓存、开发工具缓存、
崩溃转储、Windows 更新缓存、系统临时文件。扫描只读；选择与确认后优先移入
回收站（Windows SHFileOperation + FOF_ALLOWUNDO），回收站不可用时默认跳过并
报告，只有调用方显式允许才会永久删除。

安全边界：
  - 清理目标必须严格位于当前类别的白名单根目录之内（真实路径校验，拦截符号
    链接 / 联结点逃逸）；
  - 根目录本身、用户目录本身、盘符根目录、程序数据目录永不进入待清理列表，
    也不能被删除；
  - 不跟随符号链接 / 重解析点目录，不删除目录，只删除普通文件；
  - 大文件与重复文件只做只读分析，本模块不提供删除入口。
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
import secrets
import stat as stat_mod
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import datadir, safe_fs, safe_json

DEFAULT_AGE_DAYS = 0
AGE_CHOICES = (0, 1, 7, 14, 30, 90)
MAX_SCAN_ITEMS = 1200
MAX_SCAN_VISITED = 60000
MAX_ANALYSIS_FILES = 20000
MAX_HASHED_FILES = 400
LARGE_FILE_MIN_MB = 100
DUPLICATE_MIN_MB = 1
MAX_LARGE_FILES = 20
MAX_DUPLICATE_GROUPS = 20
HASH_PREFIX_BYTES = 64 * 1024
HASH_CHUNK_BYTES = 1024 * 1024
# AP105 / L-6：遍历硬预算（流式 scandir，不再整目录物化）。
MAX_SCAN_DEPTH = 32
MAX_DIR_ENTRIES = 4096
MAX_PENDING_DIRS = 512
WALK_TIME_BUDGET_SECONDS = 8.0


@dataclass(frozen=True)
class CategorySpec:
    key: str
    name: str
    description: str
    needs_admin: bool = False


CATEGORIES: Tuple[CategorySpec, ...] = (
    CategorySpec(
        "user_temp",
        "用户临时文件",
        "当前用户临时目录（%TEMP%）中超过年龄阈值的文件；正在占用的会跳过",
    ),
    CategorySpec(
        "browser_cache",
        "浏览器缓存",
        "Edge / Chrome / Firefox 的缓存目录（不含书签、密码、历史记录）",
    ),
    CategorySpec(
        "dev_cache",
        "开发工具缓存",
        "pip / npm / Yarn / NuGet 的下载缓存（不含项目源码与全局包）",
    ),
    CategorySpec(
        "crash_dumps",
        "崩溃转储",
        "用户 CrashDumps 与系统 Minidump 中的转储文件",
        needs_admin=True,
    ),
    CategorySpec(
        "windows_update",
        "Windows 更新缓存",
        "SoftwareDistribution\\Download 中已下载的更新文件（通常需管理员）",
        needs_admin=True,
    ),
    CategorySpec(
        "windows_temp",
        "系统临时文件",
        "Windows\\Temp 中超过年龄阈值的文件（通常需管理员）",
        needs_admin=True,
    ),
)
CATEGORY_KEYS: Tuple[str, ...] = tuple(spec.key for spec in CATEGORIES)
CATEGORY_BY_KEY: Dict[str, CategorySpec] = {spec.key: spec for spec in CATEGORIES}
CATEGORY_LABELS: Dict[str, str] = {spec.key: spec.name for spec in CATEGORIES}

RecycleFunc = Callable[[Path], Tuple[bool, str]]


@dataclass(frozen=True)
class DiskItem:
    """一个可清理文件（只读预览项）。path 为规范化绝对路径字符串。"""

    path: str
    category: str
    category_label: str
    size: int
    mtime: float
    root: str


@dataclass
class CategorySummary:
    key: str
    name: str
    description: str
    needs_admin: bool
    item_count: int = 0
    total_bytes: int = 0
    roots: List[str] = field(default_factory=list)


@dataclass
class DiskScan:
    items: List[DiskItem] = field(default_factory=list)
    categories: List[CategorySummary] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    age_days: int = DEFAULT_AGE_DAYS
    scanned_files: int = 0
    truncated: bool = False

    @property
    def total_bytes(self) -> int:
        return sum(item.size for item in self.items)

    @property
    def total_count(self) -> int:
        return len(self.items)

    def items_for_category(self, key: str) -> List[DiskItem]:
        return [item for item in self.items if item.category == key]


@dataclass(frozen=True)
class CleanResult:
    path: str
    ok: bool
    message: str
    size: int = 0


@dataclass
class CleanSummary:
    mode: str = "recycle"
    results: List[CleanResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def ok_count(self) -> int:
        return sum(1 for item in self.results if item.ok)

    @property
    def fail_count(self) -> int:
        return sum(1 for item in self.results if not item.ok)

    @property
    def freed_bytes(self) -> int:
        return sum(item.size for item in self.results if item.ok)

    @property
    def failures(self) -> List[CleanResult]:
        return [item for item in self.results if not item.ok]


@dataclass(frozen=True)
class LargeFile:
    path: str
    size: int
    mtime: float


@dataclass
class LargeFileScan:
    files: List[LargeFile] = field(default_factory=list)
    total_large: int = 0
    total_scanned: int = 0
    roots: List[str] = field(default_factory=list)
    min_mb: int = LARGE_FILE_MIN_MB
    truncated: bool = False
    warnings: List[str] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(item.size for item in self.files)


@dataclass(frozen=True)
class DuplicateGroup:
    size: int
    files: List[str]

    @property
    def wasted_bytes(self) -> int:
        return self.size * max(0, len(self.files) - 1)


@dataclass
class DuplicateScan:
    groups: List[DuplicateGroup] = field(default_factory=list)
    total_groups: int = 0
    total_wasted_bytes: int = 0
    total_scanned: int = 0
    hashed_files: int = 0
    roots: List[str] = field(default_factory=list)
    min_mb: int = DUPLICATE_MIN_MB
    truncated: bool = False
    warnings: List[str] = field(default_factory=list)


REMINDER_DAY_CHOICES = (7, 14, 30, 90)
DEFAULT_REMINDER_DAYS = 30
DISK_STATE_MAX_BYTES = 64 * 1024


@dataclass(frozen=True)
class ReclaimEstimate:
    """可回收预估：只统计扫描结果，不执行清理。

    默认清理走回收站，因此 total_bytes / selected_bytes 表示「移出原位置、
    进入回收站」的字节数；在用户清空回收站之前，磁盘可用空间不会等量增加。
    """

    item_count: int = 0
    total_bytes: int = 0
    selected_count: int = 0
    selected_bytes: int = 0
    truncated: bool = False
    mode: str = "recycle"

    @property
    def recycle_pending(self) -> bool:
        """当前释放量是否仍暂存在回收站、尚未真正腾出磁盘空间。"""
        return self.mode == "recycle" and self.total_bytes > 0


@dataclass(frozen=True)
class DiskLastClean:
    """最近一次磁盘清理的结果摘要（落盘于 disk_state.json）。"""

    timestamp: float = 0.0
    freed_bytes: int = 0
    ok_count: int = 0
    fail_count: int = 0


@dataclass(frozen=True)
class ReminderStatus:
    """计划提醒判定结果；只决定是否提醒，从不触发删除或清理。"""

    due: bool = False
    next_due_ts: float = 0.0
    anchor_ts: float = 0.0
    interval_days: int = DEFAULT_REMINDER_DAYS


# ----------------------------------------------------------------------
# 默认白名单根目录（AP105 / M-1：只接受可信来源的本地绝对路径）
# ----------------------------------------------------------------------
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_FILE_ATTRIBUTE_DIRECTORY = getattr(stat_mod, "FILE_ATTRIBUTE_DIRECTORY", 0x10)


def _is_reparse_stat(info: os.stat_result) -> bool:
    """只依据 lstat 结果判断符号链接 / 目录联接 / 其他重解析点。"""
    if stat_mod.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _is_reparse_path(path: Path) -> Optional[bool]:
    """True 表示重解析点或无法确认，False 表示普通对象，None 表示不存在。"""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return True
    return _is_reparse_stat(info)


def _path_is_plain(path: Path) -> bool:
    """路径上所有已存在的分量都不是重解析点，且 realpath 与字面路径一致。"""
    try:
        abs_text = os.path.abspath(str(path))
        safe_fs.absolute_local_path(abs_text)
        if os.path.normcase(os.path.realpath(abs_text)) != os.path.normcase(abs_text):
            return False
        current = Path(abs_text)
        while True:
            flag = _is_reparse_path(current)
            if flag is True:
                return False
            parent = current.parent
            if parent == current:
                break
            current = parent
        return True
    except (OSError, ValueError, safe_fs.SafePathError):
        return False


def _first_existing(paths: Iterable[Path]) -> List[Path]:
    seen: set[str] = set()
    result: List[Path] = []
    for path in paths:
        candidate = _safe_abspath(Path(path))
        if candidate is None or _is_drive_root(candidate):
            continue
        try:
            # 先 lstat / 普通目录校验，再判断是否目录；不在校验前 is_dir()。
            if not safe_fs.is_plain_dir_no_reparse(candidate):
                continue
            key = os.path.normcase(os.path.abspath(str(candidate)))
        except (OSError, ValueError, safe_fs.SafePathError):
            continue
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result


def _browser_roots(local: Optional[Path]) -> List[Path]:
    if local is None:
        return []
    candidates: List[Path] = []
    # 按「浏览器 → User Data → 每份配置 → Cache/Cache_Data 或 Code Cache」展开；
    # 只碰缓存目录，不碰书签 / 密码 / 历史 / 扩展数据。
    for browser in (
        local / "Google" / "Chrome" / "User Data",
        local / "Microsoft" / "Edge" / "User Data",
        local / "BraveSoftware" / "Brave-Browser" / "User Data",
    ):
        try:
            if not safe_fs.is_plain_dir_no_reparse(browser):
                continue
            for profile in browser.iterdir():
                if not safe_fs.is_plain_dir_no_reparse(profile):
                    continue
                for tail in (Path("Cache") / "Cache_Data", Path("Code Cache")):
                    target = profile / tail
                    if safe_fs.is_plain_dir_no_reparse(target):
                        candidates.append(target)
        except OSError:
            continue
    firefox = local / "Mozilla" / "Firefox" / "Profiles"
    try:
        if safe_fs.is_plain_dir_no_reparse(firefox):
            for profile in firefox.iterdir():
                cache = profile / "cache2"
                if safe_fs.is_plain_dir_no_reparse(profile) and safe_fs.is_plain_dir_no_reparse(
                    cache
                ):
                    candidates.append(cache)
    except OSError:
        pass
    return _first_existing(candidates)


def _env_path(env: Dict[str, str], key: str) -> Optional[Path]:
    """读取环境变量路径；UNC / 设备命名空间 / 相对路径 / ADS 一律拒绝。"""
    value = env.get(key, "").strip().strip('"')
    if not value:
        return None
    try:
        return safe_fs.absolute_local_path(value)
    except safe_fs.SafePathError:
        return None


def _safe_abspath(path: Path) -> Optional[Path]:
    """规范化本地绝对路径；不调用 realpath / is_dir，避免触发重解析。"""
    try:
        return safe_fs.absolute_local_path(path)
    except safe_fs.SafePathError:
        return None


def _is_same_or_under(target: Path, base: Path) -> bool:
    try:
        target_norm = os.path.normcase(os.path.normpath(str(target)))
        base_norm = os.path.normcase(os.path.normpath(str(base)))
        if target_norm == base_norm:
            return True
        return os.path.commonpath([target_norm, base_norm]) == base_norm
    except (OSError, ValueError):
        return False


def _norm_match_path(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _norm_same_or_under(target_norm: str, base_norm: str) -> bool:
    """纯字符串前缀判断（双方均已 normcase+normpath），供扫描热路径复用。"""
    if target_norm == base_norm:
        return True
    prefix = base_norm.rstrip("\\/") + os.sep
    return target_norm.startswith(prefix)


def _same_path(first: Path, second: Path) -> bool:
    try:
        return os.path.normcase(os.path.normpath(str(first))) == os.path.normcase(
            os.path.normpath(str(second))
        )
    except (OSError, ValueError):
        return False


@functools.lru_cache(maxsize=1)
def _windows_sensitive_roots() -> Tuple[Path, ...]:
    """系统级禁止目录（来自 Known Folder，不信任环境变量）。"""
    if os.name != "nt":
        return ()
    roots: List[Path] = []
    try:
        windows = safe_fs.known_folder_path("Windows")
        roots.append(windows)
        drive = Path(windows.anchor)
        for name in ("Program Files", "Program Files (x86)", "ProgramData"):
            roots.append(drive / name)
    except (OSError, ValueError):
        pass
    return tuple(roots)


def _is_drive_root(path: Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(path))) == os.path.normcase(
            os.path.abspath(str(path.anchor or path))
        )
    except (OSError, ValueError):
        return True


def _trusted_temp_from_win32() -> Optional[Path]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        length = 32768
        buffer = ctypes.create_unicode_buffer(length)
        get_temp = getattr(kernel32, "GetTempPath2W", None) or kernel32.GetTempPathW
        get_temp.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
        get_temp.restype = wintypes.DWORD
        written = int(get_temp(length, buffer))
        if written <= 0 or written >= length:
            return None
        return safe_fs.absolute_local_path(buffer.value)
    except (OSError, ValueError, AttributeError):
        return None


def _system_root_candidates(env: Dict[str, str]) -> List[Path]:
    roots: List[Path] = list(_windows_sensitive_roots())
    env_system = _env_path(env, "SYSTEMROOT") or _env_path(env, "WINDIR")
    if env_system is not None:
        roots.append(env_system)
    return roots


def default_category_roots(
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, List[Path]]:
    """按可信 Known Folder / 受校验环境变量解析六类白名单目录。

    任何 UNC、设备命名空间、相对路径、ADS 或指向系统目录 / 用户配置根的
    TEMP/TMP 都会被丢弃，不发起 SMB 或磁盘访问。
    """
    explicit = env is not None
    env_map = dict(os.environ) if env is None else dict(env)
    had_temp_env = bool(
        str(env_map.get("TEMP") or "").strip() or str(env_map.get("TMP") or "").strip()
    )
    home = _env_path(env_map, "USERPROFILE") or _env_path(env_map, "HOME")
    local = _env_path(env_map, "LOCALAPPDATA")
    roaming = _env_path(env_map, "APPDATA")
    system_root = _env_path(env_map, "SYSTEMROOT") or _env_path(env_map, "WINDIR")

    if not explicit and os.name == "nt":
        # 生产路径：优先 Known Folder 与 GetTempPath2W，失败才退回已校验环境变量。
        try:
            local = safe_fs.absolute_local_path(safe_fs.known_folder_path("LocalAppData"))
            roaming = safe_fs.absolute_local_path(safe_fs.known_folder_path("RoamingAppData"))
            home = roaming.parent.parent
            system_root = safe_fs.absolute_local_path(safe_fs.known_folder_path("Windows"))
        except (OSError, ValueError, safe_fs.SafePathError):
            pass

    # TEMP / TMP 不得指向系统目录、Program Files / ProgramData、用户配置根本身或盘根。
    temp_forbidden_subtrees: List[Path] = list(_windows_sensitive_roots())
    for key in ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        value = env_map.get(key)
        if value:
            parsed = _safe_abspath(Path(value))
            if parsed is not None:
                temp_forbidden_subtrees.append(parsed)
    if system_root is not None:
        temp_forbidden_subtrees.append(system_root)
    temp_forbidden_exact: List[Path] = []
    for candidate in (home, local, roaming, system_root):
        if candidate is not None:
            temp_forbidden_exact.append(candidate)
            temp_forbidden_exact.append(candidate / "System32")
            temp_forbidden_exact.append(candidate / "SysWOW64")

    temp_dir: Optional[Path] = None
    if not explicit and os.name == "nt":
        temp_dir = _trusted_temp_from_win32()
    if temp_dir is None:
        for key in ("TEMP", "TMP"):
            candidate = _env_path(env_map, key)
            if candidate is None or _is_drive_root(candidate):
                continue
            if any(_is_same_or_under(candidate, base) for base in temp_forbidden_subtrees):
                continue
            if any(
                _is_same_or_under(candidate, base) and _same_path(candidate, base)
                for base in temp_forbidden_exact
            ):
                continue
            if home is not None and any(
                _is_same_or_under(candidate, home / name)
                for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")
            ):
                continue
            temp_dir = candidate
            break
    if temp_dir is None and local is not None and not (explicit and had_temp_env):
        candidate = local / "Temp"
        if _safe_abspath(candidate) is not None and not any(
            _is_same_or_under(candidate, base) for base in temp_forbidden_subtrees
        ):
            temp_dir = candidate
    if temp_dir is not None and _is_drive_root(temp_dir):
        temp_dir = None

    roots: Dict[str, List[Path]] = {key: [] for key in CATEGORY_KEYS}
    roots["user_temp"] = _first_existing([temp_dir] if temp_dir is not None else [])

    roots["browser_cache"] = _browser_roots(local)

    dev_candidates: List[Path] = []
    if local is not None:
        dev_candidates.extend(
            [
                local / "pip" / "Cache",
                local / "npm-cache",
                local / "Yarn" / "Cache",
                local / "NuGet" / "v3-cache",
            ]
        )
    if roaming is not None:
        dev_candidates.extend([roaming / "npm-cache", roaming / "Yarn" / "Cache"])
    roots["dev_cache"] = _first_existing(dev_candidates)

    if system_root is not None:
        roots["crash_dumps"] = _first_existing(
            ([local / "CrashDumps"] if local is not None else []) + [system_root / "Minidump"]
        )
        roots["windows_update"] = _first_existing(
            [system_root / "SoftwareDistribution" / "Download"]
        )
        roots["windows_temp"] = _first_existing([system_root / "Temp"])
    elif local is not None:
        roots["crash_dumps"] = _first_existing([local / "CrashDumps"])
    return roots


# ----------------------------------------------------------------------
# 回收站（Windows SHFileOperationW）
# ----------------------------------------------------------------------
class _SHFILEOPSTRUCTW:
    """按 ctypes 延迟构造 SHFILEOPSTRUCTW，避免非 Windows 上导入失败。"""

    @staticmethod
    def build() -> Any:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", wintypes.LPVOID),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        return SHFILEOPSTRUCTW


def send_to_recycle_bin(path: Path) -> Tuple[bool, str]:
    """把单个文件移入系统回收站；不永久删除。返回 (成功, 错误信息)。"""
    if sys.platform != "win32":
        return False, "当前系统不支持回收站"
    text = str(path)
    try:
        import ctypes
        from ctypes import wintypes

        struct_cls = _SHFILEOPSTRUCTW.build()
        operation = struct_cls()
        operation.hwnd = None
        operation.wFunc = 3  # FO_DELETE
        # pFrom 要求双 NUL 结尾；Windows wchar_t 是 UTF-16 码元，非 BMP 字符占 2 个，
        # 不能按 Python 码点（len(text)）分配，否则含 emoji 等路径会缓冲区不足。
        utf16_units = len(text.encode("utf-16-le")) // 2
        buffer = ctypes.create_unicode_buffer(text + "\0", utf16_units + 2)
        operation.pFrom = ctypes.cast(buffer, wintypes.LPCWSTR)
        operation.pTo = None
        flags = 0x0040 | 0x0010 | 0x0004 | 0x0400  # ALLOWUNDO | NOCONFIRM | SILENT | NOERRORUI
        operation.fFlags = flags
        operation.fAnyOperationsAborted = False
        operation.hNameMappings = None
        operation.lpszProgressTitle = None
        shell32 = ctypes.windll.shell32
        shell32.SHFileOperationW.restype = ctypes.c_int
        result = shell32.SHFileOperationW(ctypes.byref(operation))
    except Exception as exc:  # noqa: BLE001 - 回收站是系统调用，失败只能降级报错
        return False, f"调用系统回收站失败：{exc}"
    if result != 0:
        return False, f"系统回收站返回错误码 {result}"
    if operation.fAnyOperationsAborted:
        return False, "回收站操作被取消"
    if os.path.exists(text):
        return False, "文件仍在原位置（可能被占用）"
    return True, ""


# ----------------------------------------------------------------------
# 扫描与清理
# ----------------------------------------------------------------------
class DiskCleanScanner:
    """白名单磁盘清理：扫描可清理文件、清理已选项，以及只读大文件 / 重复分析。"""

    def __init__(
        self,
        *,
        root_overrides: Optional[Dict[str, Sequence[Path]]] = None,
        env: Optional[Dict[str, str]] = None,
        home: Optional[Path] = None,
        protected_roots: Optional[Sequence[Path]] = None,
        analysis_roots: Optional[Sequence[Path]] = None,
        recycle_func: Optional[RecycleFunc] = None,
        now_func: Optional[Callable[[], float]] = None,
    ) -> None:
        self._env = dict(os.environ) if env is None else dict(env)
        home_text = self._env.get("USERPROFILE") or self._env.get("HOME")
        self.home = Path(home or (home_text if home_text else Path.home()))
        self._overrides = {
            key: [Path(p) for p in paths] for key, paths in (root_overrides or {}).items()
        }
        self._default_roots = default_category_roots(self._env)
        self._protected = self._collect_protected(protected_roots or [])
        self._analysis_roots = list(analysis_roots) if analysis_roots is not None else None
        self.recycle_func: RecycleFunc = recycle_func or send_to_recycle_bin
        self._now_func = now_func or time.time
        self._sensitive_roots = self._build_sensitive_roots()
        # Phase P：禁止路径集合按扫描器实例预计算，避免逐文件重新解析 env /
        # normpath / commonpath（800 文件实测 1600 次检查中 90% 是重复计算）。
        self._root_norm_cache: Dict[str, Optional[str]] = {}
        self._forbidden_config_invalid = False
        self._allowed_system_roots = self._allowed_system_root_norms()
        self._forbidden_exact_norms = self._build_forbidden_exact_norms()
        self._protected_subtree_norms = self._build_protected_subtree_norms()
        self._windows_sensitive_norms = self._build_windows_sensitive_norms()
        self._program_base_norms = self._build_program_base_norms()

    # ---- 路径基础 ----
    def _norm(self, value: os.PathLike[str] | str) -> str:
        return os.path.normcase(os.path.abspath(os.path.normpath(str(value))))

    def _collect_protected(self, extra: Sequence[Path]) -> List[Path]:
        """只收「整棵子树都不可碰」的数据目录；用户目录本身只做精确匹配拒绝。"""
        protected: List[Path] = []
        candidates: List[Path] = []
        try:
            candidates.append(datadir.local_root())
            candidates.append(datadir.roaming_root())
        except Exception:  # noqa: BLE001 - 保护目录解析失败不能拦住构造
            pass
        candidates.extend(extra)
        seen: set[str] = set()
        for path in candidates:
            try:
                key = self._norm(path)
            except (OSError, ValueError):
                continue
            if key in seen:
                continue
            seen.add(key)
            protected.append(Path(os.path.abspath(str(path))))
        return protected

    def _build_sensitive_roots(self) -> List[Path]:
        roots: List[Path] = []
        try:
            anchor = Path(self.home).anchor
            if anchor:
                roots.append(Path(anchor))
        except (OSError, ValueError):
            pass
        for key in (
            "USERPROFILE",
            "HOME",
            "SYSTEMROOT",
            "WINDIR",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PROGRAMDATA",
        ):
            value = self._env.get(key)
            if value:
                candidate = _safe_abspath(Path(value))
                if candidate is not None:
                    roots.append(candidate)
        roots.extend(_windows_sensitive_roots())
        # 盘符根
        for path in list(roots):
            if path.anchor:
                roots.append(Path(path.anchor))
        return self._dedup_paths(roots)

    @staticmethod
    def _dedup_paths(paths: Sequence[Path]) -> List[Path]:
        result: List[Path] = []
        seen: set[str] = set()
        for path in paths:
            candidate = _safe_abspath(path)
            if candidate is None:
                continue
            key = os.path.normcase(os.path.abspath(str(candidate)))
            if key in seen:
                continue
            seen.add(key)
            result.append(candidate)
        return result

    def _allowed_system_root_norms(self) -> set[str]:
        allowed: set[str] = set()
        system_roots: List[Path] = []
        for key in ("SYSTEMROOT", "WINDIR"):
            value = self._env.get(key)
            if value:
                candidate = _safe_abspath(Path(value))
                if candidate is not None:
                    system_roots.append(candidate)
        system_roots.extend(p for p in _windows_sensitive_roots() if p.name.casefold() == "windows")
        for system_root in system_roots:
            for tail in (
                Path("Temp"),
                Path("Minidump"),
                Path("SoftwareDistribution") / "Download",
            ):
                allowed.add(os.path.normcase(os.path.abspath(str(system_root / tail))))
        return allowed

    def _is_within_allowed_system_root(self, path: Path) -> bool:
        try:
            target = os.path.normcase(os.path.abspath(str(path)))
        except (OSError, ValueError):
            return False
        allowed = getattr(self, "_allowed_system_roots", None)
        if allowed is None:
            allowed = self._allowed_system_root_norms()
            self._allowed_system_roots = allowed
        return any(_norm_same_or_under(target, root) for root in allowed)

    def _build_forbidden_exact_norms(self) -> frozenset[str]:
        paths: List[Path] = [self.home]
        try:
            anchor = Path(self.home).anchor
            if anchor:
                paths.append(Path(anchor))
        except (OSError, ValueError):
            self._forbidden_config_invalid = True
        for key in (
            "USERPROFILE",
            "HOME",
            "LOCALAPPDATA",
            "APPDATA",
            "SYSTEMROOT",
            "WINDIR",
            "PROGRAMFILES",
            "PROGRAMDATA",
        ):
            value = self._env.get(key)
            if value:
                parsed = _safe_abspath(Path(value))
                if parsed is not None:
                    paths.append(parsed)
        result: set[str] = set()
        for base in paths:
            try:
                result.add(_norm_match_path(base))
            except (OSError, ValueError):
                self._forbidden_config_invalid = True
        return frozenset(result)

    def _build_protected_subtree_norms(self) -> Tuple[str, ...]:
        values: List[str] = []
        for protected in self._protected:
            try:
                values.append(_norm_match_path(protected))
            except (OSError, ValueError):
                continue
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"):
            try:
                values.append(_norm_match_path(self.home / name))
            except (OSError, ValueError):
                continue
        return tuple(values)

    def _build_windows_sensitive_norms(self) -> Tuple[str, ...]:
        values: List[str] = []
        for base in _windows_sensitive_roots():
            try:
                values.append(_norm_match_path(base))
            except (OSError, ValueError):
                continue
        return tuple(values)

    def _build_program_base_norms(self) -> Tuple[str, ...]:
        values: List[str] = []
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
            value = self._env.get(key)
            if not value:
                continue
            parsed = _safe_abspath(Path(value))
            if parsed is not None:
                try:
                    values.append(_norm_match_path(parsed))
                except (OSError, ValueError):
                    continue
        return tuple(values)

    def _root_norm_for_match(self, root: Path) -> Optional[str]:
        key = str(root)
        cached = self._root_norm_cache.get(key)
        if cached is not None or key in self._root_norm_cache:
            return cached
        root_abs = _safe_abspath(root)
        if root_abs is None:
            value: Optional[str] = None
        else:
            try:
                value = _norm_match_path(root_abs)
            except (OSError, ValueError):
                value = None
        if len(self._root_norm_cache) >= 256:
            self._root_norm_cache.clear()
        self._root_norm_cache[key] = value
        return value

    def _root_is_forbidden(self, category: str, root: Path) -> bool:
        """根目录本身不得是盘符根、用户配置根、系统/受保护子树。"""
        candidate = self._norm(root)
        if _is_drive_root(root):
            return True
        # 受保护数据目录整棵子树都拒绝
        for protected in self._protected:
            if _is_same_or_under(root, protected):
                return True
        # 常见用户目录（文档 / 桌面 / 下载等）及其子树
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"):
            if _is_same_or_under(root, self.home / name):
                return True
        # 系统级目录只允许与类别对应的精确默认根
        system_roots: List[Path] = []
        for key in ("SYSTEMROOT", "WINDIR"):
            value = self._env.get(key)
            if value:
                parsed = _safe_abspath(Path(value))
                if parsed is not None:
                    system_roots.append(parsed)
        system_roots.extend(p for p in _windows_sensitive_roots() if p.name.casefold() == "windows")
        for system_root in system_roots:
            if _is_same_or_under(root, system_root):
                expected = {
                    "windows_temp": system_root / "Temp",
                    "windows_update": system_root / "SoftwareDistribution" / "Download",
                    "crash_dumps": system_root / "Minidump",
                }.get(category)
                if expected is None or candidate != self._norm(expected):
                    return True
        # Program Files / ProgramData 等直接拒绝
        for base in _windows_sensitive_roots():
            if base.name.casefold() == "windows":
                continue
            if _is_same_or_under(root, base):
                return True
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
            value = self._env.get(key)
            if not value:
                continue
            program_base = _safe_abspath(Path(value))
            if program_base is not None and _is_same_or_under(root, program_base):
                return True
        # 明确的禁止根（home 本身、local/roaming 本身、userprofile 本身）
        forbidden_exact: List[Path] = [self.home]
        for key in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA"):
            value = self._env.get(key)
            if value:
                parsed = _safe_abspath(Path(value))
                if parsed is not None:
                    forbidden_exact.append(parsed)
        return any(
            _is_same_or_under(root, base) and candidate == self._norm(base)
            for base in forbidden_exact
        )

    def _root_owned_by_current_user(self, root: Path) -> bool:
        """提权实例只接受当前用户拥有或受信系统根的目录。"""
        if os.name != "nt":
            return True
        try:
            owner_sid, _protected, _aces = safe_fs.query_windows_dacl(root)
            current_sid = safe_fs.current_user_sid()
            if not (owner_sid and current_sid):
                return False
            owner = owner_sid.casefold()
            if owner == current_sid.casefold():
                return True
            # 提权进程创建的目录属主通常是 BUILTIN\Administrators（S-1-5-32-544）；
            # 当前实例本身已提权时，这类目录与当前用户目录同等可信，否则会误跳过用户临时目录。
            return owner == "s-1-5-32-544" and self._is_elevated()
        except (OSError, ValueError):
            return False

    def roots_for(self, category: str) -> List[Path]:
        roots = self._overrides.get(category, self._default_roots.get(category, []))
        result: List[Path] = []
        seen: set[str] = set()
        for root in roots:
            abs_root = _safe_abspath(Path(root))
            if abs_root is None:
                continue
            if not safe_fs.is_plain_dir_no_reparse(abs_root):
                continue
            if self._root_is_forbidden(category, abs_root):
                continue
            if self._is_elevated() and not (
                self._is_within_allowed_system_root(abs_root)
                or self._root_owned_by_current_user(abs_root)
            ):
                continue
            key = self._norm(abs_root)
            if key in seen:
                continue
            seen.add(key)
            result.append(abs_root)
        return result

    def _is_elevated(self) -> bool:
        if os.name != "nt":
            return False
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001 - 判断失败按非提权处理
            return False

    def _is_protected(self, path: Path) -> bool:
        target = self._norm(path)
        for root in self._protected:
            root_text = self._norm(root)
            if target == root_text or target.startswith(root_text.rstrip("\\/") + os.sep):
                return True
        return False

    def _is_reparse(self, entry: os.DirEntry[str]) -> bool:
        try:
            if entry.is_symlink():
                return True
            info = entry.stat(follow_symlinks=False)
            attrs = getattr(info, "st_file_attributes", 0)
            return bool(attrs & getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
        except OSError:
            return True

    def _walk_files(
        self,
        roots: Sequence[Path],
        warnings: List[str],
        max_visited: int,
        *,
        skip_protected: bool = True,
        max_depth: int = MAX_SCAN_DEPTH,
        max_dir_entries: int = MAX_DIR_ENTRIES,
        max_pending_dirs: int = MAX_PENDING_DIRS,
        time_budget: float = WALK_TIME_BUDGET_SECONDS,
    ) -> Tuple[List[Tuple[Path, os.stat_result, Path]], int, bool]:
        """流式遍历白名单根下的普通文件；返回 [(path, stat, root)], 访问数, 是否截断。

        AP105 / L-6：
          - 使用 os.scandir 逐项迭代，不把整目录物化成 list；
          - 文件与目录都计入 visited；
          - 限制单目录条目数、递归深度、待处理目录栈与总耗时，超预算即截断返回。
        """
        found: List[Tuple[Path, os.stat_result, Path]] = []
        visited = 0
        truncated = False
        seen_files: set[str] = set()
        started = time.monotonic()
        for root in roots:
            abs_root = _safe_abspath(Path(root))
            if abs_root is None or not safe_fs.is_plain_dir_no_reparse(abs_root):
                if len(warnings) < 12:
                    warnings.append(f"根目录是符号链接 / 重解析点或不可访问，已跳过：{root}")
                continue
            stack: List[Tuple[Path, int]] = [(abs_root, 0)]
            while stack:
                if time.monotonic() - started >= time_budget:
                    truncated = True
                    break
                current, depth = stack.pop()
                if visited >= max_visited:
                    truncated = True
                    break
                visited += 1  # 目录也计入遍历预算
                # 每层都重新确认：扫描期间目录可能被替换成目录联接
                if not safe_fs.is_plain_dir_no_reparse(current):
                    if len(warnings) < 12:
                        warnings.append(f"跳过重解析点或已变化的目录：{current}")
                    continue
                if depth > max_depth:
                    truncated = True
                    continue
                try:
                    with os.scandir(current) as iterator:
                        entry_count = 0
                        for entry in iterator:
                            entry_count += 1
                            if entry_count > max_dir_entries:
                                truncated = True
                                break
                            if truncated:
                                break
                            if visited >= max_visited:
                                truncated = True
                                break
                            if time.monotonic() - started >= time_budget:
                                truncated = True
                                break
                            try:
                                if self._is_reparse(entry):
                                    continue
                                path = Path(entry.path)
                                if entry.is_dir(follow_symlinks=False):
                                    if skip_protected and self._is_protected(path):
                                        continue
                                    if depth + 1 > max_depth:
                                        truncated = True
                                        continue
                                    if len(stack) >= max_pending_dirs:
                                        truncated = True
                                        continue
                                    stack.append((path, depth + 1))
                                    continue
                                if not entry.is_file(follow_symlinks=False):
                                    continue
                                visited += 1
                                if skip_protected and self._is_forbidden_target(
                                    path, root=abs_root
                                ):
                                    continue
                                key = self._norm(path)
                                if key in seen_files:
                                    continue
                                info = entry.stat(follow_symlinks=False)
                                if not stat_mod.S_ISREG(info.st_mode):
                                    continue
                                seen_files.add(key)
                                found.append((path, info, abs_root))
                            except OSError as exc:
                                if len(warnings) < 12:
                                    warnings.append(f"无法读取 {entry.path}：{exc}")
                except OSError as exc:
                    if len(warnings) < 12:
                        warnings.append(f"无法读取 {current}：{exc}")
                    continue
                if truncated:
                    break
            if truncated:
                break
        return found, visited, truncated

    # ---- 可清理文件扫描 ----
    def scan(
        self,
        age_days: int = DEFAULT_AGE_DAYS,
        categories: Optional[Sequence[str]] = None,
        now: Optional[float] = None,
        max_items: int = MAX_SCAN_ITEMS,
        max_visited: int = MAX_SCAN_VISITED,
    ) -> DiskScan:
        try:
            days = int(age_days)
        except (TypeError, ValueError):
            days = DEFAULT_AGE_DAYS
        days = max(0, min(days, 3650))
        now_ts = self._now_func() if now is None else float(now)
        cutoff = now_ts - days * 86400
        if categories is None:
            selected = list(CATEGORY_KEYS)
        else:
            selected = [key for key in CATEGORY_KEYS if key in set(categories)]

        warnings: List[str] = []
        summaries: List[CategorySummary] = []
        items: List[DiskItem] = []
        seen_roots: set[str] = set()
        seen_files: set[str] = set()
        visited_total = 0
        truncated = False
        # 每个类别公平分配预算：避免一个超大的 %TEMP% 把逐出上限吃光，
        # 导致后面的浏览器缓存 / 开发缓存 / 转储目录永远扫不到。
        selected_count = max(1, len(selected))
        per_cat_items = max(80, max_items // selected_count)
        per_cat_visited = max(4000, max_visited // selected_count)
        by_key = {spec.key: spec for spec in CATEGORIES}
        for key in selected:
            spec = by_key.get(key)
            if spec is None:
                continue
            roots = self.roots_for(spec.key)
            configured = self._overrides.get(spec.key, self._default_roots.get(spec.key, []))
            for candidate in configured:
                candidate_abs = _safe_abspath(Path(candidate))
                if candidate_abs is None:
                    if len(warnings) < 12:
                        warnings.append(
                            f"白名单根目录不是受信任的本地绝对路径，已跳过：{candidate}"
                        )
                    continue
                if not safe_fs.is_plain_dir_no_reparse(candidate_abs):
                    try:
                        os.lstat(candidate_abs)
                    except OSError:
                        continue
                    if len(warnings) < 12:
                        warnings.append(
                            f"白名单根目录是符号链接 / 重解析点，已跳过：{candidate_abs}"
                        )
            summary = CategorySummary(
                key=spec.key,
                name=spec.name,
                description=spec.description,
                needs_admin=spec.needs_admin,
                roots=[str(root) for root in roots],
            )
            summaries.append(summary)
            cat_visited = 0
            cat_truncated = False
            for root in roots:
                root_key = self._norm(root)
                if root_key in seen_roots:
                    continue
                seen_roots.add(root_key)
                root_abs = _safe_abspath(Path(root))
                if root_abs is None or not safe_fs.is_plain_dir_no_reparse(root_abs):
                    continue
                budget = max(0, per_cat_visited - cat_visited)
                if budget <= 0:
                    cat_truncated = True
                    break
                found, visited, cut = self._walk_files([root], warnings, budget)
                cat_visited += visited
                visited_total += visited
                if cut:
                    cat_truncated = True
                for path, info, _root in found:
                    if info.st_size <= 0 or info.st_mtime > cutoff:
                        continue
                    if self._is_forbidden_target(path, root=root_abs):
                        continue
                    key_norm = self._norm(path)
                    if key_norm in seen_files:
                        continue
                    seen_files.add(key_norm)
                    if summary.item_count >= per_cat_items or len(items) >= max_items:
                        truncated = True
                        cat_truncated = True
                        break
                    item = DiskItem(
                        path=os.path.abspath(str(path)),
                        category=spec.key,
                        category_label=spec.name,
                        size=int(info.st_size),
                        mtime=float(info.st_mtime),
                        root=os.path.abspath(str(root)),
                    )
                    items.append(item)
                    summary.item_count += 1
                    summary.total_bytes += item.size
                if cat_truncated:
                    break
            if cat_truncated:
                truncated = True

        if truncated and not any("截断" in warning for warning in warnings):
            warnings.append("文件数量较多，扫描结果已截断；可提高年龄阈值或减少类别后再扫")
        items.sort(key=lambda it: (-it.size, self._norm(it.path)))
        return DiskScan(
            items=items,
            categories=summaries,
            warnings=warnings[:12],
            age_days=days,
            scanned_files=visited_total,
            truncated=truncated,
        )

    def _is_forbidden_target(self, path: Path, root: Optional[Path] = None) -> bool:
        """明确禁止删除：根目录 / 用户目录 / 盘符根 / 系统子树 / 受保护子树。"""
        target_abs = _safe_abspath(path)
        if target_abs is None:
            return True
        try:
            target = _norm_match_path(target_abs)
        except (OSError, ValueError):
            return True
        root_norm: Optional[str] = None
        if root is not None:
            root_norm = self._root_norm_for_match(root)
            if root_norm is None:
                return True
            if target == root_norm:
                return True
        if self._forbidden_config_invalid:
            return True
        if target in self._forbidden_exact_norms:
            return True
        # 禁止路径的任意子目录：受保护数据目录、常见用户目录、系统/Program Files/ProgramData
        for base in self._protected_subtree_norms:
            if _norm_same_or_under(target, base):
                return True
        for base in self._windows_sensitive_norms:
            if not _norm_same_or_under(target, base):
                continue
            # 系统目录下只有白名单类别根（Temp / Minidump / SoftwareDistribution\Download）
            # 及其内部文件可清理；其它系统子树一律拒绝。
            if (
                root_norm is not None
                and _norm_same_or_under(root_norm, base)
                and self._is_within_allowed_system_root(Path(root_norm))
                and _norm_same_or_under(target, root_norm)
            ):
                continue
            return True
        return any(_norm_same_or_under(target, base) for base in self._program_base_norms)

    def _validate_clean_target(self, item: DiskItem) -> Tuple[Optional[Path], str]:
        if item.category not in CATEGORY_BY_KEY:
            return None, f"未知类别：{item.category}"
        try:
            path = safe_fs.absolute_local_path(item.path)
        except safe_fs.SafePathError:
            return None, "路径不是受信任的本地绝对路径，已拒绝"
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return None, "文件已不存在"
        except OSError as exc:
            return None, f"无法访问文件：{exc}"
        if _is_reparse_stat(info):
            return None, "目标是符号链接或重解析点，已跳过"
        if not stat_mod.S_ISREG(info.st_mode):
            return None, "目标不是普通文件，已跳过"
        roots = self.roots_for(item.category)
        if not roots:
            return None, "该类别的白名单目录不可用"
        try:
            target_abs = Path(os.path.abspath(str(path)))
            target_norm = self._norm(target_abs)
        except (OSError, ValueError):
            return None, "路径无法规范化，已拒绝"
        lexical_under = False
        matched_root: Optional[Path] = None
        for root in roots:
            try:
                root_abs = Path(os.path.abspath(str(root)))
                root_norm = self._norm(root_abs)
                if target_norm == root_norm:
                    return None, "不能删除白名单根目录本身"
                if os.path.commonpath([target_norm, root_norm]) != root_norm:
                    continue
                lexical_under = True
                # 词法在根内后，要求整条路径无重解析点且 realpath 等于字面路径：
                # 扫描后把子目录换成目录联接、或把文件换成链接都会被拒绝。
                if not (_path_is_plain(root_abs) and _path_is_plain(target_abs)):
                    return None, "路径经过符号链接或重解析点，已拒绝"
                if self._is_forbidden_target(target_abs, root=root_abs):
                    return None, "目标是受保护目录，已拒绝"
                matched_root = root_abs
                break
            except ValueError:
                continue
            except OSError:
                return None, "无法校验路径，已拒绝"
        if not lexical_under:
            return None, "路径不在当前类别的白名单目录内，已拒绝"
        if self._is_forbidden_target(target_abs, root=matched_root):
            return None, "目标是受保护目录，已拒绝"
        for protected in self._protected:
            try:
                protected_norm = self._norm(os.path.realpath(str(protected)))
                if os.path.commonpath([target_norm, protected_norm]) == protected_norm:
                    return None, "目标位于受保护的数据 / 用户目录内，已拒绝"
            except ValueError:
                continue
            except OSError:
                continue
        return target_abs, ""

    def clean_items(
        self,
        items: Sequence[DiskItem],
        *,
        mode: str = "recycle",
        allow_permanent_fallback: bool = False,
    ) -> CleanSummary:
        if mode not in ("recycle", "permanent"):
            raise ValueError(f"不支持的清理方式：{mode}")
        results: List[CleanResult] = []
        for item in items:
            path, reason = self._validate_clean_target(item)
            if path is None:
                results.append(CleanResult(item.path, False, reason))
                continue
            try:
                current_size = int(path.stat().st_size)
            except OSError:
                current_size = int(item.size)
            if mode == "recycle":
                # 回收站 API 只接受路径：调用前立刻重新完整校验一次，尽量缩小竞态窗口
                fresh_path, fresh_reason = self._validate_clean_target(item)
                if fresh_path is None:
                    results.append(
                        CleanResult(item.path, False, f"移入回收站前校验失败：{fresh_reason}")
                    )
                    continue
                path = fresh_path
                if self.recycle_func is send_to_recycle_bin and sys.platform == "win32":
                    ok, message = self._recycle_with_staged_name(path)
                else:
                    verified, verify_reason = self._verify_recycle_candidate(path)
                    if not verified:
                        results.append(
                            CleanResult(item.path, False, f"移入回收站前校验失败：{verify_reason}")
                        )
                        continue
                    ok, message = self.recycle_func(path)
                if ok:
                    results.append(CleanResult(item.path, True, "已移入回收站", current_size))
                    continue
                if not allow_permanent_fallback:
                    results.append(
                        CleanResult(item.path, False, f"移入回收站失败：{message or '未知原因'}")
                    )
                    continue
                fresh_path, fresh_reason = self._validate_clean_target(item)
                if fresh_path is None:
                    results.append(
                        CleanResult(
                            item.path,
                            False,
                            f"回收站与永久删除均失败：永久删除前校验失败：{fresh_reason}",
                        )
                    )
                    continue
                ok, fallback_msg = self._permanent_delete(fresh_path)
                if ok:
                    results.append(
                        CleanResult(
                            item.path,
                            True,
                            f"已永久删除（回收站不可用：{message or '未知原因'}）",
                            current_size,
                        )
                    )
                else:
                    results.append(
                        CleanResult(item.path, False, f"回收站与永久删除均失败：{fallback_msg}")
                    )
                continue
            fresh_path, fresh_reason = self._validate_clean_target(item)
            if fresh_path is None:
                results.append(CleanResult(item.path, False, f"删除前校验失败：{fresh_reason}"))
                continue
            ok, message = self._permanent_delete(fresh_path)
            if ok:
                results.append(CleanResult(item.path, True, "已永久删除", current_size))
            else:
                results.append(CleanResult(item.path, False, message))
        return CleanSummary(mode=mode, results=results)

    def _recycle_with_staged_name(self, path: Path) -> Tuple[bool, str]:
        """句柄校验 + 句柄持有下改名为同卷不可预测名，再调用系统回收站。

        避免「校验关闭句柄后按原路径重新解析」的窗口：关闭后传给 Shell 的是
        随机暂存名而不是用户可见的原路径。Shell 重新解析暂存名到真正回收之间
        仍有极窄残余窗口（已在 docs/THREAT-MODEL.md 明确记录）。
        """
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        get_info = kernel32.GetFileInformationByHandle
        get_info.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        get_info.restype = wintypes.BOOL
        get_final = kernel32.GetFinalPathNameByHandleW
        get_final.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        get_final.restype = wintypes.DWORD
        set_info = kernel32.SetFileInformationByHandle
        set_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        set_info.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        class ByHandleFileInformation(ctypes.Structure):
            _fields_ = [
                ("dwFileAttributes", wintypes.DWORD),
                ("ftCreationTime", wintypes.FILETIME),
                ("ftLastAccessTime", wintypes.FILETIME),
                ("ftLastWriteTime", wintypes.FILETIME),
                ("dwVolumeSerialNumber", wintypes.DWORD),
                ("nFileSizeHigh", wintypes.DWORD),
                ("nFileSizeLow", wintypes.DWORD),
                ("nNumberOfLinks", wintypes.DWORD),
                ("nFileIndexHigh", wintypes.DWORD),
                ("nFileIndexLow", wintypes.DWORD),
            ]

        class FileRenameInfo(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("RootDirectory", wintypes.HANDLE),
                ("FileNameLength", wintypes.DWORD),
                ("FileName", wintypes.WCHAR * 1),
            ]

        delete_access = 0x00010000
        file_read_attributes = 0x0080
        share_all = 0x00000007
        open_existing = 3
        flag_open_reparse_point = 0x00200000
        file_rename_info_class = 3
        invalid_handle = wintypes.HANDLE(-1).value
        try:
            before = os.lstat(path)
        except OSError as exc:
            return False, f"目标无法访问：{exc}"
        if _is_reparse_stat(before) or not stat_mod.S_ISREG(before.st_mode):
            return False, "目标在清理前变化，已拒绝"
        try:
            handle = create_file(
                str(path),
                delete_access | file_read_attributes,
                share_all,
                None,
                open_existing,
                flag_open_reparse_point,
                None,
            )
        except OSError as exc:
            return False, f"目标无法打开：{exc}"
        if handle == invalid_handle or handle is None:
            return False, f"目标无法打开：{ctypes.WinError(ctypes.get_last_error())}"
        staged: Optional[Path] = None
        try:
            info = ByHandleFileInformation()
            if not get_info(handle, ctypes.byref(info)):
                return False, f"目标无法打开：{ctypes.WinError(ctypes.get_last_error())}"
            attrs = int(info.dwFileAttributes)
            if attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
                return False, "目标在清理前变为重解析点，已拒绝"
            if attrs & _FILE_ATTRIBUTE_DIRECTORY:
                return False, "目标在清理前变为目录，已拒绝"
            if int(info.nNumberOfLinks) != 1:
                return False, "目标是硬链接，已拒绝"
            file_id = (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow)
            if int(getattr(before, "st_ino", 0) or 0) not in (0, file_id):
                return False, "目标在清理前被替换，已拒绝"
            buffer_len = 32768
            buffer = ctypes.create_unicode_buffer(buffer_len)
            length = get_final(handle, buffer, buffer_len, 0)
            if length == 0 or length >= buffer_len:
                return False, f"目标路径无法确认：{ctypes.WinError(ctypes.get_last_error())}"
            final = buffer.value
            if final.startswith("\\\\?\\UNC\\"):
                final = "\\\\" + final[8:]
            elif final.startswith("\\\\?\\"):
                final = final[4:]
            expected = os.path.abspath(str(path))
            if os.path.normcase(os.path.normpath(final)) != os.path.normcase(
                os.path.normpath(expected)
            ):
                return False, "目标真实路径在清理前变化，已拒绝"
            stage_name = f".ramc-recycle-{secrets.token_hex(16)}.tmp"
            staged = path.parent / stage_name
            name_bytes = str(staged).encode("utf-16-le")
            name_offset = FileRenameInfo.FileName.offset
            raw = ctypes.create_string_buffer(name_offset + len(name_bytes) + 2)
            header = ctypes.cast(raw, ctypes.POINTER(FileRenameInfo)).contents
            header.Flags = 0
            header.RootDirectory = None
            header.FileNameLength = len(name_bytes)
            ctypes.memmove(ctypes.addressof(raw) + name_offset, name_bytes, len(name_bytes))
            if not set_info(
                handle,
                file_rename_info_class,
                raw,
                name_offset + len(name_bytes),
            ):
                return False, f"暂存改名失败：{ctypes.WinError(ctypes.get_last_error())}"
        finally:
            close_handle(handle)
        ok, message = send_to_recycle_bin(staged)
        if ok:
            return True, ""
        # 回收站失败尽量改回原名，保证失败后文件还在原位置。
        with contextlib.suppress(OSError):
            if staged.exists() and not path.exists():
                os.rename(staged, path)
        return False, message

    @staticmethod
    def _verify_recycle_candidate(path: Path) -> Tuple[bool, str]:
        """回收站调用前再次按句柄确认文件身份与真实路径，拦截校验后的替换。"""
        if sys.platform != "win32":
            try:
                info = os.lstat(path)
                if _is_reparse_stat(info) or not stat_mod.S_ISREG(info.st_mode):
                    return False, "目标在清理前变化，已拒绝"
                return True, ""
            except OSError as exc:
                return False, f"目标无法访问：{exc}"
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        get_info = kernel32.GetFileInformationByHandle
        get_info.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        get_info.restype = wintypes.BOOL
        get_final = kernel32.GetFinalPathNameByHandleW
        get_final.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        get_final.restype = wintypes.DWORD
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        class ByHandleFileInformation(ctypes.Structure):
            _fields_ = [
                ("dwFileAttributes", wintypes.DWORD),
                ("ftCreationTime", wintypes.FILETIME),
                ("ftLastAccessTime", wintypes.FILETIME),
                ("ftLastWriteTime", wintypes.FILETIME),
                ("dwVolumeSerialNumber", wintypes.DWORD),
                ("nFileSizeHigh", wintypes.DWORD),
                ("nFileSizeLow", wintypes.DWORD),
                ("nNumberOfLinks", wintypes.DWORD),
                ("nFileIndexHigh", wintypes.DWORD),
                ("nFileIndexLow", wintypes.DWORD),
            ]

        file_read_attributes = 0x0080
        share_all = 0x00000007
        open_existing = 3
        flag_open_reparse_point = 0x00200000
        invalid_handle = wintypes.HANDLE(-1).value
        try:
            before = os.lstat(path)
        except OSError as exc:
            return False, f"目标无法访问：{exc}"
        if _is_reparse_stat(before) or not stat_mod.S_ISREG(before.st_mode):
            return False, "目标在清理前变化，已拒绝"
        try:
            handle = create_file(
                str(path),
                file_read_attributes,
                share_all,
                None,
                open_existing,
                flag_open_reparse_point,
                None,
            )
        except OSError as exc:
            return False, f"目标无法打开：{exc}"
        if handle == invalid_handle or handle is None:
            return False, f"目标无法打开：{ctypes.WinError(ctypes.get_last_error())}"
        try:
            info = ByHandleFileInformation()
            if not get_info(handle, ctypes.byref(info)):
                return False, f"目标无法打开：{ctypes.WinError(ctypes.get_last_error())}"
            attrs = int(info.dwFileAttributes)
            if attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
                return False, "目标在清理前变为重解析点，已拒绝"
            if attrs & _FILE_ATTRIBUTE_DIRECTORY:
                return False, "目标在清理前变为目录，已拒绝"
            if int(info.nNumberOfLinks) != 1:
                return False, "目标是硬链接，已拒绝"
            file_id = (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow)
            if int(getattr(before, "st_ino", 0) or 0) not in (0, file_id):
                return False, "目标在清理前被替换，已拒绝"
            buffer_len = 32768
            buffer = ctypes.create_unicode_buffer(buffer_len)
            length = get_final(handle, buffer, buffer_len, 0)
            if length == 0 or length >= buffer_len:
                return False, f"目标路径无法确认：{ctypes.WinError(ctypes.get_last_error())}"
            final = buffer.value
            if final.startswith("\\\\?\\UNC\\"):
                final = "\\\\" + final[8:]
            elif final.startswith("\\\\?\\"):
                final = final[4:]
            expected = os.path.abspath(str(path))
            if os.path.normcase(os.path.normpath(final)) != os.path.normcase(
                os.path.normpath(expected)
            ):
                return False, "目标真实路径在清理前变化，已拒绝"
            return True, ""
        finally:
            close_handle(handle)

    @staticmethod
    def _permanent_delete(path: Path) -> Tuple[bool, str]:
        """永久删除单个普通文件；Windows 上通过句柄确认身份且不跟随重解析点。"""
        if sys.platform == "win32":
            return DiskCleanScanner._windows_delete_no_follow(path)
        try:
            info = os.lstat(path)
            if _is_reparse_stat(info):
                return False, "目标是符号链接或重解析点，已拒绝"
            if not stat_mod.S_ISREG(info.st_mode):
                return False, "目标不是普通文件，已跳过"
            os.unlink(path)
            return True, ""
        except OSError as exc:
            return False, f"删除失败：{exc}"

    @staticmethod
    def _windows_delete_no_follow(path: Path) -> Tuple[bool, str]:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        get_info = kernel32.GetFileInformationByHandle
        get_info.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        get_info.restype = wintypes.BOOL
        get_final = kernel32.GetFinalPathNameByHandleW
        get_final.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        get_final.restype = wintypes.DWORD
        set_info = kernel32.SetFileInformationByHandle
        set_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        set_info.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        class ByHandleFileInformation(ctypes.Structure):
            _fields_ = [
                ("dwFileAttributes", wintypes.DWORD),
                ("ftCreationTime", wintypes.FILETIME),
                ("ftLastAccessTime", wintypes.FILETIME),
                ("ftLastWriteTime", wintypes.FILETIME),
                ("dwVolumeSerialNumber", wintypes.DWORD),
                ("nFileSizeHigh", wintypes.DWORD),
                ("nFileSizeLow", wintypes.DWORD),
                ("nNumberOfLinks", wintypes.DWORD),
                ("nFileIndexHigh", wintypes.DWORD),
                ("nFileIndexLow", wintypes.DWORD),
            ]

        class FileDispositionInfo(ctypes.Structure):
            _fields_ = [("DeleteFile", wintypes.BOOLEAN)]

        delete_access = 0x00010000
        share_all = 0x00000007
        open_existing = 3
        flag_open_reparse_point = 0x00200000
        file_disposition_info_class = 4
        invalid_handle = wintypes.HANDLE(-1).value
        try:
            handle = create_file(
                str(path),
                delete_access,
                share_all,
                None,
                open_existing,
                flag_open_reparse_point,
                None,
            )
        except OSError as exc:
            return False, f"删除失败：{exc}"
        if handle == invalid_handle or handle is None:
            return False, f"删除失败：{ctypes.WinError(ctypes.get_last_error())}"
        try:
            info = ByHandleFileInformation()
            if not get_info(handle, ctypes.byref(info)):
                return False, f"删除失败：{ctypes.WinError(ctypes.get_last_error())}"
            attrs = int(info.dwFileAttributes)
            if attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
                return False, "目标在删除前变为重解析点，已拒绝"
            if attrs & _FILE_ATTRIBUTE_DIRECTORY:
                return False, "目标在删除前变为目录，已拒绝"
            if int(info.nNumberOfLinks) != 1:
                return False, "目标是硬链接，已拒绝"
            buffer_len = 32768
            buffer = ctypes.create_unicode_buffer(buffer_len)
            length = get_final(handle, buffer, buffer_len, 0)
            if length == 0 or length >= buffer_len:
                return False, f"删除失败：{ctypes.WinError(ctypes.get_last_error())}"
            final = buffer.value
            if final.startswith("\\\\?\\UNC\\"):
                final = "\\\\" + final[8:]
            elif final.startswith("\\\\?\\"):
                final = final[4:]
            expected = os.path.abspath(str(path))
            if os.path.normcase(os.path.normpath(final)) != os.path.normcase(
                os.path.normpath(expected)
            ):
                return False, "目标路径在删除前发生变化，已拒绝删除"
            disposition = FileDispositionInfo(True)
            if not set_info(
                handle,
                file_disposition_info_class,
                ctypes.byref(disposition),
                ctypes.sizeof(disposition),
            ):
                return False, f"删除失败：{ctypes.WinError(ctypes.get_last_error())}"
            return True, ""
        finally:
            close_handle(handle)

    # ---- 只读分析：大文件 / 重复文件 ----
    def default_analysis_roots(self) -> List[Path]:
        if self._analysis_roots is not None:
            return _first_existing(self._analysis_roots)
        candidates = [
            self.home / name
            for name in ("Downloads", "Documents", "Desktop", "Videos", "Pictures", "Music")
        ]
        return _first_existing(candidates)

    def analyze_large_files(
        self,
        roots: Optional[Sequence[Path]] = None,
        min_mb: int = LARGE_FILE_MIN_MB,
        limit: int = MAX_LARGE_FILES,
        max_files: int = MAX_ANALYSIS_FILES,
    ) -> LargeFileScan:
        scan_roots = _first_existing(roots) if roots is not None else self.default_analysis_roots()
        warnings: List[str] = []
        min_bytes = max(1, int(min_mb) * 1024 * 1024)
        files, visited, truncated = self._walk_files(
            scan_roots, warnings, max_files, skip_protected=True
        )
        large = [
            LargeFile(os.path.abspath(str(path)), int(info.st_size), float(info.st_mtime))
            for path, info, _root in files
            if int(info.st_size) >= min_bytes
        ]
        large.sort(key=lambda it: (-it.size, self._norm(it.path)))
        if truncated:
            warnings.append(f"文件数量超过分析上限（{max_files}），大文件结果可能不完整")
        return LargeFileScan(
            files=large[: max(1, int(limit))],
            total_large=len(large),
            total_scanned=visited,
            roots=[str(root) for root in scan_roots],
            min_mb=int(min_mb),
            truncated=truncated,
            warnings=warnings[:12],
        )

    @staticmethod
    def _hash_file(path: Path, full: bool) -> str:
        digest = hashlib.sha256()
        remaining = -1 if full else HASH_PREFIX_BYTES
        with path.open("rb") as handle:
            while True:
                want = HASH_CHUNK_BYTES if remaining < 0 else min(HASH_CHUNK_BYTES, remaining)
                if want <= 0:
                    break
                chunk = handle.read(want)
                if not chunk:
                    break
                digest.update(chunk)
                if remaining >= 0:
                    remaining -= len(chunk)
        return digest.hexdigest()

    def analyze_duplicates(
        self,
        roots: Optional[Sequence[Path]] = None,
        min_mb: int = DUPLICATE_MIN_MB,
        limit: int = MAX_DUPLICATE_GROUPS,
        max_files: int = MAX_ANALYSIS_FILES,
        max_hashed: int = MAX_HASHED_FILES,
    ) -> DuplicateScan:
        """只读重复文件分析：先按大小分组，再比前缀哈希与全量哈希，从不删除。"""
        scan_roots = _first_existing(roots) if roots is not None else self.default_analysis_roots()
        warnings: List[str] = []
        min_bytes = max(1, int(min_mb) * 1024 * 1024)
        files, visited, truncated = self._walk_files(
            scan_roots, warnings, max_files, skip_protected=True
        )
        by_size: Dict[int, List[Path]] = {}
        for path, info, _root in files:
            size = int(info.st_size)
            if size < min_bytes:
                continue
            by_size.setdefault(size, []).append(path)

        hashed = 0
        groups_all: List[DuplicateGroup] = []
        hash_capped = False
        size_candidates = sorted(
            ((size, paths) for size, paths in by_size.items() if len(paths) >= 2),
            key=lambda pair: -pair[0],
        )
        for size, paths in size_candidates:
            if hashed >= max_hashed:
                hash_capped = True
                break
            # 前缀哈希
            prefix_groups: Dict[str, List[Path]] = {}
            for path in paths:
                if hashed >= max_hashed:
                    hash_capped = True
                    break
                try:
                    digest = self._hash_file(path, full=False)
                except OSError as exc:
                    if len(warnings) < 12:
                        warnings.append(f"无法读取 {path}：{exc}")
                    continue
                hashed += 1
                prefix_groups.setdefault(digest, []).append(path)
            for prefix_paths in prefix_groups.values():
                if len(prefix_paths) < 2:
                    continue
                full_groups: Dict[str, List[Path]] = {}
                for path in prefix_paths:
                    if hashed >= max_hashed:
                        hash_capped = True
                        break
                    try:
                        digest = self._hash_file(path, full=True)
                    except OSError as exc:
                        if len(warnings) < 12:
                            warnings.append(f"无法读取 {path}：{exc}")
                        continue
                    hashed += 1
                    full_groups.setdefault(digest, []).append(path)
                for same in full_groups.values():
                    if len(same) >= 2:
                        groups_all.append(
                            DuplicateGroup(
                                size=size,
                                files=sorted(os.path.abspath(str(p)) for p in same),
                            )
                        )
            if hash_capped:
                break

        groups_all.sort(key=lambda group: (-group.wasted_bytes, -group.size, group.files[0]))
        total_wasted = sum(group.wasted_bytes for group in groups_all)
        if truncated:
            warnings.append(f"文件数量超过分析上限（{max_files}），重复分析结果可能不完整")
        if hash_capped:
            warnings.append(f"待比对文件较多，仅哈希了前 {max_hashed} 个文件；可缩小分析范围")
        return DuplicateScan(
            groups=groups_all[: max(1, int(limit))],
            total_groups=len(groups_all),
            total_wasted_bytes=total_wasted,
            total_scanned=visited,
            hashed_files=hashed,
            roots=[str(root) for root in scan_roots],
            min_mb=int(min_mb),
            truncated=truncated or hash_capped,
            warnings=warnings[:12],
        )


def summarize_categories(scan: DiskScan) -> List[CategorySummary]:
    """返回本次扫描各类别的计数与字节数（便于测试与界面）。"""
    return list(scan.categories)


def filter_cleanable_categories(keys: Sequence[str]) -> List[str]:
    """按内置顺序过滤出合法类别 key，未知项忽略。"""
    wanted = set(keys)
    return [key for key in CATEGORY_KEYS if key in wanted]


def guess_category_for_path(
    path: Path, scanner: Optional[DiskCleanScanner] = None
) -> Optional[str]:
    """调试 / 测试辅助：返回路径所在的白名单类别（只看目录包含关系）。"""
    target = os.path.normcase(os.path.abspath(str(path)))
    active = scanner or DiskCleanScanner()
    for spec in CATEGORIES:
        for root in active.roots_for(spec.key):
            root_norm = os.path.normcase(os.path.abspath(str(root)))
            try:
                if target != root_norm and os.path.commonpath([target, root_norm]) == root_norm:
                    return spec.key
            except ValueError:
                continue
    return None


# ----------------------------------------------------------------------
# AP85：可回收预估、上次清理记录与可选计划提醒（只读 / 只提醒）
# ----------------------------------------------------------------------
def estimate_reclaim(
    scan: DiskScan,
    selected: Optional[Sequence[DiskItem]] = None,
    *,
    mode: str = "recycle",
) -> ReclaimEstimate:
    """汇总可回收预估；只读统计，不接触文件系统，也不执行清理。"""
    items = list(scan.items) if scan is not None else []
    total_bytes = sum(max(0, int(item.size)) for item in items)
    chosen = list(selected or [])
    selected_bytes = sum(max(0, int(item.size)) for item in chosen)
    return ReclaimEstimate(
        item_count=len(items),
        total_bytes=total_bytes,
        selected_count=len(chosen),
        selected_bytes=selected_bytes,
        truncated=bool(getattr(scan, "truncated", False)),
        mode="recycle" if mode != "permanent" else "permanent",
    )


def reminder_status(
    enabled: bool,
    interval_days: int,
    now: float,
    *,
    last_reminder_ts: float = 0.0,
    last_clean_ts: float = 0.0,
) -> ReminderStatus:
    """判定磁盘清理提醒是否到期；只提醒，不自动删除或自动清理。

    锚点取「上次提醒」与「上次清理」的较新者：刚清过盘不会马上又催。
    """
    try:
        days = int(interval_days)
    except (TypeError, ValueError, OverflowError):
        days = DEFAULT_REMINDER_DAYS
    days = max(1, min(days, 365))
    try:
        current = float(now)
    except (TypeError, ValueError, OverflowError):
        current = time.time()
    if not math.isfinite(current):
        current = time.time()
    anchors: List[float] = []
    for raw in (last_reminder_ts, last_clean_ts):
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value) and value > 0:
            anchors.append(value)
    anchor = max(anchors) if anchors else 0.0
    if not enabled:
        return ReminderStatus(False, 0.0, anchor, days)
    if anchor <= 0:
        return ReminderStatus(True, current, 0.0, days)
    next_due = anchor + days * 86400
    return ReminderStatus(current >= next_due, next_due, anchor, days)


def load_last_clean(path: Optional[Path] = None) -> Optional[DiskLastClean]:
    """单句柄有界读取最近一次磁盘清理摘要；链接 / 重解析点一律拒绝。"""
    raw_target = Path(path) if path is not None else datadir.disk_state_path()
    try:
        target = safe_fs.absolute_local_path(raw_target)
        data = safe_fs.read_bounded_no_follow(target, DISK_STATE_MAX_BYTES)
        text = data.decode("utf-8-sig")
    except (OSError, ValueError, safe_fs.SafePathError):
        return None
    raw, error = safe_json.parse_json_text(
        text,
        max_bytes=DISK_STATE_MAX_BYTES,
        max_depth=4,
        prefix="读取磁盘清理记录失败：",
    )
    if error or not isinstance(raw, dict):
        return None
    payload = raw.get("last_clean")
    if not isinstance(payload, dict):
        return None
    try:
        timestamp = float(payload.get("timestamp", 0.0))
        freed = int(payload.get("freed_bytes", 0))
        ok_count = int(payload.get("ok_count", 0))
        fail_count = int(payload.get("fail_count", 0))
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(timestamp) or timestamp <= 0:
        return None
    if freed < 0 or ok_count < 0 or fail_count < 0:
        return None
    return DiskLastClean(
        timestamp=timestamp,
        freed_bytes=freed,
        ok_count=ok_count,
        fail_count=fail_count,
    )


def save_last_clean(record: DiskLastClean, path: Optional[Path] = None) -> bool:
    """原子写入最近一次磁盘清理摘要；拒绝跟随符号链接，失败只返回 False。"""
    raw_target = Path(path) if path is not None else datadir.disk_state_path()
    try:
        timestamp = float(record.timestamp)
        freed = int(record.freed_bytes)
        ok_count = int(record.ok_count)
        fail_count = int(record.fail_count)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(timestamp) or timestamp <= 0:
        return False
    if freed < 0 or ok_count < 0 or fail_count < 0:
        return False
    try:
        target = safe_fs.absolute_local_path(raw_target)
        safe_fs.ensure_plain_dir(target.parent, mode=0o700)
        payload = json.dumps(
            {
                "version": 1,
                "last_clean": {
                    "timestamp": timestamp,
                    "freed_bytes": freed,
                    "ok_count": ok_count,
                    "fail_count": fail_count,
                },
            },
            ensure_ascii=False,
        )
        safe_fs.write_new_atomic_no_follow(target, payload, mode=0o600)
        return True
    except (OSError, ValueError, safe_fs.SafePathError):
        return False
