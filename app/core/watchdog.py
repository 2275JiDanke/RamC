"""watchdog.py - 睡眠/休眠唤醒后的「唤醒守护」（Windows 任务计划程序）。

为什么需要它：
  v0.38.0 的现场证据（用户反馈「电脑睡了一觉回来，托盘图标没了」）里，进程是
  突然消失的：没有未捕获异常、没有 WER 崩溃记录、没有 `last_crash.json`，
  日志在待机开始前戛然而止。同一时间段系统日志里有一条 Winlogon 1002
  「外壳程序意外停止，userinit.exe 被重新启动」——现代待机（S0）期间外壳重启，
  有些桌面程序会被系统直接结束（TerminateProcess），程序自己拦不住。

  既然拦不住，就反过来做「回来」：
    1. 登记一个任务计划任务 `RamC WakeGuard`，触发器订阅系统日志
       Kernel-Power 的 507（退出现代待机）/ 107（从睡眠或休眠恢复），
       恢复后延迟 6 秒执行 `<当前 exe> --recover`；
    2. 程序还在：`--recover` 只通过单实例管道发 `resume`，让已有实例复核托盘
       图标并立刻补扫一轮，不弹窗口；
    3. 程序被杀了：`--recover` 直接隐藏启动回托盘，并弹一条气泡说明来由。

为什么不在程序里守一个常驻子进程：项目一直在压自身后台占用，多一个常驻进程
不划算；任务计划由系统调度，程序不在时它也不占内存。

边界（刻意不做的事）：
  - 用户从托盘「退出」时写 `user_quit.flag`（见 app/session.py），守护拉起的
    `--recover` 看到标记就静默退出——不擅自把用户主动关掉的程序复活；正常启动
    会清掉标记。
  - 源码运行（非打包）不登记任务：`sys.executable` 是共用的 python.exe，
    没有意义还容易污染。
  - 任务只对当前用户、交互会话（LogonType InteractiveToken）生效，不需要管理员。

不依赖 Qt；`schtasks` 调用集中在 `_run_schtasks`，单测里替换它即可。
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional, Sequence, Tuple
from xml.sax.saxutils import escape as _xml_escape
from xml.sax.saxutils import unescape as _xml_unescape

from ..log import get_logger
from . import datadir, winpath

logger = get_logger("watchdog")

TASK_NAME = "RamC WakeGuard"
RECOVER_FLAG = "--recover"
# 恢复后延迟几秒再拉起：给外壳（explorer / 托盘区）一点时间把通知区域准备好
DELAY_SECONDS = 6

# 订阅系统日志：507 = Modern Standby 退出；107 = 从睡眠/休眠恢复
_SUBSCRIPTION = (
    "<QueryList><Query Id=\"0\" Path=\"System\"><Select Path=\"System\">"
    "*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] "
    "and (EventID=507 or EventID=107)]]"
    "</Select></Query></QueryList>"
)


def _windows() -> bool:
    return sys.platform == "win32"


def current_exe() -> str:
    """打包版 exe 的完整路径；源码运行返回空串（守护只对打包版有意义）。"""
    if not getattr(sys, "frozen", False):
        return ""
    return sys.executable


def current_user() -> str:
    """任务计划的用户标识，形如 `DESKTOP-XXX\\user`。"""
    domain = os.environ.get("USERDOMAIN") or ""
    user = os.environ.get("USERNAME") or ""
    if domain and user:
        return f"{domain}\\{user}"
    return user or domain


def _same_path(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.normpath(a)) == os.path.normcase(
        os.path.normpath(b)
    )


def _run_schtasks(args: Sequence[str]) -> Tuple[int, str, str]:
    """执行受信 System32 schtasks.exe，返回 (退出码, stdout, stderr)；不抛异常。"""
    try:
        exe = str(winpath.trusted_system_tool("schtasks.exe"))
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except Exception as exc:  # noqa: BLE001 - 超时 / 找不到受信 schtasks 都按失败返回
        return 1, "", str(exc)


def _task_arguments() -> str:
    """唤醒守护拉起参数：--recover 加便携 --data-dir（与自启项一致）。"""
    return subprocess.list2cmdline([RECOVER_FLAG, *datadir.cli_args()])


def build_task_xml(exe_path: str, user: str) -> str:
    """生成任务计划 XML（UTF-16 写盘后交给 `schtasks /Create /XML`）。"""
    command = _xml_escape(exe_path)
    arguments = _xml_escape(_task_arguments())
    author = _xml_escape(user)
    subscription = _xml_escape(_SUBSCRIPTION)
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\r\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\n'
        "  <RegistrationInfo>\r\n"
        f"    <Author>{author}</Author>\r\n"
        "    <Description>RamC 唤醒守护：睡眠/休眠恢复后若程序已被系统关闭，"
        "会自动拉回托盘。</Description>\r\n"
        "  </RegistrationInfo>\r\n"
        "  <Triggers>\r\n"
        "    <EventTrigger>\r\n"
        "      <Enabled>true</Enabled>\r\n"
        f"      <Subscription>{subscription}</Subscription>\r\n"
        f"      <Delay>PT{DELAY_SECONDS}S</Delay>\r\n"
        "    </EventTrigger>\r\n"
        "  </Triggers>\r\n"
        "  <Principals>\r\n"
        '    <Principal id="Author">\r\n'
        f"      <UserId>{author}</UserId>\r\n"
        "      <LogonType>InteractiveToken</LogonType>\r\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\r\n"
        "    </Principal>\r\n"
        "  </Principals>\r\n"
        "  <Settings>\r\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\r\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\r\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\r\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\r\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\r\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\r\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\r\n"
        "    <Enabled>true</Enabled>\r\n"
        "    <Hidden>false</Hidden>\r\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\r\n"
        "    <WakeToRun>false</WakeToRun>\r\n"
        "    <ExecutionTimeLimit>PT1M</ExecutionTimeLimit>\r\n"
        "    <Priority>7</Priority>\r\n"
        "  </Settings>\r\n"
        '  <Actions Context="Author">\r\n'
        "    <Exec>\r\n"
        f"      <Command>{command}</Command>\r\n"
        f"      <Arguments>{arguments}</Arguments>\r\n"
        "    </Exec>\r\n"
        "  </Actions>\r\n"
        "</Task>\r\n"
    )


def _registered_task() -> Tuple[str, Optional[str]]:
    """一次查询同时解析 Command 与 Arguments；任务不存在时返回 ("", None)。"""
    code, out, _ = _run_schtasks(["/Query", "/TN", TASK_NAME, "/XML"])
    if code != 0 or not out:
        return "", None
    cmd_match = re.search(r"<Command>(.*?)</Command>", out, re.S)
    if not cmd_match:
        return "", None
    command = _xml_unescape(cmd_match.group(1)).strip()
    arg_match = re.search(r"<Arguments>(.*?)</Arguments>", out, re.S)
    arguments = _xml_unescape(arg_match.group(1)).strip() if arg_match else None
    return command, arguments


def registered_command() -> str:
    """读出已登记任务的可执行文件路径；任务不存在或查询失败返回空串。"""
    return _registered_task()[0]


def registered_arguments() -> Optional[str]:
    """读出已登记任务的参数；查询结果不含 Arguments 时返回 None（旧任务/精简输出）。"""
    return _registered_task()[1]


def _create(exe_path: str, user: str) -> bool:
    """用 XML 覆盖创建任务；返回是否成功。临时 XML 使用独占随机文件并在用后删除。"""
    tmp: Optional[Path] = None
    try:
        handle, tmp_name = tempfile.mkstemp(
            prefix="ramc_wakeguard_", suffix=".xml"
        )
        tmp = Path(tmp_name)
        # Task Scheduler 的 XML 导入认 UTF-16；声明也是 UTF-16，写盘保持一致
        with os.fdopen(handle, "w", encoding="utf-16") as stream:
            stream.write(build_task_xml(exe_path, user))
            stream.flush()
        logger.debug("唤醒守护任务 XML 临时文件：%s", tmp)
        code, _, _ = _run_schtasks(["/Create", "/TN", TASK_NAME, "/XML", str(tmp), "/F"])
        return code == 0
    except Exception as exc:  # noqa: BLE001 - 写临时文件失败按登记失败处理
        logger.debug("创建唤醒守护任务失败：%s", exc)
        return False
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def sync(enabled: bool) -> str:
    """让唤醒守护任务与设置一致。返回给人看的修正说明，无改动返回空串。

    `enabled` 跟随「开机自动启动」：关闭后不留任何计划任务，避免用户关了自启
    却还被守护偷偷拉起来。幂等、永不抛异常。
    """
    if not _windows():
        return ""
    exe = current_exe()
    if not exe:
        # 源码运行：不登记任务，也不去动系统里可能已有的任务
        return ""
    try:
        have, have_args = _registered_task()
        if not enabled:
            if not have:
                return ""
            code, _, _ = _run_schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
            return "已移除唤醒守护任务" if code == 0 else ""
        expected_args = _task_arguments()
        if have and _same_path(have, exe) and (have_args is None or have_args == expected_args):
            return ""
        ok = _create(exe, current_user())
        if not ok:
            return ""
        return "已登记唤醒守护任务" if not have else "已把唤醒守护更新为当前版本"
    except Exception:  # noqa: BLE001 - 守护同步失败不能影响启动
        return ""


def describe() -> Tuple[str, bool]:
    """设置页状态行：(文字, 是否已就绪)。"""
    if not _windows():
        return ("唤醒守护：仅 Windows 可用", False)
    if not current_exe():
        return ("唤醒守护：仅打包版可用", False)
    have = registered_command()
    if not have:
        return ("唤醒守护：未登记（启动时会自动登记）", False)
    if _same_path(have, current_exe()):
        return ("唤醒守护：已就绪（睡眠恢复后自动拉回）", True)
    return ("唤醒守护：指向旧版本，启动时会自动更新", False)


def remove() -> bool:
    """直接删除任务（排查 / 卸载用）；任务不存在也算成功。"""
    if not _windows():
        return False
    if not registered_command():
        return True
    code, _, _ = _run_schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    return code == 0


def run_now() -> bool:
    """立刻触发一次任务（真机验证 / 排查用）。"""
    if not _windows():
        return False
    code, _, _ = _run_schtasks(["/Run", "/TN", TASK_NAME])
    return code == 0


def task_xml_path_hint() -> Optional[str]:
    """兼容旧排查入口：临时 XML 已改为 random mkstemp 并即时删除，没有固定路径。"""
    return None