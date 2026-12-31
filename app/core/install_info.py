"""install_info.py - 区分布源码运行、便携版/单文件版与安装版。

只有通过 Setup 安装到本机（目录里有 uninstall.ps1，或注册表卸载项指向
当前 exe）的安装版才允许应用内在线更新；便携 zip 与单文件 exe 只能
打开 GitHub 发布页手动下载新版本。
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from typing import Iterable, List, Optional

BUILD_SOURCE = "source"
BUILD_PORTABLE = "portable"
BUILD_INSTALLED = "installed"

UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC"


def _norm(path: Path) -> str:
    try:
        return str(path.expanduser().resolve()).casefold()
    except OSError:
        return str(path.expanduser()).casefold()


def _same_path(left: Optional[Path], right: Optional[Path]) -> bool:
    if left is None or right is None:
        return False
    return _norm(Path(left)) == _norm(Path(right))


def _registry_value(root_name: str, key_path: str, value_name: str) -> str:
    try:
        import winreg
    except Exception:  # noqa: BLE001 - 非 Windows 环境没有 winreg
        return ""
    root = getattr(winreg, root_name, None)
    if root is None:
        return ""
    try:
        with winreg.OpenKey(root, key_path) as key:
            value, _kind = winreg.QueryValueEx(key, value_name)
            return str(value or "")
    except OSError:
        return ""


def registered_install_dirs() -> List[Path]:
    """读取 HKCU / HKLM 卸载项里的 InstallLocation，只返回绝对路径。"""
    dirs: List[Path] = []
    seen = set()
    for root_name in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"):
        for value_name in ("InstallLocation", "DisplayIcon"):
            raw = _registry_value(root_name, UNINSTALL_KEY, value_name).strip().strip('"')
            if not raw:
                continue
            candidate = Path(raw.split(",")[0].strip())
            if value_name == "DisplayIcon" and candidate.suffix.lower() == ".exe":
                candidate = candidate.parent
            if not candidate.is_absolute():
                continue
            key = _norm(candidate)
            if key in seen:
                continue
            seen.add(key)
            dirs.append(candidate)
    return dirs


def _has_uninstall_marker(directory: Path) -> bool:
    try:
        return (directory / "uninstall.ps1").is_file() and (directory / "Uninstall.cmd").is_file()
    except OSError:
        return False


def detect_build_kind(
    exe: Optional[Path] = None,
    *,
    registered_dirs: Optional[Iterable[Path]] = None,
) -> str:
    """返回 ``source`` / ``portable`` / ``installed``。

    - 未冻结（源码运行）且未指定 exe：``source``；
    - exe 所在目录有卸载脚本，或与注册表 InstallLocation 一致：``installed``；
    - 其余冻结 exe（单文件版 / 便携 zip / 目录版）：``portable``。
    """
    if exe is None:
        if not getattr(sys, "frozen", False):
            return BUILD_SOURCE
        exe = Path(sys.executable)
    target = Path(exe).expanduser()
    with contextlib.suppress(OSError):
        target = target.resolve()
    directory = target if target.is_dir() else target.parent
    if not target.is_file() and not target.is_dir():
        return BUILD_SOURCE

    dirs = list(registered_dirs) if registered_dirs is not None else registered_install_dirs()
    for reg_dir in dirs:
        try:
            reg_resolved = Path(reg_dir).expanduser().resolve()
        except OSError:
            reg_resolved = Path(reg_dir).expanduser()
        if target.is_file() and _same_path(target, reg_resolved):
            return BUILD_INSTALLED
        if directory == reg_resolved or _same_path(directory, reg_resolved):
            return BUILD_INSTALLED
    if target.is_file() and _has_uninstall_marker(directory):
        return BUILD_INSTALLED
    if target.is_dir() and _has_uninstall_marker(target):
        return BUILD_INSTALLED
    return BUILD_PORTABLE


def is_installed_build(
    exe: Optional[Path] = None,
    *,
    registered_dirs: Optional[Iterable[Path]] = None,
) -> bool:
    return detect_build_kind(exe, registered_dirs=registered_dirs) == BUILD_INSTALLED


def is_machine_install(exe: Optional[Path] = None) -> bool:
    """当前安装是否位于机器级目录（Program Files / HKLM 卸载项）。"""
    if exe is None:
        if not getattr(sys, "frozen", False):
            return False
        exe = Path(sys.executable)
    target = Path(exe).expanduser()
    with contextlib.suppress(OSError):
        target = target.resolve()
    directory = target if target.is_dir() else target.parent
    for value_name in ("InstallLocation", "DisplayIcon"):
        raw = _registry_value("HKEY_LOCAL_MACHINE", UNINSTALL_KEY, value_name).strip().strip('"')
        if not raw:
            continue
        reg = Path(raw.split(",")[0].strip())
        if value_name == "DisplayIcon" and reg.suffix.lower() == ".exe":
            reg = reg.parent
        if reg.is_absolute() and (
            _same_path(reg, directory) or (target.is_file() and _same_path(reg, target))
        ):
            return True
    env = os.environ
    candidates = [
        env.get("ProgramFiles", r"C:\Program Files"),
        env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ]
    leaf = Path(install_dir_for(exe) or directory).name or ""
    dir_key = _norm(directory)
    for base in candidates:
        if not base:
            continue
        base_dir = Path(base) / leaf
        if _same_path(base_dir, directory) or dir_key.startswith(_norm(Path(base)) + os.sep):
            return True
    return False


def install_dir_for(exe: Optional[Path] = None) -> Optional[Path]:
    """安装版返回安装目录；其他形态返回 None。"""
    if exe is None:
        if not getattr(sys, "frozen", False):
            return None
        exe = Path(sys.executable)
    if not is_installed_build(exe):
        return None
    target = Path(exe).expanduser()
    directory = target if target.is_dir() else target.parent
    try:
        return directory.resolve()
    except OSError:
        return directory


def build_kind_label(kind: str) -> str:
    return {
        BUILD_INSTALLED: "安装版",
        BUILD_PORTABLE: "便携版 / 单文件版",
        BUILD_SOURCE: "源码运行",
    }.get(kind, kind)
