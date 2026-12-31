"""唤醒守护（任务计划）：XML 结构、幂等同步、描述分支与安全边界。"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Tuple

from app.core import watchdog

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
EXE = r"C:\Apps\RamC\release\v0.39.0\RamC-0.39.0.exe"


def test_task_xml_is_well_formed_and_subscribes_kernel_power() -> None:
    xml = watchdog.build_task_xml(EXE, r"PC\alice")
    root = ET.fromstring(xml.encode("utf-16"))

    sub = root.find("t:Triggers/t:EventTrigger/t:Subscription", NS)
    assert sub is not None and sub.text
    assert "Microsoft-Windows-Kernel-Power" in sub.text
    assert "EventID=507" in sub.text and "EventID=107" in sub.text
    delay = root.find("t:Triggers/t:EventTrigger/t:Delay", NS)
    assert delay is not None and delay.text == "PT6S"

    cmd = root.find("t:Actions/t:Exec/t:Command", NS)
    args = root.find("t:Actions/t:Exec/t:Arguments", NS)
    assert cmd is not None and cmd.text == EXE
    assert args is not None and args.text == "--recover"

    principal = root.find("t:Principals/t:Principal/t:LogonType", NS)
    assert principal is not None and principal.text == "InteractiveToken"
    # 普通权限用户即可登记，不需要管理员
    level = root.find("t:Principals/t:Principal/t:RunLevel", NS)
    assert level is not None and level.text == "LeastPrivilege"


def test_task_xml_escapes_special_characters_in_path() -> None:
    xml = watchdog.build_task_xml(r"F:\a&b\c<d>.exe", "u")
    root = ET.fromstring(xml.encode("utf-16"))
    cmd = root.find("t:Actions/t:Exec/t:Command", NS)
    assert cmd is not None and cmd.text == r"F:\a&b\c<d>.exe"


def test_registered_command_parses_query_output(monkeypatch) -> None:
    monkeypatch.setattr(
        watchdog,
        "_run_schtasks",
        lambda args: (
            0,
            f"<Task><Actions><Exec><Command>{EXE}</Command></Exec></Actions></Task>",
            "",
        ),
    )
    assert watchdog.registered_command() == EXE


def test_registered_command_returns_empty_when_task_missing(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "_run_schtasks", lambda args: (1, "", "ERROR: 找不到任务"))
    assert watchdog.registered_command() == ""


class _FakeTasks:
    """记录 schtasks 调用；模拟一个「当前只登记了 exe」的任务计划。"""

    def __init__(self, current: str = "") -> None:
        self.current = current
        self.calls: List[List[str]] = []
        self.created_xml: List[str] = []

    def __call__(self, args) -> Tuple[int, str, str]:
        call = list(args)
        self.calls.append(call)
        verb = call[0]
        if verb == "/Query":
            if not self.current:
                return 1, "", "ERROR: 找不到任务"
            return 0, f"<Task><Command>{self.current}</Command></Task>", ""
        if verb == "/Create":
            xml_path = Path(call[call.index("/XML") + 1])
            self.created_xml.append(xml_path.read_text(encoding="utf-16"))
            self.current = EXE
            return 0, "成功", ""
        if verb == "/Delete":
            existed = bool(self.current)
            self.current = ""
            return (0 if existed else 1), "", ""
        return 1, "", "未知动词"


def test_sync_registers_task_then_is_idempotent(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    monkeypatch.setattr(watchdog, "current_user", lambda: r"PC\user")
    fake = _FakeTasks()
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(True) == "已登记唤醒守护任务"
    assert len(fake.created_xml) == 1
    assert EXE in fake.created_xml[0]
    create_call = [c for c in fake.calls if c[0] == "/Create"][0]
    assert create_call[1:4] == ["/TN", watchdog.TASK_NAME, "/XML"]
    assert create_call[-1] == "/F"

    # 第二次：路径一致，不再写任务
    fake.calls.clear()
    assert watchdog.sync(True) == ""
    assert [c[0] for c in fake.calls] == ["/Query"]


def test_sync_updates_when_exe_path_changed(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    monkeypatch.setattr(watchdog, "current_user", lambda: r"PC\user")
    fake = _FakeTasks(current=r"C:\Apps\RamC\release\v0.38.0\RamC-0.38.0.exe")
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(True) == "已把唤醒守护更新为当前版本"
    assert len(fake.created_xml) == 1


def test_sync_path_compare_is_case_insensitive(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    fake = _FakeTasks(current=EXE.upper())
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(True) == ""
    assert [c[0] for c in fake.calls] == ["/Query"]


def test_sync_disabled_removes_existing_task(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    fake = _FakeTasks(current=EXE)
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(False) == "已移除唤醒守护任务"
    assert fake.current == ""
    assert any(c[0] == "/Delete" and watchdog.TASK_NAME in c for c in fake.calls)


def test_sync_disabled_without_task_does_nothing(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    fake = _FakeTasks()
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(False) == ""
    assert [c[0] for c in fake.calls] == ["/Query"]


def test_sync_skips_entirely_for_source_runs(monkeypatch) -> None:
    """源码运行绝不碰 schtasks：测试里调开关也不该删掉用户真机上的任务。"""
    monkeypatch.setattr(watchdog, "current_exe", lambda: "")
    fake = _FakeTasks(current=EXE)
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)

    assert watchdog.sync(True) == ""
    assert watchdog.sync(False) == ""
    assert fake.calls == []


def test_sync_reports_nothing_when_create_fails(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    monkeypatch.setattr(watchdog, "current_user", lambda: r"PC\user")

    def failing(args):
        return (1, "", "拒绝访问")

    monkeypatch.setattr(watchdog, "_run_schtasks", failing)
    assert watchdog.sync(True) == ""


def test_describe_branches(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "_windows", lambda: False)
    text, ok = watchdog.describe()
    assert "仅 Windows" in text and ok is False

    monkeypatch.setattr(watchdog, "_windows", lambda: True)
    monkeypatch.setattr(watchdog, "current_exe", lambda: "")
    text, ok = watchdog.describe()
    assert "仅打包版" in text and ok is False

    monkeypatch.setattr(watchdog, "current_exe", lambda: EXE)
    monkeypatch.setattr(watchdog, "_run_schtasks", _FakeTasks())
    text, ok = watchdog.describe()
    assert "未登记" in text and ok is False

    monkeypatch.setattr(watchdog, "_run_schtasks", _FakeTasks(current=EXE))
    text, ok = watchdog.describe()
    assert "已就绪" in text and ok is True

    stale = r"C:\Apps\RamC\release\v0.38.0\RamC-0.38.0.exe"
    monkeypatch.setattr(watchdog, "_run_schtasks", _FakeTasks(current=stale))
    text, ok = watchdog.describe()
    assert "旧版本" in text and ok is False


def test_run_now_and_remove_use_task_name(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "_windows", lambda: True)
    calls: List[List[str]] = []

    def fake(args):
        calls.append(list(args))
        if args[0] == "/Query":
            return 0, f"<Task><Command>{EXE}</Command></Task>", ""
        return 0, "", ""

    monkeypatch.setattr(watchdog, "_run_schtasks", fake)
    assert watchdog.run_now() is True
    assert watchdog.remove() is True
    verbs = [c[0] for c in calls]
    assert "/Run" in verbs and "/Delete" in verbs
    assert all(watchdog.TASK_NAME in c for c in calls if c[0] != "/Query")


def test_remove_without_task_is_noop(monkeypatch) -> None:
    monkeypatch.setattr(watchdog, "_windows", lambda: True)
    fake = _FakeTasks()
    monkeypatch.setattr(watchdog, "_run_schtasks", fake)
    assert watchdog.remove() is True
    assert [c[0] for c in fake.calls] == ["/Query"]
