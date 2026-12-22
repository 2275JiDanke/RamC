"""setup_app.py - RamC 的图形安装程序（替代 Inno Setup 的自建方案）。

为什么自己做：Inno Setup 的安装包下载在本机被网络拦住（GitHub 直连失败），
而「双击一个 exe 就能装好」这个体验不该因此缺失。这里用 tkinter + PyInstaller
打一个单文件安装器，载荷是已经验证过的单文件 RamC.exe。

安装行为（按用户安装，不需要管理员）：
  - 复制 exe 到 %LOCALAPPDATA%\\Programs\\RamC
  - 开始菜单快捷方式（可选桌面快捷方式）
  - 写入 HKCU 卸载项，出现在「应用和功能」里
  - 生成 Uninstall.cmd / uninstall.ps1，卸载时删快捷方式、注册表与目录

静默模式（给构建流程自测用）：
  RamC-Setup.exe --silent --dir D:\\tmp\\x --no-shortcuts --no-registry
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import List, Optional, Tuple

try:  # 构建时由 tools/build_setup.py 写入，源码运行时退回占位值
    from _build_version import VERSION
except Exception:  # noqa: BLE001
    VERSION = "0.0.0"

APP_NAME = "RamC"
EXE_NAME = "RamC.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC"
LEGACY_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC"
CREATE_NO_WINDOW = 0x08000000
# 受保护目录只通过 Windows Known Folder API（解析当前进程用户令牌）获取，
# 不读取可被低权限进程篡改的环境变量。这里用 FOLDERID GUID 而非旧 CSIDL，
# 并显式传入进程令牌，确保假的 USERPROFILE / APPDATA 环境变量无法影响结果。
FOLDERID_MAP = {
    0x02: "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}",  # Programs
    0x10: "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",  # Desktop
    0x17: "{0139D44E-6AFE-49F2-8690-3DAFCAE6FFB8}",  # CommonPrograms
    0x19: "{C4AA340D-F20F-4863-AFEF-F87EF2E6BA25}",  # CommonDesktopDirectory
    0x1A: "{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}",  # RoamingAppData
    0x1C: "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}",  # LocalAppData
    0x23: "{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}",  # ProgramData
    0x24: "{F38BF404-1D43-42F2-9305-67DE0B28FC23}",  # Windows
    0x25: "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}",  # System
    0x26: "{905E63B6-C1BF-494E-B29C-65B732D3D21A}",  # ProgramFiles
    0x28: "{5E6C858F-0E22-4760-9AFE-EA3317B67173}",  # Profile
    0x2A: "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}",  # ProgramFilesX86
}
CSIDL_PROGRAMS = 0x02
CSIDL_DESKTOPDIRECTORY = 0x10
CSIDL_COMMON_PROGRAMS = 0x17
CSIDL_COMMON_DESKTOPDIRECTORY = 0x19
CSIDL_APPDATA = 0x1A
CSIDL_LOCAL_APPDATA = 0x1C
CSIDL_COMMON_APPDATA = 0x23
CSIDL_WINDOWS = 0x24
CSIDL_SYSTEM = 0x25
CSIDL_PROGRAM_FILES = 0x26
CSIDL_PROFILE = 0x28
CSIDL_PROGRAM_FILESX86 = 0x2A
_REPARSE_ATTRIBUTE = 0x400


class _Guid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_from_text(text: str) -> _Guid:
    import uuid

    raw = uuid.UUID(text).bytes_le
    guid = _Guid()
    ctypes.memmove(ctypes.addressof(guid), raw, 16)
    return guid
# 覆盖安装时杀毒软件可能刚扫描过旧 exe，短暂占用会表现为 PermissionError。
# 先退避重试，仍失败才判定为用户没退出程序。
_REPLACE_RETRIES = 10
_REPLACE_DELAY_SECONDS = 0.5


def _say(message: str, error: bool = False) -> None:
    """windowed exe 里 sys.stdout 可能是 None，静默模式也不能因此崩掉。"""
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        print(message, file=stream)


def _known_folder_path(csidl: int) -> Optional[Path]:
    """通过 SHGetKnownFolderPath（携当前进程用户令牌）取真实系统目录；失败返回 None。

    绝不回退环境变量；令牌解析可避免假的 USERPROFILE / APPDATA 改变安全目录。
    """
    if os.name != "nt":
        return None
    guid_text = FOLDERID_MAP.get(csidl)
    if not guid_text:
        return None
    token = None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)

        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        getter = shell32.SHGetKnownFolderPath
        getter.argtypes = [
            ctypes.POINTER(_Guid),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        getter.restype = ctypes.c_long
        free_mem = ole32.CoTaskMemFree
        free_mem.argtypes = [ctypes.c_void_p]
        free_mem.restype = None
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
        ):
            return None
        guid = _guid_from_text(guid_text)
        out = ctypes.c_wchar_p()
        result = getter(ctypes.byref(guid), 0, token, ctypes.byref(out))
        try:
            if result == 0 and out.value:
                return Path(out.value)
        finally:
            if out:
                free_mem(ctypes.cast(out, ctypes.c_void_p))
    except Exception:  # noqa: BLE001 - API 不可用时按失败处理，不回退环境变量
        return None
    finally:
        if token is not None and getattr(token, "value", None):
            with contextlib.suppress(Exception):
                close_handle(token)
    return None


def _required_known_folder(csidl: int, label: str) -> Path:
    """安全 guard 专用：解析失败时拒绝继续，不让环境变量兜底。"""
    path = _known_folder_path(csidl)
    if path is not None:
        return path
    if os.name == "nt":
        raise ValueError(f"无法通过系统 API 解析受保护目录（{label}），已拒绝安装")
    return Path(os.path.abspath(os.sep)) / f"__guard_{label}__"


def default_dir() -> Path:
    base = _known_folder_path(CSIDL_LOCAL_APPDATA)
    if base is None:
        base = Path.home() / "AppData" / "Local"
    return base / "Programs" / "RamC"


def machine_default_dir() -> Path:
    """机器级安装默认目录：系统 Program Files 下的 RamC。"""
    base = _known_folder_path(CSIDL_PROGRAM_FILES)
    if base is None:
        base = Path(r"C:\Program Files")
    return base / "RamC"


def common_start_menu_programs_dir() -> Path:
    folder = _known_folder_path(CSIDL_COMMON_PROGRAMS)
    if folder is None:
        root = _known_folder_path(CSIDL_COMMON_APPDATA) or Path(r"C:\ProgramData")
        folder = root / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return folder


def common_desktop_dir() -> Path:
    folder = _known_folder_path(CSIDL_COMMON_DESKTOPDIRECTORY)
    if folder is None:
        return Path(r"C:\Users\Public\Desktop")
    return folder


def _is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.WinDLL("shell32", use_last_error=True).IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - 权限探测失败按非管理员处理
        return False


def start_menu_programs_dir() -> Path:
    folder = _known_folder_path(CSIDL_PROGRAMS)
    if folder is None:
        folder = (
            Path.home()
            / "AppData"
            / "Roaming"
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
        )
    return folder


def _to_long_path(absolute: str) -> str:
    """把路径中已存在部分的 8.3 短名展开为长名；API 不可用或失败时原样返回。

    不能直接用 realpath(absolute) 和 absolute 比较判断重解析点：Windows 的
    8.3 短路径（例如 CI 的 C:\\Users\\RUNNER~1\\...）会被 realpath 展开成长路径，
    造成字符串不相等而误判为符号链接 / 重解析点。
    """
    if os.name != "nt":
        return absolute
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        getter = kernel32.GetLongPathNameW
        getter.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        getter.restype = ctypes.c_uint32
        tail: list[str] = []
        prefix = absolute
        while prefix and not os.path.exists(prefix):
            parent = os.path.dirname(prefix)
            if not parent or parent == prefix:
                return absolute
            tail.insert(0, os.path.basename(prefix))
            prefix = parent
        buf = ctypes.create_unicode_buffer(32768)
        length = getter(prefix, buf, len(buf))
        if length == 0 or length >= len(buf):
            return absolute
        long_prefix = buf.value
        return os.path.join(long_prefix, *tail) if tail else long_prefix
    except Exception:  # noqa: BLE001 - 展开失败时退回原路径
        return absolute


def _has_reparse_component(path: Path) -> bool:
    """路径本身或任一上级目录是符号链接 / 目录联接 / 重解析点时返回 True。"""
    try:
        absolute = _to_long_path(os.path.abspath(str(path)))
        if os.path.normcase(os.path.realpath(absolute)) != os.path.normcase(absolute):
            return True
        current = Path(absolute)
        while True:
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                pass
            except OSError:
                return True
            else:
                attrs = getattr(info, "st_file_attributes", 0)
                if stat.S_ISLNK(info.st_mode) or (attrs & _REPARSE_ATTRIBUTE):
                    return True
            parent = current.parent
            if parent == current:
                break
            current = parent
        return False
    except (OSError, ValueError):
        return True


def _is_local_drive_path(path: Path) -> bool:
    text = os.path.abspath(str(path))
    if text.startswith("\\\\") or text.startswith("//"):
        return False
    if os.name == "nt":
        drive, _tail = os.path.splitdrive(text)
        return len(drive) == 2 and drive[0].isalpha() and drive[1] == ":"
    return True


def _trusted_powershell_path() -> Path:
    """定位系统目录下的 Windows PowerShell，校验普通文件与无重解析点，不回退 PATH。"""
    if os.name != "nt":
        raise OSError("当前平台不是 Windows，无法定位系统 PowerShell")
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        getter = kernel32.GetSystemDirectoryW
        getter.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        getter.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(260)
        length = int(getter(buffer, len(buffer)))
        if length <= 0 or length >= len(buffer):
            raise OSError("GetSystemDirectoryW 返回无效长度")
        candidate = Path(buffer.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    except OSError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OSError(f"无法获取 Windows 系统目录：{exc}") from exc
    try:
        if not candidate.is_file():
            raise OSError(f"系统 PowerShell 不存在：{candidate}")
        if _has_reparse_component(candidate):
            raise OSError(f"系统 PowerShell 路径包含重解析点：{candidate}")
        info = os.lstat(candidate)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"系统 PowerShell 不是普通文件：{candidate}")
    except OSError as exc:
        if "系统 PowerShell" in str(exc):
            raise
        raise OSError(f"校验系统 PowerShell 失败：{exc}") from exc
    return candidate


def _is_same_or_under(path: Path, guard: Path) -> bool:
    try:
        target = os.path.normcase(os.path.abspath(str(path)))
        base = os.path.normcase(os.path.abspath(str(guard)))
        return target == base or target.startswith(base.rstrip("\\/") + os.sep)
    except (OSError, ValueError):
        return True


def normalize_install_dir(target_dir: Path | str) -> Path:
    """把 --dir / GUI 输入解析为绝对路径；不跟随符号链接，留给校验层拒绝重解析点。"""
    text = str(target_dir or "").strip()
    if not text:
        return Path("")
    return Path(os.path.abspath(os.path.expanduser(text)))


def _validate_target_location(target_dir: Path | str, *, machine: bool = False) -> Path:
    """校验安装目录位置：本地固定盘绝对路径、末级为 RamC、无重解析点、
    不落在系统 / 受保护目录。"""
    text = str(target_dir or "").strip()
    if not text or "\x00" in text:
        raise ValueError("安装目录为空或包含非法字符")
    candidate = Path(os.path.abspath(os.path.expanduser(text)))
    if not _is_local_drive_path(candidate):
        raise ValueError(f"安装目录必须是本地磁盘绝对路径（不支持网络路径或设备路径）：{candidate}")
    if candidate.parent == candidate or not candidate.name:
        raise ValueError(f"拒绝把磁盘根目录当作安装目录：{candidate}")
    if candidate.name.casefold() != APP_NAME.casefold():
        raise ValueError(f"安装目录最后一级必须是「{APP_NAME}」：{candidate}")
    if _has_reparse_component(candidate):
        raise ValueError(f"安装目录或其上级目录是符号链接 / 重解析点，已拒绝：{candidate}")

    # 系统 / 受保护目录只信任 Known Folder API 的解析结果；环境变量只可能影响
    # 非安全展示，不再参与安全判断（审计 L-3）。
    home = _required_known_folder(CSIDL_PROFILE, "UserProfile")
    local_app_data = _required_known_folder(CSIDL_LOCAL_APPDATA, "LocalAppData")
    roaming_app_data = _required_known_folder(CSIDL_APPDATA, "AppData")
    desktop = _required_known_folder(CSIDL_DESKTOPDIRECTORY, "Desktop")
    system_guards = [
        _required_known_folder(CSIDL_WINDOWS, "Windows"),
        _required_known_folder(CSIDL_SYSTEM, "System"),
        _required_known_folder(CSIDL_COMMON_APPDATA, "CommonApplicationData"),
    ]
    program_files_guards = [
        _required_known_folder(CSIDL_PROGRAM_FILES, "ProgramFiles"),
        _required_known_folder(CSIDL_PROGRAM_FILESX86, "ProgramFilesX86"),
    ]
    # 系统目录整棵子树都不允许安装；仅显式机器级安装允许落到 Program Files
    # 子树（仍要求末级为 RamC 且无重解析点）。用户目录只拒绝目录本身
    # （默认安装位置就在 LOCALAPPDATA\Programs\RamC，不能整棵子树拒掉）。
    user_guards = [home, local_app_data, roaming_app_data, desktop]
    for guard in system_guards:
        if _is_same_or_under(candidate, guard):
            raise ValueError(f"拒绝安装到系统目录：{candidate}")
    if not machine:
        for guard in program_files_guards:
            if _is_same_or_under(candidate, guard):
                raise ValueError(f"拒绝安装到系统目录：{candidate}")
    else:
        matched_root: Optional[Path] = None
        for guard in program_files_guards:
            if _is_same_or_under(candidate, guard):
                matched_root = Path(os.path.abspath(str(guard)))
                break
        if matched_root is None:
            raise ValueError(
                f"机器级安装仅允许安装到 Program Files 子树，已拒绝：{candidate}"
            )
        if not matched_root.is_dir():
            raise ValueError(f"Program Files 目录不存在或不可用：{matched_root}")
        _validate_machine_install_security(candidate, matched_root)
    for guard in user_guards:
        if os.path.normcase(str(candidate)) == os.path.normcase(os.path.abspath(str(guard))):
            raise ValueError(f"拒绝把受保护目录当作安装目录：{candidate}")
    if candidate.exists() and not candidate.is_dir():
        raise ValueError(f"安装目标已存在但不是目录：{candidate}")
    return candidate


def validate_install_target(target_dir: Path | str, *, machine: bool = False) -> Path:
    """完整校验安装目录：位置安全，且已存在的非空目录必须带完整安装标记。"""
    candidate = _validate_target_location(target_dir, machine=machine)
    if candidate.exists():
        try:
            has_entries = any(candidate.iterdir())
        except OSError as exc:
            raise ValueError(f"无法读取安装目录：{exc}") from exc
        if has_entries and not (
            (candidate / EXE_NAME).is_file() and (candidate / "uninstall.ps1").is_file()
        ):
            raise ValueError(
                f"目标目录已存在且不是 RamC 安装目录（需同时包含 {EXE_NAME} 与 uninstall.ps1），已拒绝：{candidate}"
            )
    return candidate


def installed_version(*, machine: bool = False) -> Optional[str]:
    """读当前用户 / 机器级卸载项里的 DisplayVersion；没有记录返回 None。

    只看注册表会漏掉「exe 还在、注册表被清理」的半安装状态，
    所以调用方再配合 exe 是否存在判断。
    """
    if os.name != "nt":
        return None
    import winreg

    root = winreg.HKEY_LOCAL_MACHINE if machine else winreg.HKEY_CURRENT_USER
    with contextlib.suppress(OSError), winreg.OpenKey(root, UNINSTALL_KEY) as key:
        value, _kind = winreg.QueryValueEx(key, "DisplayVersion")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def compare_versions(existing: str, incoming: str) -> str:
    """返回 upgrade / downgrade / same / unknown，用于安装器文案。"""
    def parts(text: str) -> Tuple[int, ...]:
        out: List[int] = []
        for chunk in text.split("."):
            digits = "".join(ch for ch in chunk if ch.isdigit())
            out.append(int(digits) if digits else 0)
        return tuple(out)

    if not existing or not any(ch.isdigit() for ch in existing):
        return "unknown"
    old, new = parts(existing), parts(incoming)
    width = max(len(old), len(new))
    old += (0,) * (width - len(old))
    new += (0,) * (width - len(new))
    if old == new:
        return "same"
    return "upgrade" if old < new else "downgrade"


def payload_path() -> Path:
    """PyInstaller 解包目录里带着载荷；源码直跑时用仓库里的 dist。"""
    bundled = Path(getattr(sys, "_MEIPASS", "")) / EXE_NAME
    if bundled.is_file():
        return bundled
    return Path(__file__).resolve().parents[1] / "dist" / EXE_NAME


def _ps_quote(value: object) -> str:
    """把任意字符串安全嵌进 PowerShell 单引号字符串（单引号翻倍）。"""
    return "'" + str(value).replace("'", "''") + "'"


def desktop_dir() -> Path:
    """取 Windows 真实桌面路径（兼容 OneDrive 桌面重定向），优先 Known Folder。"""
    folder = _known_folder_path(CSIDL_DESKTOPDIRECTORY)
    if folder is not None:
        return folder
    return Path.home() / "Desktop"


def _powershell(script: str) -> None:
    try:
        powershell = str(_trusted_powershell_path())
    except OSError as exc:
        raise RuntimeError(f"无法定位系统 PowerShell：{exc}") from exc
    result = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        check=False,
        creationflags=CREATE_NO_WINDOW,
        capture_output=True,
    )
    if result.returncode != 0:
        raw = result.stderr or result.stdout or b""
        try:
            detail = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            detail = raw.decode("mbcs", errors="replace").strip()
        raise RuntimeError(
            f"PowerShell 操作失败（退出码 {result.returncode}）：{detail or '无错误输出'}"
        )


def make_shortcut(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    _powershell(
        "$ErrorActionPreference = 'Stop'; "
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({_ps_quote(link)}); "
        f"$s.TargetPath = {_ps_quote(target)}; "
        f"$s.WorkingDirectory = {_ps_quote(target.parent)}; "
        f"$s.IconLocation = {_ps_quote(str(target) + ',0')}; "
        "$s.Save()"
    )


def _safe_tree_ps_functions() -> str:
    """PowerShell 安全目录校验与删除函数：不跟随、不递归进入重解析点。"""
    return (
        "function Test-ReparseTree([string]$path) {\n"
        "    $probe = $path\n"
        "    while ($probe) {\n"
        "        $item = Get-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue\n"
        "        if ($item -and (([int]$item.Attributes -band [int][IO.FileAttributes]::ReparsePoint) -ne 0)) { return $true }\n"
        "        $parent = Split-Path -Parent $probe\n"
        "        if (-not $parent -or ($parent -eq $probe)) { break }\n"
        "        $probe = $parent\n"
        "    }\n"
        "    return $false\n"
        "}\n"
        "function Remove-SafeTree([string]$dir) {\n"
        "    if (-not (Test-Path -LiteralPath $dir)) { return }\n"
        "    $item = Get-Item -LiteralPath $dir -Force\n"
        "    if (([int]$item.Attributes -band [int][IO.FileAttributes]::ReparsePoint) -ne 0) {\n"
        "        if ($item.PSIsContainer) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) }\n"
        "        return\n"
        "    }\n"
        "    foreach ($child in @(Get-ChildItem -LiteralPath $dir -Force)) {\n"
        "        $childAttrs = [int]$child.Attributes\n"
        "        if (($childAttrs -band [int][IO.FileAttributes]::ReparsePoint) -ne 0) {\n"
        "            if ($child.PSIsContainer) { [IO.Directory]::Delete($child.FullName, $false) } else { [IO.File]::Delete($child.FullName) }\n"
        "        } elseif ($child.PSIsContainer) {\n"
        "            Remove-SafeTree $child.FullName\n"
        "        } else {\n"
        "            try { $child.Attributes = [IO.FileAttributes]::Normal } catch {}\n"
        "            [IO.File]::Delete($child.FullName)\n"
        "        }\n"
        "    }\n"
        "    $item = Get-Item -LiteralPath $dir -Force\n"
        "    try { $item.Attributes = [IO.FileAttributes]::Directory } catch {}\n"
        "    if ($item.PSIsContainer) { [IO.Directory]::Delete($dir, $false) } else { [IO.File]::Delete($dir) }\n"
        "}\n"
    )


def _remove_entry_no_follow(path: Path) -> None:
    """删除已存在的目录项本身（符号链接 / 硬链接只删链接，不写其指向目标）。"""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise RuntimeError(f"无法检查目标路径：{path}：{exc}") from exc
    attrs = getattr(info, "st_file_attributes", 0)
    is_link = stat.S_ISLNK(info.st_mode) or bool(attrs & _REPARSE_ATTRIBUTE)
    if stat.S_ISDIR(info.st_mode) and not is_link:
        raise RuntimeError(f"目标路径是目录，拒绝覆盖写入：{path}")
    try:
        os.unlink(path)
    except OSError as exc:
        raise RuntimeError(f"无法移除已存在的链接或文件：{path}：{exc}") from exc


def _atomic_write_text(path: Path, text: str, encoding: str) -> None:
    """先写同目录独占临时文件再原子替换，避免跟随预置符号链接 / 硬链接。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        _remove_entry_no_follow(path)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def _ensure_regular_staging(path: Path) -> None:
    """确认待替换的暂存文件仍是普通文件，且未被替换为符号链接 / 重解析点。"""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise RuntimeError(f"临时安装文件不存在或无法检查：{path}：{exc}") from exc
    attrs = getattr(info, "st_file_attributes", 0)
    if (
        stat.S_ISLNK(info.st_mode)
        or bool(attrs & _REPARSE_ATTRIBUTE)
        or not stat.S_ISREG(info.st_mode)
    ):
        raise RuntimeError(f"临时安装文件不是普通文件（疑似链接或重解析点），安装中止：{path}")


