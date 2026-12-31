"""AP29（v0.48.0）：场景感知（前台 / 全屏 / 演示 / 会议）与自动避让。"""

from __future__ import annotations

import sys
import types

import pytest

from app.core.presence import (
    SCENE_FULLSCREEN,
    SCENE_MEETING,
    SCENE_NONE,
    SCENE_PRESENTATION,
    Presence,
    PresenceMonitor,
    _is_fullscreen_rect,
    _key_in_use,
    _scene_from,
    avoid_reason,
    foreground_agent_ids,
)
from app.core.scanner import AgentStatus, ProcessMatch
from app.ui.alert_manager import AlertManager


def _status(rule_id: str = "doubao", memory_mb: float = 1500.0, pid: int = 100) -> AgentStatus:
    proc = ProcessMatch(pid=pid, name=f"{rule_id}.exe", memory_mb=memory_mb, private_mb=memory_mb)
    return AgentStatus(
        rule_id=rule_id,
        name=rule_id,
        running=True,
        processes=[proc],
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        cpu_percent=50.0,
        idle_sec=0.0,
    )


class _Snapshot:
    percent = 10.0


# ---------------------------------------------------------------------------
# 感知层纯函数
# ---------------------------------------------------------------------------
def test_scene_priority_and_labels():
    assert _scene_from(0, False, False) == SCENE_NONE
    assert _scene_from(3, False, False) == SCENE_FULLSCREEN  # D3D 全屏
    assert _scene_from(7, False, False) == SCENE_FULLSCREEN  # 应用全屏
    assert _scene_from(4, False, False) == SCENE_PRESENTATION
    # 会议优先于全屏：投屏开会时先说「会议中」
    assert _scene_from(3, True, False) == SCENE_MEETING
    assert _scene_from(0, False, True) == SCENE_MEETING
    assert Presence(scene=SCENE_MEETING, mic=True).describe() == "会议中（麦克风占用）"
    assert Presence(scene=SCENE_FULLSCREEN).describe() == "全屏应用"
    assert Presence().describe() == ""
    assert not Presence().active


def test_geometry_fullscreen_needs_no_caption():
    monitor = (0, 0, 1920, 1080)
    # 无标题栏铺满：全屏
    assert _is_fullscreen_rect((0, 0, 1920, 1080), monitor, False)
    # 有标题栏的最大化窗口：不算
    assert not _is_fullscreen_rect((0, 0, 1920, 1080), monitor, True)
    # 只占半屏：不算
    assert not _is_fullscreen_rect((0, 0, 960, 1080), monitor, False)
    # 副屏坐标系（负坐标）也要能对上
    dual = (-1920, 0, 0, 1080)
    assert _is_fullscreen_rect((-1920, 0, 0, 1080), dual, False)
    assert not _is_fullscreen_rect((-1920, 0, 0, 1080), monitor, False)


def test_avoid_reason_respects_switches(config):
    full = Presence(scene=SCENE_FULLSCREEN)
    assert avoid_reason(config, full) == "全屏应用"
    config.set("cleanup.pause_on_fullscreen", False, autosave=False)
    assert avoid_reason(config, full) == ""

    meeting = Presence(scene=SCENE_MEETING, camera=True)
    assert avoid_reason(config, meeting) == "会议中（摄像头占用）"
    config.set("cleanup.pause_on_meeting", False, autosave=False)
    assert avoid_reason(config, meeting) == ""

    assert avoid_reason(config, None) == ""
    assert avoid_reason(config, Presence()) == ""


def test_presence_monitor_caches_and_degrades():
    calls = {"n": 0}
    clock = {"now": 100.0}

    def probe() -> Presence:
        calls["n"] += 1
        return Presence(scene=SCENE_FULLSCREEN, foreground_pid=42, foreground_exe="game.exe")

    monitor = PresenceMonitor(probe=probe, clock=lambda: clock["now"], max_age=3.0)
    first = monitor.read()
    assert first.scene == SCENE_FULLSCREEN and calls["n"] == 1
    # 缓存窗口内不重复探测
    clock["now"] = 101.0
    assert monitor.read() is first and calls["n"] == 1
    # 过期后重探；force 立即重探
    clock["now"] = 110.0
    monitor.read()
    assert calls["n"] == 2
    monitor.read(force=True)
    assert calls["n"] == 3

    def boom() -> Presence:
        raise RuntimeError("Win32 挂了")

    broken = PresenceMonitor(probe=boom)
    degraded = broken.read()
    # AP137：探测失败必须显式标记 probe_failed，供性能守护 fail-closed
    assert degraded == Presence(probe_failed=True)
    monitor.invalidate()
    assert calls["n"] == 3  # invalidate 只清缓存，不主动探测


