"""AP80（v0.68.0）：时段基线异常 —— 本地学习、显著偏离阈值、告警开关、误报率回放。"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.core import i18n
from app.core.baseline import (
    BaselineTracker,
    build_model,
    detect,
    run_backtest,
    synthetic_benchmark_samples,
)
from app.core.config import Config
from app.core.memory import MemorySnapshot
from app.core.presence import Presence
from app.core.scanner import AgentStatus

ANCHOR = datetime(2026, 12, 20, 15, 0)
NOW = ANCHOR.timestamp()


def _slot_ts(days_ago: int, hour: int, minute: int = 0) -> int:
    return int(
        (ANCHOR - timedelta(days=days_ago)).replace(hour=hour, minute=minute, second=0).timestamp()
    )


def _history(
    rule_id: str, hour: int, values: list[float], name: str = "Test Agent"
) -> list[tuple[int, str, str, float]]:
    return [
        (_slot_ts(day, hour), rule_id, name, value) for day, value in enumerate(values, start=1)
    ]


class _FakeStore:
    def __init__(self, rows: list[tuple[int, str, str, float]]) -> None:
        self.rows = rows
        self.calls = 0

    def agent_memory_rows(self, since: float, until: float | None = None):
        self.calls += 1
        return [row for row in self.rows if row[0] >= since and (until is None or row[0] <= until)]


def _status(rule_id: str = "cursor", mb: float = 900.0, running: bool = True) -> AgentStatus:
    return AgentStatus(
        rule_id=rule_id,
        name="Cursor" if rule_id == "cursor" else rule_id,
        running=running,
        total_memory_mb=mb,
        total_private_mb=mb * 0.8,
    )


def _isolate_baseline(alerts) -> None:
    cfg = alerts.config
    cfg.set("monitor.agent_limit_enabled", False, autosave=False)
    cfg.set("monitor.alert_enabled", False, autosave=False)
    cfg.set("monitor.system_alert_enabled", False, autosave=False)
    cfg.set("monitor.baseline_alert_enabled", True, autosave=False)
    cfg.set("monitor.baseline_cooldown_sec", 1800, autosave=False)
    alerts.presence_provider = lambda: Presence()


# ---------------------------------------------------------------------------
# 核心：学习与判定
# ---------------------------------------------------------------------------
def test_learns_time_slot_baseline_and_excludes_today():
    rows = _history("cursor", 15, [480, 500, 520, 510])
    rows.extend(_history("cursor", 9, [280, 300, 320, 310]))
    rows.append((_slot_ts(0, 15, 30), "cursor", "Cursor", 2500.0))  # 当天异常不得抬高基线
    model = build_model(rows, now=NOW)
    slot = model.for_rule("cursor", 15)
    assert slot is not None
    # 4 个历史值的中位数 505；当天 2500 没被计入
    assert slot.median_mb == 505.0
    assert slot.days == 4
    assert slot.samples == 4
    assert model.for_rule("cursor", 9).median_mb == 305.0
    # 同 Agent 不同小时段互不串用
    assert model.for_rule("cursor", 12) is None


def test_cold_start_requires_three_distinct_days():
    model = build_model(_history("cursor", 15, [300, 320]), now=NOW)
    assert model.for_rule("cursor", 15) is None
    assert detect(model, "cursor", "Cursor", 2000.0, now=NOW) is None

    model2 = build_model(_history("cursor", 15, [300, 320, 310]), now=NOW)
    slot = model2.for_rule("cursor", 15)
    assert slot is not None and slot.days == 3 and slot.median_mb == 310.0


def test_significant_deviation_requires_ratio_delta_and_robust_sigma():
    # 非常稳的 300 MB 基线：倍数 1.5 与绝对 +150 都是 450
    model = build_model(_history("cursor", 15, [300, 300, 300, 300]), now=NOW)
    assert detect(model, "cursor", "Cursor", 449.0, now=NOW) is None
    hit = detect(model, "cursor", "Cursor", 450.0, now=NOW)
    assert hit is not None
    assert hit.ratio == 1.5
    assert hit.median_mb == 300.0 and hit.threshold_mb == 450.0

    # 低基线 200 MB：+150 的绝对增量比 1.5 倍（300）更严格 → 阈值 350
    low = build_model(_history("cursor", 15, [200, 200, 200]), now=NOW)
    assert detect(low, "cursor", "Cursor", 340.0, now=NOW) is None
    assert detect(low, "cursor", "Cursor", 350.0, now=NOW) is not None

    # 噪声大的基线：4σ 才是主导条件，避免把正常波动当异常
    noisy = build_model(_history("cursor", 15, [500, 550, 450, 600, 500, 700]), now=NOW)
    slot = noisy.for_rule("cursor", 15)
    assert slot is not None
    assert slot.median_mb == 525.0
    assert slot.mad_mb == 50.0
    assert slot.trigger_mb >= 525.0 + 4 * 1.4826 * 50.0 - 0.1
    assert detect(noisy, "cursor", "Cursor", slot.trigger_mb - 1, now=NOW) is None
    assert detect(noisy, "cursor", "Cursor", slot.trigger_mb + 1, now=NOW) is not None

    # 极小基线不参与判定，避免 40 → 300 这种小对象噪声
    tiny = build_model(_history("cursor", 15, [40, 40, 40]), now=NOW)
    assert detect(tiny, "cursor", "Cursor", 1000.0, now=NOW) is None


def test_tracker_caches_model_and_checks_only_running_agents():
    store = _FakeStore(_history("cursor", 15, [300, 310, 320]))
    tracker = BaselineTracker(store, now_fn=lambda: NOW, ttl_sec=300)
    assert len(tracker.check_statuses([_status("cursor", 900.0)])) == 1
    assert tracker.check_statuses([_status("cursor", 900.0, running=False)]) == []
    assert tracker.check_statuses([_status("cursor", 400.0)]) == []
    assert store.calls == 1
    # TTL 过期后重查；force 可立即刷新
    tracker._now = lambda: NOW + 301
    tracker.check_statuses([_status("cursor", 900.0)])
    assert store.calls == 2
    tracker.invalidate()
    tracker.check_statuses([_status("cursor", 900.0)])
    assert store.calls == 3


def test_tracker_survives_missing_or_broken_store():
    class Broken:
        def agent_memory_rows(self, since, until=None):
            raise RuntimeError("db locked")

    tracker = BaselineTracker(Broken(), now_fn=lambda: NOW)
    assert tracker.check_statuses([_status("cursor", 900.0)]) == []
    assert tracker.model().empty


# ---------------------------------------------------------------------------
# 告警通道：只对显著偏离告警，可关闭
# ---------------------------------------------------------------------------
def test_alert_manager_fires_baseline_once_and_can_be_disabled(config, monkeypatch):
    from app.ui import alert_manager as alert_module
    from app.ui.alert_manager import AlertManager

    monkeypatch.setattr(alert_module.time, "time", lambda: NOW)
    alerts = AlertManager(config)
    _isolate_baseline(alerts)
    store = _FakeStore(_history("cursor", 15, [300, 310, 320]))
    alerts.baseline_tracker = BaselineTracker(store, now_fn=lambda: NOW)
    calls: list[dict] = []

    def fake_show(status, reason="idle", limit_mb=0.0, auto_cleaned=False, anomaly=None):
        calls.append(
            {
                "rule_id": status.rule_id,
                "reason": reason,
                "mb": anomaly.current_mb if anomaly else 0,
            }
        )

    monkeypatch.setattr(alerts, "_show", fake_show)
    alerts._last_alert = {}

    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert len(calls) == 1
    assert calls[0]["reason"] == "baseline"
    assert calls[0]["mb"] == 900.0

    # 冷却期内不重复弹
    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert len(calls) == 1

    # 可关闭：即使冷却已过也不再弹
    alerts._last_alert = {}
    config.set("monitor.baseline_alert_enabled", False, autosave=False)
    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert len(calls) == 1


def test_alert_manager_silent_snooze_and_dedup_with_limit(config, monkeypatch):
    from app.ui import alert_manager as alert_module
    from app.ui.alert_manager import AlertManager

    monkeypatch.setattr(alert_module.time, "time", lambda: NOW)
    alerts = AlertManager(config)
    _isolate_baseline(alerts)
    store = _FakeStore(_history("cursor", 15, [300, 310, 320]))
    alerts.baseline_tracker = BaselineTracker(store, now_fn=lambda: NOW)
    shows: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False, anomaly=None: shows.append(
            {"reason": reason}
        ),
    )

    # 静默模式：只计数不弹
    config.set("monitor.silent_mode", True, autosave=False)
    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert shows == []
    assert alerts.suppressed_count == 1

    # 关闭静默，但在本轮限值通道已经命中 → 基线不重复弹
    config.set("monitor.silent_mode", False, autosave=False)
    config.set("monitor.agent_limit_enabled", True, autosave=False)
    config.set("monitor.agent_limit_mb", 500, autosave=False)
    alerts._last_alert = {}
    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert [item["reason"] for item in shows] == ["limit"]

    # 限值关掉、恢复基线；稍后提醒期内不弹
    config.set("monitor.agent_limit_enabled", False, autosave=False)
    alerts._last_alert = {}
    alerts.snooze("cursor", 600)
    alerts.check([_status("cursor", 900.0)], MemorySnapshot(percent=40.0))
    assert [item["reason"] for item in shows] == ["limit"]


def test_baseline_popup_renders_baseline_copy(qtbot):
    from PySide6.QtWidgets import QLabel

    from app.ui.components.alert import AlertPopup

    popup = AlertPopup(
        "cursor",
        "Cursor",
        900.0,
        reason="baseline",
        baseline_median_mb=300.0,
        baseline_threshold_mb=450.0,
        baseline_hour=15,
    )
    qtbot.addWidget(popup)
    text = "\n".join(label.text() for label in popup.findChildren(QLabel))
    assert "偏离时段基线" in text
    assert "300" in text and "450" in text and "15" in text
    assert "时段基线提醒：Cursor" in popup.accessibleName()


# ---------------------------------------------------------------------------
# 误报率对比数据记录
# ---------------------------------------------------------------------------
def test_backtest_false_positive_rate_drops():
    result = run_backtest()
    data = result.as_dict()
    assert data["total"] == 1536
    assert data["negatives"] == 1456 and data["positives"] == 80
    assert data["old_fp"] == 329 and data["old_tp"] == 39
    assert data["new_fp"] == 0 and data["new_tp"] == 79
    assert data["new_fp_rate"] < data["old_fp_rate"]
    assert data["old_fp_rate"] >= 0.20
    assert data["new_fp_rate"] <= 0.02
    assert data["new_tp_rate"] > data["old_tp_rate"]
    assert data["fp_rate_drop_pct_points"] >= 20.0


def test_benchmark_is_deterministic_and_has_expected_shape():
    first = synthetic_benchmark_samples(now=NOW)
    second = synthetic_benchmark_samples(now=NOW)
    assert len(first) == 3840
    assert [(x.ts, x.rule_id, x.ws_mb, x.anomaly) for x in first] == [
        (x.ts, x.rule_id, x.ws_mb, x.anomaly) for x in second
    ]
    assert len({x.rule_id for x in first}) == 4
    eval_start = int((ANCHOR.replace(hour=0, minute=0, second=0) - timedelta(days=4)).timestamp())
    anomal = [x for x in first if x.anomaly]
    assert len(anomal) == 80
    # 注入异常只出现在评估期（最后 4 天），不污染训练集
    assert all(x.ts >= eval_start for x in anomal)
    assert len({datetime.fromtimestamp(x.ts).date() for x in anomal}) == 4


# ---------------------------------------------------------------------------
# 配置与四语
# ---------------------------------------------------------------------------
def test_baseline_defaults_and_config_validation(config: Config):
    assert config.get("monitor.baseline_alert_enabled") is True
    assert config.get("monitor.baseline_cooldown_sec") == 1800

    config.set("monitor.baseline_cooldown_sec", 5, autosave=False)
    assert config.get("monitor.baseline_cooldown_sec") == 60
    config.set("monitor.baseline_cooldown_sec", 999999, autosave=False)
    assert config.get("monitor.baseline_cooldown_sec") == 86400
    assert config.set("monitor.baseline_alert_enabled", False, autosave=False)
    assert config.get("monitor.baseline_alert_enabled") is False


def test_baseline_i18n_has_english_traditional_and_japanese():
    from app.core.i18n_catalog_ui_u import ROWS

    assert len(ROWS) == 9
    try:
        for locale, index in (("zh-TW", 1), ("en", 2), ("ja", 3)):
            i18n.set_language(locale)
            for row in ROWS:
                out = i18n.tr(
                    row[0],
                    name="Cursor",
                    gb="0.88",
                    hour="15",
                    base="300",
                    threshold="450",
                    now="900",
                    ratio="3.0",
                )
                assert out != row[0]
                assert out == row[index].format(
                    name="Cursor",
                    gb="0.88",
                    hour="15",
                    base="300",
                    threshold="450",
                    now="900",
                    ratio="3.0",
                )
        i18n.set_language("en")
        assert i18n.tr("偏离时段基线") == "Deviates from time-slot baseline"
        assert i18n.tr("时段基线异常提醒") == "Time-slot baseline anomaly alerts"
    finally:
        i18n.reset()
