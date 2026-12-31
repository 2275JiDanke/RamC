"""AP104：文件系统安全底座（AP104 / 审计 M-6、L-4、L-7 部分）。

所有函数在访问磁盘前先把路径限制为本地绝对路径，并逐级拒绝符号链接 / 重解析点，
避免 UNC、设备命名空间、相对路径与 ADS 触发 SMB 认证或越界读写。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import winpath

_FileData = bytes | bytearray | memoryview | str
_REPARSE_ATTRIBUTE = 0x400

_KNOWN_FOLDER_GUIDS = {
    "Startup": "B97D20BB-F46A-4C97-BA10-5E3608430854",
    "CommonStartup": "82A5EA35-D9CD-47C5-9629-E15D2F714E6E",
    "LocalAppData": "F1B32785-6FBA-4FCF-9D55-7B8E7F157091",
    "RoamingAppData": "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Windows": "F38BF404-1D43-42F2-9305-67DE0B28FC23",
}


class SafePathError(ValueError):
    """路径不是受支持的本地绝对路径，或路径包含链接 / 重解析点。"""


def _reject_control_chars(raw: str) -> None:
    if any(ch in raw for ch in ("\x00", "\r", "\n")):
        raise SafePathError("路径包含非法控制字符")


def absolute_local_path(value: object, *, suffix: str = "") -> Path:
    """校验本地绝对路径；拒绝 UNC / 设备命名空间 / ADS / 相对路径 / 控制字符。

    不调用 resolve()，避免把预置符号链接 / 重解析点解引用后再写入。
    """
    if isinstance(value, Path):
        raw = str(value)
    elif isinstance(value, str):
        raw = value
    else:
        raise SafePathError("路径必须是字符串或 Path")
    raw = raw.strip().strip('"').strip()
    if not raw:
        raise SafePathError("路径为空")
    _reject_control_chars(raw)
    if os.name == "nt":
        if raw.startswith(("\\\\", "//", "\\", "/")):
            raise SafePathError(f"拒绝 UNC / 设备 / 根相对路径：{raw}")
        if len(raw) >= 2 and raw[1] == ":":
            rest = raw[2:]
            if not rest.startswith("\\") or ":" in rest:
                raise SafePathError(f"拒绝非法盘符或 ADS 路径：{raw}")
            normalized = winpath.normalize_local_file_path(raw, suffix=suffix)
            if not normalized:
                raise SafePathError(f"路径不是本地盘绝对路径：{raw}")
            return Path(normalized)
        if ":" in raw:
            raise SafePathError(f"拒绝 ADS 或非法盘符路径：{raw}")
        raise SafePathError(f"拒绝相对路径：{raw}")
    if raw.startswith("//"):
        raise SafePathError(f"拒绝 UNC 风格路径：{raw}")
    if not os.path.isabs(raw):
        raise SafePathError(f"拒绝相对路径：{raw}")
    normalized = os.path.normpath(raw)
    if suffix and not normalized.lower().endswith(suffix.lower()):
        raise SafePathError(f"路径后缀不符合要求（需要 {suffix}）：{raw}")
    return Path(normalized)


def _stat_is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_ATTRIBUTE
    )


def _stat_link_count(info: os.stat_result) -> int:
    try:
        return max(1, int(getattr(info, "st_nlink", 1) or 1))
    except (TypeError, ValueError):
        return 1


def _check_parent_chain_no_reparse(path: Path) -> None:
    """逐级检查父目录存在且不是链接 / 重解析点；缺失抛 FileNotFoundError。"""
    current = path.parent
    while True:
        info = os.lstat(current)
        if _stat_is_reparse(info):
            raise SafePathError(f"父路径包含符号链接 / 重解析点：{current}")
        if not stat.S_ISDIR(info.st_mode):
            raise SafePathError(f"父路径不是目录：{current}")
        parent = current.parent
        if parent == current:
            break
        current = parent


def lstat_no_follow(path: object) -> os.stat_result:
    """校验本地绝对路径后执行 os.lstat（不跟随目标链接）。"""
    candidate = absolute_local_path(path)
    return os.lstat(candidate)


def _is_plain_no_reparse(path: object, *, want_dir: bool) -> bool:
    try:
        candidate = absolute_local_path(path)
        _check_parent_chain_no_reparse(candidate)
        info = os.lstat(candidate)
    except (OSError, SafePathError):
        return False
    if _stat_is_reparse(info):
        return False
    if want_dir:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and _stat_link_count(info) <= 1


def is_plain_file_no_reparse(path: object) -> bool:
    """路径是普通文件且父链 / 自身均无重解析点。"""
    return _is_plain_no_reparse(path, want_dir=False)


def is_plain_dir_no_reparse(path: object) -> bool:
    """路径是普通目录且父链 / 自身均无重解析点。"""
    return _is_plain_no_reparse(path, want_dir=True)


def _windows_open_no_follow(candidate: Path, flags: int) -> int:
    """Windows：CreateFileW + OPEN_REPARSE_POINT 原子拒绝最终分量链接。

    先以 FILE_FLAG_OPEN_REPARSE_POINT 打开目标本身，再在句柄上核对属性；
    目标若是符号链接 / 目录联接等重解析点，不会跟随到链接目标，直接拒绝。
    """
    import msvcrt
    from ctypes import wintypes

    generic_read = 0x80000000
    generic_write = 0x40000000
    file_append_data = 0x0004
    share_all = 0x1 | 0x2 | 0x4  # READ | WRITE | DELETE
    open_existing = 3
    open_always = 4
    create_new = 1
    create_always = 2
    truncate_existing = 5
    file_flag_open_reparse_point = 0x00200000
    file_attribute_normal = 0x80
    file_attribute_directory = 0x10
    file_type_disk = 1

    if int(flags) & os.O_RDWR == os.O_RDWR:
        desired_access = generic_read | generic_write
    elif int(flags) & os.O_WRONLY:
        desired_access = file_append_data if int(flags) & os.O_APPEND else generic_write
    else:
        desired_access = generic_read
    if int(flags) & os.O_CREAT:
        if int(flags) & os.O_EXCL:
            disposition = create_new
        elif int(flags) & os.O_TRUNC:
            disposition = create_always
        else:
            disposition = open_always
    elif int(flags) & os.O_TRUNC:
        disposition = truncate_existing
    else:
        disposition = open_existing

    class _ByHandleFileInformation(ctypes.Structure):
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
    get_file_type = kernel32.GetFileType
    get_file_type.argtypes = [wintypes.HANDLE]
    get_file_type.restype = wintypes.DWORD
    get_info = kernel32.GetFileInformationByHandle
    get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ByHandleFileInformation)]
    get_info.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    invalid_handle = ctypes.c_void_p(-1).value
    handle = create_file(
        str(candidate),
        desired_access,
        share_all,
        None,
        disposition,
        file_attribute_normal | file_flag_open_reparse_point,
        None,
    )
    if handle is None or handle == invalid_handle:
        error = ctypes.get_last_error()
        message = ctypes.FormatError(error) if error else "CreateFileW 失败"
        if error in (2, 3):
            raise FileNotFoundError(error, message, str(candidate))
        if error in (80, 183):
            raise FileExistsError(error, message, str(candidate))
        if error in (5, 32):
            raise PermissionError(error, message, str(candidate))
        raise OSError(error, message, str(candidate))

    try:
        if get_file_type(handle) != file_type_disk:
            raise SafePathError(f"目标不是普通磁盘文件：{candidate}")
        info = _ByHandleFileInformation()
        if not get_info(handle, ctypes.byref(info)):
            error = ctypes.get_last_error()
            raise OSError(error, ctypes.FormatError(error), str(candidate))
        attrs = int(info.dwFileAttributes)
        if attrs & _REPARSE_ATTRIBUTE:
            raise SafePathError(f"目标在打开时是链接 / 重解析点：{candidate}")
        if attrs & file_attribute_directory:
            raise SafePathError(f"目标不是普通文件：{candidate}")
        if int(getattr(info, "nNumberOfLinks", 1) or 1) > 1:
            raise SafePathError(f"目标是硬链接，已拒绝打开：{candidate}")
        fd_flags = int(flags) | getattr(os, "O_BINARY", 0)
        os_flags = getattr(os, "O_NOINHERIT", 0)
        fd = msvcrt.open_osfhandle(int(handle), fd_flags | os_flags)
        # open_osfhandle 接管句柄所有权，后续由 os.close(fd) 关闭
        return fd
    except BaseException:
        with contextlib.suppress(OSError):
            close_handle(handle)
        raise


def open_no_follow(path: object, flags: int, mode: int = 0o600) -> int:
    """安全打开本地文件并返回 fd；拒绝链接 / 重解析点、硬链接与非普通文件。"""
    candidate = absolute_local_path(path)
    _check_parent_chain_no_reparse(candidate)
    try:
        info = os.lstat(candidate)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise OSError(f"无法检查目标路径：{candidate}（{exc}）") from exc
    if info is not None and (
        _stat_is_reparse(info) or not stat.S_ISREG(info.st_mode) or _stat_link_count(info) > 1
    ):
        raise SafePathError(f"目标不是可安全打开的普通文件（或为链接 / 硬链接）：{candidate}")
    if os.name == "nt":
        fd = _windows_open_no_follow(candidate, flags)
    else:
        safe_flags = int(flags) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(candidate), safe_flags, mode)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or _stat_link_count(opened) > 1:
            raise SafePathError(f"打开结果不是普通单链接文件：{candidate}")
    except Exception:
        os.close(fd)
        raise
    return fd


def read_bounded_no_follow(path: object, max_bytes: int) -> bytes:
    """单句柄有界读取普通文件；拒绝链接、重解析点与超限文件。"""
    if max_bytes < 0:
        raise ValueError("max_bytes 不能为负数")
    candidate = absolute_local_path(path)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = open_no_follow(candidate, flags)
    try:
        info = os.fstat(fd)
        if info.st_size > max_bytes:
            raise OSError(
                f"文件过大（超过 {max_bytes // 1024} KB 上限，上限 {max_bytes} B）：{candidate}"
            )
        chunks: List[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise OSError(f"文件超过读取上限（{max_bytes} B）：{candidate}")
        return data
    finally:
        os.close(fd)


def _to_bytes(data: _FileData) -> bytes:
    if isinstance(data, str):
        return data.encode("utf-8")
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    raise TypeError("写入内容必须是 bytes 或 str")


def write_new_atomic_no_follow(
    path: object,
    data: _FileData,
    *,
    mode: int = 0o600,
    harden: Optional[Callable[[Path, Path], None]] = None,
) -> Path:
    """独占临时文件 + fsync + 不跟随目标链接的原子替换。"""
    target = absolute_local_path(path)
    _check_parent_chain_no_reparse(target)
    parent = target.parent
    if not is_plain_dir_no_reparse(parent):
        raise SafePathError(f"目标父目录不存在或是链接 / 重解析点：{parent}")
    try:
        existing = os.lstat(target)
    except FileNotFoundError:
        existing = None
    if existing is not None and (
        _stat_is_reparse(existing)
        or not stat.S_ISREG(existing.st_mode)
        or _stat_link_count(existing) > 1
    ):
        raise SafePathError(f"拒绝覆盖链接 / 重解析点、硬链接或非普通文件：{target}")
    payload = _to_bytes(data)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
    temp_path = Path(temp_name)
    backup_path: Optional[Path] = None
    replaced = False
    try:
        with contextlib.suppress(OSError):
            os.chmod(temp_path, mode)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if harden is not None:
            harden(temp_path, target)
        # 替换前再次确认目标没有在临时文件写入期间被替换为链接
        _check_parent_chain_no_reparse(target)
        try:
            again = os.lstat(target)
        except FileNotFoundError:
            again = None
        if again is not None and (
            _stat_is_reparse(again)
            or not stat.S_ISREG(again.st_mode)
            or _stat_link_count(again) > 1
        ):
            raise SafePathError(f"替换前目标变成链接 / 重解析点、硬链接或非普通文件：{target}")
        if again is not None:
            backup_path = parent / f".{target.name}.{secrets.token_hex(6)}.bak"
            try:
                os.link(str(target), str(backup_path))
            except OSError:
                backup_path = None
        os.replace(str(temp_path), str(target))
        replaced = True
        try:
            _check_parent_chain_no_reparse(target)
            post = os.lstat(target)
            if (
                _stat_is_reparse(post)
                or not stat.S_ISREG(post.st_mode)
                or _stat_link_count(post) > 1
            ):
                raise SafePathError(f"替换后目标不是普通单链接文件：{target}")
        except BaseException:
            # 后置校验失败：有备份则回滚旧文件，无备份则清理新写入目标，避免留下异常状态。
            if backup_path is not None:
                with contextlib.suppress(OSError):
                    os.replace(str(backup_path), str(target))
                    backup_path = None
            else:
                with contextlib.suppress(OSError):
                    os.unlink(str(target))
            raise
        if backup_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(str(backup_path))
        return target
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if not replaced:
            with contextlib.suppress(OSError):
                temp_path.unlink()
        if backup_path is not None:
            with contextlib.suppress(OSError):
                backup_path.unlink()
        raise


def owner_only_sddl() -> str:
    """返回仅当前用户完全控制的受保护 DACL（SDDL）；非 Windows 返回空串。"""
    if os.name != "nt":
        return ""
    try:
        sid = current_user_sid()
    except OSError:
        return ""
    if not sid:
        return ""
    return f"D:P(A;;FA;;;{sid})"


def write_private_temp(
    directory: str | os.PathLike[str],
    prefix: str,
    suffix: str,
    data: bytes | bytearray | memoryview | str,
) -> Path:
    """在仅当前用户可访问的目录中独占创建随机临时文件并写入内容。"""
    dir_path = Path(directory)
    ensure_plain_dir(dir_path.parent, mode=0o700)
    target_dir = ensure_private_dir(dir_path, sddl=owner_only_sddl())
    payload = _to_bytes(data)
    name = f"{prefix}{secrets.token_hex(12)}{suffix}"
    path = target_dir / name
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = open_no_follow(path, flags, 0o600)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(f"写入临时文件失败：{path}")
            view = view[written:]
        with contextlib.suppress(OSError):
            os.fsync(fd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        with contextlib.suppress(OSError):
            path.unlink()
        raise
    else:
        with contextlib.suppress(OSError):
            os.close(fd)
    return path


def ensure_private_dir(path: object, sddl: str = "") -> Path:
    """创建或收紧仅当前用户可访问的目录；Windows 可选应用 SDDL DACL。"""
    target = absolute_local_path(path)
    _check_parent_chain_no_reparse(target)
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = os.lstat(target)
    if _stat_is_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise SafePathError(f"私有目录路径不是普通目录：{target}")
    if os.name != "nt":
        os.chmod(target, 0o700)
    elif sddl:
        _set_windows_dacl_sddl(target, sddl)
    return target


def ensure_plain_dir(path: object, *, mode: int = 0o755) -> Path:
    """逐级校验并创建普通目录；任何已存在组件是链接 / 重解析点即拒绝。"""
    target = absolute_local_path(path)
    missing: List[Path] = []
    current = target
    while True:
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            missing.append(current)
            parent = current.parent
            if parent == current:
                raise SafePathError(f"无法定位本地盘根目录：{target}") from None
            current = parent
            continue
        if _stat_is_reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise SafePathError(f"路径组件不是普通目录或包含重解析点：{current}")
        # 已存在组件的父链同样必须无重解析点
        ancestor = current.parent
        while True:
            ancestor_info = os.lstat(ancestor)
            if _stat_is_reparse(ancestor_info):
                raise SafePathError(f"父路径包含符号链接 / 重解析点：{ancestor}")
            parent = ancestor.parent
            if parent == ancestor:
                break
            ancestor = parent
        break
    for directory in reversed(missing):
        os.mkdir(directory, mode)
        info = os.lstat(directory)
        if _stat_is_reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise SafePathError(f"创建后的目录不是普通目录：{directory}")
    return target


def _set_windows_dacl_sddl(path: Path, sddl: str) -> None:
    """用 SDDL 设置受保护 DACL（Windows）；失败抛 OSError。"""
    if os.name != "nt":
        raise OSError("SDDL DACL 仅支持 Windows")
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(sd), None
    ):
        raise OSError(f"解析 SDDL 失败（Windows 错误 {ctypes.get_last_error()}）")
    try:
        present = wintypes.BOOL()
        dacl = ctypes.c_void_p()
        defaulted = wintypes.BOOL()
        if not advapi32.GetSecurityDescriptorDacl(
            sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
        ):
            raise OSError(f"读取 SDDL DACL 失败（Windows 错误 {ctypes.get_last_error()}）")
        if not present.value or not dacl.value:
            raise OSError("SDDL 没有包含 DACL")
        error = advapi32.SetNamedSecurityInfoW(
            str(path),
            1,  # SE_FILE_OBJECT
            0x00000004 | 0x1000,  # DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
            None,
            None,
            dacl,
            None,
        )
        if error != 0:
            raise OSError(f"设置目录 DACL 失败（Windows 错误 {error}）：{path}")
    finally:
        kernel32.LocalFree(sd)


def known_folder_path(name: str) -> Path:
    """用 SHGetKnownFolderPath 取 Known Folder；失败抛 OSError，不回退环境变量。"""
    guid_text = _KNOWN_FOLDER_GUIDS.get(str(name))
    if not guid_text:
        raise OSError(f"未知 Known Folder：{name}")
    if os.name != "nt":
        raise OSError("Known Folder 仅支持 Windows")
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _parse_guid(text: str) -> _GUID:
        parts = text.split("-")
        if len(parts) != 5:
            raise OSError(f"GUID 格式错误：{text}")
        data4 = bytes.fromhex(parts[3] + parts[4])
        return _GUID(
            int(parts[0], 16),
            int(parts[1], 16),
            int(parts[2], 16),
            (ctypes.c_ubyte * 8).from_buffer_copy(data4),
        )

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32.SHGetKnownFolderPath.argtypes = [
        ctypes.POINTER(_GUID),
        wintypes.DWORD,
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

    guid = _parse_guid(guid_text)
    out_ptr = ctypes.c_void_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out_ptr))
    if hr != 0 or not out_ptr.value:
        raise OSError(f"SHGetKnownFolderPath 失败（HRESULT {hr & 0xFFFFFFFF:#x}）：{name}")
    try:
        value = ctypes.wstring_at(out_ptr.value)
    finally:
        ole32.CoTaskMemFree(out_ptr)
    if not value:
        raise OSError(f"Known Folder 返回空路径：{name}")
    return Path(value)


def current_user_sid() -> str:
    """返回当前进程用户的字符串 SID；失败抛 OSError。"""
    if os.name != "nt":
        raise OSError("当前用户 SID 仅支持 Windows")
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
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
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        0x0008,
        ctypes.byref(token),  # TOKEN_QUERY
    ):
        raise OSError(f"打开当前进程令牌失败（Windows 错误 {ctypes.get_last_error()}）")
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))  # TokenUser
        if needed.value <= 0:
            raise OSError("无法获取当前用户令牌信息长度")
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, needed.value, ctypes.byref(needed)):
            raise OSError(f"读取当前用户令牌失败（Windows 错误 {ctypes.get_last_error()}）")
        # TOKEN_USER 第一个字段就是 SID_AND_ATTRIBUTES.Sid 指针
        sid_ptr = ctypes.c_void_p.from_buffer(buffer).value
        if not sid_ptr:
            raise OSError("当前用户令牌缺少 SID")
        text_ptr = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid_ptr), ctypes.byref(text_ptr)):
            raise OSError(f"转换当前用户 SID 失败（Windows 错误 {ctypes.get_last_error()}）")
        try:
            return str(text_ptr.value or "")
        finally:
            kernel32.LocalFree(ctypes.cast(text_ptr, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def query_windows_dacl(path: object) -> Tuple[str, bool, List[Tuple[int, int, str, int]]]:
    """返回 (属主 SID, DACL 是否受保护, [(ACE 类型, 标志, SID, 掩码), ...])。"""
    if os.name != "nt":
        raise OSError("Windows DACL 查询仅支持 Windows")
    from ctypes import wintypes

    candidate = absolute_local_path(path)
    info = os.lstat(candidate)
    if _stat_is_reparse(info):
        raise SafePathError(f"拒绝查询链接 / 重解析点的 DACL：{candidate}")

    class _ACL(ctypes.Structure):
        _fields_ = [
            ("AclRevision", ctypes.c_ubyte),
            ("Sbz1", ctypes.c_ubyte),
            ("AclSize", wintypes.WORD),
            ("AceCount", wintypes.WORD),
            ("Sbz2", wintypes.WORD),
        ]

    class _ACE_HEADER(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        ]

    class _ACCESS_ACE(ctypes.Structure):
        _fields_ = [
            ("Header", _ACE_HEADER),
            ("Mask", wintypes.DWORD),
            ("SidStart", wintypes.DWORD),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
    advapi32.GetAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    owner_ptr = ctypes.c_void_p()
    dacl_ptr = ctypes.c_void_p()
    sd_ptr = ctypes.c_void_p()
    error = advapi32.GetNamedSecurityInfoW(
        str(candidate),
        1,  # SE_FILE_OBJECT
        0x00000001 | 0x00000004,  # OWNER | DACL
        ctypes.byref(owner_ptr),
        None,
        ctypes.byref(dacl_ptr),
        None,
        ctypes.byref(sd_ptr),
    )
    if error != 0:
        raise OSError(f"读取安全描述符失败（Windows 错误 {error}）：{candidate}")

    def _sid_text(sid_ptr: ctypes.c_void_p) -> str:
        buf = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(buf)):
            raise OSError(f"解析 SID 失败（Windows 错误 {ctypes.get_last_error()}）")
        try:
            return str(buf.value or "")
        finally:
            kernel32.LocalFree(ctypes.cast(buf, ctypes.c_void_p))

    try:
        owner_sid = _sid_text(ctypes.c_void_p(owner_ptr.value or 0))
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        protected = False
        if advapi32.GetSecurityDescriptorControl(
            sd_ptr, ctypes.byref(control), ctypes.byref(revision)
        ):
            protected = bool(control.value & 0x1000)  # SE_DACL_PROTECTED
        entries: List[Tuple[int, int, str, int]] = []
        if dacl_ptr.value:
            acl = ctypes.cast(dacl_ptr, ctypes.POINTER(_ACL)).contents
            for index in range(acl.AceCount):
                ace_ptr = ctypes.c_void_p()
                if not advapi32.GetAce(dacl_ptr, index, ctypes.byref(ace_ptr)):
                    raise OSError(f"读取 ACL 条目失败（Windows 错误 {ctypes.get_last_error()}）")
                ace = ctypes.cast(ace_ptr, ctypes.POINTER(_ACE_HEADER)).contents
                ace_type = int(ace.AceType)
                if ace_type in (0, 1):
                    access = ctypes.cast(ace_ptr, ctypes.POINTER(_ACCESS_ACE)).contents
                    sid_ptr = ctypes.c_void_p(ctypes.addressof(ace) + 8)
                    entries.append(
                        (ace_type, int(ace.AceFlags), _sid_text(sid_ptr), int(access.Mask))
                    )
                else:
                    entries.append((ace_type, int(ace.AceFlags), "", 0))
        return owner_sid, protected, entries
    finally:
        kernel32.LocalFree(sd_ptr)
