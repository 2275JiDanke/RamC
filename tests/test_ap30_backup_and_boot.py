"""AP30（v0.49.0）：计划任务兜底、开机延迟与锁屏让路。

分四块：
  1. `core/schedule_task.py` 的 XML 生成 / 解析 / 幂等同步（全部在 `_run_schtasks`
     这一层拦截，不真的写系统任务）；
  2. `--scheduled-clean` 的让路条件与成功路径（主程序在跑 / 电池 / 场景 / 无目标）；
  3. 感知层新增的「锁屏」场景与开关；
  4. 主窗口的开机延迟：延迟期间不扫，主动打开窗口或到点后立刻扫。
"""

from __future__ import annotations

import types
from datetime import date

import pytest

from app.core import datadir, schedule_task
from app.core.cli import parse_args, run_scheduled_clean
from app.core.presence import (
    SCENE_LOCKED,
    Presence,
    _locked_state,
    _scene_from,
    avoid_reason,
)
from app.core.scanner import AgentStatus, ProcessMatch
from app.core.schedule import pick_cleanable_pids


def _status(
    rule_id: str = "doubao",
    memory_mb: float = 1500.0,
    pid: int = 100,
    cpu: float = 1.0,
    idle: float = 600.0,
) -> AgentStatus:
    proc = ProcessMatch(pid=pid, name=f"{rule_id}.exe", memory_mb=memory_mb, private_mb=memory_mb)
    return AgentStatus(
        rule_id=rule_id,
        name=rule_id,
        running=True,
        processes=[proc],
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        cpu_percent=cpu,
        idle_sec=idle,
    )


# ---------------------------------------------------------------------------
# 1. 计划任务 XML 与同步
# ---------------------------------------------------------------------------
def test_normalize_and_xml_shape():
    assert schedule_task.normalize(["22:00", "09:00", "9:00", "bad"]) == ["09:00", "22:00"]
    xml = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00", "22:00"])
    assert xml.count("<CalendarTrigger>") == 2
    assert "T09:00:00" in xml and "T22:00:00" in xml
    # 动作必须走 --scheduled-clean，不能顺手把界面拉起来
    assert "--scheduled-clean" in xml
    assert "InteractiveToken" in xml and "LeastPrivilege" in xml
    # 错过时间要补跑，但不唤醒机器
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
    assert "<WakeToRun>false</WakeToRun>" in xml


def test_weekdays_only_uses_weekly_schedule():
    xml = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00"], weekdays_only=True)
    assert "<ScheduleByWeek>" in xml
    assert "<Monday" in xml and "<Friday" in xml
    assert "<ScheduleByDay>" not in xml


def test_parse_registered_roundtrip():
    xml = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["08:30", "20:15"])
    assert schedule_task.parse_registered(xml) == (["08:30", "20:15"], False)
    weekly = schedule_task.build_task_xml(
        "C:\\App\\RamC.exe", "PC\\me", ["08:30"], weekdays_only=True
    )
    assert schedule_task.parse_registered(weekly) == (["08:30"], True)
    assert schedule_task.parse_registered("") == ([], False)


class _Schtasks:
    """假的 schtasks：记录每次调用，按需返回预置的任务 XML。"""

    def __init__(self, existing_xml: str = "") -> None:
        self.existing_xml = existing_xml
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(list(args))
        if "/Query" in args:
            if not self.existing_xml:
                return 1, "", "ERROR: 找不到任务"
            return 0, self.existing_xml, ""
        return 0, "成功", ""

    @property
    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def packed_exe(monkeypatch):
    """把当前进程伪装成打包版：计划任务只对 `sys.frozen` 生效。"""
    monkeypatch.setattr(schedule_task, "current_exe", lambda: "C:\\App\\RamC.exe")
    monkeypatch.setattr(schedule_task, "current_user", lambda: "PC\\me")
    return "C:\\App\\RamC.exe"


def test_sync_creates_when_enabled(packed_exe, monkeypatch):
    fake = _Schtasks()
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    notice = schedule_task.sync(True, ["09:00", "22:00"])
    assert notice == "已登记定时清理计划任务"
    assert fake.verbs == ["/Query", "/Create"]