def test_capability_key_semantics(monkeypatch):
    """LastUsedTimeStart 为 0 说明从没用过，Stop 也是 0，不能当成正在占用。"""
    fake = types.ModuleType("winreg")

    def make(start: int, stop: int):
        values = {"LastUsedTimeStart": start, "LastUsedTimeStop": stop}

        def _query(_key, name):
            if name not in values:
                raise OSError("no value")
            return values[name], 4

        return _query

    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(fake, "QueryValueEx", make(0, 0), raising=False)
    assert not _key_in_use(object())

    monkeypatch.setattr(fake, "QueryValueEx", make(1234, 0), raising=False)
    assert _key_in_use(object())

    monkeypatch.setattr(fake, "QueryValueEx", make(1234, 5678), raising=False)
    assert not _key_in_use(object())

    # REG_BINARY 的 FILETIME 也能解析
    def binary(_key, name):
        if name == "LastUsedTimeStart":
            return b"\x01\x00\x00\x00\x00\x00\x00\x00", 3
        return b"\x00\x00\x00\x00\x00\x00\x00\x00", 3

    monkeypatch.setattr(fake, "QueryValueEx", binary, raising=False)
    assert _key_in_use(object())


def test_foreground_agent_ids_matches_pid():
    statuses = [_status("doubao", pid=100), _status("cursor", pid=200)]
    presence = Presence(foreground_pid=200, foreground_exe="cursor.exe")
    assert foreground_agent_ids(statuses, presence) == {"cursor"}
    assert foreground_agent_ids(statuses, Presence(foreground_pid=999)) == set()
    assert foreground_agent_ids(statuses, None) == set()
    assert foreground_agent_ids([], presence) == set()


# ---------------------------------------------------------------------------
# 告警避让
# ---------------------------------------------------------------------------
def _manager(config, monkeypatch):
    alerts = AlertManager(config)
    calls: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False: calls.append(
            {"rule_id": status.rule_id, "reason": reason}
        ),
    )
    return alerts, calls


def test_alert_manager_suppresses_during_scene(config, monkeypatch):
    alerts, calls = _manager(config, monkeypatch)
    cleaned: list[str] = []
    alerts.clean_handler = lambda rule_id: cleaned.append(rule_id) or True
    config.set("monitor.agent_limit_mb", 800, autosave=False)
    config.set("monitor.agent_limit_auto_clean", True, autosave=False)

    scene = {"value": Presence(scene=SCENE_MEETING, mic=True)}
    alerts.presence_provider = lambda: scene["value"]
    reasons: list[str] = []
    alerts.avoided.connect(reasons.append)

    alerts.check([_status()], _Snapshot())
    assert calls == [] and cleaned == []
    assert alerts.avoided_rounds == 1
    assert reasons == ["会议中（麦克风占用）"]

    # 同一场景 60 秒内只提示一次，但避让轮次继续累加
    alerts.check([_status()], _Snapshot())
    assert reasons == ["会议中（麦克风占用）"]
    assert alerts.avoided_rounds == 2
    assert alerts._avoided_last_pending == 1  # 确实压住了一个待提醒的 Agent

    # 场景结束：恢复告警，并照常提交自动回收
    scene["value"] = Presence()
    alerts.check([_status()], _Snapshot())
    assert cleaned == ["doubao"]
    assert len(calls) == 1

    # 关掉会议避让开关后不再压
    alerts2, calls2 = _manager(config, monkeypatch)
    alerts2.clean_handler = lambda rule_id: True
    alerts2.presence_provider = lambda: Presence(scene=SCENE_MEETING, mic=True)
    config.set("cleanup.pause_on_meeting", False, autosave=False)
    alerts2.check([_status("other")], _Snapshot())
    assert [c["rule_id"] for c in calls2] == ["other"]


