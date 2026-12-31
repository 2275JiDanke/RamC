"""管理员权限相关：检测当前是否提权，以及以管理员身份重启自身。

为什么要提权：L2（Standby / EmptyWorkingSet）要对别的进程调用
OpenProcess(PROCESS_SET_QUOTA)，普通权限会被“拒绝访问”，所以需要
UAC 提权后的实例来跑深度清理。

本模块不依赖 PySide6，只做进程级操作，方便被无界面脚本复用。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from . import datadir
from .memory import is_admin

__all__ = ["is_admin", "current_target", "relaunch_as_admin", "relaunch_plain"]

# ShellExecuteW 返回值 <= 32 表示失败（微软文档约定）
_SHELL_SUCCESS_MIN = 32
# 重启后应回到正常前台界面：一次性启动模式不再带给新实例
_DROP_ON_RELAUNCH = {"--autostart", "--recover"}


def _relaunch_args() -> list[str]:
    """重启 / 提权后要带过去的参数：保留 --data-dir 等，去掉一次性模式开关。

    `--data-dir` 相对路径在这里统一转成绝对路径：提权后的新实例工作目录可能
    不同，原样传相对路径会读到另一个数据目录（见 0.45 安全审查 SEC-4/B3）。
    """
    args = [item for item in sys.argv[1:] if item.lower() not in _DROP_ON_RELAUNCH]
    normalized: list[str] = []
    index = 0
    while index < len(args):
        item = args[index]
        lower = item.lower()
        if lower in ("--data-dir", "-data-dir") and index + 1 < len(args):
            resolved = datadir.normalize_path(args[index + 1])
            normalized.append(item)
            normalized.append(str(resolved) if resolved is not None else args[index + 1])
            index += 2
            continue
        if lower.startswith("--data-dir=") or lower.startswith("-data-dir="):
            name, _, raw = item.partition("=")
            resolved = datadir.normalize_path(raw)
            normalized.append(f"{name}={resolved}" if resolved is not None else item)
            index += 1
            continue
        normalized.append(item)
        index += 1
    return normalized


def _relaunch_argv() -> list[str]:
    """返回重新拉起自身用的参数列表（argv[0] 为绝对可执行文件路径）。"""
    args = _relaunch_args()
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]

    exe = sys.executable
    candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(candidate):
        exe = candidate
    argv0 = sys.argv[0] if sys.argv else ""
    # 只有真正的 .py 入口才作为脚本传给 pythonw；通过 ramc 等
    # 控制台入口脚本（argv[0] 是 exe/启动器名）启动时不能再把它当脚本。
    if argv0.lower().endswith(".py"):
        return [exe, os.path.abspath(argv0), *args]
    return [exe, *args]


def current_target() -> tuple[str, str]:
    """返回 (可执行文件, 参数字符串)，用于重新拉起当前程序 / 提权。

    打包后 sys.executable 就是 exe；源码运行时用 pythonw.exe 拉脚本，
    避免重启后多一个黑色控制台窗口。参数用 subprocess.list2cmdline 统一加引号，
    保留 --data-dir 等启动参数（便携模式提权后仍读同一份数据目录）。
    """
    argv = _relaunch_argv()
    return argv[0], subprocess.list2cmdline(argv[1:])


def relaunch_plain() -> tuple[bool, str]:
    """以当前权限重新启动自身（恢复备份后用），返回 (是否已发起, 提示文案)。"""
    try:
        subprocess.Popen(_relaunch_argv(), close_fds=True)
    except OSError as exc:  # pragma: no cover - 依赖系统环境
        return False, f"重启失败：{exc}"
    return True, "已重新启动 RamC"


def relaunch_as_admin() -> tuple[bool, str]:
    """请求以管理员身份重新启动，返回 (是否已发起, 提示文案)。

    返回 True 只代表 UAC 已弹出且系统接受了请求，不代表用户点了“是”；
    所以调用方应在本函数返回 True 后退出当前实例，否则会出现两个窗口。
    """
    if os.name != "nt":
        return False, "仅 Windows 支持以管理员身份重启"
    if is_admin():
        return False, "当前已经是管理员权限"

    exe, params = current_target()
    try:
        result = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            exe,
            params,
            None,
            1,  # SW_SHOWNORMAL
        )
    except Exception as exc:  # pragma: no cover - 依赖系统环境
        return False, f"提权调用失败：{exc}"

    if int(result) <= _SHELL_SUCCESS_MIN:
        # 常见：5 = 用户取消 UAC，2 = 文件不存在
        code = int(result)
        hint = "（用户取消了 UAC 授权）" if code == 5 else ""
        return False, f"提权未启动，错误码 {code}{hint}"
    return True, "已请求管理员权限，确认 UAC 后将自动重启"
