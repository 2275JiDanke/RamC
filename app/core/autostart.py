"""autostart.py - Windows 开机自启（HKCU Run 项）的读写与启动自愈。

为什么单独抽一层：
  原来只有一个 `settings._set_run_at_startup()`，只在用户拨开关那一刻写一次
  注册表。它带来两个真实故障：

  1. **升级后路径失效**：Run 项写的是当时那个 exe 的完整路径（如
     `release\\v0.35.0\\RamC-0.35.0.exe`）。发行版只保留最新一版目录，
     旧目录删掉后 Run 项还指着已不存在的文件，Windows 开机就静默失败——
     用户勾了「开机自动启动」，开机却没动静。
  2. **被系统标成禁用**：任务管理器「启动应用」里关掉过这一项，或 Windows 记了
     「用户禁过它」，会写到 `Explorer\\StartupApproved\\Run`；只重写 Run 项不够，
     这个标记还在就依然不会启动。

  所以每次启动都做一次自愈（`sync_autostart`）：路径不对就改回当前 exe，
  被标禁用就清掉标记，配置关掉但注册表还留着就删掉。全部幂等，失败不阻断启动。

不依赖 Qt，方便单测里替换 `_reg()` 返回假注册表。
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, List, Optional, Tuple

from . import datadir

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "RamC"


def _reg() -> Any:
    """返回 winreg 模块；非 Windows 返回 None（调用方据此走「不支持」分支）。"""
    if sys.platform != "win32":
        return None
    import winreg

    return winreg


def current_command() -> str:
    """当前运行方式对应的开机自启命令行（便携 --data-dir 一并保留）。"""
    extra = datadir.cli_args()
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([sys.executable, "--autostart", *extra])
    python_dir = sys.executable.rsplit("\\", 1)[0]
    pythonw = os.path.join(python_dir, "pythonw.exe")
    script = sys.argv[0] if sys.argv else ""
    if script.lower().endswith(".py"):
        # 登录时 cwd 是系统目录，相对脚本路径会找不到 main.py；必须写绝对路径
        return subprocess.list2cmdline([pythonw, os.path.abspath(script), "--autostart", *extra])
    return subprocess.list2cmdline([sys.executable, "--autostart", *extra])


def command_exe_path(command: str) -> str:
    """从 Run 项的命令行里取出可执行文件路径（带引号、不带引号都认）。"""
    text = str(command or "").strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    lower = text.lower()
    idx = lower.find(".exe")
    if idx >= 0:
        return text[: idx + 4].strip()
    return text.split(" ", 1)[0]


def _split_command_args(command: str) -> List[str]:
    """把 Windows 命令行拆成参数（支持双引号包裹的路径，保留路径中的反斜杠）。"""
    args: List[str] = []
    current: List[str] = []
    in_quotes = False
    for ch in str(command or ""):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch.isspace() and not in_quotes:
            if current:
                args.append("".join(current))
                current = []
        else:
            current.append(ch)
    if current:
        args.append("".join(current))
    return args


def _command_script_path(command: str, exe: str) -> Optional[str]:
    """源码模式命令里 python(w).exe 后面的 .py 脚本路径；不是脚本启动返回 None。"""
    if os.path.basename(exe).lower() not in ("python.exe", "pythonw.exe"):
        return None
    args = _split_command_args(command)
    if len(args) < 2:
        return None
    script = args[1]
    if script.startswith("-") or not script.lower().endswith(".py"):
        return None
    return script


def command_is_valid(command: str) -> bool:
    path = command_exe_path(command)
    if not path or not os.path.isfile(path):
        return False
    script = _command_script_path(command, path)
    if script is not None:
        return os.path.isfile(script)
    return True


def _read_value(subkey: str, name: str) -> Any:
    reg = _reg()
    if reg is None:
        return None
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, subkey) as key:
            return reg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _write_run(command: str) -> None:
    reg = _reg()
    if reg is None:
        return
    with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_WRITE) as key:
        reg.SetValueEx(key, VALUE_NAME, 0, reg.REG_SZ, command)


def _delete_value(subkey: str, name: str) -> None:
    reg = _reg()
    if reg is None:
        return
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, subkey, 0, reg.KEY_WRITE) as key:
            reg.DeleteValue(key, name)
    except OSError:
        pass


def registered_command() -> Optional[str]:
    value = _read_value(RUN_KEY, VALUE_NAME)
    return str(value) if isinstance(value, str) else None


def approved_bytes() -> Optional[bytes]:
    value = _read_value(APPROVED_KEY, VALUE_NAME)
    return bytes(value) if isinstance(value, (bytes, bytearray)) else None


def mark_disabled(data: Optional[bytes]) -> bool:
    """StartupApproved 里这一项是否被标成「已禁用」。

    Windows 写的是 12 字节：前 4 字节是状态位，02 = 启用、03 = 在任务管理器里
    被关掉（后面 8 字节是时间）。只看最低位：奇数即禁用。
    """
    if not data:
        return False
    return (data[0] & 1) == 1


def set_autostart(enabled: bool) -> str:
    """写入/删除 Run 项。返回给用户看的说明文字，失败时给出原因。"""
    if _reg() is None:
        return "仅 Windows 支持开机自启"
    try:
        if enabled:
            _write_run(current_command())
            # 曾被任务管理器关过的话，只重写路径不够：StartupApproved 里的禁用
            # 标记还在，开机照样不会启动 —— 一并清掉，并明确告诉用户
            if mark_disabled(approved_bytes()):
                _delete_value(APPROVED_KEY, VALUE_NAME)
                return "已启用开机自启（已清除系统禁用标记）"
            return "已启用开机自启"
        _delete_value(RUN_KEY, VALUE_NAME)
        _delete_value(APPROVED_KEY, VALUE_NAME)
        return "已关闭开机自启"
    except Exception as exc:  # noqa: BLE001 - 注册表异常把原因交给用户看
        return f"设置开机自启失败：{exc}"


def sync_autostart(enabled: bool) -> str:
    """启动自愈：让 Run 项与「当前 exe / 配置开关 / 启用标记」三者一致。

    返回做了什么修正（没有改动返回空串），调用方写日志用；永不抛异常。
    """
    if _reg() is None:
        return ""
    try:
        fixed: List[str] = []
        have = registered_command()
        if not enabled:
            if have is not None:
                _delete_value(RUN_KEY, VALUE_NAME)
                _delete_value(APPROVED_KEY, VALUE_NAME)
                fixed.append("已移除与设置不符的开机自启项")
            return "；".join(fixed)
        want = current_command()
        if have != want:
            _write_run(want)
            fixed.append("已把开机自启路径更新为当前版本")
        if mark_disabled(approved_bytes()):
            _delete_value(APPROVED_KEY, VALUE_NAME)
            fixed.append("已恢复被系统禁用标记挡住的自动启动")
        return "；".join(fixed)
    except Exception:  # noqa: BLE001 - 自愈失败不能影响启动
        return ""


def describe() -> Tuple[str, bool]:
    """给设置页显示的一行状态：(文字, Run 项指向的 exe 是否有效)。"""
    if _reg() is None:
        return ("仅 Windows 支持开机自启", False)
    command = registered_command()
    if not command:
        return ("尚未写入开机自启项", False)
    path = command_exe_path(command)
    if command_is_valid(command):
        return (f"已登记：{path}", True)
    return (f"已登记的路径已失效：{path}（程序启动时会自动改回当前版本）", False)


def register_restart() -> bool:
    """向 Windows 登记「异常退出后自动重启」。

    `RegisterApplicationRestart` 是系统自带的崩溃 / 更新后重启机制：进程因
    未处理错误被终止、或关机更新重启后，shell 会用给定命令行重新拉起它。
    这里传 `--recover`：拉起来的实例默认静默回托盘，不发呆也不吓人。

    只对打包版登记：源码运行的命令行是 `python.exe main.py`，重启到的是
    没有 argv[0] 脚本的 Python 解释器。失败静默返回 False。
    """
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return False
    try:
        import ctypes

        # RESTART_NO_CRASH(1) | RESTART_NO_HANG(2) | RESTART_NO_PATCH(4) | RESTART_NO_REBOOT(8)
        # 四个标志都是「不要重启」；要允许崩溃 / 无响应 / 更新安装 / 更新重启后拉起，必须传 0。
        # v0.42.0 及之前误把四个 NO_* 全置位，等于把自动重启彻底关掉了。
        flags = 0
        restart_args = subprocess.list2cmdline(["--recover", *datadir.cli_args()])
        result = int(
            ctypes.windll.kernel32.RegisterApplicationRestart(restart_args, flags)
        )
        return result == 0
    except Exception:  # noqa: BLE001 - 登记失败不影响运行
        return False