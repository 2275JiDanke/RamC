"""
memory.py - 内存清理核心模块

两级清理能力：
  L1 进程级：EmptyWorkingSet() 释放指定进程的冗余工作集，安全、可精确到单个 Agent。
  L2 系统级：NtSetSystemInformation(SystemMemoryListInformation, ...) 清理
             Standby / Low-priority Standby / Modified 列表，以及系统文件缓存。
             L2 属于 Windows 内部（未公开）API，需要管理员权限，效果约 10-50%。

安全设计：
  - 所有 Win32 调用均包在 try/except 中，失败只记录不崩溃。
  - SYSTEM_MEMORY_LIST_COMMAND 枚举值来自 ReactOS/WDK 定义，顺序不可更改，
    错一位就会执行完全不同的内存命令。
  - 文件缓存清理使用 SetSystemFileCacheSize，并在 finally 中恢复原设置，
    避免系统缓存上限被永久改为 0。
"""

from __future__ import annotations

import contextlib
import ctypes
import math
import os
import platform
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import psutil

IS_WINDOWS = platform.system() == "Windows"

# ---------------- Win32 常量 ----------------
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x0002
ERROR_SUCCESS = 0
STATUS_SUCCESS = 0

# SYSTEM_INFORMATION_CLASS
SystemMemoryListInformation = 0x50  # 80

# SYSTEM_MEMORY_LIST_COMMAND（顺序来自 WDK ntifs.h，禁止调整）
MemoryCaptureCommitted = 0
MemoryCaptureNonCommitted = 1
MemoryCaptureModified = 2
MemoryEmptyWorkingSets = 3
MemoryFlushModifiedList = 4
MemoryPurgeStandbyList = 5
MemoryPurgeLowPriorityStandbyList = 6

MB = 1024 * 1024

# 系统文件缓存上限从清零到恢复的临界区保护锁。
# QThread.terminate() 是强制终止，线程被杀时不会执行 finally；退出收尾必须
# 先拿到这把锁再 terminate，保证不会在 0 上限窗口里杀掉清理线程。
_FILE_CACHE_CRITICAL_LOCK = threading.Lock()


def acquire_file_cache_critical_guard(timeout: float = 0.0) -> bool:
    """尝试获取系统文件缓存临界区保护锁；返回是否在 timeout 秒内拿到。"""
    return _FILE_CACHE_CRITICAL_LOCK.acquire(timeout=max(0.0, timeout))


def release_file_cache_critical_guard() -> None:
    """释放系统文件缓存临界区保护锁（只由已获取它的调用方调用）。"""
    _FILE_CACHE_CRITICAL_LOCK.release()


# ---------------- Win32 结构体 ----------------
class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [
        ("PrivilegeCount", wintypes.DWORD),
        ("Privileges", LUID_AND_ATTRIBUTES * 1),
    ]


class PERFORMANCE_INFORMATION(ctypes.Structure):
    """GetPerformanceInfo 结构，用于读取系统缓存（含 Standby）。"""

    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    """GetProcessMemoryInfo 的扩展结构。

    比 `PROCESS_MEMORY_COUNTERS` 多三项，其中 `PrivateWorkingSetSize` 就是
    任务管理器「内存」列显示的「专用工作集」——psutil 在 Windows 上给不出来。
    """

    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
        ("PrivateWorkingSetSize", ctypes.c_size_t),
        ("SharedCommitUsage", ctypes.c_size_t),
    ]