# ---------------------------------------------------------------------------
# 主窗口：定时清理避让 / 前台 Agent 跳过 / 侧栏状态
# ---------------------------------------------------------------------------
def test_schedule_due_defers_in_scene_without_marking_run(main_window, monkeypatch):
    window = main_window
    status = _status("doubao")
    # 定时清理默认只清低活跃 Agent：这里先让它满足条件，才能验证「场景挡住的是执行」而不是「本来就无可清」
    status.cpu_percent = 0.0
    status.idle_sec = 999.0
    window.statuses = [status]
    window._presence_now = Presence(scene=SCENE_FULLSCREEN, foreground_pid=100)
    runs: list[tuple] = []
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda pids, scope="", respect=True, respect_skip_list=False: (
            runs.append((pids, scope)) or True
        ),
    )

    window._on_schedule_due("time")
    assert runs == []
    # 没有消耗时段：场景结束后这一次仍会补上
    assert window.config.get("meta.schedule_last_ts", 0.0) == 0.0
    assert window.config.get("meta.schedule_last_slot", "") == ""

    # 场景结束，同一次触发可以正常执行
    window._presence_now = Presence()
    window._on_schedule_due("time")
    assert runs and runs[0][1] == "定时清理"


def test_schedule_pids_skips_foreground_agent(main_window):
    window = main_window
    doubao = _status("doubao", pid=100)
    cursor = _status("cursor", pid=200)
    for item in (doubao, cursor):
        item.cpu_percent = 0.0
        item.idle_sec = 999.0
    window.statuses = [doubao, cursor]
    window._presence_now = Presence(foreground_pid=100, foreground_exe="doubao.exe")
    pids = window._schedule_pids()
    assert pids == [200]

    # 关掉前台避让：两个都清
    window.config.set("cleanup.skip_foreground_agent", False, autosave=False)
    assert sorted(window._schedule_pids()) == [100, 200]

    # 手动一键优化不受影响
    assert sorted(window._all_cleanable_pids()) == [100, 200]


def test_sidebar_shows_scene_avoid_and_recovers(main_window, monkeypatch):
    window = main_window
    window._presence_now = Presence(scene=SCENE_MEETING, camera=True)
    window._refresh_sidebar_footer()
    assert "会议中" in window._footer_state.text()
    assert "避让" in window._footer_state.text()

    # 场景结束：一句恢复提示，侧栏回到后台监控
    window.presence = PresenceMonitor(probe=lambda: Presence())
    shown: list[str] = []
    monkeypatch.setattr(
        window.status_strip, "show_message", lambda text, timeout=4000: shown.append(text)
    )
    window._refresh_presence()
    window._refresh_sidebar_footer()
    assert "避让" not in window._footer_state.text()
    assert shown and "恢复" in shown[0]


def test_scene_notice_is_throttled(main_window, monkeypatch):
    window = main_window
    shown: list[str] = []
    monkeypatch.setattr(
        window.status_strip, "show_message", lambda text, timeout=4000: shown.append(text)
    )
    window._on_scene_avoided("会议中（摄像头占用）")
    window._on_scene_avoided("会议中（摄像头占用）")
    assert len(shown) == 1 and "已避让" in shown[0]


def test_settings_page_has_scene_card(config):
    from app.ui.settings import RUN_SECTION_ORDER, SettingsPage

    assert "场景避让" in RUN_SECTION_ORDER
    page = SettingsPage(config)
    try:
        # 三个开关已经落到配置键上（默认开）
        assert config.get("cleanup.pause_on_fullscreen") is True
        assert config.get("cleanup.pause_on_meeting") is True
        assert config.get("cleanup.skip_foreground_agent") is True
    finally:
        page.deleteLater()


@pytest.mark.parametrize("scene", [SCENE_FULLSCREEN, SCENE_PRESENTATION])
def test_presentation_shares_fullscreen_switch(config, scene):
    config.set("cleanup.pause_on_fullscreen", True, autosave=False)
    assert avoid_reason(config, Presence(scene=scene))
    config.set("cleanup.pause_on_fullscreen", False, autosave=False)
    assert avoid_reason(config, Presence(scene=scene)) == ""
