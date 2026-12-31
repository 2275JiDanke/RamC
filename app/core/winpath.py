"""Windows 系统可执行文件与本地路径防护（AP70 / 审计 M-4、M-5）。

这里只做纯校验，不启动进程、不读文件内容：
- `trusted_powershell_path()`：只接受 `GetSystemDirectoryW()` 返回的系统目录下的
  Windows PowerShell，校验整条路径无重解析点且为普通文件，绝不回退 PATH；
- `normalize_local_exe_path()`：只接受本地磁盘绝对路径（如 `C:\\Tools\\a.exe`），
  拒绝 UNC、`\\\\?\\` / `\\\\.\\` 设备命名空间、相对路径与 ADS 冒号。
"""

from __future__ import annotations

import ctypes
import os
import re
import stat
from pathlib import Path
from typing import Optional

_DRIVE_ROOT_RE = re.compile(r"^[A-Za-z]:\\")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:$")


def system_directory() -> Optional[Path]:
    """用 GetSystemDirectoryW 取固定系统目录；失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        getter = kernel32.GetSystemDirectoryW
        getter.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        getter.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(260)
        length = int(getter(buffer, len(buffer)))
        if length <= 0 or length >= len(buffer):
            return None
        return Path(buffer.value)
    except Exception:  # noqa: BLE001 - 取不到系统目录按不可用处理
        return None


def is_plain_regular_file(path: Path) -> bool:
    """确认路径是普通文件且整条路径没有符号链接 / 重解析点。"""
    try:
        candidate = Path(path)
        if not candidate.is_file():
            return False
        lexical = os.path.normcase(os.path.abspath(str(candidate)))
        resolved = os.path.normcase(os.path.realpath(str(candidate)))
        if lexical != resolved:
            return False
        current = candidate
        while True:
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode):
                return False
            if getattr(info, "st_file_attributes", 0) & 0x400:  # ReparsePoint
                return False
            parent = current.parent
            if parent == current:
                break
            current = parent
        return stat.S_ISREG(candidate.lstat().st_mode)
    except (OSError, ValueError):
        return False


def trusted_powershell_path() -> Path:
    """返回受信任的 Windows PowerShell 绝对路径；失败抛 OSError，不回退 PATH。"""
    if os.name != "nt":
        raise OSError("当前平台不是 Windows，无法定位系统 PowerShell")
    system_dir = system_directory()
    if system_dir is None:
        raise OSError("无法通过 GetSystemDirectoryW 获取 Windows 系统目录")
    candidate = system_dir / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not is_plain_regular_file(candidate):
        raise OSError(f"系统 PowerShell 不存在或不是受信任的普通文件：{candidate}")
    return candidate


def trusted_system_tool(name: str) -> Path:
    """返回 System32 下的受信系统工具绝对路径；失败抛 OSError，绝不回退 PATH。

    只接受文件名（不接受目录 / 盘符 / 分隔符），防止调用方把用户输入变成任意路径。
    """
    if os.name != "nt":
        raise OSError("当前平台不是 Windows，无法定位受信系统工具")
    clean = str(name or "").strip().lower()
    if not clean or any(ch in clean for ch in ("/", "\\", ":", "\x00", " ", "\r", "\n")):
        raise OSError(f"非法系统工具名：{name!r}")
    if not clean.endswith(".exe"):
        clean += ".exe"
    if not re.fullmatch(r"[a-z0-9_.-]+\.exe", clean) or clean in (".exe", "..exe"):
        raise OSError(f"非法系统工具名：{name!r}")
    system_dir = system_directory()
    if system_dir is None:
        raise OSError("无法通过 GetSystemDirectoryW 获取 Windows 系统目录")
    candidate = system_dir / clean
    if not is_plain_regular_file(candidate):
        raise OSError(f"系统工具不存在或不是受信任的普通文件：{candidate}")
    return candidate


def normalize_local_file_path(value: object, *, suffix: str = "") -> str:
    """规范化本地磁盘绝对文件路径；UNC / 设备命名空间 / 相对路径 / ADS 返回空串。"""
    if not isinstance(value, str):
        return ""
    raw = value.strip().strip('"').strip()
    if not raw:
        return ""
    if any(ch in raw for ch in ("\x00", "\r", "\n")):
        return ""
    # 拒绝 UNC（两种分隔符）、设备命名空间、根相对与相对路径
    if raw.startswith(("\\\\", "//", "\\", "/")):
        return ""
    drive, rest = (raw[:2], raw[2:]) if len(raw) >= 2 and raw[1] == ":" else ("", raw)
    if not _DRIVE_PREFIX_RE.match(drive):
        return ""
    if not rest.startswith("\\"):
        return ""
    # 不允许 ADS / 额外冒号（例如 C:\a.exe:stream）
    if ":" in rest:
        return ""
    normalized = os.path.normpath(raw) if os.name == "nt" else _normpath_windows(raw)
    if not _DRIVE_ROOT_RE.match(normalized):
        return ""
    if suffix and not normalized.lower().endswith(suffix.lower()):
        return ""
    return normalized


def normalize_local_exe_path(value: object) -> str:
    """规范化本地磁盘 exe 绝对路径；UNC / 设备命名空间 / 相对路径返回空串。"""
    return normalize_local_file_path(value, suffix=".exe")


def _normpath_windows(raw: str) -> str:
    """在非 Windows 环境也按 Windows 规则归一化（便于单元测试）。"""
    import ntpath

    return ntpath.normpath(raw)