# ---------------- Win32 DLL 绑定 ----------------
if IS_WINDOWS:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    psapi_dll = ctypes.WinDLL("psapi", use_last_error=True)

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL

    kernel32.GetSystemFileCacheSize.argtypes = [
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetSystemFileCacheSize.restype = wintypes.BOOL
    kernel32.SetSystemFileCacheSize.argtypes = [
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    kernel32.SetSystemFileCacheSize.restype = wintypes.BOOL

    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.LookupPrivilegeValueW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(LUID),
    ]
    advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(TOKEN_PRIVILEGES),
        wintypes.DWORD,
        ctypes.POINTER(TOKEN_PRIVILEGES),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL

    psapi_dll.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
    psapi_dll.EmptyWorkingSet.restype = wintypes.BOOL
    psapi_dll.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
        wintypes.DWORD,
    ]
    psapi_dll.GetProcessMemoryInfo.restype = wintypes.BOOL
    psapi_dll.GetPerformanceInfo.argtypes = [
        ctypes.POINTER(PERFORMANCE_INFORMATION),
        wintypes.DWORD,
    ]
    psapi_dll.GetPerformanceInfo.restype = wintypes.BOOL

    ntdll.NtSetSystemInformation.argtypes = [
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    ntdll.NtSetSystemInformation.restype = wintypes.LONG
else:
    kernel32 = advapi32 = ntdll = psapi_dll = None  # type: ignore[assignment]


# ---------------- 数据模型 ----------------
def get_system_cache_mb() -> float:
    """通过 GetPerformanceInfo 读取系统缓存（含 Standby 页），Windows 专用。"""
    if not IS_WINDOWS:
        return 0.0
    try:
        info = PERFORMANCE_INFORMATION()
        info.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
        if psapi_dll.GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)):
            page_size = info.PageSize or 4096
            return round(info.SystemCache * page_size / MB, 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


@dataclass
class MemorySnapshot:
    total_mb: float = 0.0
    available_mb: float = 0.0
    used_mb: float = 0.0
    percent: float = 0.0
    cached_mb: float = 0.0

    @classmethod
    def capture(cls) -> "MemorySnapshot":
        vm = psutil.virtual_memory()
        return cls(
            total_mb=round(vm.total / MB, 1),
            available_mb=round(vm.available / MB, 1),
            used_mb=round(vm.used / MB, 1),
            percent=round(vm.percent, 1),
            # psutil 在 Windows 上没有 cached 字段，改用系统性能计数器
            cached_mb=get_system_cache_mb(),
        )


@dataclass
class MemoryComposition:
    """系统内存构成（v0.50.0）。

    为什么单独一张卡：任务管理器只给一个「使用中 %」，用户看不到「可用内存」
    里其实有一大块是可回收的系统缓存，也看不到「提交量」和物理内存是两回事。
    这张卡只读、不改任何设置（尤其不碰 pagefile）。
    """

    physical_total_mb: float = 0.0
    physical_available_mb: float = 0.0
    used_mb: float = 0.0
    used_percent: float = 0.0
    system_cache_mb: float = 0.0  # 含 Standby 页，属于「随时可回收」
    commit_used_mb: float = 0.0
    commit_limit_mb: float = 0.0
    kernel_paged_mb: float = 0.0
    kernel_nonpaged_mb: float = 0.0
    processes: int = 0
    threads: int = 0
    handles: int = 0
    available: bool = False  # 拿不到性能计数器时为 False，界面只显示 psutil 部分

    @property
    def commit_percent(self) -> float:
        if self.commit_limit_mb <= 0:
            return 0.0
        return round(min(100.0, self.commit_used_mb / self.commit_limit_mb * 100), 1)

    @classmethod
    def capture(cls) -> "MemoryComposition":
        vm = psutil.virtual_memory()
        data = cls(
            physical_total_mb=round(vm.total / MB, 1),
            physical_available_mb=round(vm.available / MB, 1),
            used_mb=round(vm.used / MB, 1),
            used_percent=round(vm.percent, 1),
            system_cache_mb=get_system_cache_mb(),
        )
        if not IS_WINDOWS:
            return data
        try:
            info = PERFORMANCE_INFORMATION()
            info.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
            if not psapi_dll.GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)):
                return data
            page = info.PageSize or 4096
            data.physical_total_mb = (
                round(info.PhysicalTotal * page / MB, 1) or data.physical_total_mb
            )
            data.physical_available_mb = round(info.PhysicalAvailable * page / MB, 1)
            data.system_cache_mb = round(info.SystemCache * page / MB, 1)
            data.commit_used_mb = round(info.CommitTotal * page / MB, 1)
            data.commit_limit_mb = round(info.CommitLimit * page / MB, 1)
            data.kernel_paged_mb = round(info.KernelPaged * page / MB, 1)
            data.kernel_nonpaged_mb = round(info.KernelNonpaged * page / MB, 1)
            data.processes = int(info.ProcessCount)
            data.threads = int(info.ThreadCount)
            data.handles = int(info.HandleCount)
            data.available = True
        except Exception:  # noqa: BLE001 - 拿不到就只显示 psutil 部分
            return data
        return data


@dataclass
class CleanupResult:
    success: bool = False
    freed_mb: float = 0.0  # 头条数字 = 工作集回收 + 系统缓存减少
    reclaimed_mb: float = 0.0  # L1：逐进程工作集前后差
    cache_freed_mb: float = 0.0  # L2：系统缓存（含 Standby）减少量
    available_delta_mb: float = 0.0  # 可用内存变化，仅作参考（会被系统其他活动污染）
    cleaned_processes: int = 0
    skipped_processes: int = 0
    system_actions: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    duration_ms: float = 0.0
    # ---- 代价（v0.4.1）----
    # EmptyWorkingSet 只是把页面推到待机列表，进程下次访问还得重新缺页读回来。
    # 只报「省了 800 MB」而不报代价，等于把最贵的那一半藏起来。
    refaults: int = 0  # 清理后短时间内新增的缺页次数（采样窗口内）
    io_read_mb: float = 0.0  # 同期磁盘读取增量
    io_write_mb: float = 0.0  # 同期磁盘写入增量
    cost_measured: int = 0  # 参与代价采样的进程数
    # 逐 PID 的实测释放量：调用方拿着 PID→Agent 的归属表才能汇总出「谁最费」
    per_process_mb: Dict[int, float] = field(default_factory=dict)

    def summary(self) -> str:
        parts: List[str] = []
        if self.reclaimed_mb or self.cache_freed_mb:
            detail: List[str] = []
            if self.reclaimed_mb:
                detail.append(f"工作集 {self.reclaimed_mb:.1f}")
            if self.cache_freed_mb:
                detail.append(f"缓存 {self.cache_freed_mb:.1f}")
            parts.append(f"释放约 {self.freed_mb:.1f} MB（{' · '.join(detail)}）")
        else:
            parts.append("未测到可回收内存")
        parts.append(f"处理进程 {self.cleaned_processes}")
        if self.skipped_processes:
            parts.append(f"跳过 {self.skipped_processes}")
        if self.cost_measured and (self.refaults or self.io_read_mb or self.io_write_mb):
            parts.append(
                "代价 "
                f"缺页 {self.refaults} 次 · 读写 {self.io_read_mb:.1f}/{self.io_write_mb:.1f} MB"
            )
        if self.system_actions:
            parts.append("系统缓存: " + "/".join(self.system_actions))
        parts.extend(self.notes)
        if self.errors:
            parts.append(f"错误 {len(self.errors)}")
        return " · ".join(parts)


