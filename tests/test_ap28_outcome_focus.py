"""AP28（v0.47.0）：清理效果对比 / 回弹解释 + 勿扰（暂停 / 静默 / 稍后提醒）。"""

from __future__ import annotations

import time

from app.core.outcome import (
    VERDICT_EMPTY,
    VERDICT_GOOD,
    VERDICT_PARTIAL,
    VERDICT_PENDING,
    VERDICT_REBOUND,
    agent_rebound_summary,
    build_outcome,
    latest_outcome,
    rebound_series,
)
from app.core.scanner import AgentStatus
from app.ui.alert_manager import AlertManager
from app.ui.tray_controller import TrayController


def _status(rule_id: str = "doubao", memory_mb: float = 1500.0) -> AgentStatus:
    return AgentStatus(
        rule_id=rule_id,
        name=rule_id,
        running=True,
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        cpu_percent=50.0,
        idle_sec=0.0,
    )


class _Snapshot:
    percent = 10.0


def _record(ts: float, freed: float, settle: dict | None = None, **extra) -> dict:
    record = {
        "ts": ts,
        "freed": freed,
        "agents": [{"id": "doubao", "name": "豆包", "mb": freed}],
        "refaults": 120,
        "io_read": 2.5,
        "io_write": 0.5,
    }
    if settle is not None:
        record["settle"] = settle
    record.update(extra)
    return record


# ---------------------------------------------------------------------------
# 核心：outcome.py
# ---------------------------------------------------------------------------
def test_outcome_empty_and_pending():
    empty = build_outcome(None)
    assert empty.verdict == VERDICT_EMPTY and not empty.has_settle
    assert "还没有清理记录" in empty.title

    pending = build_outcome(_record(100.0, 800.0))
    assert pending.verdict == VERDICT_PENDING
    assert pending.drop_pct is None and pending.freed_mb == 800.0
    assert "没有实测" in pending.explanation
    assert "回读" in pending.suggestion


def test_outcome_good_partial_rebound_verdicts():
    good = build_outcome(
        _record(
            100.0,
            1000.0,
            {
                "freed_mb": 1000.0,
                "dropped_mb": 800.0,
                "rebound_mb": 200.0,
                "agents": [{"name": "豆包", "dropped_mb": 800.0}],
            },
        )
    )
    assert good.verdict == VERDICT_GOOD and good.drop_pct == 80.0
    assert good.rebound_mb == 200.0 and good.top_agent == "豆包"
    assert "有效" in good.explanation and "回弹不是清理失败" in good.explanation
    assert good.cost_text == "代价：缺页 120 次 · 磁盘 3.0 MB"

    partial = build_outcome(
        _record(100.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 550.0, "rebound_mb": 450.0})
    )
    assert partial.verdict == VERDICT_PARTIAL and partial.drop_pct == 55.0
    assert "空闲" in partial.suggestion

    rebound = build_outcome(
        _record(100.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 150.0, "rebound_mb": 850.0})
    )
    assert rebound.verdict == VERDICT_REBOUND and rebound.drop_pct == 15.0
    assert "跳过名单" in rebound.suggestion and "稍后提醒" in rebound.suggestion

    # 回落超过报告值：含自然退出，有效率钳在 100%
    natural = build_outcome(
        _record(100.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 1300.0, "rebound_mb": 0.0})
    )
    assert natural.verdict == VERDICT_GOOD and natural.drop_pct == 100.0
    assert "自然退出" in natural.explanation


def test_outcome_uses_record_freed_when_settle_missing_freed_and_handles_zero():
    settle = {"dropped_mb": 400.0, "rebound_mb": 600.0}
    out = build_outcome(_record(100.0, 1000.0, settle))
    assert out.freed_mb == 1000.0 and out.drop_pct == 40.0

    zero = build_outcome(_record(100.0, 0.0, {"freed_mb": 0.0, "dropped_mb": 10.0}))
    assert zero.verdict == VERDICT_PENDING and zero.drop_pct is None

    dirty = build_outcome({"ts": "bad", "freed": "x", "settle": "oops"})
    assert dirty.ts == 0.0 and dirty.freed_mb == 0.0 and dirty.drop_pct is None

    # 未回读时成本极低也有专门文案
    bare = build_outcome({"ts": 1.0, "freed": 0.0})
    assert bare.refaults == 0 and bare.io_mb == 0.0
    assert "没有采样到" in bare.cost_text


