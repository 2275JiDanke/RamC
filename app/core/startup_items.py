"""startup_items.py - 开机启动项只读扫描与可恢复禁用（v0.56.0，阶段 C1）。

范围：
  - 注册表 Run：HKCU\\...\\Run、HKLM\\...\\Run（64 位）与 WOW6432Node Run（32 位）；
  - 启动文件夹：当前用户与所有用户的「启动」目录；
  - 登录任务：Windows 任务计划程序中带登录触发器的任务，只读展示。

安全边界：
  - 注册表禁用只写 `Explorer\\StartupApproved\\Run` / `Run32` 的 12 字节状态值，
    从不删除 Run 项本身；恢复时删除该状态值即可回到系统默认的启用状态。
  - 启动文件夹禁用是把文件移动到数据目录下的 `startup_disabled/`，并在
    `startup.json` 里记录原始路径；不删除原文件，恢复时校验原始父目录后移回。
  - 登录任务不修改任务计划程序，只展示状态与动作；由用户到系统里处理。
  - 从不执行扫描到的命令行；命令只作为文本展示。
  - 本程序自己的自启项（HKCU Run 的 `RamC`）标记为不可在本页切换，
    仍由「设置 → 运行 → 开机自启」统一管理，避免两处状态互相打架。

不依赖 Qt；注册表、启动目录和登录任务扫描都可注入，方便单测。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import datadir, safe_fs
from .autostart import APPROVED_KEY, RUN_KEY, VALUE_NAME, mark_disabled
from .safe_json import parse_json_text
from .startup_impact import (
    BootTimeProvider,
    ProcessProvider,
    StartupImpact,
    StartupTimeProvider,
    collect_startup_impact,
)
from .winpath import trusted_powershell_path

WOW6432_RUN_KEY = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED_RUN32_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32"

# 与 Windows 任务管理器一致的 StartupApproved 状态块：首字节 03 表示已禁用，
# 02 表示启用；8 个时间字节这里写 0，系统只读取状态位。
DISABLED_BYTES = bytes([0x03]) + b"\x00" * 11

SOURCE_RUN_HKCU = "run_hkcu"
SOURCE_RUN_HKLM = "run_hklm"
SOURCE_RUN_HKLM32 = "run_hklm32"
SOURCE_FOLDER_USER = "folder_user"
SOURCE_FOLDER_COMMON = "folder_common"
SOURCE_TASK = "logon_task"

SOURCE_LABELS: Dict[str, str] = {
    SOURCE_RUN_HKCU: "注册表 Run（当前用户）",
    SOURCE_RUN_HKLM: "注册表 Run（本机 64 位）",
    SOURCE_RUN_HKLM32: "注册表 Run（本机 32 位）",
    SOURCE_FOLDER_USER: "启动文件夹（当前用户）",
    SOURCE_FOLDER_COMMON: "启动文件夹（所有用户）",
    SOURCE_TASK: "登录任务（任务计划程序）",
}

RUN_FILTER_SOURCES = (SOURCE_RUN_HKCU, SOURCE_RUN_HKLM, SOURCE_RUN_HKLM32)
FOLDER_FILTER_SOURCES = (SOURCE_FOLDER_USER, SOURCE_FOLDER_COMMON)
TASK_FILTER_SOURCES = (SOURCE_TASK,)


@dataclass(frozen=True)
class RunLocation:
    source: str
    root: str
    run_key: str
    approved_key: str


RUN_LOCATIONS: Tuple[RunLocation, ...] = (
    RunLocation(SOURCE_RUN_HKCU, "HKCU", RUN_KEY, APPROVED_KEY),
    RunLocation(SOURCE_RUN_HKLM, "HKLM", RUN_KEY, APPROVED_KEY),
    RunLocation(SOURCE_RUN_HKLM32, "HKLM", WOW6432_RUN_KEY, APPROVED_RUN32_KEY),
)
_RUN_BY_SOURCE: Dict[str, RunLocation] = {loc.source: loc for loc in RUN_LOCATIONS}


@dataclass(frozen=True)
class StartupItem:
    id: str
    source: str
    source_label: str
    name: str
    command: str
    location: str
    enabled: bool
    can_toggle: bool
    note: str = ""


@dataclass
class StartupScan:
    items: List[StartupItem]
    warnings: List[str]
    impacts: Dict[str, StartupImpact] = field(default_factory=dict)


@dataclass(frozen=True)
class FolderLocation:
    source: str
    path: Path


# ----------------------------------------------------------------------
# 注册表后端
# ----------------------------------------------------------------------
class RegistryBackend:
    """注册表最小操作集；默认实现走 winreg，测试可替换成内存实现。"""

    def enum_strings(self, root: str, subkey: str) -> List[Tuple[str, str]]:
        raise NotImplementedError

    def query_binary(self, root: str, subkey: str, name: str) -> Optional[bytes]:
        raise NotImplementedError

    def set_binary(self, root: str, subkey: str, name: str, data: bytes) -> None:
        raise NotImplementedError

    def delete_value(self, root: str, subkey: str, name: str) -> None:
        raise NotImplementedError


class WinRegistryBackend(RegistryBackend):
    def _winreg(self) -> Any:
        if sys.platform != "win32":
            return None
        import winreg

        return winreg

    def _root(self, root: str) -> Any:
        reg = self._winreg()
        if reg is None:
            return None
        return reg.HKEY_CURRENT_USER if root == "HKCU" else reg.HKEY_LOCAL_MACHINE

    def enum_strings(self, root: str, subkey: str) -> List[Tuple[str, str]]:
        reg = self._winreg()
        root_handle = self._root(root)
        if reg is None or root_handle is None:
            return []
        rows: List[Tuple[str, str]] = []
        try:
            with reg.OpenKey(root_handle, subkey, 0, reg.KEY_READ) as key:
                index = 0
                while True:
                    try:
                        name, value, _kind = reg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if isinstance(value, str) and name:
                        rows.append((str(name), str(value)))
        except OSError:
            return []
        return rows

    def query_binary(self, root: str, subkey: str, name: str) -> Optional[bytes]:
        reg = self._winreg()
        root_handle = self._root(root)
        if reg is None or root_handle is None:
            return None
        try:
            with reg.OpenKey(root_handle, subkey, 0, reg.KEY_READ) as key:
                value = reg.QueryValueEx(key, name)[0]
        except OSError:
            return None
        return bytes(value) if isinstance(value, (bytes, bytearray)) else None

    def set_binary(self, root: str, subkey: str, name: str, data: bytes) -> None:
        reg = self._winreg()
        root_handle = self._root(root)
        if reg is None or root_handle is None:
            raise OSError("当前系统不支持注册表操作")
        with reg.CreateKeyEx(root_handle, subkey, 0, reg.KEY_SET_VALUE) as key:
            reg.SetValueEx(key, name, 0, reg.REG_BINARY, data)

    def delete_value(self, root: str, subkey: str, name: str) -> None:
        reg = self._winreg()
        root_handle = self._root(root)
        if reg is None or root_handle is None:
            raise OSError("当前系统不支持注册表操作")
        try:
            with reg.OpenKey(root_handle, subkey, 0, reg.KEY_SET_VALUE) as key:
                reg.DeleteValue(key, name)
        except FileNotFoundError:
            return


# ----------------------------------------------------------------------
# 启动文件夹
# ----------------------------------------------------------------------
def user_startup_dir() -> Path:
    """用 Known Folder 解析当前用户启动目录；失败也不信任 APPDATA 环境变量。"""
    if os.name == "nt":
        try:
            return safe_fs.absolute_local_path(safe_fs.known_folder_path("Startup"))
        except (OSError, ValueError, safe_fs.SafePathError):
            pass
    return (
        Path.home()
        / "AppData"
        / "Roaming"
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def common_startup_dir() -> Path:
    """用 Known Folder 解析公共启动目录；失败也不信任 PROGRAMDATA 环境变量。"""
    if os.name == "nt":
        try:
            return safe_fs.absolute_local_path(safe_fs.known_folder_path("CommonStartup"))
        except (OSError, ValueError, safe_fs.SafePathError):
            pass
    try:
        drive = os.path.splitdrive(str(Path.home()))[0]
    except (OSError, ValueError):
        drive = ""
    return (
        Path(drive + "\\ProgramData")
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _path_key(path: Path) -> str:
    return _norm(path)


def _folder_item_id(source: str, filename: str) -> str:
    return f"{source}:{filename}"


def _path_without_reparse(path: Path) -> bool:
    """确认整条路径（含自身）没有符号链接 / Windows 重解析点。"""
    try:
        path = Path(os.path.abspath(str(path)))
        if _norm(path) != _norm(path.resolve()):
            return False
        current = path
        while True:
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode):
                return False
            attributes = getattr(info, "st_file_attributes", 0)
            if attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return False
            parent = current.parent
            if parent == current:
                break
            current = parent
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _plain_regular_file(path: Path) -> bool:
    try:
        path = Path(os.path.abspath(str(path)))
        # safe_fs 先校验本地绝对路径 / 父链无重解析点，再 lstat 自身；保留
        # realpath 比对语义以拦截目录联接 / 符号链接重定向。
        safe_fs.absolute_local_path(path)
        if _norm(path) != _norm(path.resolve()):
            return False
        if not safe_fs.is_plain_file_no_reparse(path):
            return False
        return stat.S_ISREG(path.lstat().st_mode)
    except (OSError, ValueError, safe_fs.SafePathError):
        return False


def _plain_dir(path: Path) -> bool:
    try:
        candidate = safe_fs.absolute_local_path(path)
        if not _path_without_reparse(candidate):
            return False
        return safe_fs.is_plain_dir_no_reparse(candidate)
    except (OSError, ValueError, safe_fs.SafePathError):
        return False


def _lexical_child(path: Path, folder: Path, name: str) -> bool:
    """词法校验 path 是 folder 的直接子项且文件名等于 name。"""
    try:
        candidate = safe_fs.absolute_local_path(path)
        base = safe_fs.absolute_local_path(folder)
    except (ValueError, safe_fs.SafePathError):
        return False
    if not name or name in (".", ".."):
        return False
    if any(sep and sep in name for sep in ("/", "\\")):
        return False
    return candidate.name == name and _norm(candidate.parent) == _norm(base)


def _exists_no_follow(path: Path) -> bool:
    """本地绝对路径上的 lstat 存在性检查；绝不跟随链接、不触发 UNC SMB。"""
    try:
        safe_fs.lstat_no_follow(path)
        return True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, safe_fs.SafePathError):
        # 无法确认或非法路径按“存在/不可用”处理，调用方会拒绝覆盖。
        return True


def _file_signature(path: Path) -> Tuple[int, str]:
    """有界读取普通文件并返回 (size, sha256)；用于禁用清单完整性校验。"""
    digest = hashlib.sha256()
    size = 0
    fd = safe_fs.open_no_follow(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > 32 * 1024 * 1024:
                raise OSError("启动项文件过大，无法计算完整性摘要")
            digest.update(chunk)
    finally:
        os.close(fd)
    return size, digest.hexdigest()


# ----------------------------------------------------------------------
# 登录任务（只读）
# ----------------------------------------------------------------------
_PS_LOGON_TASKS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "$ErrorActionPreference='SilentlyContinue';"
    "$tasks = Get-ScheduledTask | Where-Object {"
    "  $_.Triggers | Where-Object { $_.CimClass.CimClassName -like '*LogonTrigger*' }"
    "} | ForEach-Object {"
    "  [pscustomobject]@{"
    "    name = [string]$_.TaskName;"
    "    path = [string]$_.TaskPath;"
    "    state = [string]$_.State;"
    "    actions = (($_.Actions | ForEach-Object {"
    "      (([string]$_.Execute) + ' ' + ([string]$_.Arguments)).Trim()"
    "    }) -join '; ')"
    "  }"
    "};"
    "if ($tasks -eq $null) { '[]' } else { ConvertTo-Json -InputObject @($tasks) -Compress }"
)


def parse_logon_tasks_json(text: str) -> List[Dict[str, str]]:
    """解析 PowerShell 输出的 JSON；坏输出或空输出返回空列表，不抛异常。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    data, error = parse_json_text(
        raw,
        max_bytes=2 * 1024 * 1024,
        max_depth=8,
        prefix="登录任务 JSON 解析失败：",
    )
    if error:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    rows: List[Dict[str, str]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        rows.append(
            {
                "name": name,
                "path": str(entry.get("path") or "\\"),
                "state": str(entry.get("state") or ""),
                "actions": str(entry.get("actions") or ""),
            }
        )
    return rows


def scan_logon_tasks() -> Tuple[List[Dict[str, str]], Optional[str]]:
    """只读调用 Get-ScheduledTask；非 Windows、超时或失败均返回空 + 提示。"""
    if sys.platform != "win32":
        return [], "仅 Windows 支持读取登录任务"
    try:
        powershell = str(trusted_powershell_path())
    except OSError as exc:
        return [], f"读取登录任务失败：{exc}"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _PS_LOGON_TASKS,
            ],
            capture_output=True,
            timeout=8,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"读取登录任务失败：{exc}"
    stdout = completed.stdout.decode("utf-8-sig", errors="replace")
    if completed.returncode != 0 and not stdout.strip():
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        return [], f"读取登录任务失败：{stderr[:120] or '未知错误'}"
    return parse_logon_tasks_json(stdout), None