# ---------------- 权限与底层调用 ----------------
def is_admin() -> bool:
    """检测当前进程是否具备管理员权限。"""
    if not IS_WINDOWS:
        return False
    try:
        return (
            bool(kernel32.IsUserAnAdmin())
            if hasattr(kernel32, "IsUserAnAdmin")
            else _is_admin_via_token()
        )
    except Exception:  # noqa: BLE001
        return False


def _is_admin_via_token() -> bool:
    """通过检查 Administrators 组 SID 判断权限（IsUserAnAdmin 的兜底方案）。"""
    try:
        import win32security  # noqa: PLC0415 - 可选依赖，缺 pywin32 时走兜底

        sid = win32security.create_sid(win32security.SECURITY_NT_AUTHORITY, 0x00000020, 0x00000220)
        return bool(
            win32security.CheckTokenMembership(
                None,
                sid,
            )
        )
    except Exception:  # noqa: BLE001
        return False


# IsUserAnAdmin 实际在 shell32，这里显式绑定以免混淆
if IS_WINDOWS:
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _shell32.IsUserAnAdmin.argtypes = []
    _shell32.IsUserAnAdmin.restype = wintypes.BOOL
    kernel32.IsUserAnAdmin = _shell32.IsUserAnAdmin  # type: ignore[attr-defined]


def enable_privilege(privilege_name: str) -> bool:
    """为当前进程启用指定权限（如 SeIncreaseQuotaPrivilege）。"""
    if not IS_WINDOWS:
        return False
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(),
            TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
            ctypes.byref(token),
        ):
            return False
        try:
            luid = LUID()
            if not advapi32.LookupPrivilegeValueW(None, privilege_name, ctypes.byref(luid)):
                return False
            tp = TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
            ok = advapi32.AdjustTokenPrivileges(
                token,
                False,
                ctypes.byref(tp),
                ctypes.sizeof(tp),
                None,
                None,
            )
            # AdjustTokenPrivileges 即使部分失败也返回 True，需检查 LastError
            return bool(ok) and ctypes.get_last_error() == ERROR_SUCCESS
        finally:
            kernel32.CloseHandle(token)
    except Exception:  # noqa: BLE001
        return False


def prepare_privileges() -> Tuple[bool, bool]:
    """启用 L2 系统清理所需权限，返回 (IncreaseQuota, ProfileSingleProcess)。"""
    quota = enable_privilege("SeIncreaseQuotaPrivilege")
    profile = enable_privilege("SeProfileSingleProcessPrivilege")
    return quota, profile


def _handle_creation_time(handle: Any) -> Optional[float]:
    """读取已打开进程句柄的创建时间（Unix 秒），失败返回 None。"""
    if not IS_WINDOWS:
        return None
    try:
        created = wintypes.FILETIME()
        exited = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
        return ticks / 10_000_000.0 - 11644473600.0
    except Exception:  # noqa: BLE001
        return None


def empty_process_working_set(
    pid: int, expected_create_time: Optional[float] = None
) -> Tuple[bool, str]:
    """清空单个进程的工作集（L1 清理）。返回 (是否成功, 说明)。

    expected_create_time 非空时，在已打开的进程句柄上核对创建时间；
    不一致说明 PID 在检查到使用之间已被复用，必须放弃本次清理。
    """
    if not IS_WINDOWS:
        return False, "仅 Windows 平台支持"
    try:
        h = kernel32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA,
            False,
            pid,
        )
        if not h:
            return False, f"OpenProcess 失败 (err={ctypes.get_last_error()})"
        try:
            if expected_create_time and expected_create_time > 0:
                actual = _handle_creation_time(h)
                if actual is None:
                    return False, "无法读取进程创建时间，已跳过"
                if abs(actual - float(expected_create_time)) > 0.01:
                    return False, "PID 已被复用（进程创建时间不一致），已跳过"
            if not psapi_dll.EmptyWorkingSet(h):
                return False, f"EmptyWorkingSet 失败 (err={ctypes.get_last_error()})"
            return True, "OK"
        finally:
            kernel32.CloseHandle(h)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _process_created_at(proc: Any) -> float:
    """取进程创建时间，读不到返回 0（清理链路会按身份缺失 fail-closed 跳过）。"""
    try:
        value = float(proc.create_time())
    except (AttributeError, OSError, psutil.Error, TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def _process_session_id(pid: int) -> Optional[int]:
    """Windows 进程所在会话 ID；调用失败返回 None。"""
    if not IS_WINDOWS or pid <= 0:
        return None
    try:
        sid = wintypes.DWORD(0)
        ok = kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(sid))
        return int(sid.value) if ok else None
    except Exception:  # noqa: BLE001
        return None