def _copy_payload_exclusive(source: Path, staging: Path) -> int:
    """以 O_CREAT|O_EXCL 独占创建暂存文件并复制载荷，拒绝跟随任何预置链接。"""
    _remove_entry_no_follow(staging)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        fd = os.open(str(staging), flags, 0o600)
    except FileExistsError as exc:
        raise RuntimeError(f"临时安装文件路径被抢占，安装中止：{staging}") from exc
    except OSError as exc:
        raise RuntimeError(f"无法创建临时安装文件：{staging}：{exc}") from exc
    try:
        with source.open("rb") as src:
            expected = os.fstat(src.fileno()).st_size
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
                copied = os.fstat(out.fileno()).st_size
        if copied != expected:
            raise RuntimeError("复制后的文件大小与载荷不一致，安装中止。")
        _ensure_regular_staging(staging)
        return copied
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(staging)
        raise


def write_uninstaller(target_dir: Path, *, machine: bool = False) -> None:
    target_dir = _validate_target_location(target_dir, machine=machine)
    try:
        powershell = str(_trusted_powershell_path())
    except OSError as exc:
        raise RuntimeError(f"无法生成卸载脚本：{exc}") from exc
    exe = target_dir / EXE_NAME
    ps1 = target_dir / "uninstall.ps1"
    _atomic_write_text(
        ps1,
        "# 由安装程序生成：删快捷方式、注册表与安装目录\n"
        "$ErrorActionPreference = 'Stop'\n"
        f"$dir = {_ps_quote(target_dir)}\n"
        f"$exe = {_ps_quote(exe)}\n"
        + _safe_tree_ps_functions()
        + "Set-Location $env:TEMP\n"
        "$full = [System.IO.Path]::GetFullPath($dir).TrimEnd('\\')\n"
        "$root = [System.IO.Path]::GetPathRoot($full).TrimEnd('\\')\n"
        "$leaf = Split-Path -Leaf $full\n"
        "$guards = @([Environment]::GetFolderPath('UserProfile'), "
        "[Environment]::GetFolderPath('LocalApplicationData'), "
        "[Environment]::GetFolderPath('ApplicationData'), "
        "[Environment]::GetFolderPath('Windows'), "
        "[Environment]::GetFolderPath('ProgramFiles'), "
        "[Environment]::GetFolderPath('ProgramFilesX86'), "
        "[Environment]::GetFolderPath('CommonApplicationData'), "
        "[Environment]::GetFolderPath('Desktop'))\n"
        "if (-not $full -or ($full -ieq $root) -or ($leaf -ine 'RamC')) { throw \"拒绝卸载：目标不是 RamC 安装目录：$full\" }\n"
        "if ($full -notmatch '^[A-Za-z]:\\\\') { throw \"拒绝卸载：目标不是本地磁盘绝对路径：$full\" }\n"
        "foreach ($g in $guards) {\n"
        "    if ($g -and ($full -ieq [System.IO.Path]::GetFullPath($g).TrimEnd('\\'))) { throw \"拒绝卸载受保护目录：$full\" }\n"
        "}\n"
        "if (Test-ReparseTree $full) { throw \"拒绝卸载：安装目录或其上级目录是符号链接 / 重解析点：$full\" }\n"
        "if ((Test-Path -LiteralPath $full) -and -not ((Test-Path -LiteralPath (Join-Path $full 'RamC.exe')) -and "
        "(Test-Path -LiteralPath (Join-Path $full 'uninstall.ps1')))) {\n"
        "    throw \"目标目录不是 RamC 安装目录（缺少 RamC.exe / uninstall.ps1）：$full\"\n"
        "}\n"
        "Get-Process -Name 'RamC' -ErrorAction SilentlyContinue |\n"
        "    Where-Object { $_.Path -and ($_.Path -ieq $exe) } |\n"
        "    ForEach-Object { $_.Kill() }\n"
        "Start-Sleep -Milliseconds 400\n"
        "$start = [Environment]::GetFolderPath('Programs')\n"
        "if ($start) { $p = Join-Path $start 'RamC.lnk'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }\n"
        "$start = [Environment]::GetFolderPath('CommonPrograms')\n"
        "if ($start) { $p = Join-Path $start 'RamC.lnk'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }\n"
        "$desktop = [Environment]::GetFolderPath('Desktop')\n"
        "if ($desktop) { $p = Join-Path $desktop 'RamC.lnk'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }\n"
        "$desktop = [Environment]::GetFolderPath('CommonDesktopDirectory')\n"
        "if ($desktop) { $p = Join-Path $desktop 'RamC.lnk'; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }\n"
        f"foreach ($key in @('HKCU:\\{UNINSTALL_KEY}', 'HKCU:\\{LEGACY_UNINSTALL_KEY}', 'HKLM:\\{UNINSTALL_KEY}', 'HKLM:\\{LEGACY_UNINSTALL_KEY}')) {{\n"
        "    if (Test-Path -LiteralPath $key) { Remove-Item -LiteralPath $key -Recurse -Force }\n"
        "}\n"
        "if (Test-Path -LiteralPath $full) { Remove-SafeTree $full }\n",
        "utf-8-sig",
    )
    cmd = target_dir / "Uninstall.cmd"
    _atomic_write_text(
        cmd,
        "@echo off\r\n"
        f'"{powershell}" -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"\r\n',
        "mbcs" if os.name == "nt" else "utf-8",
    )