# ----------------------------------------------------------------------
# 管理器
# ----------------------------------------------------------------------
class StartupManager:
    """扫描与切换启动项；所有写操作都可逆并返回给用户看的结果文字。"""

    def __init__(
        self,
        manifest_path: Optional[Path] = None,
        disabled_dir: Optional[Path] = None,
        user_folder: Optional[Path] = None,
        common_folder: Optional[Path] = None,
        registry: Optional[RegistryBackend] = None,
        task_provider: Optional[Callable[[], Tuple[List[Dict[str, str]], Optional[str]]]] = None,
        process_provider: Optional[ProcessProvider] = None,
        boot_time_provider: Optional[BootTimeProvider] = None,
        startup_time_provider: Optional[StartupTimeProvider] = None,
    ) -> None:
        self.manifest_path = Path(manifest_path or datadir.startup_path())
        self.disabled_dir = Path(disabled_dir or datadir.startup_disabled_dir())
        self.user_folder = Path(user_folder or user_startup_dir())
        self.common_folder = Path(common_folder or common_startup_dir())
        self.registry = registry or WinRegistryBackend()
        self.task_provider = task_provider or scan_logon_tasks
        # AP84：只读影响评估的采样入口，可在测试中注入；不执行扫描到的命令。
        self.process_provider = process_provider
        self.boot_time_provider = boot_time_provider
        self.startup_time_provider = startup_time_provider

    # ---- 扫描 ----
    def scan(self, include_tasks: bool = True) -> StartupScan:
        items: List[StartupItem] = []
        warnings: List[str] = []
        items.extend(self._scan_run(warnings))
        items.extend(self._scan_folders(warnings))
        if include_tasks:
            items.extend(self._scan_tasks(warnings))
        try:
            impacts = collect_startup_impact(
                items,
                process_provider=self.process_provider,
                boot_time_provider=self.boot_time_provider,
                startup_time_provider=self.startup_time_provider,
            )
        except Exception:  # noqa: BLE001 - 影响评估失败不能阻断只读扫描
            impacts = {}
        return StartupScan(items=items, warnings=warnings, impacts=impacts)

    def _scan_run(self, warnings: List[str]) -> List[StartupItem]:
        rows: List[StartupItem] = []
        label = SOURCE_LABELS
        for loc in RUN_LOCATIONS:
            try:
                entries = self.registry.enum_strings(loc.root, loc.run_key)
            except Exception as exc:  # noqa: BLE001 - 注册表异常按提示返回
                warnings.append(f"{label[loc.source]} 读取失败：{exc}")
                continue
            for name, command in entries:
                try:
                    approved = self.registry.query_binary(loc.root, loc.approved_key, name)
                except Exception:  # noqa: BLE001 - 状态读不到按启用处理
                    approved = None
                protected = loc.source == SOURCE_RUN_HKCU and name == VALUE_NAME
                note = "请在「设置 → 运行 → 开机自启」中管理" if protected else ""
                rows.append(
                    StartupItem(
                        id=f"run:{loc.source}:{name}",
                        source=loc.source,
                        source_label=label[loc.source],
                        name=name,
                        command=command,
                        location=f"{loc.root}\\{loc.run_key}",
                        enabled=not mark_disabled(approved),
                        can_toggle=not protected,
                        note=note,
                    )
                )
        rows.sort(key=lambda item: (item.source, item.name.casefold()))
        return rows

    def _scan_folders(self, warnings: List[str]) -> List[StartupItem]:
        try:
            manifest = self._load_manifest()
        except OSError as exc:
            manifest = {}
            warnings.append(f"读取启动项记录失败：{exc}")
        folders = (
            FolderLocation(SOURCE_FOLDER_USER, self.user_folder),
            FolderLocation(SOURCE_FOLDER_COMMON, self.common_folder),
        )
        rows: List[StartupItem] = []
        for loc in folders:
            if not _plain_dir(loc.path):
                continue
            try:
                children = sorted(loc.path.iterdir(), key=lambda p: p.name.casefold())
            except OSError as exc:
                warnings.append(f"{SOURCE_LABELS[loc.source]} 读取失败：{exc}")
                continue
            for child in children:
                if child.name.casefold() == "desktop.ini":
                    continue
                try:
                    child_info = safe_fs.lstat_no_follow(child)
                except (OSError, ValueError, safe_fs.SafePathError):
                    continue
                if (
                    stat.S_ISLNK(child_info.st_mode)
                    or bool(getattr(child_info, "st_file_attributes", 0) & 0x400)
                    or not stat.S_ISREG(child_info.st_mode)
                ):
                    continue
                if not _plain_regular_file(child):
                    continue
                key = _path_key(child)
                record = manifest.get(key)
                # 记录说已禁用但原位置又出现同名文件（手动放回 / 恢复失败）：
                # 以磁盘事实为准，按启用展示并提示记录已过期。
                if record is not None:
                    warnings.append(f"启动项记录已过期（原位置仍有文件）：{child}")
                rows.append(
                    StartupItem(
                        id=_folder_item_id(loc.source, child.name),
                        source=loc.source,
                        source_label=SOURCE_LABELS[loc.source],
                        name=child.name,
                        command=str(child),
                        location=str(loc.path),
                        enabled=True,
                        can_toggle=True,
                    )
                )
        # 被我们移到禁用区的条目也要列出来，否则界面上看不到、也无法一键恢复。
        for key, record in sorted(manifest.items()):
            original_text = str(record.get("original") or key)
            try:
                original = safe_fs.absolute_local_path(original_text)
            except (ValueError, safe_fs.SafePathError):
                if len(warnings) < 12:
                    warnings.append("启动项记录包含非法原始路径，已忽略")
                continue
            source = self._folder_source_for(original)
            if source is None:
                continue
            folder = self.user_folder if source == SOURCE_FOLDER_USER else self.common_folder
            if not _lexical_child(original, folder, original.name):
                continue
            if _exists_no_follow(original):
                continue
            rows.append(
                StartupItem(
                    id=_folder_item_id(source, original.name),
                    source=source,
                    source_label=SOURCE_LABELS[source],
                    name=original.name,
                    command=str(original),
                    location=str(original.parent),
                    enabled=False,
                    can_toggle=True,
                    note="已由 RamC 移至禁用区，原文件保留",
                )
            )
        rows.sort(key=lambda item: (item.source, item.name.casefold()))
        return rows

    def _folder_source_for(self, path: Path) -> Optional[str]:
        parent = _norm(path.parent)
        if parent == _norm(self.user_folder):
            return SOURCE_FOLDER_USER
        if parent == _norm(self.common_folder):
            return SOURCE_FOLDER_COMMON
        return None

    def _scan_tasks(self, warnings: List[str]) -> List[StartupItem]:
        rows: List[StartupItem] = []
        try:
            tasks, error = self.task_provider()
        except Exception as exc:  # noqa: BLE001 - 任务查询失败不影响其他启动项
            tasks, error = [], f"读取登录任务失败：{exc}"
        if error:
            warnings.append(error)
        for task in tasks:
            name = str(task.get("name") or "").strip()
            if not name:
                continue
            path = str(task.get("path") or "\\")
            state = str(task.get("state") or "").strip() or "Unknown"
            rows.append(
                StartupItem(
                    id=f"task:{path}{name}",
                    source=SOURCE_TASK,
                    source_label=SOURCE_LABELS[SOURCE_TASK],
                    name=name,
                    command=str(task.get("actions") or ""),
                    location=f"{path}{name}",
                    enabled=state.casefold() != "disabled",
                    can_toggle=False,
                    note=f"状态：{state} · 任务计划程序只读",
                )
            )
        rows.sort(key=lambda item: (item.location.casefold(), item.name.casefold()))
        return rows

    # ---- 切换 ----
    def set_enabled(self, item: StartupItem, enabled: bool) -> Tuple[bool, str]:
        if not item.can_toggle:
            return False, "该项由系统管理，本页只读"
        if item.source in _RUN_BY_SOURCE:
            return self._set_run_enabled(item, enabled)
        if item.source in (SOURCE_FOLDER_USER, SOURCE_FOLDER_COMMON):
            return self._set_folder_enabled(item, enabled)
        return False, "未知的启动项类型"

    def _set_run_enabled(self, item: StartupItem, enabled: bool) -> Tuple[bool, str]:
        loc = _RUN_BY_SOURCE[item.source]
        try:
            if enabled:
                self.registry.delete_value(loc.root, loc.approved_key, item.name)
                return True, f"已恢复启动项「{item.name}」"
            self.registry.set_binary(loc.root, loc.approved_key, item.name, DISABLED_BYTES)
            return True, f"已禁用启动项「{item.name}」（原 Run 项保留，可随时恢复）"
        except Exception as exc:  # noqa: BLE001 - 权限不足等把原因交给用户
            return False, f"切换「{item.name}」失败：{exc}"

    def _folder_path(self, item: StartupItem) -> Optional[Path]:
        folder = self.user_folder if item.source == SOURCE_FOLDER_USER else self.common_folder
        if item.id != _folder_item_id(item.source, item.name):
            return None
        candidate = Path(item.location) / item.name
        if _norm(candidate.parent) != _norm(folder):
            return None
        return candidate

    def _set_folder_enabled(self, item: StartupItem, enabled: bool) -> Tuple[bool, str]:
        path = self._folder_path(item)
        if path is None:
            return False, "启动项路径校验失败，未做任何修改"
        return (
            self._restore_folder(path, item.name)
            if enabled
            else self._disable_folder(path, item.name)
        )

    def _disable_folder(self, path: Path, name: str) -> Tuple[bool, str]:
        try:
            path_abs = safe_fs.absolute_local_path(path)
        except (ValueError, safe_fs.SafePathError):
            return False, "启动项路径校验失败，未做任何修改"
        source = self._folder_source_for(path_abs)
        folder = self.user_folder if source == SOURCE_FOLDER_USER else self.common_folder
        if source is None or not _lexical_child(path_abs, folder, name):
            return False, "启动项路径校验失败，未做任何修改"
        try:
            path_info = safe_fs.lstat_no_follow(path_abs)
        except FileNotFoundError:
            return False, f"「{name}」已不在原位置"
        except (OSError, ValueError, safe_fs.SafePathError):
            return False, f"「{name}」路径不可访问"
        if (
            stat.S_ISLNK(path_info.st_mode)
            or bool(getattr(path_info, "st_file_attributes", 0) & 0x400)
            or not stat.S_ISREG(path_info.st_mode)
        ):
            return False, f"「{name}」不是普通文件，未做任何修改"
        if not _plain_regular_file(path_abs):
            return False, f"「{name}」路径经过重解析点，未做任何修改"
        try:
            manifest = self._load_manifest()
        except OSError as exc:
            return False, f"读取启动项记录失败：{exc}"
        key = _path_key(path_abs)
        if key in manifest:
            # 原位置文件仍然存在，说明旧禁用记录已过期（用户手动放回或恢复中途
            # 失败后残留）。清掉旧记录继续本次禁用，不能永远卡在「已禁用」。
            manifest.pop(key, None)
        try:
            sig_size, sig_hash = _file_signature(path_abs)
        except (OSError, ValueError, safe_fs.SafePathError) as exc:
            return False, f"读取「{name}」失败：{exc}"
        try:
            disabled_root = safe_fs.ensure_plain_dir(self.disabled_dir, mode=0o700)
            digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
            target = disabled_root / f"{digest}__{path_abs.name}"
            if _exists_no_follow(target):
                target = disabled_root / f"{digest}__{int(time.time())}__{path_abs.name}"
            os.rename(str(path_abs), str(target))
        except (OSError, ValueError, safe_fs.SafePathError) as exc:
            return False, f"移动「{name}」失败：{exc}"
        manifest[key] = {
            "original": str(path_abs),
            "moved_to": str(target),
            "ts": time.time(),
            "name": path_abs.name,
            "size": sig_size,
            "sha256": sig_hash,
        }
        try:
            self._save_manifest(manifest)
        except OSError as exc:
            # 记录写不进去就把文件搬回原处，不能留下「移走了但恢复不了」的状态。
            with contextlib.suppress(OSError):
                os.rename(str(target), str(path_abs))
            return False, f"写入启动项记录失败：{exc}"
        return True, f"已禁用启动文件夹条目「{name}」（文件保留在禁用区，可恢复）"

    def _restore_folder(self, path: Path, name: str) -> Tuple[bool, str]:
        try:
            path_abs = safe_fs.absolute_local_path(path)
        except (ValueError, safe_fs.SafePathError):
            return False, f"「{name}」的启动项路径不合法，已拒绝恢复"
        source = self._folder_source_for(path_abs)
        folder = self.user_folder if source == SOURCE_FOLDER_USER else self.common_folder
        if source is None or not _lexical_child(path_abs, folder, name):
            return False, f"「{name}」的启动项路径不合法，已拒绝恢复"
        key = _path_key(path_abs)
        try:
            manifest = self._load_manifest()
        except OSError as exc:
            return False, f"读取启动项记录失败：{exc}"
        record = manifest.get(key)
        if record is None:
            return False, f"找不到「{name}」的禁用记录"
        raw_moved = str(record.get("moved_to") or "").strip()
        if not raw_moved:
            return False, f"「{name}」的禁用记录缺少备份路径，已拒绝恢复"
        # 先做本地绝对路径校验（拒绝 UNC / 设备命名空间 / ADS / 相对路径），
        # 再做词法归属 disabled_dir 校验，最后才触碰文件系统。
        try:
            moved = safe_fs.absolute_local_path(raw_moved)
            disabled_root = safe_fs.absolute_local_path(self.disabled_dir)
        except (ValueError, safe_fs.SafePathError):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        if not _lexical_child(moved, disabled_root, moved.name):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        if not _plain_dir(disabled_root) or not _plain_dir(path_abs.parent):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        try:
            moved_info = safe_fs.lstat_no_follow(moved)
        except FileNotFoundError:
            return False, f"「{name}」的备份文件不存在：{moved}"
        except (OSError, ValueError, safe_fs.SafePathError):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        if (
            stat.S_ISLNK(moved_info.st_mode)
            or bool(getattr(moved_info, "st_file_attributes", 0) & 0x400)
            or not stat.S_ISREG(moved_info.st_mode)
        ):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        if not _plain_regular_file(moved):
            return False, f"「{name}」的禁用记录路径不合法，已拒绝恢复"
        # 清单完整性绑定：新格式记录原名 / 大小 / SHA-256，篡改或替换禁用区
        # 文件都会与记录不一致而拒绝恢复；旧格式无这些字段时仍限制在禁用区内。
        recorded_name = record.get("name")
        if recorded_name is not None and str(recorded_name) != path_abs.name:
            return False, f"「{name}」的禁用记录与文件名不一致，已拒绝恢复"
        try:
            if record.get("size") is not None and int(record["size"]) != int(moved_info.st_size):
                return False, f"「{name}」的备份文件大小与记录不一致，已拒绝恢复"
            recorded_hash = record.get("sha256")
            if recorded_hash is not None:
                _size, actual_hash = _file_signature(moved)
                if str(recorded_hash).casefold() != actual_hash.casefold():
                    return False, f"「{name}」的备份文件校验失败，已拒绝恢复"
        except (OSError, TypeError, ValueError, safe_fs.SafePathError):
            return False, f"「{name}」的备份文件无法校验，已拒绝恢复"
        if _exists_no_follow(path_abs):
            return False, f"原位置已存在「{name}」，未覆盖"
        try:
            os.rename(str(moved), str(path_abs))
        except OSError as exc:
            return False, f"恢复「{name}」失败：{exc}"
        del manifest[key]
        try:
            self._save_manifest(manifest)
        except OSError as exc:
            # 记录没删掉就搬回禁用区，保持记录与磁盘一致。
            with contextlib.suppress(OSError):
                os.rename(str(path_abs), str(moved))
            return False, f"写入启动项记录失败：{exc}"
        return True, f"已恢复启动项「{name}」"

    def restore_all(self, items: Sequence[StartupItem]) -> Tuple[int, int, List[str]]:
        """恢复当前列表里所有「已禁用且可切换」的项，返回（成功数、失败数、消息）。"""
        target = [item for item in items if not item.enabled and item.can_toggle]
        if not target:
            return 0, 0, ["没有可恢复的启动项"]
        ok_count = 0
        fail_count = 0
        messages: List[str] = []
        for item in target:
            ok, message = self.set_enabled(item, True)
            if ok:
                ok_count += 1
            else:
                fail_count += 1
            messages.append(message)
        return ok_count, fail_count, messages

    # ---- 自管清单（启动文件夹禁用记录） ----
    def _load_manifest(self) -> Dict[str, Dict[str, Any]]:
        """读取禁用清单；只有“确实不存在”才返回空。

        AP136（L-3）：权限拒绝 / 路径不安全 / 内容损坏都显式抛 OSError，调用方
        据此中止禁用或恢复，绝不把读失败当成空清单再覆盖写回丢掉旧记录。
        """
        try:
            path = safe_fs.absolute_local_path(self.manifest_path)
        except (ValueError, safe_fs.SafePathError) as exc:
            raise OSError(f"启动项清单路径不安全：{exc}") from exc
        try:
            data = safe_fs.read_bounded_no_follow(path, 512 * 1024)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, safe_fs.SafePathError) as exc:
            raise OSError(f"读取启动项清单失败：{exc}") from exc
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise OSError(f"启动项清单编码损坏：{exc}") from exc
        raw, error = parse_json_text(
            text,
            max_bytes=512 * 1024,
            max_depth=8,
            prefix="启动项清单读取失败：",
        )
        if error or not isinstance(raw, dict):
            raise OSError(f"启动项清单损坏，已拒绝覆盖：{error or '顶层不是对象'}")
        entries = raw.get("disabled")
        if not isinstance(entries, dict):
            raise OSError("启动项清单损坏：缺少 disabled 对象")
        result: Dict[str, Dict[str, Any]] = {}
        for key, value in entries.items():
            if isinstance(key, str) and isinstance(value, dict):
                result[key] = value
        return result

    def _save_manifest(self, entries: Dict[str, Dict[str, Any]]) -> None:
        path = safe_fs.absolute_local_path(self.manifest_path)
        safe_fs.ensure_plain_dir(path.parent, mode=0o700)
        payload = json.dumps({"version": 1, "disabled": entries}, ensure_ascii=False, indent=2)
        safe_fs.write_new_atomic_no_follow(path, payload, mode=0o600)


def summarize(items: Iterable[StartupItem]) -> Dict[str, int]:
    """给界面统计卡用的计数。"""
    counts = {"total": 0, "enabled": 0, "disabled": 0, "readonly": 0}
    for item in items:
        counts["total"] += 1
        if item.enabled:
            counts["enabled"] += 1
        else:
            counts["disabled"] += 1
        if not item.can_toggle:
            counts["readonly"] += 1
    return counts