def _process_integrity_rid(pid: int) -> Optional[int]:
    """读取进程令牌的完整性级别 RID（Medium=8192 / High=12288 等）；失败返回 None。"""
    if not IS_WINDOWS or pid <= 0:
        return None
    handle = None
    token = None
    try:
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        token = wintypes.HANDLE()
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
        if needed.value <= 0 or needed.value > 4096:
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 25, buffer, needed.value, ctypes.byref(needed)):
            return None
        sid_ptr = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        if not sid_ptr:
            return None
        count_ptr = advapi32.GetSidSubAuthorityCount(sid_ptr)
        if not count_ptr or count_ptr[0] == 0:
            return None
        rid_ptr = advapi32.GetSidSubAuthority(sid_ptr, count_ptr[0] - 1)
        return int(rid_ptr[0]) if rid_ptr else None
    except Exception:  # noqa: BLE001
        return None
    finally:
        if token:
            with contextlib.suppress(Exception):
                kernel32.CloseHandle(token)
        if handle:
            with contextlib.suppress(Exception):
                kernel32.CloseHandle(handle)


def _elevated_target_allowed(pid: int) -> Tuple[bool, str]:
    """H-2：提权实例只能清理当前会话且完整性不高于自身的进程（失败关闭）。"""
    if not is_admin():
        return True, ""
    own_session = _process_session_id(os.getpid())
    target_session = _process_session_id(pid)
    if own_session is None or target_session is None:
        return False, "管理员实例无法确认目标会话，已跳过"
    if own_session != target_session:
        return False, "管理员实例拒绝清理其他会话的进程"
    own_rid = _process_integrity_rid(os.getpid())
    target_rid = _process_integrity_rid(pid)
    if own_rid is None or target_rid is None:
        return False, "管理员实例无法确认目标完整性级别，已跳过"
    if target_rid > own_rid:
        return False, "管理员实例拒绝清理更高完整性级别的进程"
    return True, ""


def _process_name(proc: Any) -> str:
    try:
        return str(proc.name() or "")
    except (AttributeError, OSError, psutil.Error):
        return ""


def own_memory_counters() -> Optional[Tuple[int, int, int]]:
    """读自己这个进程的 (私有提交, 工作集, 私有工作集)，单位字节。

    非 Windows 或调用失败返回 None——调用方只用来显示与记录，不该因此报错。
    """
    if not IS_WINDOWS:
        return None
    try:
        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        handle = kernel32.GetCurrentProcess()
        ok = psapi_dll.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        if not ok:
            return None
        return (
            int(counters.PrivateUsage),
            int(counters.WorkingSetSize),
            int(counters.PrivateWorkingSetSize),
        )
    except Exception:  # noqa: BLE001 - 读数失败不该影响主流程
        return None


def trim_own_working_set() -> Tuple[bool, str]:
    """把「自己」的闲置工作集还给系统。

    和 L1 清理同一个 API，只是目标换成当前进程：页面被推到待机列表，物理内存
    立刻还给系统，下次访问再缺页读回来（几十毫秒）。所以只在窗口不可见时调用，
    可见时调用只会让界面在重绘时抖一下。

    注意口径：这只降低「工作集 / 私有工作集」（任务管理器显示的内存），
    私有提交（提交大小）不变——Python 与 Qt 的对象还在。
    """
    if not IS_WINDOWS:
        return False, "仅 Windows 平台支持"
    try:
        handle = kernel32.GetCurrentProcess()
        if not psapi_dll.EmptyWorkingSet(handle):
            return False, f"EmptyWorkingSet 失败 (err={ctypes.get_last_error()})"
        return True, "OK"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _nt_memory_command(command: int) -> Tuple[bool, str]:
    """向系统发送内存列表命令（L2 清理底层调用）。"""
    if not IS_WINDOWS:
        return False, "仅 Windows 平台支持"
    try:
        cmd = wintypes.ULONG(command)
        status = ntdll.NtSetSystemInformation(
            SystemMemoryListInformation,
            ctypes.cast(ctypes.byref(cmd), ctypes.c_void_p),
            ctypes.sizeof(cmd),
        )
        if status == STATUS_SUCCESS:
            return True, "OK"
        return False, f"NtSetSystemInformation 返回 0x{status & 0xFFFFFFFF:08X}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def purge_standby_list(low_priority_only: bool = False) -> Tuple[bool, str]:
    command = MemoryPurgeLowPriorityStandbyList if low_priority_only else MemoryPurgeStandbyList
    return _nt_memory_command(command)


def flush_modified_list() -> Tuple[bool, str]:
    return _nt_memory_command(MemoryFlushModifiedList)