def write_registry(target_dir: Path, *, machine: bool = False) -> None:
    import winreg

    exe = target_dir / EXE_NAME
    root = winreg.HKEY_LOCAL_MACHINE if machine else winreg.HKEY_CURRENT_USER
    with winreg.CreateKey(root, UNINSTALL_KEY) as key:
        values: dict[str, int | str] = {
            "DisplayName": APP_NAME,
            "DisplayVersion": VERSION,
            "Publisher": "RamC",
            "InstallLocation": str(target_dir),
            "DisplayIcon": str(exe),
            "UninstallString": f'"{target_dir / "Uninstall.cmd"}"',
            "NoModify": 1,
            "NoRepair": 1,
            "EstimatedSize": int(exe.stat().st_size / 1024) if exe.exists() else 0,
        }
        for name, value in values.items():
            if isinstance(value, int):
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
            else:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _replace_with_retry(staging: Path, target: Path) -> None:
    """原子替换目标文件；对短暂的文件占用做退避重试。"""
    last_error: PermissionError | None = None
    for attempt in range(_REPLACE_RETRIES):
        try:
            _ensure_regular_staging(staging)
            os.replace(staging, target)
            return
        except PermissionError as exc:
            last_error = exc
            if attempt + 1 < _REPLACE_RETRIES:
                time.sleep(_REPLACE_DELAY_SECONDS)
    with contextlib.suppress(OSError):
        os.unlink(staging)
    raise RuntimeError(
        "目标程序正在运行，无法覆盖安装。请先退出 RamC（含托盘图标），再试一次。"
    ) from last_error


