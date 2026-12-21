"""schedule_task.py - 定时清理的「计划任务兜底」（Windows 任务计划程序）。

为什么需要它：
  程序自己的定时器只在进程活着时有效。用户关了程序、或者程序被系统结束，
  到点的清理就永远等不到。任务计划由系统调度，程序不在也能把
  `<exe> --scheduled-clean` 拉起来跑一次，跑完即退，不占内存。

边界（刻意不做的事）：
  - 只在打包版登记：源码运行的 `sys.executable` 是共用 python.exe，登记没有意义；
  - 只在用户开启「定时清理」且勾选兜底时登记，关掉就删，不留隐形任务；
  - 任务以当前用户 + 交互令牌运行，不需要管理员，也不会弹 UAC；
  - 命令行走 `--scheduled-clean`，那条路径自己会判断「主程序是否在跑 / 是否在
    电池上 / 是否全屏或锁屏」，这里不重复这些判断。

与 watchdog 的分工：watchdog 管「睡醒后把程序拉回来」，本模块管「到点清理」，
两者各用一个任务名，互不覆盖，也都只在 `schtasks` 一层打交道。
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape as _xml_escape
from xml.sax.saxutils import unescape as _xml_unescape

from ..log import get_logger
from . import datadir, i18n, winpath
from .schedule import MAX_TIMES as _SCHEDULE_MAX_TIMES
from .schedule import normalize_times, parse_hhmm

logger = get_logger("schedule_task")

TASK_NAME = "RamC Scheduled Clean"
SCHEDULED_FLAG = "--scheduled-clean"
# 一个任务挂多个 CalendarTrigger；上限与设置页一致（core.schedule.MAX_TIMES）
MAX_TIMES = _SCHEDULE_MAX_TIMES
# 任务自身允许跑多久：扫一轮 + 清一轮的宽裕值，超时由系统结束
EXECUTION_LIMIT = "PT10M"


def _windows() -> bool:
    return sys.platform == "win32"


def current_exe() -> str:
    """打包版 exe 完整路径；源码运行返回空串（计划任务只对打包版有意义）。"""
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


def task_name() -> str:
    """任务名。便携版按数据目录加指纹，避免和安装版互相覆盖同一个任务。"""
    custom = datadir.override()
    if custom is None:
        return TASK_NAME
    digest = hashlib.sha1(str(custom).casefold().encode("utf-8")).hexdigest()[:6]
    return f"{TASK_NAME} {digest}"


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


def task_arguments() -> str:
    """任务动作参数：`--scheduled-clean`，便携版带 --data-dir。"""
    return subprocess.list2cmdline([SCHEDULED_FLAG, *datadir.cli_args()])


def normalize(times: Sequence[object]) -> List[str]:
    """时段规范化：去重、升序、最多 MAX_TIMES 个；非法值丢弃。"""
    cleaned = [item for item in normalize_times(times) if parse_hhmm(item)]
    return cleaned[:MAX_TIMES]


def _triggers_xml(times: Sequence[str], weekdays_only: bool) -> str:
    """每个时段一个 CalendarTrigger；工作日限定用 ScheduleByWeek(MON-FRI)。"""
    today = date.today().isoformat()
    blocks: List[str] = []
    for text in times:
        bound = f"{today}T{text}:00"
        if weekdays_only:
            schedule = (
                "      <ScheduleByWeek>\r\n"
                "        <DaysOfWeek>\r\n"
                "          <Monday />\r\n"
                "          <Tuesday />\r\n"
                "          <Wednesday />\r\n"
                "          <Thursday />\r\n"
                "          <Friday />\r\n"
                "        </DaysOfWeek>\r\n"
                "        <WeeksInterval>1</WeeksInterval>\r\n"
                "      </ScheduleByWeek>\r\n"
            )
        else:
            schedule = (
                "      <ScheduleByDay>\r\n"
                "        <DaysInterval>1</DaysInterval>\r\n"
                "      </ScheduleByDay>\r\n"
            )
        blocks.append(
            "    <CalendarTrigger>\r\n"
            f"      <StartBoundary>{bound}</StartBoundary>\r\n"
            "      <Enabled>true</Enabled>\r\n"
            f"{schedule}"
            "    </CalendarTrigger>\r\n"
        )
    return "".join(blocks)


def build_task_xml(
    exe_path: str,
    user: str,
    times: Sequence[str],
    weekdays_only: bool = False,
) -> str:
    """生成任务计划 XML（UTF-16 写盘后交给 `schtasks /Create /XML`）。"""
    command = _xml_escape(exe_path)
    arguments = _xml_escape(task_arguments())
    author = _xml_escape(user)
    triggers = _triggers_xml(normalize(times), weekdays_only)
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\r\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\n'
        "  <RegistrationInfo>\r\n"
        f"    <Author>{author}</Author>\r\n"
        "    <Description>RamC 定时清理兜底：程序不在时到点执行一次"
        "--scheduled-clean，跑完即退。</Description>\r\n"
        "  </RegistrationInfo>\r\n"
        "  <Triggers>\r\n"
        f"{triggers}"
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
        "    <Hidden>true</Hidden>\r\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\r\n"
        "    <WakeToRun>false</WakeToRun>\r\n"
        f"    <ExecutionTimeLimit>{EXECUTION_LIMIT}</ExecutionTimeLimit>\r\n"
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


def _query_xml() -> str:
    """读取已登记任务的 XML；任务不存在或查询失败返回空串。"""
    code, out, _ = _run_schtasks(["/Query", "/TN", task_name(), "/XML"])
    if code != 0 or not out:
        return ""
    return out


def parse_registered(xml_text: str) -> Tuple[List[str], bool]:
    """从任务 XML 解析 (时段列表, 是否工作日限定)；空文本返回 ([], False)。"""
    if not xml_text:
        return [], False
    times: List[str] = []
    for raw in re.findall(r"<StartBoundary>(.*?)</StartBoundary>", xml_text, re.S):
        text = _xml_unescape(raw).strip()
        if "T" not in text:
            continue
        clock = text.split("T", 1)[1][:5]
        if parse_hhmm(clock):
            times.append(clock)
    weekdays_only = "<ScheduleByWeek>" in xml_text
    return normalize(times), weekdays_only


def registered_command() -> str:
    """已登记任务的可执行文件路径；不存在返回空串。"""
    text = _query_xml()
    if not text:
        return ""
    match = re.search(r"<Command>(.*?)</Command>", text, re.S)
    return _xml_unescape(match.group(1)).strip() if match else ""


def registered() -> Tuple[List[str], bool]:
    """已登记任务的 (时段, 工作日限定)。"""
    return parse_registered(_query_xml())


def _parse_task(xml_text: str) -> Tuple[str, List[str], bool]:
    """一次解析出 (Command, 时段, 工作日限定)；空文本返回 ("", [], False)。

    `sync` 与 `describe` 都要这三样：拆成两次 `schtasks /Query` 会让设置页每
    30 秒多起一个子进程，没必要。
    """
    if not xml_text:
        return "", [], False
    match = re.search(r"<Command>(.*?)</Command>", xml_text, re.S)
    command = _xml_unescape(match.group(1)).strip() if match else ""
    times, weekdays_only = parse_registered(xml_text)
    return command, times, weekdays_only


def _same_path(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.normpath(a)) == os.path.normcase(
        os.path.normpath(b)
    )


def _create(exe_path: str, user: str, times: Sequence[str], weekdays_only: bool) -> bool:
    """用 XML 覆盖创建任务；返回是否成功。临时 XML 用后即删。"""
    tmp: Optional[Path] = None
    try:
        handle, tmp_name = tempfile.mkstemp(prefix="ramc_sched_", suffix=".xml")
        tmp = Path(tmp_name)
        # Task Scheduler 的 XML 导入认 UTF-16；声明也是 UTF-16，写盘保持一致
        with os.fdopen(handle, "w", encoding="utf-16") as stream:
            stream.write(build_task_xml(exe_path, user, times, weekdays_only))
            stream.flush()
        logger.debug("定时清理任务 XML 临时文件：%s", tmp)
        code, _, _ = _run_schtasks(
            ["/Create", "/TN", task_name(), "/XML", str(tmp), "/F"]
        )
        return code == 0
    except Exception as exc:  # noqa: BLE001 - 写临时文件失败按登记失败处理
        logger.debug("创建定时清理任务失败：%s", exc)
        return False
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def _delete() -> bool:
    code, _, _ = _run_schtasks(["/Delete", "/TN", task_name(), "/F"])
    return code == 0


def sync(
    enabled: bool,
    times: Sequence[str],
    weekdays_only: bool = False,
    schedule_enabled: bool = True,
) -> str:
    """让计划任务与设置一致。返回给人看的修正说明，无改动返回空串。

    幂等、永不抛异常：隐藏功能失败不能影响保存设置或启动。
    """
    if not _windows():
        return ""
    exe = current_exe()
    if not exe:
        # 源码运行：不登记任务，也不去动系统里可能已有的任务
        return ""
    want_times = normalize(times)
    want = bool(enabled) and bool(schedule_enabled) and bool(want_times)
    try:
        have_cmd, have_times, have_weekdays = _parse_task(_query_xml())
        if not want:
            if not have_cmd:
                return ""
            return "已移除定时清理计划任务" if _delete() else ""
        same_plan = have_times == want_times and have_weekdays == bool(weekdays_only)
        if have_cmd and _same_path(have_cmd, exe) and same_plan:
            return ""
        if not _create(exe, current_user(), want_times, weekdays_only):
            logger.debug("定时清理计划任务登记失败（schtasks 返回非 0）")
            return ""
        return "已登记定时清理计划任务" if not have_cmd else "已把定时清理计划任务更新为当前时段"
    except Exception:  # noqa: BLE001 - 兜底同步失败不能影响主流程
        return ""


def inspect(
    enabled: bool,
    times: Sequence[str],
    weekdays_only: bool = False,
    schedule_enabled: bool = True,
    backup_enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    """只读探查计划任务状态（供管理视图使用，不创建 / 修改 / 删除任务）。

    与 ``describe`` 共用同一套判定口径，但返回结构化字段；``backup_enabled``
    为 False 时表示用户没有开启「计划任务兜底」。
    """
    want_times = normalize(times)
    command = current_exe()
    backup = bool(enabled) if backup_enabled is None else bool(backup_enabled)
    result: Dict[str, Any] = {
        "platform_supported": _windows(),
        "packaged": bool(command),
        "schedule_enabled": bool(schedule_enabled),
        "backup_enabled": None if backup_enabled is None else bool(backup_enabled),
        "task_name": task_name() if _windows() else TASK_NAME,
        "configured_times": want_times,
        "configured_weekdays_only": bool(weekdays_only),
        "registered": False,
        "registered_command": "",
        "registered_times": [],
        "registered_weekdays_only": False,
        "status": "unknown",
        "status_text": "",
        "ready": False,
    }
    status = "disabled"
    text = i18n.tr("计划任务兜底：未开启")
    ready = False
    if not _windows():
        status = "unsupported"
        text = i18n.tr("计划任务兜底：仅 Windows 可用")
    elif not command:
        status = "not_packaged"
        text = i18n.tr("计划任务兜底：仅打包版可用")
    elif not schedule_enabled:
        status = "schedule_disabled"
        text = i18n.tr("计划任务兜底：定时清理未开启")
    elif not backup:
        status = "backup_disabled"
        text = i18n.tr("计划任务兜底：未开启")
    elif not want_times:
        status = "no_times"
        text = i18n.tr("计划任务兜底：没有有效时段")
    else:
        have_cmd, have_times, have_weekdays = _parse_task(_query_xml())
        result["registered"] = bool(have_cmd)
        result["registered_command"] = have_cmd
        result["registered_times"] = have_times
        result["registered_weekdays_only"] = bool(have_weekdays)
        if not have_cmd:
            status = "not_registered"
            text = i18n.tr("计划任务兜底：未登记（保存设置后自动登记）")
        elif not _same_path(have_cmd, command):
            status = "outdated"
            text = i18n.tr("计划任务兜底：指向旧版本，会自动更新")
        elif have_times != want_times or have_weekdays != bool(weekdays_only):
            status = "pending_sync"
            shown = "、".join(want_times)
            text = i18n.tr("计划任务兜底：时段待同步（应为 {times}）", times=shown)
        else:
            status = "ready"
            ready = True
            text = i18n.tr("计划任务兜底：已就绪（{n} 个时段）", n=len(want_times))
    result.update(status=status, status_text=text, ready=ready)
    return result


def describe(
    enabled: bool,
    times: Sequence[str],
    weekdays_only: bool = False,
    schedule_enabled: bool = True,
) -> Tuple[str, bool]:
    """设置页状态行：(文字, 是否已就绪)。"""
    if not _windows():
        return (i18n.tr("计划任务兜底：仅 Windows 可用"), False)
    if not current_exe():
        return (i18n.tr("计划任务兜底：仅打包版可用"), False)
    if not schedule_enabled:
        return (i18n.tr("计划任务兜底：定时清理未开启"), False)
    if not enabled:
        return (i18n.tr("计划任务兜底：未开启"), False)
    want_times = normalize(times)
    if not want_times:
        return (i18n.tr("计划任务兜底：没有有效时段"), False)
    have_cmd, have_times, have_weekdays = _parse_task(_query_xml())
    if not have_cmd:
        return (i18n.tr("计划任务兜底：未登记（保存设置后自动登记）"), False)
    if not _same_path(have_cmd, current_exe()):
        return (i18n.tr("计划任务兜底：指向旧版本，会自动更新"), False)
    if have_times != want_times or have_weekdays != bool(weekdays_only):
        shown = "、".join(want_times)
        return (i18n.tr("计划任务兜底：时段待同步（应为 {times}）", times=shown), False)
    return (i18n.tr("计划任务兜底：已就绪（{n} 个时段）", n=len(want_times)), True)


def remove() -> bool:
    """删除任务（排查 / 卸载用）；任务不存在也算成功。"""
    if not _windows():
        return False
    if not registered_command():
        return True
    return _delete()


def run_now() -> bool:
    """立刻触发一次任务（真机验证 / 排查用）。"""
    if not _windows():
        return False
    code, _, _ = _run_schtasks(["/Run", "/TN", task_name()])
    return code == 0