def standby_mode(options: Dict[str, Any]) -> str:
    """解析 Standby 清理档位：off / low / all。

    兼容 v4 之前的两个并列开关（clean_standby_list / clean_low_priority_standby），
    便于旧配置或外部调用方直接传 dict。
    """
    mode = str(options.get("standby_mode", "") or "").lower()
    if mode in ("off", "low", "all"):
        return mode
    if options.get("clean_standby_list", True):
        return "all"
    if options.get("clean_low_priority_standby", True):
        return "low"
    return "off"


def empty_all_working_sets() -> Tuple[bool, str]:
    return _nt_memory_command(MemoryEmptyWorkingSets)


def clean_system_file_cache() -> Tuple[bool, str]:
    """
    清理系统文件缓存：临时将缓存上限设为 0 迫使系统回收，随后恢复原值。
    若恢复失败会返回警告，避免静默留下异常的系统设置。
    """
    if not IS_WINDOWS:
        return False, "仅 Windows 平台支持"
    try:
        min_size = ctypes.c_size_t()
        max_size = ctypes.c_size_t()
        flags = wintypes.DWORD()
        has_original = bool(
            kernel32.GetSystemFileCacheSize(
                ctypes.byref(min_size),
                ctypes.byref(max_size),
                ctypes.byref(flags),
            )
        )
        orig_min, orig_max = min_size.value, max_size.value
        if not has_original:
            # 读不到原上限时绝不能盲目 Set(0)：那会把系统文件缓存上限直接改掉且无从恢复
            return False, f"GetSystemFileCacheSize 失败 (err={ctypes.get_last_error()})"

        with _FILE_CACHE_CRITICAL_LOCK:
            ok = False
            set_error = 0
            wait_error: Optional[Exception] = None
            restored = False
            restore_error = ""
            try:
                ok = bool(kernel32.SetSystemFileCacheSize(0, 0, flags.value))
                set_error = 0 if ok else ctypes.get_last_error()
                # 短暂等待让系统完成回收
                time.sleep(0.08)
            except Exception as exc:  # noqa: BLE001 - 任何中断都要先恢复原上限
                wait_error = exc
            finally:
                # 无条件恢复，并检查返回值；恢复失败必须显式告知用户。
                try:
                    restored = bool(
                        kernel32.SetSystemFileCacheSize(orig_min, orig_max, flags.value)
                    )
                except Exception as exc:  # noqa: BLE001
                    restored = False
                    restore_error = str(exc)
            if not restored:
                detail = restore_error or f"err={ctypes.get_last_error()}"
                prefix = "缓存已清理，但" if ok else "缓存清理失败，且"
                return False, f"{prefix}恢复原设置失败（{detail}），请重启资源管理器或本机"
            if wait_error is not None:
                return False, f"缓存清理过程中断：{wait_error}"
            if not ok:
                return False, f"SetSystemFileCacheSize 失败 (err={set_error})"
            return True, "OK"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


# ---------------- 高层编排 ----------------
# 系统关键进程：无论配置如何都不清理，否则可能直接影响登录与系统稳定。
# v0.50.0 起扩充：桌面合成、内存压缩、安全软件、反作弊、数据库与编译工具。
# 这些进程的共同点是「工作集被压小之后会立刻以更贵的路径重新取页」——
# DWM 掉帧、杀软重新扫描、反作弊误判、数据库缓震失效，代价都远大于省下的几十 MB。
# 全部小写，匹配时统一 name.lower()。
HARD_PROTECTED_NAMES: Set[str] = {
    # 内核与登录会话
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "logonui.exe",
    # 桌面与外壳：压工作集会直接掉帧 / 开始菜单迟滞
    "dwm.exe",
    "fontdrvhost.exe",
    "sihost.exe",
    "explorer.exe",
    "memory compression",
    "memcompression",
    # 安全软件：清理后立刻全盘重扫，反而更卡
    "msmpeng.exe",
    "nissrv.exe",
    "mpdefendercoreservice.exe",
    "avp.exe",
    "avpui.exe",
    "ekrn.exe",
    "hipstray.exe",
    "hipsdaemon.exe",
    "zhudongfangyu.exe",
    "usysdiag.exe",
    "360tray.exe",
    # 反作弊：被动过内存会被判定为作弊，风险不可接受
    "easyanticheat.exe",
    "easyanticheat_eos.exe",
    "beservice.exe",
    "vgc.exe",
    "vgtray.exe",
    "ace-guard.exe",
    "anticheatexpert.exe",
    # 数据库与编译工具：缓存失效的代价远大于回收收益
    "sqlservr.exe",
    "mysqld.exe",
    "postgres.exe",
    "mongod.exe",
    "msbuild.exe",
    "cl.exe",
    "link.exe",
    "clang.exe",
    "gcc.exe",
}

# 兼容旧名（v0.49.0 及以前的调用点与测试都引用这个名字）
PROTECTED_PROCESS_NAMES: Set[str] = HARD_PROTECTED_NAMES


def protected_names(extra: Any = ()) -> Set[str]:
    """硬保护名单 + 用户追加项（统一小写、去空白）。

    硬保护永远生效，用户只能追加、不能移除：把 lsass 从名单里删掉并不「高级」，
    只会让下一次清理把登录会话打崩。
    """
    names = set(HARD_PROTECTED_NAMES)
    for item in extra or ():
        name = str(item).strip().lower()
        if name:
            names.add(name)
    return names