def install(
    target_dir: Path,
    *,
    shortcuts: bool = True,
    desktop: bool = False,
    registry: bool = True,
    machine: bool = False,
) -> Path:
    if machine and not _is_admin():
        raise RuntimeError("机器级安装需要管理员权限")
    if str(target_dir or "").strip():
        target_dir = normalize_install_dir(target_dir)
    target_dir = validate_install_target(target_dir, machine=machine)
    source = payload_path()
    if not source.is_file():
        raise FileNotFoundError(f"安装包缺少载荷：{source}")

    if machine:
        created = False
        try:
            target_dir.mkdir(parents=True, exist_ok=False)
            created = True
        except FileExistsError:
            pass
        if created:
            try:
                _apply_admin_security(target_dir, is_dir=True)
            except Exception:
                with contextlib.suppress(OSError):
                    target_dir.rmdir()
                raise
    else:
        target_dir.mkdir(parents=True, exist_ok=True)
    # mkdir 后再次校验，防止创建过程中路径被替换成目录联接或 ACL 不合规
    target_dir = validate_install_target(target_dir, machine=machine)
    exe = target_dir / EXE_NAME
    # 先落到独占创建的临时文件，校验完整后再原子替换：复制失败不会把旧版本弄丢，
    # 目标正在运行时也只是替换失败，而不是先删掉旧 exe；悬空链接 / 硬链接也不会被跟随。
    staging = target_dir / (EXE_NAME + ".new")
    _copy_payload_exclusive(source, staging)
    _replace_with_retry(staging, exe)
    write_uninstaller(target_dir, machine=machine)

    if shortcuts:
        start = (
            common_start_menu_programs_dir() if machine else start_menu_programs_dir()
        )
        make_shortcut(start / f"{APP_NAME}.lnk", exe)
        if desktop:
            desk = common_desktop_dir() if machine else desktop_dir()
            make_shortcut(desk / f"{APP_NAME}.lnk", exe)
    if registry:
        write_registry(target_dir, machine=machine)
    return exe


# ----------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------
class InstallerApp:
    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        self.tk = tk
        self.messagebox = messagebox
        self.filedialog = filedialog
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {VERSION} 安装程序")
        self.root.resizable(False, False)
        self.root.configure(padx=24, pady=20)

        ttk.Label(
            self.root, text=f"{APP_NAME} {VERSION}", font=("Microsoft YaHei UI", 15, "bold")
        ).grid(row=0, column=0, columnspan=3, sticky="w")
        self.lbl_hint = ttk.Label(
            self.root,
            text="监控并回收 AI Agent 的闲置内存。按当前用户安装，不需要管理员权限。",
            foreground="#666666",
        )
        self.lbl_hint.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 14))

        ttk.Label(self.root, text="安装位置").grid(row=2, column=0, sticky="w")
        self.var_dir = tk.StringVar(value=str(default_dir()))
        self.var_dir.trace_add("write", lambda *_args: self._refresh_install_state())
        ttk.Entry(self.root, textvariable=self.var_dir, width=52).grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(4, 2)
        )
        ttk.Button(self.root, text="浏览…", command=self._browse).grid(
            row=3, column=2, sticky="e", padx=(8, 0), pady=(4, 2)
        )

        self.var_desktop = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.root, text="创建桌面快捷方式", variable=self.var_desktop).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(10, 0)
        )

        self.progress = ttk.Progressbar(self.root, mode="indeterminate", length=460)
        self.progress.grid(row=5, column=0, columnspan=3, sticky="we", pady=(16, 6))
        self.progress.grid_remove()  # 未开始时不显示一条空槽

        self.status = ttk.Label(self.root, text="准备就绪", foreground="#666666")
        self.status.grid(row=6, column=0, columnspan=3, sticky="w")

        self.button = ttk.Button(self.root, text="开始安装", command=self._start)
        self.button.grid(row=7, column=2, sticky="e", pady=(16, 0))

        self.installed_exe: Path | None = None
        self.existing_version: Optional[str] = None
        self._refresh_install_state()
        self.root.update_idletasks()
        self.root.eval("tk::PlaceWindow . center")

    def _refresh_install_state(self) -> None:
        """安装位置一变就重新判断「新装 / 升级 / 降级」。"""
        raw_dir = self.var_dir.get().strip()
        target = normalize_install_dir(raw_dir) if raw_dir else default_dir()
        existing = installed_version() if target == default_dir() else None
        if existing is None and (target / EXE_NAME).exists():
            existing = ""  # 目录里有 exe，但读不到版本
        self.existing_version = existing
        if existing is None:
            self.lbl_hint.configure(
                text="监控并回收 AI Agent 的闲置内存。按当前用户安装，不需要管理员权限。",
                foreground="#666666",
            )
            self.button.configure(text="开始安装")
            return
        state = compare_versions(existing, VERSION)
        old = existing or "旧版本"
        if state == "downgrade":
            text = f"检测到已安装 {old}，比本次 {VERSION} 更新；继续会降级，设置与记录会保留。"
            color = "#B45309"
        elif state == "same":
            text = f"检测到已安装 {old}；继续将覆盖修复，设置与记录会保留。"
            color = "#2563EB"
        else:
            text = f"检测到已安装 {old}，本次将升级到 {VERSION}；设置、规则与清理记录会保留。"
            color = "#2563EB"
        self.lbl_hint.configure(text=text, foreground=color)
        self.button.configure(text=f"升级到 {VERSION}" if state != "downgrade" else "仍然安装")

    def _browse(self) -> None:
        chosen = self.filedialog.askdirectory(initialdir=str(default_dir().parent))
        if chosen:
            picked = Path(chosen)
            if picked.name.casefold() != APP_NAME.casefold():
                picked = picked / APP_NAME
            self.var_dir.set(str(picked))

    def _start(self) -> None:
        raw_dir = self.var_dir.get().strip()
        target = normalize_install_dir(raw_dir) if raw_dir else default_dir()
        self.button.configure(state="disabled")
        self.progress.grid()
        self.progress.start(12)
        self.status.configure(text="正在安装…")
        self.root.update_idletasks()
        try:
            exe = install(target, desktop=self.var_desktop.get())
        except Exception as exc:  # noqa: BLE001 - 安装失败要让人看懂
            self.progress.stop()
            self.progress.grid_remove()
            self.button.configure(state="normal")
            self.status.configure(text="安装失败")
            self.messagebox.showerror("安装失败", f"{exc}")
            return
        self.progress.stop()
        self.installed_exe = exe
        self.status.configure(text=f"已安装到 {exe.parent}")
        self.button.configure(text="完成", command=self.root.destroy)
        if self.existing_version:
            done = f"已从 {self.existing_version} 升级到 {VERSION}。"
        else:
            done = f"{APP_NAME} {VERSION} 已安装。"
        self.messagebox.showinfo(
            "安装完成", f"{done}\n开始菜单里可以找到它。设置与记录都保留着。"
        )

    def run(self) -> int:
        self.root.mainloop()
        return 0