def test_rebound_series_and_agent_summary():
    records = [
        _record(300.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 100.0}),
        _record(100.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 800.0}),
        _record(200.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 550.0}),
        _record(400.0, 500.0),  # 无回读，不进曲线
        "bad",
    ]
    series = rebound_series(records)
    assert series == [(100.0, 80.0), (200.0, 55.0), (300.0, 10.0)]
    assert rebound_series(records, limit=2) == [(200.0, 55.0), (300.0, 10.0)]

    summary = agent_rebound_summary(records)
    assert len(summary) == 1
    row = summary[0]
    assert row["name"] == "豆包" and row["cleanups"] == 3
    # 有效回落率按 Agent 累计：平均 (80% + 55% + 10%) / 3
    assert abs(row["drop_pct"] - 48.3) < 0.2

    assert latest_outcome(records).ts == 400.0  # 400 是最新记录（等回读）


# ---------------------------------------------------------------------------
# 告警：暂停 / 静默 / 稍后提醒
# ---------------------------------------------------------------------------
def _manager(config, monkeypatch):
    alerts = AlertManager(config)
    calls: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False: calls.append(
            {"rule_id": status.rule_id, "reason": reason, "auto_cleaned": auto_cleaned}
        ),
    )
    return alerts, calls


def test_pause_blocks_alerts_and_auto_clean_then_resumes(config, monkeypatch):
    alerts, calls = _manager(config, monkeypatch)
    cleaned: list[str] = []
    alerts.clean_handler = lambda rule_id: cleaned.append(rule_id) or True
    config.set("monitor.agent_limit_mb", 800, autosave=False)
    config.set("monitor.agent_limit_auto_clean", True, autosave=False)

    assert alerts.pause_minutes(60)
    assert alerts.is_paused() and alerts.pause_remaining_sec() > 3500
    alerts.check([_status()], _Snapshot())
    assert calls == [] and cleaned == []

    # 重启也能读到暂停截止时间
    assert AlertManager(config).is_paused()

    assert alerts.resume()
    alerts.check([_status()], _Snapshot())
    assert len(calls) == 1 and calls[0]["auto_cleaned"] is True
    assert cleaned == ["doubao"]

    # 过期（手动写一个过去时间）即自动恢复
    config.set("meta.monitor_paused_until", time.time() - 5.0, autosave=False)
    assert not alerts.is_paused()


def test_silent_mode_still_auto_cleans_but_suppresses_popup(config, monkeypatch):
    alerts, calls = _manager(config, monkeypatch)
    cleaned: list[str] = []
    alerts.clean_handler = lambda rule_id: cleaned.append(rule_id) or True
    config.set("monitor.agent_limit_mb", 800, autosave=False)
    config.set("monitor.agent_limit_auto_clean", True, autosave=False)
    seen: list[int] = []
    alerts.suppressed.connect(seen.append)

    assert alerts.set_silent(True) and alerts.is_silent()
    alerts.check([_status()], _Snapshot())
    assert cleaned == ["doubao"] and calls == []
    assert alerts.suppressed_count == 1 and seen == [1]

    # 冷却期内静默计数不重复累加
    alerts.check([_status()], _Snapshot())
    assert alerts.suppressed_count == 1

    assert alerts.set_silent(False)
    assert alerts.suppressed_count == 0
    alerts.check([_status("claude-code")], _Snapshot())
    assert [c["rule_id"] for c in calls] == ["claude-code"]


def test_silent_mode_suppresses_system_warning_and_idle_alert(config, monkeypatch):
    alerts, calls = _manager(config, monkeypatch)
    warnings: list[str] = []
    alerts.systemWarning.connect(warnings.append)
    config.set("monitor.agent_limit_enabled", False, autosave=False)
    config.set("monitor.alert_enabled", True, autosave=False)
    config.set("monitor.alert_threshold_mb", 800, autosave=False)
    config.set("monitor.alert_idle_cpu_max", 5.0, autosave=False)
    config.set("monitor.alert_sustain_sec", 0, autosave=False)
    config.set("monitor.system_alert_enabled", True, autosave=False)
    config.set("monitor.system_alert_threshold_pct", 50, autosave=False)
    alerts.set_silent(True)

    idle = _status("idle-agent", 1200.0)
    idle.cpu_percent = 0.0
    idle.idle_sec = 999.0
    snapshot = _Snapshot()
    snapshot.percent = 95.0
    alerts.check([idle], snapshot)
    assert calls == [] and warnings == [] and alerts.suppressed_count == 2