def _rss_bytes(proc: psutil.Process) -> Optional[int]:
    """读进程工作集（字节）。

    读不到返回 None —— 不能返回 0：`EmptyWorkingSet` 把工作集彻底清空时 rss 就是 0，
    旧代码用 `if after_rss:` 判断，会把「清得最干净」的情况当成读取失败跳过，
    于是一整批进程都清空时反而报告「未测到可回收内存」。
    """
    try:
        return int(proc.memory_info().rss)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None


def process_counters(proc: Any) -> Optional[Tuple[int, int, int]]:
    """读进程代价计数器：(缺页次数, 累计读字节, 累计写字节)。

    缺页用 memory_info().num_page_faults（psutil 在 Windows 上映射到
    PROCESS_MEMORY_COUNTERS.PageFaultCount），读写用 io_counters()。
    任一取不到就返回 None 而不是塞 0——0 会被当成「真的没有代价」。
    """
    try:
        mem = proc.memory_info()
    except Exception:  # noqa: BLE001
        return None
    faults = getattr(mem, "num_page_faults", None)
    if faults is None:
        return None
    read_bytes = write_bytes = 0
    try:
        io = proc.io_counters()
        read_bytes = int(getattr(io, "read_bytes", 0) or 0)
        write_bytes = int(getattr(io, "write_bytes", 0) or 0)
    except Exception:  # noqa: BLE001 - 部分系统/权限下没有 io 计数，缺页仍然有效
        pass
    return int(faults), read_bytes, write_bytes


def cost_delta(
    before: Optional[Tuple[int, int, int]], after: Optional[Tuple[int, int, int]]
) -> Tuple[int, int, int]:
    """两次采样的增量；负值夹到 0（PID 复用或计数器回退时不该出现负数）。"""
    if before is None or after is None:
        return 0, 0, 0
    return tuple(max(0, after[i] - before[i]) for i in range(3))  # type: ignore[return-value]


def _is_cancelled(cancel: Optional[Any]) -> bool:
    return cancel is not None and bool(cancel.is_set())


def _sleep_interruptible(seconds: float, cancel: Optional[Any] = None) -> bool:
    """可被 cancel 事件打断的等待；返回 True 表示等待期间被取消。"""
    if seconds <= 0:
        return _is_cancelled(cancel)
    if cancel is None:
        time.sleep(seconds)
        return False
    deadline = time.monotonic() + seconds
    while True:
        if _is_cancelled(cancel):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


CLEANUP_MIN_PROCESS_MB_DEFAULT = 50
CLEANUP_MIN_PROCESS_MB_RANGE = (0, 2000)
CLEANUP_COST_SAMPLE_MS_DEFAULT = 250
CLEANUP_COST_SAMPLE_MS_RANGE = (0, 3000)
CLEANUP_SKIP_IDS_MAX = 256
CLEANUP_SKIP_ID_CHARS = 128


def _bounded_cleanup_int(value: Any, default: int, bounds: Tuple[int, int]) -> int:
    """把清理配置 / CLI 数值转成有限整数并夹到合法区间；非法值回退默认。"""
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    low, high = bounds
    return max(low, min(high, int(number)))


def _bounded_skip_ids(value: Any) -> List[str]:
    """归一化跳过名单：限条数与单项长度，非列表 / 非标量安全回退。"""
    if isinstance(value, str):
        source: Tuple[Any, ...] = (value,)
    elif isinstance(value, (list, tuple, set, frozenset)):
        source = tuple(value)[:CLEANUP_SKIP_IDS_MAX]
    else:
        return []
    result: List[str] = []
    seen: Set[str] = set()
    for item in source:
        if len(result) >= CLEANUP_SKIP_IDS_MAX:
            break
        if isinstance(item, (dict, list, tuple, set, frozenset)):
            continue
        text = str(item).strip()[:CLEANUP_SKIP_ID_CHARS]
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def normalize_cleanup_options(options: Any) -> Dict[str, Any]:
    """返回清洗后的 cleanup 配置副本：关键数值夹取、跳过名单有界。"""
    source = dict(options) if isinstance(options, dict) else {}
    normalized = dict(source)
    normalized["min_process_memory_mb"] = _bounded_cleanup_int(
        source.get("min_process_memory_mb", CLEANUP_MIN_PROCESS_MB_DEFAULT),
        CLEANUP_MIN_PROCESS_MB_DEFAULT,
        CLEANUP_MIN_PROCESS_MB_RANGE,
    )
    normalized["cost_sample_ms"] = _bounded_cleanup_int(
        source.get("cost_sample_ms", CLEANUP_COST_SAMPLE_MS_DEFAULT),
        CLEANUP_COST_SAMPLE_MS_DEFAULT,
        CLEANUP_COST_SAMPLE_MS_RANGE,
    )
    if "skip_rule_ids" in source:
        normalized["skip_rule_ids"] = _bounded_skip_ids(source.get("skip_rule_ids"))
    return normalized


