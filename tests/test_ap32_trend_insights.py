"""AP32（v0.51.0 / 阶段 B1）：内存趋势与泄漏嫌疑。

分五块：
  1. `core/trend_store.py`：分桶写入幂等、同分钟去重、保留期清理、坏库隔离、
     分桶均值聚合；
  2. `core/insights.py`：堆叠图拼装、纵轴刻度、最小二乘斜率、两类泄漏嫌疑
     （只涨不落 / 高位未回落）、正常波动不误报、过期数据不报；
  3. 界面组件：趋势图图层与配色、趋势卡三种状态徽标；
  4. 控制台接线：`refresh_trend` 读库出图、`_record_trend` 写库并受开关控制；
  5. 设置页两行与诊断包 `trend.json`。
"""

from __future__ import annotations

import json
import math
import random
import types
import zipfile

import pytest

from app.core.config import Config
from app.core.diagnostic import build_pack, pack_members
from app.core.insights import (
    EMPTY_CHART,
    KIND_RISING,
    KIND_STUCK,
    RANGES,
    LeakSuspect,
    build_chart,
    chart_summary,
    detect_leaks,
    format_suspects,
    linear_slope,
    nice_axis,
)
from app.core.trend_store import (
    DEFAULT_RETENTION_DAYS,
    TrendStore,
    clamp_retention,
)

NOW = 1_800_000_000.0


def _snapshot(used: float = 12000.0, avail: float = 15000.0, pct: float = 44.0):
    return types.SimpleNamespace(used_mb=used, available_mb=avail, percent=pct)


def _status(rule_id: str = "claude-code", name: str = "Claude Code", ws: float = 800.0):
    return types.SimpleNamespace(
        rule_id=rule_id,
        name=name,
        running=True,
        total_memory_mb=ws,
        total_private_mb=ws * 1.2,
    )