def _write_log(path: str, message: str) -> None:
    if not path:
        return
    target = Path(path)
    if _has_reparse_component(target):
        return
    with contextlib.suppress(OSError, RuntimeError):
        _atomic_write_text(target, message + "\n", "utf-8-sig")


_POLICY_MAX_BYTES = 256 * 1024
_ADMIN_SID = "S-1-5-32-544"
_SYSTEM_SID = "S-1-5-18"
_USERS_SID = "S-1-5-32-545"
_TRUSTED_OWNER_SIDS = frozenset({_ADMIN_SID, _SYSTEM_SID})
_TRUSTED_INSTALLER_SID = (
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
)
# Program Files 等系统目录属主通常是 TrustedInstaller；机器安装单独放宽到它。
_INSTALL_TRUSTED_OWNER_SIDS = _TRUSTED_OWNER_SIDS | {_TRUSTED_INSTALLER_SID}
_ACE_FLAG_INHERIT_ONLY = 0x08
# SYSTEM、Administrators、TrustedInstaller 之外的主体都不应拥有写入权限
_TRUSTED_WRITE_SIDS = frozenset(
    {
        _ADMIN_SID,
        _SYSTEM_SID,
        _TRUSTED_INSTALLER_SID,
    }
)
_WRITE_ACCESS_MASK = (
    0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x00000004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x00000010  # FILE_WRITE_EA
    | 0x00000040  # FILE_DELETE_CHILD
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
    | 0x00010000  # DELETE
    | 0x00040000  # WRITE_DAC
    | 0x00080000  # WRITE_OWNER
    | 0x02000000  # MAXIMUM_ALLOWED
    | 0x10000000  # GENERIC_ALL
    | 0x40000000  # GENERIC_WRITE
)
# Users 只读 / 遍历：文件 FR = 0x120089，目录 FRFX = 0x1200A9。
_FILE_READ_MASK = 0x00000001 | 0x00000008 | 0x00000080 | 0x00020000 | 0x00100000
_DIR_READ_EXECUTE_MASK = _FILE_READ_MASK | 0x00000020
_GENERIC_READ = 0x80000000
_GENERIC_EXECUTE = 0x20000000
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SE_FILE_OBJECT = 1


def _program_data_dir() -> Path:
    """通过 Known Folder 获取 ProgramData，不信任可被低权限进程改写的环境变量。"""
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(32768)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            # CSIDL_COMMON_APPDATA = 0x0023
            if shell32.SHGetFolderPathW(None, 0x0023, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except OSError:
            pass
    return Path(r"C:\ProgramData")


def _enable_privilege(name: str) -> bool:
    """尝试启用当前进程令牌中的指定权限（提权安装器默认可能处于禁用状态）。"""
    if os.name != "nt":
        return False
    from ctypes import wintypes

    class _LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class _LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]

    class _TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [
            ("PrivilegeCount", wintypes.DWORD),
            ("Privileges", _LUID_AND_ATTRIBUTES * 1),
        ]

    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32.LookupPrivilegeValueW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            ctypes.POINTER(_LUID),
        ]
        advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.AdjustTokenPrivileges.argtypes = [
            wintypes.HANDLE,
            wintypes.BOOL,
            ctypes.POINTER(_TOKEN_PRIVILEGES),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
        luid = _LUID()
        if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)
        ):
            return False
        try:
            privileges = _TOKEN_PRIVILEGES()
            privileges.PrivilegeCount = 1
            privileges.Privileges[0].Luid = luid
            privileges.Privileges[0].Attributes = 0x00000002  # SE_PRIVILEGE_ENABLED
            ok = advapi32.AdjustTokenPrivileges(
                token, False, ctypes.byref(privileges), 0, None, None
            )
            return bool(ok) and ctypes.get_last_error() == 0
        finally:
            kernel32.CloseHandle(token)
    except (OSError, ValueError):
        return False


def _sid_to_string(advapi32: ctypes.WinDLL, sid_pointer: ctypes.c_void_p) -> str:
    from ctypes import wintypes

    buf = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(buf)):
        raise OSError(f"无法解析安全标识符（Windows 错误 {ctypes.get_last_error()}）")
    try:
        return str(buf.value or "")
    finally:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(buf, ctypes.c_void_p))


def _query_security(path: Path) -> Tuple[str, List[Tuple[int, str, int]]]:
    """返回 (属主 SID, [(ACE 类型, 受托 SID, 访问掩码), ...])。"""
    if os.name != "nt":
        raise OSError("企业策略安全校验仅支持 Windows")
    from ctypes import wintypes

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
        str(path),
        SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        ctypes.byref(owner_ptr),
        None,
        ctypes.byref(dacl_ptr),
        None,
        ctypes.byref(sd_ptr),
    )
    if error != 0:
        raise OSError(f"读取安全描述符失败（Windows 错误 {error}）：{path}")
    try:
        owner_sid = _sid_to_string(advapi32, ctypes.c_void_p(owner_ptr.value or 0))
        aces: List[Tuple[int, str, int]] = []
        if dacl_ptr.value:
            acl = ctypes.cast(dacl_ptr, ctypes.POINTER(_ACL)).contents
            for index in range(acl.AceCount):
                ace_ptr = ctypes.c_void_p()
                if not advapi32.GetAce(dacl_ptr, index, ctypes.byref(ace_ptr)):
                    raise OSError(
                        f"读取 ACL 条目失败（Windows 错误 {ctypes.get_last_error()}）：{path}"
                    )
                header = ctypes.cast(ace_ptr, ctypes.POINTER(_ACE_HEADER)).contents
                if header.AceType == 1:  # ACCESS_DENIED_ACE_TYPE 不影响可写性判定
                    continue
                if header.AceType != 0:
                    raise OSError(
                        f"策略路径 DACL 含无法校验的 ACE 类型 {header.AceType}，已拒绝：{path}"
                    )
                ace = ctypes.cast(ace_ptr, ctypes.POINTER(_ACCESS_ACE)).contents
                sid_pointer = ctypes.c_void_p(ctypes.addressof(ace) + 8)
                sid = _sid_to_string(advapi32, sid_pointer)
                aces.append((int(header.AceType), sid, int(ace.Mask)))
        return owner_sid, aces
    finally:
        if sd_ptr.value:
            kernel32.LocalFree(sd_ptr)