def cleanup_options_differ(original: Any, normalized: Dict[str, Any]) -> bool:
    """判断清洗是否改变了调用方传入的关键清理参数（用于 CLI 提示）。"""
    if not isinstance(original, dict):
        return True
    for key in ("min_process_memory_mb", "cost_sample_ms"):
        if key in original and original.get(key) != normalized.get(key):
            return True
    return bool(
        "skip_rule_ids" in original
        and original.get("skip_rule_ids") != normalized.get("skip_rule_ids")
    )


def reclaimable_summary(
    statuses: Any,
    skip_rule_ids: Any = (),
    min_process_mb: float = 0,
    working_set_on: bool = True,
    protected: Any = (),
) -> Tuple[float, int, int]:
    """按一键优化的真实口径估算可回收工作集，返回 (MB, 进程数, 跳过 Agent 数)。

    托盘、控制台预估与实际清理共用这一份规则：跳过名单、最小进程阈值、
    保护名单（v0.50.0 起）、仅统计 can_clean 进程与运行中的 Agent。
    """
    skip = set(_bounded_skip_ids(skip_rule_ids))
    threshold = _bounded_cleanup_int(min_process_mb, 0, CLEANUP_MIN_PROCESS_MB_RANGE)
    blocked = protected_names(protected)
    total_mb = 0.0
    count = 0
    skipped = 0
    if not working_set_on:
        return 0.0, 0, 0
    for status in statuses or ():
        if not getattr(status, "running", False):
            continue
        if str(getattr(status, "rule_id", "")) in skip:
            skipped += 1
            continue
        for proc in getattr(status, "processes", ()) or ():
            if not getattr(proc, "can_clean", False):
                continue
            if str(getattr(proc, "name", "") or "").lower() in blocked:
                continue
            try:
                mb = float(getattr(proc, "memory_mb", 0.0) or 0.0)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(mb) or mb < 0:
                continue
            if mb < threshold:
                continue
            total_mb += mb
            count += 1
    return round(total_mb, 1), count, skipped