def test_sync_deletes_when_disabled(packed_exe, monkeypatch):
    existing = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00"])
    fake = _Schtasks(existing)
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    assert schedule_task.sync(False, ["09:00"]) == "已移除定时清理计划任务"
    assert fake.verbs == ["/Query", "/Delete"]


def test_sync_noop_when_already_same(packed_exe, monkeypatch):
    existing = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00"])
    fake = _Schtasks(existing)
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    assert schedule_task.sync(True, ["09:00"]) == ""
    assert fake.verbs == ["/Query"]


def test_sync_updates_when_times_changed(packed_exe, monkeypatch):
    existing = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00"])
    fake = _Schtasks(existing)
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    assert "更新" in schedule_task.sync(True, ["22:00"])
    assert fake.verbs == ["/Query", "/Create"]


def test_sync_ignores_source_runs(monkeypatch):
    """源码运行（非打包）不登记、也不去动系统里的任务。"""
    monkeypatch.setattr(schedule_task, "current_exe", lambda: "")
    fake = _Schtasks()
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    assert schedule_task.sync(True, ["09:00"]) == ""
    assert fake.calls == []


def test_describe_states(packed_exe, monkeypatch):
    fake = _Schtasks()
    monkeypatch.setattr(schedule_task, "_run_schtasks", fake)
    text, ready = schedule_task.describe(False, ["09:00"])
    assert "未开启" in text and ready is False
    text, ready = schedule_task.describe(True, ["09:00"])
    assert "未登记" in text and ready is False
    existing = schedule_task.build_task_xml("C:\\App\\RamC.exe", "PC\\me", ["09:00"])
    fake.existing_xml = existing
    text, ready = schedule_task.describe(True, ["09:00"])
    assert "已就绪" in text and ready is True
    text, ready = schedule_task.describe(True, ["22:00"])
    assert "待同步" in text and ready is False


# ---------------------------------------------------------------------------
# 2. --scheduled-clean
# ---------------------------------------------------------------------------
def test_cli_parse_scheduled_clean():
    parsed = parse_args(["RamC", "--scheduled-clean"])
    assert parsed["command"] == "scheduled_clean"


def _prepare(config, times: list[str] | None = None) -> None:
    config.set("cleanup.schedule_enabled", True)
    config.set("cleanup.schedule_times", times or ["09:00"])


def test_scheduled_clean_skips_when_gui_running(config, monkeypatch):
    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: True)
    _prepare(config)
    assert run_scheduled_clean(config) == 0
    assert config.get("meta.schedule_last_ts", 0) == 0


def test_scheduled_clean_skips_on_battery_and_scene(config, monkeypatch):
    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: True)
    _prepare(config)
    assert run_scheduled_clean(config) == 0
    # 电池关掉后进入场景判断：锁屏 / 全屏都要让路
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr(
        "app.core.presence.detect", lambda: Presence(scene=SCENE_LOCKED, locked=True)
    )
    assert run_scheduled_clean(config) == 0
    assert config.get("meta.schedule_last_ts", 0) == 0


def test_scheduled_clean_skips_today_and_no_targets(config, monkeypatch):
    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr("app.core.presence.detect", lambda: Presence())
    _prepare(config)
    config.set("meta.schedule_skip_date", date.today().isoformat())
    assert run_scheduled_clean(config) == 0
    # 清掉「今天跳过」但所有 Agent 都在忙 → 依然不动
    config.set("meta.schedule_skip_date", "")
    busy = [_status(cpu=80.0, idle=0.0)]
    monkeypatch.setattr("app.core.cli.AgentScanner.scan", lambda self, rules: busy)
    assert run_scheduled_clean(config) == 0
    assert config.get("meta.schedule_last_ts", 0) == 0