def _rows_24h(fn, rule_id: str = "claude-code", name: str = "Claude Code", step: int = 300):
    """造 24 小时、step 秒一桶的 (桶, rule_id, name, MB) 序列。"""
    end = int(NOW // step) * step
    rows = []
    for minute in range(-24 * 60, 1, step // 60):
        rows.append((end + minute * 60, rule_id, name, fn(minute)))
    return rows


# ---------------------------------------------------------------------------
# 1. trend_store
# ---------------------------------------------------------------------------
def test_clamp_retention_bounds():
    assert clamp_retention(14) == 14
    assert clamp_retention(3) == 7
    assert clamp_retention(99) == 30
    assert clamp_retention("abc") == DEFAULT_RETENTION_DAYS
    assert clamp_retention(None) == DEFAULT_RETENTION_DAYS


def test_write_bucket_is_idempotent_and_aggregates(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    try:
        base = 1_800_000_000 - (1_800_000_000 % 300)
        for i in range(3):
            store.write_bucket(
                base + i * 60,
                1000.0 + i * 100,
                5000.0,
                20.0 + i,
                [("a", "A", 200.0 + i * 50, 250.0)],
            )
        # 同一桶重写不增加行数（INSERT OR REPLACE），Agent 行先删后插也不重复
        store.write_bucket(base, 1000.0, 5000.0, 20.0, [("a", "A", 200.0, 250.0)])
        stats = store.stats()
        assert stats.system_rows == 3
        assert stats.agent_rows == 3

        systems = store.system_buckets(base - 60, 300)
        assert len(systems) == 1
        assert systems[0][0] == base
        assert systems[0][1] == round((1000 + 1100 + 1200) / 3, 1)

        agents = store.agent_buckets(base - 60, 300)
        assert len(agents) == 1
        assert agents[0][1] == "a" and agents[0][2] == "A"
        assert agents[0][3] == round((200 + 250 + 300) / 3, 1)
    finally:
        store.close()


def test_record_dedupes_within_same_minute(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    try:
        assert store.record(_snapshot(), [_status()], now=1_800_000_010.0) is True
        # 同一分钟的第二次采样直接跳过
        assert store.record(_snapshot(), [_status()], now=1_800_000_040.0) is False
        assert store.stats().system_rows == 1
        # 下一分钟才落盘
        assert store.record(_snapshot(), [_status()], now=1_800_000_065.0) is True
        assert store.stats().system_rows == 2
        # 没运行的 Agent 不写行
        stopped = _status()
        stopped.running = False
        store.record(_snapshot(), [stopped], now=1_800_000_130.0)
        assert store.stats().agent_rows == 2
    finally:
        store.close()


def test_prune_drops_rows_older_than_retention(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"), retention_days=7)
    try:
        old = int(NOW) - 9 * 86400
        recent = int(NOW) - 600
        store.write_bucket(old, 1000.0, 5000.0, 20.0, [("a", "A", 100.0, 100.0)])
        store.write_bucket(recent, 1000.0, 5000.0, 20.0, [("a", "A", 100.0, 100.0)])
        removed = store.prune(now=NOW, force=True)
        assert removed == 2  # 各删一条 system + agent
        stats = store.stats()
        assert stats.system_rows == 1 and stats.agent_rows == 1
        assert stats.first_ts == recent
    finally:
        store.close()


def test_corrupt_database_is_quarantined_and_rebuilt(tmp_path):
    path = tmp_path / "trend.db"
    path.write_bytes(b"this is definitely not a sqlite database" * 10)
    store = TrendStore(str(path))
    try:
        assert store.write_bucket(1_800_000_000, 1000.0, 5000.0, 20.0) is False
        quarantined = list(tmp_path.glob("trend.db.bad-*"))
        assert len(quarantined) == 1
        # 下一次写入重新建库成功
        assert store.write_bucket(1_800_000_060, 1000.0, 5000.0, 20.0) is True
        assert store.stats().system_rows == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. insights：图表与判定
# ---------------------------------------------------------------------------
def test_nice_axis_picks_readable_steps():
    assert nice_axis(21400.0) == (30000.0, 10000.0)
    assert nice_axis(9800.0) == (10000.0, 2500.0)
    assert nice_axis(500.0) == (600.0, 200.0)
    assert nice_axis(0.0) == (0.0, 0.0)
    assert nice_axis(-5.0) == (0.0, 0.0)


def test_linear_slope_matches_least_squares():
    assert linear_slope([(0, 100.0), (1, 102.0), (2, 104.0), (3, 106.0)]) == pytest.approx(2.0)
    assert linear_slope([(0, 5.0), (1, 5.0), (2, 5.0)]) == pytest.approx(0.0)
    assert linear_slope([(1, 5.0)]) == 0.0
    assert linear_slope([]) == 0.0


def test_build_chart_stacks_layers_and_other_agents():
    spec = RANGES[0]  # 1 小时，1 分钟一桶
    base = int(NOW) - 600
    system_rows = [(base + i * 60, 1000.0, 20.0) for i in range(3)]
    agent_rows = [
        (base, "a", "Agent A", 300.0),
        (base, "b", "Agent B", 200.0),
        (base, "c", "Agent C", 50.0),
        (base + 60, "a", "Agent A", 320.0),
        (base + 120, "a", "Agent A", 340.0),
    ]
    chart = build_chart(system_rows, agent_rows, spec, now=NOW, top_n=2)
    assert len(chart.points) == 3
    # top 2 按平均工作集选：a / b；c 归到「其他 Agent」
    assert chart.agent_ids == ("a", "b")
    first = chart.points[0]
    assert first.system_other_mb == 450.0  # 1000 - (300+200+50)
    assert first.other_agents_mb == 50.0
    assert dict(first.agent_mb) == {"a": 300.0, "b": 200.0}
    assert chart.stack_total(first) == 1000.0
    second = chart.points[1]
    assert dict(second.agent_mb) == {"a": 320.0, "b": 0.0}
    assert chart.max_mb == 1000.0

    # 只有系统行没 Agent：整块都是「系统与其他」
    only_system = build_chart(system_rows, [], spec, now=NOW)
    assert only_system.agent_ids == ()
    assert only_system.points[0].system_other_mb == 1000.0

    # 没有系统采样就没有点（留白，不造假）
    assert build_chart([], agent_rows, spec, now=NOW).empty


def test_detect_leaks_flags_rising_agent():
    rows = _rows_24h(lambda minute: 400.0 + 700.0 * (minute + 1440) / 1440.0)
    suspects = detect_leaks(rows, now=NOW)
    assert len(suspects) == 1
    item = suspects[0]
    assert item.kind == KIND_RISING and item.kind_label == "只涨不落"
    assert item.slope_mb_per_hour >= 25.0
    assert "涨到" in item.text


def test_detect_leaks_flags_stuck_agent():
    rng = random.Random(7)

    def claude(minute: int) -> float:
        if minute >= -180:
            if minute >= -120:
                return 2280.0 + rng.uniform(-30, 30)
            return 2500.0 + rng.uniform(-30, 30)
        return (
            1400.0
            - 240.0 * (minute + 1440) / 1260.0
            + 110.0 * math.sin(2 * math.pi * minute / 780.0)
            + rng.uniform(-60, 60)
        )

    suspects = detect_leaks(_rows_24h(claude), now=NOW)
    assert len(suspects) == 1
    item = suspects[0]
    assert item.kind == KIND_STUCK and item.kind_label == "高位未回落"
    assert item.peak_age_hours >= 0.5
    assert item.retained_pct >= 85.0


def test_detect_leaks_ignores_normal_fluctuation():
    """在基线附近正常波动的 Agent 不能报「高位未回落」（24h 最大值本就是噪声上沿）。"""
    rows = _rows_24h(lambda minute: 900.0 + 120.0 * math.sin(2 * math.pi * minute / 540.0))
    assert detect_leaks(rows, now=NOW) == []


def test_detect_leaks_needs_fresh_and_enough_points():
    rising = lambda minute: 400.0 + 700.0 * (minute + 1440) / 1440.0  # noqa: E731
    rows = _rows_24h(rising)
    stale_now = NOW + 3600.0  # 最后一个点已经是一个多小时前
    assert detect_leaks(rows, now=stale_now) == []
    few = [row for row in rows if row[0] >= int(NOW) - 20 * 60]  # 只有 5 个点
    assert detect_leaks(few, now=NOW) == []


def test_chart_summary_and_format_suspects():
    assert "还在积累数据" in chart_summary(EMPTY_CHART, RANGES[1])
    assert "还在积累数据" in chart_summary(EMPTY_CHART, RANGES[0])

    spec = RANGES[0]
    base = int(NOW) - 300
    chart = build_chart(
        [(base, 1000.0, 20.0), (base + 60, 1100.0, 22.0)],
        [],
        spec,
        now=NOW,
    )
    text = chart_summary(chart, spec)
    assert "近 1 小时" in text and "峰值" in text and "Agent 合计" in text

    suspects = [
        LeakSuspect("a", "A", KIND_RISING, 900.0, 900.0, 100.0, 0.0, 30.0, "A 在涨")
        for _ in range(5)
    ]
    lines = format_suspects(suspects, limit=3)
    assert len(lines) == 4
    assert lines[0].startswith("【只涨不落】")
    assert "还有 2 个" in lines[-1]
    assert format_suspects([]) == []


# ---------------------------------------------------------------------------
# 3. 界面组件：趋势图与趋势卡
# ---------------------------------------------------------------------------
def test_trend_chart_layers_and_colors():
    from app.ui.components.trend import TrendChart

    spec = RANGES[0]
    base = int(NOW) - 120
    chart = build_chart(
        [(base, 1000.0, 20.0), (base + 60, 1000.0, 20.0)],
        [
            (base, "claude-code", "Claude Code", 300.0),
            (base, "cursor", "Cursor", 100.0),
            (base, "cline", "Cline", 40.0),
            (base + 60, "claude-code", "Claude Code", 320.0),
        ],
        spec,
        now=NOW,
        top_n=2,
    )
    widget = TrendChart()
    try:
        widget.set_chart(chart, {"claude-code": "#D97757"}, gap_sec=90.0)
        layers = widget.layers()
        assert [key for key, _name, _values in layers] == ["sys", "claude-code", "cursor", "other"]
        assert layers[1][2] == [300.0, 320.0]
        assert widget.layer_color("claude-code") == "#D97757"
        assert widget.layer_color("cursor").startswith("#")  # 没给颜色就退回主题主色
        # 断档超过 gap 时切成两段绘制
        assert len(widget._runs()) == 1
        assert widget.sizeHint().height() == 184
    finally:
        widget.deleteLater()


def test_trend_card_chip_states():
    from app.ui.components.trend import TrendCard

    card = TrendCard()
    try:
        assert card.chip_state.text() == "积累中"
        assert card.current_index() == 1

        chart = build_chart([], [], RANGES[1], now=NOW)
        card.set_chart(chart, "空", [])
        assert card.chip_state.text() == "积累中"
        assert not card.lbl_suspects.isVisibleTo(card)

        base = int(NOW) - 300
        rows = [(base + i * 60, 1000.0, 20.0) for i in range(5)]
        chart = build_chart(rows, [], RANGES[1], now=NOW)
        card.set_chart(chart, "正常", [])
        assert card.chip_state.text() == "未发现只涨不落"

        card.set_chart(chart, "正常", ["【只涨不落】A 在涨", "【高位未回落】B 没落"])
        assert card.chip_state.text() == "疑似 2 个 Agent"
        assert "A 在涨" in card.lbl_suspects.text()

        card.set_unavailable("趋势记录已关闭")
        assert card.chip_state.text() == "未启用"
        assert card.lbl_summary.text() == "趋势记录已关闭"
        assert card.chart.layers() == []
    finally:
        card.deleteLater()


# ---------------------------------------------------------------------------
# 4. 控制台接线
# ---------------------------------------------------------------------------
def test_dashboard_refresh_trend_reads_store(main_window):
    window = main_window
    dashboard = window.dashboard
    store = window.trend_store
    assert store is not None

    def trend_now() -> float:
        import time

        return time.time()

    now = trend_now()
    end = int(now // 60) * 60
    store.clear()
    for i in range(-30, 1):
        stamp = end + i * 60
        store.write_bucket(
            stamp,
            11000.0 + i * 10,
            15000.0,
            40.0,
            [("claude-code", "Claude Code", 800.0 + i * 5, 900.0)],
        )

    dashboard.refresh_trend()
    assert "近 24 小时" in dashboard.trend_card.lbl_summary.text()
    assert dashboard.trend_card.chip_state.text() != "未启用"
    assert dashboard.trend_card.chart.layers()  # 画出了图层

    # 切到 1 小时：摘要随之变化
    dashboard.trend_card.range_switch.setCurrentIndex(0)
    dashboard.refresh_trend()
    assert "近 1 小时" in dashboard.trend_card.lbl_summary.text()

    # 关掉开关但库里已有数据：曲线照画，摘要说明「记录已关闭」
    window.config.set("monitor.trend_enabled", False, autosave=False)
    dashboard.refresh_trend()
    assert dashboard.trend_card.lbl_summary.text().startswith("（趋势记录已关闭")

    # 关掉开关且库里没数据：显示「未启用」
    store.clear()
    dashboard.refresh_trend()
    assert dashboard.trend_card.chip_state.text() == "未启用"
    assert "趋势记录已关闭" in dashboard.trend_card.lbl_summary.text()
    window.config.set("monitor.trend_enabled", True, autosave=False)
    dashboard.refresh_trend()


def test_record_trend_writes_once_per_minute_and_respects_switch(main_window):
    from app.core.memory import MemorySnapshot

    window = main_window
    store = window.trend_store
    store.clear()
    store._last_bucket = 0
    window.statuses = [_status()]
    snapshot = MemorySnapshot.capture()

    window._record_trend(snapshot)
    stats = store.stats()
    assert stats.system_rows == 1
    assert stats.agent_rows == 1

    # 同一分钟再调一次：不新增行
    window._record_trend(snapshot)
    assert store.stats().system_rows == 1

    # 关掉开关后不再记录
    window.config.set("monitor.trend_enabled", False, autosave=False)
    store.clear()
    store._last_bucket = 0
    window._record_trend(snapshot)
    assert store.stats().system_rows == 0
    window.config.set("monitor.trend_enabled", True, autosave=False)


# ---------------------------------------------------------------------------
# 5. 设置页与诊断包
# ---------------------------------------------------------------------------
def test_settings_monitor_has_trend_rows(config):
    from PySide6.QtWidgets import QLabel

    from app.ui.settings import SettingsPage

    page = SettingsPage(config)
    try:
        texts = {label.text() for label in page.findChildren(QLabel)}
        assert "记录内存趋势" in texts
        assert "趋势保留天数" in texts
        assert config.get("monitor.trend_enabled") is True
        assert config.get("monitor.trend_retention_days") == 14
    finally:
        page.deleteLater()


def test_diagnostic_pack_includes_trend_json(tmp_path):
    config = Config(str(tmp_path / "config.json"))
    config.data["agent_rules"] = []
    # 还没有趋势库时不出 trend.json
    saved = build_pack(config, tmp_path / "diag_no_trend.zip", scan=False)
    assert "trend.json" not in pack_members(saved)

    store = TrendStore(config.trend_path)
    store.write_bucket(1_800_000_000, 11000.0, 15000.0, 40.0, [("a", "A", 900.0, 1000.0)])
    store.close()

    saved = build_pack(config, tmp_path / "diag.zip", scan=False)
    members = pack_members(saved)
    assert "trend.json" in members
    with zipfile.ZipFile(saved) as bundle:
        payload = json.loads(bundle.read("trend.json").decode("utf-8"))
    assert payload["stats"]["system_rows"] == 1
    assert payload["trend_enabled"] is True
    assert isinstance(payload["leak_suspects"], list)