def cleanup(
    pids: List[Any],
    options: Dict[str, Any],
    respect_min_size: bool = True,
    cancel: Optional[Any] = None,
) -> CleanupResult:
    """
    执行一次清理。

    参数：
      pids: 待清理的 Agent 进程 PID 列表
      options: config.cleanup 配置字典
      respect_min_size: 是否遵守 min_process_memory_mb。
        一键优化/自动清理传 True（小进程清理收益低，跳过）；
        用户手动勾选或点了告警卡的「立即回收」传 False——用户已经明确指定，
        再以「太小」为由跳过只会让人困惑。

    释放量的口径（v0.2.1 起改为直接测量，不再用"可用内存差"）：
      - L1：逐进程记录 EmptyWorkingSet 前后的工作集差，累加为 reclaimed_mb；
      - L2：以 L1 结束后、L2 开始前为基线，取系统缓存（含 Standby）减少量，
            避免把刚被 trim 进待机列表的页面重复计入两份；
      - 可用内存变化只作为 available_delta_mb 保留，不参与头条数字。
    """
    options = normalize_cleanup_options(options)
    started = time.perf_counter()
    result = CleanupResult()
    cancelled = False
    before = MemorySnapshot.capture()
    if _is_cancelled(cancel):
        cancelled = True
        result.notes.append("程序退出，已中止剩余进程清理")

    # ---- L1：进程工作集 ----
    trimmed: List[Tuple[psutil.Process, int, Optional[Tuple[int, int, int]]]] = []
    if options.get("process_working_set", True) and not cancelled:
        skip_small = int(options.get("min_process_memory_mb", 50)) * MB if respect_min_size else 0
        # 硬保护（系统关键 / 桌面 / 杀软 / 反作弊 / 数据库）+ 用户追加项
        protected = protected_names(options.get("protected_process_names"))
        # beta0.0.4（M-1）：清理目标必须是扫描阶段捕获的 (pid, create_time)。
        # 只传裸 PID 或缺少 create_time 时 fail-closed，禁止执行时用当前时间自我校验。
        targets: List[Tuple[int, float]] = []
        for raw in pids:
            if isinstance(raw, (tuple, list)) and len(raw) >= 2:
                try:
                    pid_value = int(raw[0])
                    expected_value = float(raw[1])
                except (TypeError, ValueError):
                    result.errors.append(f"无效清理目标: {raw!r}")
                    continue
            else:
                result.errors.append(f"PID {raw}: 缺少进程创建时间，已拒绝清理")
                continue
            if pid_value <= 0 or not math.isfinite(expected_value) or expected_value <= 0:
                result.errors.append(f"PID {pid_value}: 进程身份缺失，已拒绝清理")
                continue
            targets.append((pid_value, expected_value))
        for pid, expected_ctime in targets:
            if _is_cancelled(cancel):
                cancelled = True
                result.notes.append("程序退出，已中止剩余进程清理")
                break
            try:
                allowed, reason = _elevated_target_allowed(pid)
                if not allowed:
                    result.errors.append(f"PID {pid}: {reason}")
                    continue
                proc = psutil.Process(pid)
                name = _process_name(proc)
                created_at = _process_created_at(proc)
                if created_at <= 0 or abs(created_at - expected_ctime) > 0.01:
                    result.errors.append(f"{name}({pid}): 进程身份已变化或无法确认，已跳过")
                    continue
                if name.lower() in protected:
                    result.skipped_processes += 1
                    continue
                before_rss = _rss_bytes(proc) or 0
                if before_rss < skip_small:
                    result.skipped_processes += 1
                    continue
                before_counters = process_counters(proc)
                ok, msg = empty_process_working_set(pid, expected_ctime)
                if not ok:
                    result.errors.append(f"{name}({pid}): {msg}")
                    continue
                # 清理后再次核对身份；若 PID 在窗口内被复用或进程已退出，不计入成功。
                if abs(_process_created_at(proc) - expected_ctime) > 0.01:
                    result.errors.append(f"{name}({pid}): 进程身份在清理窗口内发生变化")
                    continue
                result.cleaned_processes += 1
                trimmed.append((proc, before_rss, before_counters))
            except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
                result.errors.append(f"PID {pid}: {exc}")
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"PID {pid}: {exc}")

        if trimmed:
            # EmptyWorkingSet 是同步调用，但页面回收、计数器更新以及「马上又缺页回来」
            # 都需要一个极短窗口才能被观测到。窗口可配（cleanup.cost_sample_ms）：
            # 默认 250 ms 是「测得到、又不会让一次清理明显变慢」的折中；
            # 重型应用调到 1000 ms 以上才能看出真实回补量。设 0 表示不采样。
            sample_ms = int(options.get("cost_sample_ms", 250) or 0)
            if sample_ms > 0 and _sleep_interruptible(sample_ms / 1000, cancel):
                cancelled = True
                result.notes.append("程序退出，提前结束代价采样")
            reclaimed = 0
            faults = 0
            read_bytes = 0
            write_bytes = 0
            measured = 0
            for proc, before_rss, before_counters in trimmed:
                after_rss = _rss_bytes(proc)
                # after_rss == 0 是「清得干净」，None 才是「进程没了读不到」
                if after_rss is not None:
                    freed_bytes = max(0, before_rss - after_rss)
                    reclaimed += freed_bytes
                    result.per_process_mb[proc.pid] = round(freed_bytes / MB, 1)
                delta = cost_delta(before_counters, process_counters(proc))
                if before_counters is not None:
                    measured += 1
                    faults += delta[0]
                    read_bytes += delta[1]
                    write_bytes += delta[2]
            result.reclaimed_mb = round(reclaimed / MB, 1)
            result.refaults = faults
            result.io_read_mb = round(read_bytes / MB, 1)
            result.io_write_mb = round(write_bytes / MB, 1)
            result.cost_measured = measured

    # ---- L2：系统缓存 ----
    l2_baseline: Optional[MemorySnapshot] = None
    if options.get("system_cache_enabled", True) and not cancelled:
        if not is_admin():
            # 普通权限是常见情况，不是错误，避免每条记录都顶一个"错误 1"
            result.notes.append("系统缓存清理需管理员权限，已跳过")
        else:
            prepare_privileges()  # 启用 SeIncreaseQuota / SeProfileSingleProcess
            # L1 结束后重取基线，避免把刚 trim 进待机列表的页面重复计算两次
            l2_baseline = MemorySnapshot.capture()
            actions: List[str] = []
            # 三态单选：off / low / all。旧版 if / elif 会让「仅低优先级」
            # 在全量大开关也打开时被静默忽略，用户以为在温和清理，实际是全量 purge。
            mode = standby_mode(options)
            if mode == "all":
                ok, msg = purge_standby_list(low_priority_only=False)
                if ok:
                    actions.append("Standby列表")
                else:
                    result.errors.append(f"Standby: {msg}")
            elif mode == "low":
                ok, msg = purge_standby_list(low_priority_only=True)
                if ok:
                    actions.append("低优先级Standby")
                else:
                    result.errors.append(f"低优先级Standby: {msg}")

            if options.get("clean_modified_list", False):
                ok, msg = flush_modified_list()
                if ok:
                    actions.append("Modified列表")
                else:
                    result.errors.append(f"Modified: {msg}")

            if options.get("clean_file_cache", True):
                ok, msg = clean_system_file_cache()
                if ok:
                    actions.append("文件缓存")
                else:
                    result.errors.append(f"文件缓存: {msg}")

            result.system_actions = actions

    # 短暂等待系统更新计数器，再测量（退出时可以被取消事件提前唤醒）
    _sleep_interruptible(0.12, cancel)
    after = MemorySnapshot.capture()

    if result.system_actions and l2_baseline is not None:
        result.cache_freed_mb = round(max(0.0, l2_baseline.cached_mb - after.cached_mb), 1)
    result.available_delta_mb = round(after.available_mb - before.available_mb, 1)
    result.freed_mb = round(max(0.0, result.reclaimed_mb + result.cache_freed_mb), 1)
    result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
    result.success = result.cleaned_processes > 0 or bool(result.system_actions)
    return result
