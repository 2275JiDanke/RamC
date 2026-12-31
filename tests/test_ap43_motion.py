"""AP43（v0.62.1）：动效三档与后台暂停的回归测试。"""

from __future__ import annotations

from app.ui import motion
from app.ui import tokens as tk
from app.ui.components.glass import LivePill, TickerLabel


def _reset_hub() -> None:
    motion.hub.set_foreground(True)


def test_motion_duration_matrix(monkeypatch):
    token = tk.current()
    monkeypatch.setattr(token, "motion_level", "full")
    monkeypatch.setattr(token, "animations", True)
    _reset_hub()
    assert motion.duration(400) == 400
    assert motion.duration(400, ambient=True) == 400

    monkeypatch.setattr(token, "motion_level", "low")
    assert motion.duration(400) == 220
    assert motion.duration(400, ambient=True) == 0  # 低动效不允许常驻循环

    monkeypatch.setattr(token, "motion_level", "off")
    assert motion.duration(400) == 0
    assert motion.allowed() is False

    monkeypatch.setattr(token, "motion_level", "full")
    motion.hub.set_background()
    assert motion.duration(400) == 0  # 退到后台一律直接落终态
    _reset_hub()
    assert motion.duration(400) == 400


def test_ticker_label_text_always_target(qt_application, monkeypatch):
    token = tk.current()
    monkeypatch.setattr(token, "motion_level", "full")
    monkeypatch.setattr(token, "animations", True)
    _reset_hub()
    label = TickerLabel("10.0 GB")
    label.setText("2.68 GB")
    assert label.text() == "2.68 GB"  # 动画期间对外也是最终值
    motion.hub.set_background()
    assert label.text() == "2.68 GB"
    _reset_hub()


def test_live_pill_stops_breathing_in_background(qt_application, monkeypatch):
    token = tk.current()
    monkeypatch.setattr(token, "motion_level", "full")
    monkeypatch.setattr(token, "animations", True)
    _reset_hub()
    pill = LivePill("实时监控中", "live")
    pill.show()
    pill.sync()
    assert pill._timer.isActive()
    motion.hub.set_background()
    assert not pill._timer.isActive()
    _reset_hub()
    pill.sync()
    assert pill._timer.isActive()
    pill.set_state("自动扫描已暂停", "paused")
    pill.sync()
    assert not pill._timer.isActive()
    pill.hide()


def test_config_motion_level_syncs_legacy_bool(config):
    cfg = config
    cfg.set("ui.motion_level", "off")
    assert cfg.get("ui.show_animations") is False
    cfg.set("ui.show_animations", True)
    assert cfg.get("ui.motion_level") == "full"
    cfg.set("ui.motion_level", "low")
    assert cfg.get("ui.show_animations") is True
    assert cfg.get("ui.motion_level") == "low"