def _query_security_with_flags(
    path: Path,
) -> Tuple[str, List[Tuple[int, int, str, int]]]:
    """返回 (属主 SID, [(ACE 类型, ACE 标志, 受托 SID, 访问掩码), ...])。

    与 `_query_security` 分开实现，保留 ACE 标志以跳过仅继承（INHERIT_ONLY）条目；
    遇到无法校验的 ACE 类型时直接抛 OSError（fail-closed）。
    """
    if os.name != "nt":
        raise OSError("机器级安装安全校验仅支持 Windows")
    from ctypes import wintypes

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
        str(path),
        SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        ctypes.byref(owner_ptr),
        None,
        ctypes.byref(dacl_ptr),
        None,
        ctypes.byref(sd_ptr),
    )
    if error != 0:
        raise OSError(f"读取安全描述符失败（Windows 错误 {error}）：{path}")
    try:
        owner_sid = _sid_to_string(advapi32, ctypes.c_void_p(owner_ptr.value or 0))
        aces: List[Tuple[int, int, str, int]] = []
        if dacl_ptr.value:
            acl = ctypes.cast(dacl_ptr, ctypes.POINTER(_ACL)).contents
            for index in range(acl.AceCount):
                ace_ptr = ctypes.c_void_p()
                if not advapi32.GetAce(dacl_ptr, index, ctypes.byref(ace_ptr)):
                    raise OSError(
                        f"读取 ACL 条目失败（Windows 错误 {ctypes.get_last_error()}）：{path}"
                    )
                header = ctypes.cast(ace_ptr, ctypes.POINTER(_ACE_HEADER)).contents
                if header.AceType == 1:  # ACCESS_DENIED_ACE_TYPE 不影响可写性判定
                    continue
                if header.AceType != 0:
                    raise OSError(
                        f"机器安装目标 DACL 含无法校验的 ACE 类型 {header.AceType}，已拒绝：{path}"
                    )
                ace = ctypes.cast(ace_ptr, ctypes.POINTER(_ACCESS_ACE)).contents
                sid_pointer = ctypes.c_void_p(ctypes.addressof(ace) + 8)
                sid = _sid_to_string(advapi32, sid_pointer)
                aces.append(
                    (int(header.AceType), int(header.AceFlags), sid, int(ace.Mask))
                )
        return owner_sid, aces
    finally:
        if sd_ptr.value:
            kernel32.LocalFree(sd_ptr)


def _machine_install_acl_error(path: Path) -> str:
    """校验单个机器安装目录/祖先的属主与 DACL 是否仅管理员可写。"""
    try:
        owner_sid, aces = _query_security_with_flags(path)
    except OSError as exc:
        return f"无法读取机器安装目标安全属性：{path}（{exc}）"
    if owner_sid not in _INSTALL_TRUSTED_OWNER_SIDS:
        return (
            f"机器安装目标或其上级目录属主不是 Administrators/SYSTEM/TrustedInstaller"
            f"（{owner_sid}），已拒绝安装：{path}"
        )
    for _ace_type, flags, sid, mask in aces:
        if flags & _ACE_FLAG_INHERIT_ONLY:
            continue
        if sid not in _TRUSTED_WRITE_SIDS and mask & _WRITE_ACCESS_MASK:
            return (
                f"机器安装目标或其上级目录允许非管理员主体写入（{sid}），"
                f"已拒绝安装：{path}"
            )
    return ""


def _validate_machine_install_security(target: Path, program_files_root: Path) -> None:
    """校验目标及到 Program Files 根为止的已存在父链 ACL 与重解析点。"""
    root_abs = Path(os.path.abspath(str(program_files_root)))
    current = Path(os.path.abspath(str(target)))
    while True:
        if os.path.lexists(current):
            if _has_reparse_component(current):
                raise ValueError(
                    f"机器安装目标或其上级目录是符号链接 / 重解析点，已拒绝：{current}"
                )
            try:
                info = os.lstat(current)
            except OSError as exc:
                raise ValueError(f"无法访问机器安装目录：{current}（{exc}）") from exc
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"机器安装目标或其上级路径不是目录：{current}")
            error = _machine_install_acl_error(current)
            if error:
                raise ValueError(error)
        if os.path.normcase(str(current)) == os.path.normcase(str(root_abs)):
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


def _admin_security_sddl(is_dir: bool) -> str:
    inherit = "OICI" if is_dir else ""
    users_rights = "FRFX" if is_dir else "FR"
    return (
        f"O:BAD:P(A;{inherit};FA;;;SY)(A;{inherit};FA;;;BA)"
        f"(A;{inherit};{users_rights};;;{_USERS_SID})"
    )


def _apply_admin_security(path: Path, is_dir: bool) -> None:
    """将对象属主设为 Administrators；SYSTEM/Administrators 可写，Users 只读/遍历。"""
    if os.name != "nt":
        raise OSError("企业策略安全加固仅支持 Windows")
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorOwner.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.GetSecurityDescriptorOwner.restype = wintypes.BOOL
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

    sddl = _admin_security_sddl(is_dir)
    sd_ptr = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(sd_ptr), None
    ):
        raise OSError(
            f"构造管理员安全描述符失败（Windows 错误 {ctypes.get_last_error()}）"
        )
    try:
        owner_ptr = ctypes.c_void_p()
        owner_defaulted = wintypes.BOOL()
        if not advapi32.GetSecurityDescriptorOwner(
            sd_ptr, ctypes.byref(owner_ptr), ctypes.byref(owner_defaulted)
        ):
            raise OSError("无法从安全描述符提取属主 SID")
        dacl_present = wintypes.BOOL()
        dacl_ptr = ctypes.c_void_p()
        dacl_defaulted = wintypes.BOOL()
        if not advapi32.GetSecurityDescriptorDacl(
            sd_ptr,
            ctypes.byref(dacl_present),
            ctypes.byref(dacl_ptr),
            ctypes.byref(dacl_defaulted),
        ):
            raise OSError("无法从安全描述符提取 DACL")

        owner_sid, _aces = _query_security(path)
        if owner_sid not in _TRUSTED_OWNER_SIDS:
            for privilege in ("SeTakeOwnershipPrivilege", "SeRestorePrivilege"):
                _enable_privilege(privilege)
            error = advapi32.SetNamedSecurityInfoW(
                str(path),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION,
                owner_ptr,
                None,
                None,
                None,
            )
            if error != 0:
                raise OSError(
                    f"无法将策略路径属主设为 Administrators（Windows 错误 {error}，需要管理员权限）：{path}"
                )
            owner_sid, _aces = _query_security(path)
            if owner_sid not in _TRUSTED_OWNER_SIDS:
                raise OSError(f"策略路径属主仍不是 Administrators/SYSTEM：{owner_sid}")

        error = advapi32.SetNamedSecurityInfoW(
            str(path),
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            dacl_ptr,
            None,
        )
        if error != 0:
            raise OSError(
                f"设置管理员 ACL 失败（Windows 错误 {error}）：{path}"
            )
    finally:
        kernel32.LocalFree(sd_ptr)


def _validate_policy_security(
    path: Path,
    *,
    is_dir: bool,
    owner_sid: str,
    aces: List[Tuple[int, str, int]],
    reparse: bool,
    require_users_read: bool = False,
) -> None:
    """校验策略目录/文件的安全属性（纯逻辑，便于单测）。"""
    label = "策略目录" if is_dir else "策略文件"
    if reparse:
        raise OSError(f"{label}或其上级路径是符号链接 / 重解析点，已拒绝：{path}")
    if owner_sid not in _TRUSTED_OWNER_SIDS:
        raise OSError(f"{label}属主不是 Administrators/SYSTEM（{owner_sid}），已拒绝：{path}")
    users_read_mask = 0
    for ace_type, sid, mask in aces:
        if ace_type != 0:  # 只检查 ACCESS_ALLOWED_ACE
            continue
        if sid not in _TRUSTED_WRITE_SIDS and mask & _WRITE_ACCESS_MASK:
            raise OSError(f"{label}允许非管理员主体写入（{sid}），已拒绝：{path}")
        if sid == _USERS_SID:
            effective = int(mask)
            if effective & _GENERIC_READ:
                effective |= _FILE_READ_MASK
            if effective & _GENERIC_EXECUTE:
                effective |= 0x00000020
            users_read_mask |= effective
    if require_users_read:
        required = _DIR_READ_EXECUTE_MASK if is_dir else _FILE_READ_MASK
        if (users_read_mask & required) != required:
            raise OSError(
                f"{label}未授予 Users 只读{'/遍历' if is_dir else ''}权限，已拒绝：{path}"
            )