def test_snooze_suppresses_only_one_agent_until_deadline(config, monkeypatch):
    alerts, calls = _manager(config, monkeypatch)
    config.set("monitor.agent_limit_mb", 800, autosave=False)
    config.set("monitor.agent_limit_cooldown_sec", 10, autosave=False)
    seen: list[tuple[str, int]] = []
    alerts.snoozed.connect(lambda rid, sec: seen.append((rid, sec)))

    assert alerts.snooze("doubao", 600) == 600
    assert alerts.is_snoozed("doubao") and alerts.snooze_remaining_sec("doubao") > 550
    assert seen == [("doubao", 600)]

    alerts.check([_status("doubao"), _status("claude-code")], _Snapshot())
    assert [c["rule_id"] for c in calls] == ["claude-code"]

    # 到期后恢复提醒
    alerts._snoozed_until["doubao"] = time.time() - 1.0
    assert not alerts.is_snoozed("doubao")
    alerts.check([_status("doubao")], _Snapshot())
    assert "doubao" in [c["rule_id"] for c in calls]


# ---------------------------------------------------------------------------
# 托盘 + 主窗口接线
# ---------------------------------------------------------------------------
def test_tray_pause_and_silent_actions_emit(config):
    tray = TrayController(config)
    pauses: list[bool] = []
    silents: list[bool] = []
    tray.pauseToggled.connect(pauses.append)
    tray.silentToggled.connect(silents.append)

    tray.act_pause.trigger()
    assert pauses == [True]
    tray.set_paused(True, 59)
    assert "剩 59 分钟" in tray.act_pause.text()
    tray.set_paused(False)
    assert "暂停监控 1 小时" in tray.act_pause.text()

    tray.act_silent.trigger()
    assert silents == [True]

    config.set("meta.monitor_paused_until", time.time() + 600, autosave=False)
    config.set("monitor.silent_mode", True, autosave=False)
    tray._sync_dnd_state()
    assert tray.act_pause.isChecked() and tray.act_silent.isChecked()


def test_main_window_wires_pause_and_silent_state(config, qtbot, monkeypatch):
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        window._on_tray_pause_toggled(True)
        assert window.alerts.is_paused()
        assert window.tray_controller.act_pause.isChecked()
        assert "监控已暂停" in window._footer_state.text()

        window._on_tray_pause_toggled(False)
        assert not window.alerts.is_paused()
        assert not window.tray_controller.act_pause.isChecked()

        window._on_tray_silent_toggled(True)
        assert config.get("monitor.silent_mode", False) is True
        assert window.alerts.is_silent()
        assert window.tray_controller.act_silent.isChecked()
        assert "静默" in window._footer_state.text()

        window._on_tray_silent_toggled(False)
        assert config.get("monitor.silent_mode", True) is False
        assert not window.alerts.is_silent()
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_dashboard_outcome_card_refreshes(config, qtbot):
    from app.ui.components.outcome import OutcomeCard

    card = OutcomeCard()
    qtbot.addWidget(card)
    card.set_outcome(None, [])
    assert not card.isVisible()  # 未显示前 widget 默认不可见；隐藏状态由 setVisible(False) 标记
    assert card.isHidden()

    out = build_outcome(
        _record(100.0, 1000.0, {"freed_mb": 1000.0, "dropped_mb": 850.0, "rebound_mb": 150.0})
    )
    card.set_outcome(out, [(90.0, 60.0), (100.0, 85.0)])
    assert not card.isHidden()
    assert card.lbl_freed.text() == "1000 MB"
    assert card.lbl_dropped.text() == "850 MB"
    assert card.lbl_rebound.text() == "150 MB"
    assert card.chip_verdict.text() == "有效"
    assert "回弹不是清理失败" in card.lbl_explain.text()
    assert card.lbl_suggest.text().startswith("下一步：")

    # 对比卡内嵌曲线保存了序列并可重绘
    assert card.curve._points == [(90.0, 60.0), (100.0, 85.0)]
    card.resize(640, 220)
    card.grab()  # 触发 paintEvent，确认自绘不抛异常
