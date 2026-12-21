"""AP82（v0.68.0）：场景策略升级 —— 进入前整理 / 结束后恢复、生成中只标记、规则可视化。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core import i18n, scene_policy, scene_presets
from app.core.config import Config
from app.core.config.schema import DEFAULTS, SPECS
from app.core.presence import (
    SCENE_FULLSCREEN,
    SCENE_LOCKED,
    SCENE_MEETING,
    SCENE_PRESENTATION,
    Presence,
    PresenceMonitor,
)
from app.core.scanner import AgentStatus, ProcessMatch
from app.ui.alert_manager import AlertManager
from app.ui.dashboard import ROLE_ID

ROOT = Path(__file__).resolve().parents[1]


def _status(
    rule_id: str = "doubao",
    pid: int = 100,
    memory_mb: float = 1500.0,
    cpu: float = 50.0,
) -> AgentStatus:
    proc = ProcessMatch(
        pid=pid, name=f"{rule_id}.exe", memory_mb=memory_mb, private_mb=memory_mb
    )
    return AgentStatus(
        rule_id=rule_id,
        name=rule_id,
        running=True,
        processes=[proc],
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        cpu_percent=cpu,
        idle_sec=0.0,
    )


class _Snapshot:
    percent = 10.0


# ---------------------------------------------------------------------------
# 核心：准备 / 恢复状态机
# ---------------------------------------------------------------------------
def test_snapshot_keys_cover_both_presets_and_schema() -> None:
    for preset_key in scene_policy.PRESET_FOR_KIND.values():
        preset = scene_presets.get_preset(preset_key)
        assert preset is not None
        for key, value in preset.values:
            assert key in scene_policy.SNAPSHOT_KEYS
            assert key in SPECS, key
            assert key in SPECS and value is not None
    assert "scene.preset" in scene_policy.SNAPSHOT_KEYS


def test_prepare_gaming_applies_preset_and_persists(config: Config) -> None:
    before_gap = config.get("monitor.alert_cooldown_sec")
    before_preset = config.get("scene.preset")
    result = scene_policy.prepare_scene(config, scene_policy.KIND_GAMING)
    assert result.ok and not result.already_armed
    assert result.preset == "gaming"
    assert config.get("scene.preset") == "gaming"
    assert config.get("monitor.alert_cooldown_sec") == 600
    assert config.get("monitor.silent_mode") is True
    assert scene_policy.armed_kind(config) == "gaming"
    state = scene_policy.armed_state(config)
    assert state is not None
    assert state["before"]["monitor.alert_cooldown_sec"] == before_gap
    assert state["before"]["scene.preset"] == before_preset
    assert state["seen_active"] is False

    reloaded = Config(str(config.path))
    assert scene_policy.armed_kind(reloaded) == "gaming"
    assert reloaded.get("scene.preset") == "gaming"


def test_prepare_meeting_maps_focus_and_rejects_conflict(config: Config) -> None:
    first = scene_policy.prepare_scene(config, scene_policy.KIND_MEETING)
    assert first.ok and first.preset == "focus"
    assert config.get("scene.preset") == "focus"
    assert config.get("monitor.alert_cooldown_sec") == 300
    assert config.get("monitor.agent_limit_cooldown_sec") == 1800

    # 重复准备同一场景：不覆盖快照、不重复改值
    snapshot_before = dict(config.get("meta.scene_restore_snapshot"))
    again = scene_policy.prepare_scene(config, scene_policy.KIND_MEETING)
    assert again.ok and again.already_armed
    assert config.get("meta.scene_restore_snapshot") == snapshot_before

    # 另一种场景必须先恢复再切换，避免覆盖原快照
    conflict = scene_policy.prepare_scene(config, scene_policy.KIND_GAMING)
    assert conflict.ok is False
    assert "当前已准备进入" in conflict.message
    assert scene_policy.armed_kind(config) == "meeting"


def test_prepare_rejects_unknown_kind(config: Config) -> None:
    result = scene_policy.prepare_scene(config, "sleep")
    assert result.ok is False
    assert config.get("meta.scene_armed") == ""


def test_prepare_save_failure_rolls_back_all_values_and_meta(config: Config) -> None:
    config.set("monitor.alert_cooldown_sec", 123, autosave=False)
    before = {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS}
    original_save = config.save
    config.save = lambda: False  # type: ignore[method-assign]
    try:
        result = scene_policy.prepare_scene(config, scene_policy.KIND_GAMING)
    finally:
        config.save = original_save
    assert result.ok is False
    assert {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS} == before
    assert config.get("meta.scene_armed") == ""
    assert config.get("meta.scene_restore_snapshot") == {}


def test_prepare_skips_managed_keys(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config, "is_managed", lambda key: key == "monitor.alert_cooldown_sec"
    )
    config.set("monitor.alert_cooldown_sec", 120, autosave=False)
    result = scene_policy.prepare_scene(config, scene_policy.KIND_GAMING)
    assert result.ok is True
    assert "monitor.alert_cooldown_sec" in result.skipped_managed
    assert config.get("monitor.alert_cooldown_sec") == 120
    state = scene_policy.armed_state(config)
    assert state is not None
    assert "monitor.alert_cooldown_sec" not in state["before"]
    assert config.get("scene.preset") == "gaming"

    restored = scene_policy.restore_scene(config)
    assert restored.ok is True
    assert "monitor.alert_cooldown_sec" not in restored.skipped_managed
    assert config.get("monitor.alert_cooldown_sec") == 120


def test_restore_restores_before_values_and_clears_state(config: Config) -> None:
    before = {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS}
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING).ok
    result = scene_policy.restore_scene(config)
    assert result.ok is True
    assert result.kind == "gaming"
    assert {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS} == before
    assert config.get("meta.scene_armed") == ""
    assert config.get("meta.scene_restore_snapshot") == {}
    assert Config(str(config.path)).get("scene.preset") == before["scene.preset"]
    # 没有准备时再次恢复：明确失败，不写盘
    again = scene_policy.restore_scene(config)
    assert again.ok is False


def test_restore_preserves_user_changes_during_scene(config: Config) -> None:
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING).ok
    # 用户在场景期间主动把扫描间隔从预设值改回 7 秒
    config.set("monitor.scan_interval_sec", 7, autosave=False)
    result = scene_policy.restore_scene(config)
    assert result.ok is True
    assert "monitor.scan_interval_sec" in result.kept_user
    assert "monitor.scan_interval_sec" not in result.changed
    assert config.get("monitor.scan_interval_sec") == 7
    # 其他未被用户改动的预设键仍恢复原值
    assert config.get("scene.preset") == "custom"
    assert config.get("monitor.alert_cooldown_sec") == DEFAULTS["monitor"]["alert_cooldown_sec"]


def test_restore_skips_managed_keys(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING).ok
    monkeypatch.setattr(config, "is_managed", lambda key: key == "scene.preset")
    result = scene_policy.restore_scene(config)
    assert result.ok is True
    assert "scene.preset" in result.skipped_managed
    assert config.get("scene.preset") == "gaming"
    assert config.get("meta.scene_armed") == ""


def test_restore_save_failure_rolls_back_values_and_state(config: Config) -> None:
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING).ok
    current = {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS}
    snapshot_before = dict(config.get("meta.scene_restore_snapshot"))
    original_save = config.save
    config.save = lambda: False  # type: ignore[method-assign]
    try:
        result = scene_policy.restore_scene(config)
    finally:
        config.save = original_save
    assert result.ok is False
    assert "保存配置失败" in result.message
    assert {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS} == current
    assert config.get("meta.scene_armed") == "gaming"
    assert config.get("meta.scene_restore_snapshot") == snapshot_before


def test_corrupted_snapshot_is_ignored_safely(config: Config) -> None:
    config.set("meta.scene_armed", "gaming", autosave=False)
    config.set(
        "meta.scene_restore_snapshot",
        {"kind": "meeting", "before": {}, "applied": {}},
        autosave=False,
    )
    assert scene_policy.armed_state(config) is None
    assert scene_policy.armed_kind(config) == ""
    assert scene_policy.restore_scene(config).ok is False
    event = scene_policy.advance_presence(
        config, Presence(scene=SCENE_FULLSCREEN), now=100.0
    )
    assert event.event == "none"


# ---------------------------------------------------------------------------
# 核心：进入 / 结束推进与自动恢复
# ---------------------------------------------------------------------------
def test_advance_presence_enters_then_restores_after_scene_end(config: Config) -> None:
    before = {key: config.get(key) for key in scene_policy.SNAPSHOT_KEYS if key != "scene.preset"}
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING, now=10.0).ok

    armed = scene_policy.advance_presence(config, Presence(), now=20.0)
    assert armed.event == "armed"
    assert config.get("scene.preset") == "gaming"

    entered = scene_policy.advance_presence(
        config, Presence(scene=SCENE_FULLSCREEN, foreground_pid=1), now=30.0
    )
    assert entered.event == "entered" and entered.kind == "gaming"
    state = scene_policy.armed_state(config)
    assert state is not None and state["seen_active"] is True
    assert config.get("scene.preset") == "gaming"

    active = scene_policy.advance_presence(
        config, Presence(scene=SCENE_FULLSCREEN), now=40.0
    )
    assert active.event == "active"
    assert config.get("scene.preset") == "gaming"

    # 切到另一场景（会议）也算游戏 / 全屏场景结束 → 自动恢复
    restored = scene_policy.advance_presence(
        config, Presence(scene=SCENE_MEETING), now=50.0
    )
    assert restored.event == "restored"
    assert restored.restore is not None and restored.restore.ok
    assert config.get("scene.preset") == "custom"
    assert all(config.get(key) == value for key, value in before.items())
    assert config.get("meta.scene_armed") == ""
    assert scene_policy.advance_presence(config, Presence(), now=60.0).event == "none"


def test_advance_presence_meeting_scene_restores_only_after_seen(config: Config) -> None:
    assert scene_policy.prepare_scene(config, scene_policy.KIND_MEETING).ok
    # 尚未看到会议场景：全屏游戏不会触发恢复
    assert (
        scene_policy.advance_presence(
            config, Presence(scene=SCENE_FULLSCREEN), now=1.0
        ).event
        == "armed"
    )
    assert config.get("scene.preset") == "focus"
    assert (
        scene_policy.advance_presence(
            config, Presence(scene=SCENE_MEETING), now=2.0
        ).event
        == "entered"
    )
    # 会议结束 → 恢复
    assert (
        scene_policy.advance_presence(config, Presence(), now=3.0).event
        == "restored"
    )
    assert config.get("scene.preset") == "custom"


def test_advance_presence_reports_restore_failure(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert scene_policy.prepare_scene(config, scene_policy.KIND_GAMING).ok
    assert (
        scene_policy.advance_presence(
            config, Presence(scene=SCENE_PRESENTATION), now=1.0
        ).event
        == "armed"
    )
    assert (
        scene_policy.advance_presence(
            config, Presence(scene=SCENE_FULLSCREEN), now=2.0
        ).event
        == "entered"
    )
    original_save = config.save
    config.save = lambda: False  # type: ignore[method-assign]
    try:
        event = scene_policy.advance_presence(config, Presence(), now=3.0)
    finally:
        config.save = original_save
    assert event.event == "restore_failed"
    assert event.restore is not None and event.restore.ok is False
    assert config.get("scene.preset") == "gaming"
    assert Config(str(config.path)).get("scene.preset") == "gaming"


# ---------------------------------------------------------------------------
# 核心：前台 Agent 生成中只标记不清理
# ---------------------------------------------------------------------------
def test_generating_rule_ids_requires_foreground_and_cpu_activity() -> None:
    active = _status("doubao", pid=100, cpu=25.0)
    idle = _status("cursor", pid=200, cpu=2.0)
    stopped = _status("kimi", pid=300, cpu=50.0)
    stopped.running = False
    presence = Presence(foreground_pid=100)
    assert scene_policy.generating_rule_ids([active, idle, stopped], presence, 5.0) == {
        "doubao"
    }
    # 前台切到其他进程后，不再标记原 Agent
    assert (
        scene_policy.generating_rule_ids(
            [active, idle], Presence(foreground_pid=999), 5.0
        )
        == set()
    )
    # CPU 不高于阈值视为已空闲，不再标记
    assert (
        scene_policy.generating_rule_ids([idle], Presence(foreground_pid=200), 5.0)
        == set()
    )
    # 无前台 / 异常阈值不崩
    assert scene_policy.generating_rule_ids([active], None, 5.0) == set()
    assert scene_policy.generating_rule_ids([active], Presence(), 5.0) == set()
    assert scene_policy.generating_rule_ids(
        [active], presence, "bad"  # type: ignore[arg-type]
    ) == {"doubao"}


def test_apply_generating_marks_sets_and_clears() -> None:
    status = _status("doubao", pid=100, cpu=30.0)
    marked = scene_policy.apply_generating_marks(
        [status], Presence(foreground_pid=100), 5.0
    )
    assert marked == {"doubao"}
    assert status.cleanup_mark == scene_policy.MARK_GENERATING
    scene_policy.apply_generating_marks([status], Presence(), 5.0)
    assert status.cleanup_mark == ""


def test_alert_manager_marks_generating_and_never_auto_cleans(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    alerts = AlertManager(config)
    shown: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False: shown.append(
            {"rule_id": status.rule_id, "auto_cleaned": auto_cleaned}
        ),
    )
    cleaned: list[str] = []
    alerts.clean_handler = lambda rule_id: cleaned.append(rule_id) or True
    alerts.presence_provider = lambda: Presence(foreground_pid=100)
    config.set("monitor.agent_limit_mb", 800, autosave=False)
    config.set("monitor.agent_limit_auto_clean", True, autosave=False)

    status = _status("doubao", pid=100, memory_mb=1500.0, cpu=50.0)
    alerts.check([status], _Snapshot())
    assert cleaned == []
    assert status.cleanup_mark == "generating"
    assert len(shown) == 1 and shown[0]["auto_cleaned"] is False

    # 同一冷却内不重复提示，也不会自动清理
    alerts.check([status], _Snapshot())
    assert cleaned == []

    # 生成结束（CPU 降到空闲）且跨过限值冷却后，自动回收恢复
    status.cpu_percent = 0.0
    status.idle_sec = 999.0
    alerts._last_alert.clear()
    alerts.check([status], _Snapshot())
    assert cleaned == ["doubao"]
    assert status.cleanup_mark == ""


def test_schedule_pids_skip_generating_even_without_foreground_switch(
    main_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = main_window
    generating = _status("doubao", pid=100, cpu=40.0, memory_mb=1500.0)
    generating.idle_sec = 999.0
    other = _status("cursor", pid=200, cpu=0.0, memory_mb=1000.0)
    other.idle_sec = 999.0
    window.statuses = [generating, other]
    window._presence_now = Presence(foreground_pid=100)
    window.config.set("cleanup.skip_foreground_agent", False, autosave=False)
    window.config.set("cleanup.min_process_memory_mb", 32, autosave=False)
    assert sorted(window._schedule_pids()) == [200]

    # 生成结束、CPU 空闲且关闭前台跳过后，重新进入可清理集合
    generating.cpu_percent = 0.0
    assert sorted(window._schedule_pids()) == [100, 200]
    # 手动一键优化始终可用
    assert sorted(window._all_cleanable_pids()) == [100, 200]


# ---------------------------------------------------------------------------
# 核心：规则可视化数据
# ---------------------------------------------------------------------------
def test_scene_rules_reflect_switches_and_snapshot(config: Config) -> None:
    rows = {row.key: row for row in scene_policy.scene_rules(config, Presence(), False)}
    assert set(rows) == {"lock", "battery", "presentation", "meeting"}
    assert all(row.enabled for row in rows.values())
    assert all(not row.active and not row.blocked for row in rows.values())

    locked = scene_policy.scene_rules(config, Presence(scene=SCENE_LOCKED), True)
    by_key = {row.key: row for row in locked}
    assert by_key["lock"].active and by_key["lock"].blocked
    assert by_key["battery"].active and by_key["battery"].blocked
    assert not by_key["presentation"].active and not by_key["presentation"].blocked
    assert not by_key["meeting"].blocked

    fullscreen = {
        row.key: row
        for row in scene_policy.scene_rules(config, Presence(scene=SCENE_FULLSCREEN), False)
    }
    assert fullscreen["presentation"].active and fullscreen["presentation"].blocked
    assert not fullscreen["meeting"].active

    # 关闭对应避让开关：active 仍展示真实当前状态，但不再 blocked
    config.set("cleanup.pause_when_locked", False, autosave=False)
    config.set("cleanup.schedule_skip_on_battery", False, autosave=False)
    off = {
        row.key: row
        for row in scene_policy.scene_rules(config, Presence(scene=SCENE_LOCKED), True)
    }
    assert off["lock"].active and not off["lock"].blocked
    assert off["battery"].active and not off["battery"].blocked


def test_current_scene_is_avoided_helper(config: Config) -> None:
    assert not scene_policy.current_scene_is_avoided(config, Presence())
    assert scene_policy.current_scene_is_avoided(
        config, Presence(scene=SCENE_FULLSCREEN)
    )
    config.set("cleanup.pause_on_fullscreen", False, autosave=False)
    assert not scene_policy.current_scene_is_avoided(
        config, Presence(scene=SCENE_FULLSCREEN)
    )


# ---------------------------------------------------------------------------
# 主窗口：进入前整理一次 / 场景内自动路径 0 / 结束后恢复 / 手动仍有效
# ---------------------------------------------------------------------------
def test_main_window_scene_prepare_auto_path_zero_and_restore(
    main_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = main_window
    monkeypatch.setattr("app.ui.main_window.is_on_battery", lambda: False)
    before_scan = window.config.get("monitor.scan_interval_sec")
    before_preset = window.config.get("scene.preset")
    runs: list[tuple] = []
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda pids, scope="", respect=True: runs.append((list(pids), scope)) or True,
    )

    # 场景处于全屏：用户点击「进入游戏前整理一次」→ 手动整理 1 次 + 切换预设
    window.presence = PresenceMonitor(
        probe=lambda: Presence(scene=SCENE_FULLSCREEN, foreground_pid=100)
    )
    window._presence_now = Presence(scene=SCENE_FULLSCREEN, foreground_pid=100)
    window._on_scene_prepare_requested(scene_policy.KIND_GAMING)
    assert len(runs) == 1
    assert window.config.get("scene.preset") == "gaming"
    assert window.config.get("monitor.silent_mode") is True
    assert scene_policy.armed_kind(window.config) == "gaming"
    window._refresh_presence()  # 进入匹配场景：只标记 seen_active，不清理
    assert len(runs) == 1
    page = window.settings_page
    assert "进行中" in page.lbl_scene_policy_status.text()
    assert not page.btn_scene_prepare_gaming.isEnabled()
    assert page.btn_scene_restore.isEnabled()

    # 场景内：定时触发被避让，自动清理次数保持 0
    status = _status("doubao", pid=100, cpu=0.0, memory_mb=900.0)
    status.idle_sec = 999.0
    window.statuses = [status]
    window._on_schedule_due("time")
    assert len(runs) == 1  # 只有刚才用户手动触发的那一次

    # 手动一键优化（不经过自动路径）仍然可用
    window._clean_all()
    assert len(runs) == 2
    window._on_schedule_due("time")
    assert len(runs) == 2  # 自动路径仍为 0

    # 场景结束 → 自动恢复进入前设置，且不自动清理
    window.presence = PresenceMonitor(probe=lambda: Presence())
    window._refresh_presence()
    assert scene_policy.armed_kind(window.config) == ""
    assert window.config.get("scene.preset") == before_preset
    assert window.config.get("monitor.scan_interval_sec") == before_scan
    assert window.config.get("monitor.silent_mode") is False
    assert len(runs) >= 1
    assert "尚未准备" in page.lbl_scene_policy_status.text()


def test_main_window_manual_alert_clean_works_inside_scene(
    main_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = main_window
    status = _status("doubao", pid=100, cpu=50.0, memory_mb=1500.0)
    window.statuses = [status]
    window._presence_now = Presence(scene=SCENE_FULLSCREEN, foreground_pid=100)
    window.config.set("cleanup.pause_on_fullscreen", True, autosave=False)
    runs: list[tuple] = []
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda pids, scope="", respect=True: runs.append((list(pids), scope)) or True,
    )
    submitted = window._on_alert_clean("doubao")
    assert submitted is True
    assert len(runs) == 1 and runs[0][0] == [100]
    assert "提醒清理" in runs[0][1]

def test_main_window_manual_restore_button_works(
    main_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = main_window
    monkeypatch.setattr("app.ui.main_window.is_on_battery", lambda: False)
    runs: list[tuple] = []
    monkeypatch.setattr(
        window, "_run_cleanup", lambda pids, scope="", respect=True: runs.append(scope) or True
    )
    window.presence = PresenceMonitor(probe=lambda: Presence())
    window._presence_now = Presence()
    page = window.settings_page
    page.btn_scene_prepare_meeting.click()
    assert scene_policy.armed_kind(window.config) == "meeting"
    assert window.config.get("scene.preset") == "focus"
    assert len(runs) == 1
    page.btn_scene_restore.click()
    assert scene_policy.armed_kind(window.config) == ""
    assert window.config.get("scene.preset") == "custom"
    assert page.btn_scene_prepare_meeting.isEnabled()


# ---------------------------------------------------------------------------
# 设置页可视化 / 四语 / 控制台生成中标记
# ---------------------------------------------------------------------------
def test_settings_scene_policy_controls_and_rule_visualization(
    main_window, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = main_window
    page = window.settings_page
    assert hasattr(page, "btn_scene_prepare_gaming")
    assert hasattr(page, "btn_scene_prepare_meeting")
    assert hasattr(page, "btn_scene_restore")
    assert "尚未准备进入场景" in page.lbl_scene_policy_status.text()
    assert not page.btn_scene_restore.isEnabled()

    # 同步场景与电池快照：四行规则文案反映启用态 / 当前态
    page.sync_scene_policy_snapshot(Presence(scene=SCENE_LOCKED), True)
    lock_text = page._scene_rule_rows["lock"][1].text()
    battery_text = page._scene_rule_rows["battery"][1].text()
    assert "锁屏规则：已开启" in lock_text and "当前：已锁屏" in lock_text
    assert "电池规则：已开启" in battery_text and "当前：电池供电" in battery_text
    assert "生效时" in lock_text

    config.set("cleanup.pause_when_locked", False, autosave=False)
    page.sync_scene_policy_snapshot(Presence(scene=SCENE_LOCKED), True)
    lock_text2 = page._scene_rule_rows["lock"][1].text()
    assert "锁屏规则：已关闭" in lock_text2
    assert "关闭后锁屏仍会按原规则自动清理" in lock_text2

    page.sync_scene_policy_snapshot(Presence(scene=SCENE_PRESENTATION), False)
    pres_text = page._scene_rule_rows["presentation"][1].text()
    assert "当前：演示模式" in pres_text and "当前：外接电源" in page._scene_rule_rows["battery"][1].text()


def test_dashboard_marks_foreground_generating_agent(main_window) -> None:
    window = main_window
    status = _status("doubao", pid=100, cpu=40.0)
    window.statuses = [status]
    window._presence_now = Presence(foreground_pid=100)
    window._apply_generating_marks()
    assert status.cleanup_mark == "generating"
    window.dashboard.set_statuses(window.statuses)
    root = window.dashboard.tree.invisibleRootItem()
    item = next(
        root.child(i)
        for i in range(root.childCount())
        if root.child(i).data(0, ROLE_ID) == "doubao"
    )
    assert item is not None
    assert "仅标记" in item.text(1)
    assert "前台 Agent 生成中" in item.toolTip(1)

    # 空闲后标记自动清除
    status.cpu_percent = 0.0
    window._apply_generating_marks()
    assert status.cleanup_mark == ""
    window.dashboard.set_statuses(window.statuses)
    root = window.dashboard.tree.invisibleRootItem()
    item2 = next(
        root.child(i)
        for i in range(root.childCount())
        if root.child(i).data(0, ROLE_ID) == "doubao"
    )
    assert "仅标记" not in item2.text(1)


def test_ap82_i18n_has_four_languages() -> None:
    from app.core.i18n_catalog_ui_w import ROW_COUNT, ROWS

    assert len(ROWS) == ROW_COUNT == 54
    kwargs = {"scene": "Gaming", "preset": "Gaming", "count": "2", "title": "Lock", "state": "On", "current": "Now: unlocked", "effect": "x"}
    try:
        for locale, index in (("zh-TW", 1), ("en", 2), ("ja", 3)):
            i18n.set_language(locale)
            for row in ROWS:
                out = i18n.tr(row[0], **kwargs)
                assert out != row[0]
                assert out == row[index].format(**kwargs)
        i18n.set_language("en")
        assert i18n.tr("进入游戏前整理一次") == "Tidy once before gaming"
        assert i18n.tr("仅标记") == "Marked only"
    finally:
        i18n.reset()