def _validate_policy_object(
    path: Path, *, is_dir: bool, require_users_read: bool = False
) -> None:
    label = "策略目录" if is_dir else "策略文件"
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise OSError(f"无法访问{label}：{path}（{exc}）") from exc
    if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & 0x400):
        raise OSError(f"{label}是符号链接 / 重解析点，已拒绝：{path}")
    if is_dir and not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{label}不是目录：{path}")
    if not is_dir and not stat.S_ISREG(info.st_mode):
        raise OSError(f"{label}不是普通文件：{path}")
    if _has_reparse_component(path):
        raise OSError(f"{label}或其上级路径是符号链接 / 重解析点，已拒绝：{path}")
    owner_sid, aces = _query_security(path)
    _validate_policy_security(
        path,
        is_dir=is_dir,
        owner_sid=owner_sid,
        aces=aces,
        reparse=False,
        require_users_read=require_users_read,
    )


def _ensure_secure_policy_dir(target_dir: Path) -> None:
    """确保 ProgramData 下的策略目录安全：属主 Administrators、仅管理员可写、无重解析点。"""
    parent = target_dir.parent
    if _has_reparse_component(parent) or not parent.is_dir():
        raise OSError(f"策略根目录不可用或包含重解析点：{parent}")
    if not target_dir.exists() and not os.path.lexists(target_dir):
        try:
            target_dir.mkdir()
        except FileExistsError:
            pass
        else:
            try:
                _apply_admin_security(target_dir, is_dir=True)
                _validate_policy_object(target_dir, is_dir=True, require_users_read=True)
                return
            except Exception:
                with contextlib.suppress(OSError):
                    target_dir.rmdir()
                raise
    if _has_reparse_component(target_dir):
        raise OSError(f"策略目录或其上级路径是符号链接 / 重解析点，已拒绝：{target_dir}")
    try:
        info = os.lstat(target_dir)
    except OSError as exc:
        raise OSError(f"无法访问策略目录：{target_dir}（{exc}）") from exc
    if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & 0x400):
        raise OSError(f"策略目录是符号链接 / 重解析点，已拒绝：{target_dir}")
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(f"策略目录路径不是目录：{target_dir}")
    # 预先被低权限用户创建的目录：属主不是 Administrators/SYSTEM 直接拒绝，绝不接管
    owner_sid, _aces = _query_security(target_dir)
    if owner_sid not in _TRUSTED_OWNER_SIDS:
        raise OSError(
            f"策略目录属主不是 Administrators/SYSTEM（{owner_sid}），疑似被其他用户预创建，已拒绝：{target_dir}"
        )
    # 旧版本安装器创建的目录可能继承了 ProgramData 的 Users 可写 ACE：加固后再校验
    _apply_admin_security(target_dir, is_dir=True)
    _validate_policy_object(target_dir, is_dir=True, require_users_read=True)


def _publish_policy_bytes(target_dir: Path, data: bytes) -> Path:
    target = target_dir / "policy.json"
    fd, temp_name = tempfile.mkstemp(prefix=".policy-", suffix=".tmp", dir=str(target_dir))
    staging = Path(temp_name)
    published = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            with contextlib.suppress(OSError):
                os.fsync(stream.fileno())
        _apply_admin_security(staging, is_dir=False)
        _validate_policy_object(staging, is_dir=False, require_users_read=True)
        if os.path.lexists(target):
            if _has_reparse_component(target):
                raise OSError(f"已有策略文件是符号链接 / 重解析点，已拒绝：{target}")
            if not target.is_file():
                raise OSError(f"已有策略路径不是普通文件：{target}")
            _validate_policy_object(target, is_dir=False)
        os.replace(staging, target)
        published = True
        _validate_policy_object(target, is_dir=False, require_users_read=True)
        return target
    finally:
        if not published:
            with contextlib.suppress(OSError):
                staging.unlink()


def _read_policy_document(source: Path) -> Tuple[bytes, dict]:
    target = Path(source).expanduser()
    try:
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"策略文件不是普通文件：{source}")
            if info.st_size > _POLICY_MAX_BYTES:
                raise ValueError("策略文件超过 256 KB，RamC 会整份忽略")
            raw = stream.read(_POLICY_MAX_BYTES + 1)
            if len(raw) > _POLICY_MAX_BYTES:
                raise ValueError("策略文件超过 256 KB，RamC 会整份忽略")
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"策略文件不存在：{source}") from exc
    except OSError as exc:
        raise OSError(f"读取策略文件失败：{exc}") from exc
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"策略文件不是有效的 UTF-8 JSON：{exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("策略文件顶层必须是 JSON 对象")
    if doc.get("schema") != "ramc/policy":
        raise ValueError("schema 必须为 ramc/policy")
    if doc.get("version") != 1:
        raise ValueError("version 必须为 1")
    revision = doc.get("revision", 1)
    if isinstance(revision, bool) or not isinstance(revision, int) or not 1 <= revision <= 2_147_483_647:
        raise ValueError("revision 必须是 1..2147483647 的整数")
    if "signature" in doc and not isinstance(doc.get("signature"), dict):
        raise ValueError("signature 必须是 JSON 对象")
    if not isinstance(doc.get("settings"), dict):
        raise ValueError("settings 必须是 JSON 对象")
    return raw, doc


def validate_policy_source(source: Path) -> dict:
    """静默部署前校验企业策略 JSON 的基本结构（不依赖 app 包）。"""
    _raw, doc = _read_policy_document(source)
    return doc


def _publish_trust_bytes(target_dir: Path, data: bytes) -> Path:
    target = target_dir / "policy_trust.json"
    fd, temp_name = tempfile.mkstemp(prefix=".policy-trust-", suffix=".tmp", dir=str(target_dir))
    staging = Path(temp_name)
    published = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            with contextlib.suppress(OSError):
                os.fsync(stream.fileno())
        _apply_admin_security(staging, is_dir=False)
        _validate_policy_object(staging, is_dir=False, require_users_read=True)
        if os.path.lexists(target):
            if _has_reparse_component(target):
                raise OSError(f"已有策略信任表是符号链接 / 重解析点，已拒绝：{target}")
            if not target.is_file():
                raise OSError(f"已有策略信任表路径不是普通文件：{target}")
            _validate_policy_object(target, is_dir=False)
        os.replace(staging, target)
        published = True
        _validate_policy_object(target, is_dir=False, require_users_read=True)
        return target
    finally:
        if not published:
            with contextlib.suppress(OSError):
                staging.unlink()


def _read_trust_document(source: Path) -> Tuple[bytes, dict]:
    """一次读取并校验管理员策略公钥信任表，返回 (原始字节, 文档)。"""
    target = Path(source).expanduser()
    try:
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"信任表不是普通文件：{source}")
            if info.st_size > _POLICY_MAX_BYTES:
                raise ValueError("信任表超过 256 KB，RamC 会拒绝")
            raw = stream.read(_POLICY_MAX_BYTES + 1)
            if len(raw) > _POLICY_MAX_BYTES:
                raise ValueError("信任表超过 256 KB，RamC 会拒绝")
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"策略信任表不存在：{source}") from exc
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"策略信任表不是有效的 UTF-8 JSON：{exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("策略信任表顶层必须是 JSON 对象")
    if doc.get("schema") != "ramc/policy-trust":
        raise ValueError("信任表 schema 必须为 ramc/policy-trust")
    if doc.get("version") != 1:
        raise ValueError("信任表 version 必须为 1")
    keys = doc.get("keys")
    if not isinstance(keys, list) or not keys or len(keys) > 32:
        raise ValueError("信任表 keys 必须是 1..32 个公钥的数组")
    for entry in keys:
        if not isinstance(entry, dict):
            raise ValueError("信任表 keys 条目必须是对象")
        nested = entry.get("public_key")
        public_key_dict: dict = nested if isinstance(nested, dict) else entry
        n_hex = str(public_key_dict.get("n") or "")
        e_hex = str(public_key_dict.get("e") or "")
        if not n_hex or not e_hex:
            raise ValueError("信任表公钥缺少 n / e")
        try:
            int(n_hex, 16)
            int(e_hex, 16)
        except ValueError as exc:
            raise ValueError("信任表公钥 n / e 必须是十六进制字符串") from exc
    return raw, doc