def test_scheduled_clean_cleans_and_records(config, monkeypatch):
    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr("app.core.presence.detect", lambda: Presence())
    _prepare(config)
    monkeypatch.setattr(
        "app.core.cli.AgentScanner.scan",
        lambda self, rules: [_status(pid=4321), _status("cursor", pid=8765)],
    )
    monkeypatch.setattr(
        "app.core.memory.cleanup",
        lambda pids, options, respect_min_size=False: types.SimpleNamespace(
            success=True,
            freed_mb=512.0,
            reclaimed_mb=480.0,
            cache_freed_mb=0.0,
            cleaned_processes=len(pids),
            skipped_processes=0,
            system_actions=[],
            notes=[],
            errors=[],
            duration_ms=12.0,
            refaults=0,
            io_read_mb=0.0,
            io_write_mb=0.0,
        ),
    )
    assert run_scheduled_clean(config) == 0
    assert config.get("meta.schedule_last_ts", 0) > 0
    assert str(config.get("meta.schedule_last_slot", "")).startswith(date.today().isoformat())
    records = config.history()
    assert records and records[0]["scope"] == "定时清理（计划任务兜底）"
    assert records[0]["freed"] == 512.0


def test_pick_cleanable_pids_respects_quiet_and_skip():
    statuses = [
        _status(pid=1),
        _status("cursor", pid=2, cpu=90.0, idle=0.0),
        _status("edge", pid=3),
    ]
    # quiet_only：只取低活跃的 1 和 3
    assert pick_cleanable_pids(statuses, quiet_only=True) == [1, 3]
    # 跳过名单优先于活跃度
    assert pick_cleanable_pids(statuses, {"doubao"}, quiet_only=True) == [3]
    # 关掉 quiet_only：全取
    assert pick_cleanable_pids(statuses, quiet_only=False) == [1, 2, 3]


# ---------------------------------------------------------------------------
# 3. 锁屏场景
# ---------------------------------------------------------------------------
def test_locked_scene_priority_and_labels():
    assert _scene_from(0, False, False, locked=True) == SCENE_LOCKED
    # 锁屏优先于会议与全屏：登录过程不该被清理抢 IO
    assert _scene_from(3, True, True, locked=True) == SCENE_LOCKED
    assert Presence(scene=SCENE_LOCKED, locked=True).describe() == "已锁屏"
    assert _locked_state("logonui.exe") is True
    assert _locked_state("lockapp.exe") is True
    assert _locked_state("msedge.exe") is False


def test_avoid_reason_locked_switch(config, monkeypatch):
    monkeypatch.setattr("app.core.presence._input_desktop_available", lambda: True)
    locked = Presence(scene=SCENE_LOCKED, locked=True)
    assert avoid_reason(config, locked) == "已锁屏"
    config.set("cleanup.pause_when_locked", False)
    assert avoid_reason(config, locked) == ""


def test_server_name_isolated_by_data_dir(tmp_path):
    from app.core.single_instance import server_name

    base = server_name()
    datadir.set_override(tmp_path / "a")
    portable_a = server_name()
    datadir.set_override(tmp_path / "b")
    portable_b = server_name()
    assert base != portable_a != portable_b
    assert portable_a.startswith(base)


# ---------------------------------------------------------------------------
# 4. 开机延迟
# ---------------------------------------------------------------------------
@pytest.fixture
def boot_window(qtbot, config):
    """按 boot_delay_s 构造主窗口，teardown 复用 conftest 的销毁流程。"""
    from app.ui.main_window import MainWindow

    windows = []

    def _make(delay: int):
        window = MainWindow(config, boot_delay_s=delay)
        qtbot.addWidget(window)
        windows.append(window)
        return window

    yield _make
    for window in windows:
        window._quitting = True
        window._boot_timer.stop()
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_boot_delay_defers_scan_until_finished(boot_window):
    window = boot_window(30)
    assert window._boot_done is False
    assert window.scan_service.is_running is False
    window._finish_boot_delay()
    assert window._boot_done is True
    assert window.scan_service.is_running is True
    # 重复调用不再重复启动
    window._finish_boot_delay()
    assert window._boot_done is True


def test_show_and_activate_ends_boot_delay(boot_window):
    window = boot_window(30)
    assert window._boot_done is False
    window.show_and_activate()
    assert window._boot_done is True


def test_no_boot_delay_starts_immediately(boot_window):
    window = boot_window(0)
    assert window._boot_done is True
    assert window.scan_service.is_running is True