def validate_policy_trust_source(source: Path) -> dict:
    """校验管理员策略公钥信任表（schema/version/keys 结构）。"""
    return _read_trust_document(source)[1]


def prepare_machine_policy_dir() -> Path:
    r"""预建并加固 %ProgramData%\RamC 策略目录（需管理员权限）。"""
    target_dir = _program_data_dir() / "RamC"
    _ensure_secure_policy_dir(target_dir)
    return target_dir


def deploy_machine_policy_trust(source: Path) -> Path:
    """把管理员公钥信任表写到 %ProgramData%\\RamC\\policy_trust.json（需管理员）。"""
    raw, _doc = _read_trust_document(source)
    target_dir = _program_data_dir() / "RamC"
    _ensure_secure_policy_dir(target_dir)
    return _publish_trust_bytes(target_dir, raw)


def deploy_machine_policy(source: Path) -> Path:
    """把策略写到 %ProgramData%\\RamC\\policy.json（需要管理员权限）。

    安全约束：只使用 Known Folder 定位 ProgramData；拒绝重解析点；
    目录与文件属主必须为 Administrators/SYSTEM，DACL 不允许普通用户写入；
    暂存文件使用随机名并在替换前先设管理员 ACL，再原子替换。
    """
    raw, _doc = _read_policy_document(source)
    target_dir = _program_data_dir() / "RamC"
    _ensure_secure_policy_dir(target_dir)
    return _publish_policy_bytes(target_dir, raw)


def register_user_startup(exe: Path) -> None:
    """为当前用户写入 HKCU Run 开机自启项（静默部署可选）。"""
    import subprocess
    import winreg

    command = subprocess.list2cmdline([str(exe), "--autostart"])
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
    except OSError as exc:
        raise RuntimeError(f"写入开机自启失败：{exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} 安装程序")
    parser.add_argument("--silent", action="store_true", help="无界面安装（自测用）")
    parser.add_argument("--dir", default="", help="安装目录")
    parser.add_argument(
        "--machine",
        action="store_true",
        help="机器级安装：默认安装到 Program Files，写 HKLM 卸载项与公共快捷方式（需管理员）",
    )
    parser.add_argument(
        "--prepare-policy-dir",
        action="store_true",
        help=r"静默安装时预建并加固 %ProgramData%\RamC 策略目录（需管理员）",
    )
    parser.add_argument("--no-shortcuts", action="store_true", help="不创建快捷方式")
    parser.add_argument("--desktop", action="store_true", help="同时创建桌面快捷方式（静默模式）")
    parser.add_argument("--no-registry", action="store_true", help="不写卸载项")
    parser.add_argument("--log", default="", help="把结果写到文件（windowed exe 无控制台）")
    parser.add_argument(
        "--policy", default="", help="静默安装时同时为企业策略文件部署到 ProgramData（需管理员）"
    )
    parser.add_argument(
        "--policy-trust", default="", help="静默安装时同时部署企业策略管理员公钥信任表（需管理员）"
    )
    parser.add_argument(
        "--startup", action="store_true", help="静默安装时写入当前用户开机自启项"
    )
    args = parser.parse_args(argv)

    if args.silent:
        policy_source: Path | None = Path(args.policy) if args.policy else None
        policy_trust_source: Path | None = Path(args.policy_trust) if args.policy_trust else None
        if policy_source is not None:
            try:
                validate_policy_source(policy_source)
            except Exception as exc:  # noqa: BLE001
                _say(f"策略文件无效：{exc}", error=True)
                _write_log(args.log, f"ERROR policy {exc}")
                return 4
        if policy_trust_source is not None:
            try:
                validate_policy_trust_source(policy_trust_source)
            except Exception as exc:  # noqa: BLE001
                _say(f"策略信任表无效：{exc}", error=True)
                _write_log(args.log, f"ERROR policy_trust {exc}")
                return 4
        machine = bool(args.machine)
        if machine and not _is_admin():
            _say("机器级安装需要管理员权限", error=True)
            _write_log(args.log, "ERROR machine install requires administrator")
            return 1
        prepared_policy_dir: Path | None = None
        if args.prepare_policy_dir:
            try:
                prepared_policy_dir = prepare_machine_policy_dir()
                _say(f"已预建并加固策略目录：{prepared_policy_dir}")
            except Exception as exc:  # noqa: BLE001
                _say(f"预建策略目录失败（需要管理员权限）：{exc}", error=True)
                _write_log(args.log, f"ERROR policy_dir {exc}")
                return 3
        default_target = machine_default_dir() if machine else default_dir()
        target = (
            normalize_install_dir(args.dir) if args.dir.strip() else default_target
        )
        same_default = os.path.normcase(os.path.abspath(str(target))) == os.path.normcase(
            os.path.abspath(str(default_target))
        )
        existing = installed_version(machine=machine) if same_default else None
        if existing is None and (target / EXE_NAME).exists():
            existing = ""
        try:
            exe = install(
                target,
                shortcuts=not args.no_shortcuts,
                desktop=args.desktop,
                registry=not args.no_registry,
                machine=machine,
            )
        except Exception as exc:  # noqa: BLE001
            _say(f"安装失败：{exc}", error=True)
            _write_log(args.log, f"ERROR {exc}")
            return 1
        state = compare_versions(existing or "", VERSION)
        if existing is not None:
            _say(f"检测到已安装 {existing or '旧版本'}，{state} 到 {VERSION}")
        _say(f"已安装：{exe}")
        prefix = f"UPGRADE {existing or '?'} -> {VERSION} " if existing is not None else ""
        log_message = f"OK {prefix}{exe}"
        if machine:
            log_message += " MACHINE=1"
        if prepared_policy_dir is not None:
            log_message += f" POLICY_DIR={prepared_policy_dir}"
        exit_code = 0
        if args.startup:
            try:
                register_user_startup(exe)
                _say("已写入当前用户开机自启项")
                log_message += " STARTUP=1"
            except Exception as exc:  # noqa: BLE001
                _say(f"写入开机自启失败：{exc}", error=True)
                log_message += f" STARTUP_ERROR={exc}"
                exit_code = 2
        if policy_trust_source is not None:
            try:
                trust_target = deploy_machine_policy_trust(policy_trust_source)
                _say(f"已部署策略公钥信任表：{trust_target}")
                log_message += f" POLICY_TRUST={trust_target}"
            except Exception as exc:  # noqa: BLE001
                _say(f"部署策略信任表失败（需要管理员权限或文件不可写）：{exc}", error=True)
                log_message += f" POLICY_TRUST_ERROR={exc}"
                exit_code = 3
        if policy_source is not None:
            try:
                policy_target = deploy_machine_policy(policy_source)
                _say(f"已部署企业策略：{policy_target}")
                log_message += f" POLICY={policy_target}"
            except Exception as exc:  # noqa: BLE001
                _say(f"部署企业策略失败（需要管理员权限或文件不可写）：{exc}", error=True)
                log_message += f" POLICY_ERROR={exc}"
                exit_code = 3
        _write_log(args.log, log_message)
        return exit_code

    return InstallerApp().run()


def _log_path_from_argv(argv: list[str]) -> str:
    """从命令行参数里提取 --log 目标，供入口层异常兜底写日志。"""
    for index, item in enumerate(argv):
        if item == "--log" and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith("--log="):
            return item.split("=", 1)[1]
    return ""


def _crash_fallback_log(message: str) -> None:
    """--log 被拒绝（例如路径经过重解析点）时的兜底崩溃日志，只写用户本地目录。"""
    base = _known_folder_path(CSIDL_LOCAL_APPDATA)
    if base is None:
        base = Path.home() / "AppData" / "Local"
    target = base / APP_NAME / "setup-crash.log"
    if _has_reparse_component(target):
        return
    with contextlib.suppress(OSError, RuntimeError):
        _atomic_write_text(target, message + "\n", "utf-8-sig")


def _entry(argv: list[str] | None = None) -> int:
    """进程入口：未捕获异常也尽量写入 --log，避免无控制台的安装器静默退出。"""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        return main(raw_argv)
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - 最外层兜底，保留原始退出码
        detail = traceback.format_exc().replace("\r", "").replace("\n", " | ")
        message = f"CRASH {detail}"
        log_path = _log_path_from_argv(raw_argv)
        _write_log(log_path, message)
        if not log_path or not Path(log_path).is_file():
            _crash_fallback_log(message)
        raise


if __name__ == "__main__":
    raise SystemExit(_entry())
