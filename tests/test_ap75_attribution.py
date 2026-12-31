"""AP75 / v0.68.0：内存归因 2.0（事件表 + 时间线叠加 + Top 证据 + UI 接线）。"""

from __future__ import annotations

import re
import time

import pytest

from app.core import i18n
from app.core.attribution import (
    DIR_DOWN,
    DIR_INSUFFICIENT,
    DIR_UP,
    EVENT_CLEANUP,
    EVENT_LLM_LOAD,
    EVENT_LLM_UNLOAD,
    EVENT_PROCESS_NEW,
    EVENT_RULE_CHANGE,
    EVENT_SCENE_SWITCH,
    EVENT_SETTLE,
    build_report,
    format_event,
    format_evidence,
    summary_text,
)
from app.core.insights import RANGES
from app.core.trend_store import EventRecord, TrendStore

_CJK = re.compile(r"[\u4e00-\u9fff]")
T0 = 1_800_000_000


@pytest.fixture(autouse=True)
def _restore_i18n():
    i18n.reset()
    yield
    i18n.reset()


def _store(tmp_path) -> TrendStore:
    return TrendStore(str(tmp_path / "trend.db"))


# ---------------------------------------------------------------------------
# 1. 存储层
# ---------------------------------------------------------------------------
def test_event_store_roundtrip_filter_and_limits(tmp_path):
    store = _store(tmp_path)
    try:
        assert store.add_event(T0 + 10, EVENT_PROCESS_NEW, "a", "node.exe", "PID 1", 120.456)
        assert store.add_event(T0 + 20, EVENT_SCENE_SWITCH, "", "meeting", "none")
        assert store.add_event(T0 + 30, EVENT_PROCESS_NEW, "b", "b.exe", "PID 2", 5)
        assert store.add_event(T0 + 40, "", "ignored") is False
        assert (
            store.add_events(
                [
                    EventRecord(T0 + 50, EVENT_CLEANUP, "a", "一键优化", "", 200.0),
                    EventRecord(T0 + 60, EVENT_SETTLE, "a", "", "100 MB", 25.5),
                    "not-an-event",  # type: ignore[list-item]
                ]
            )
            == 2
        )
        all_rows = store.events(T0, T0 + 100)
        assert [e.ts for e in all_rows] == [T0 + 10, T0 + 20, T0 + 30, T0 + 50, T0 + 60]
        assert all_rows[0].value == 120.46
        only_a = store.events(T0, T0 + 100, rule_id="a")
        assert {e.kind for e in only_a} == {EVENT_PROCESS_NEW, EVENT_CLEANUP, EVENT_SETTLE}
        agent_rows = store.events_for_agent("a", T0, T0 + 100)
        assert {e.kind for e in agent_rows} == {
            EVENT_PROCESS_NEW,
            EVENT_SCENE_SWITCH,
            EVENT_CLEANUP,
            EVENT_SETTLE,
        }
        assert all(e.rule_id != "b" for e in agent_rows)
        # 时间窗与 limit：取最新的一批，但仍按升序返回
        assert [e.ts for e in store.events(T0 + 20, T0 + 50)] == [T0 + 20, T0 + 30, T0 + 50]
        assert [e.ts for e in store.events(T0, T0 + 100, limit=2)] == [T0 + 50, T0 + 60]
        # 文本裁剪：不存超长换行字段
        assert store.add_event(T0 + 70, EVENT_PROCESS_NEW, "a", "x" * 500, "line1\nline2")
        clipped = store.events(T0 + 70, T0 + 70)[0]
        assert len(clipped.label) == 160 and "\n" not in clipped.detail
        assert store.stats().event_rows == 6
    finally:
        store.close()


def test_event_prune_clear_and_agent_timeline_queries(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"), retention_days=7)
    try:
        for i in range(4):
            ts = T0 + i * 60
            store.write_bucket(
                ts,
                1000,
                5000,
                20,
                [("a", "Agent A", 100 + i * 10, 200 + i * 10), ("b", "Agent B", 50, 60)],
            )
        store.add_event(T0 - 8 * 86400, EVENT_PROCESS_NEW, "a", "old.exe")
        store.add_event(T0 + 60, EVENT_PROCESS_NEW, "a", "new.exe")
        store.add_event(T0 + 120, EVENT_SCENE_SWITCH, "", "meeting")

        raw = store.agent_series("a", T0, T0 + 180)
        assert [p.ws_mb for p in raw] == [100, 110, 120, 130]
        assert [p.private_mb for p in raw] == [200, 210, 220, 230]
        bucket = store.agent_series("a", T0, T0 + 180, bucket_sec=120)
        assert len(bucket) == 2
        assert bucket[0].ws_mb == pytest.approx(105.0)
        assert store.agent_previous("a", T0 + 60).ws_mb == 100  # ts < T0+60 即 T0
        assert store.agent_previous("a", T0 + 120).ws_mb == 110
        assert store.agent_previous("a", T0) is None
        recent = store.recent_agents(T0, T0 + 180)
        assert recent[0].rule_id == "a" and recent[0].ws_mb == 130
        assert recent[1].rule_id == "b"

        removed = store.prune(now=T0 + 10, force=True)
        assert removed >= 1
        assert store.events(T0 - 9 * 86400, T0 + 200, rule_id="a") == [
            e for e in store.events(T0 - 9 * 86400, T0 + 200, rule_id="a")
        ]
        assert all(e.label != "old.exe" for e in store.events(T0 - 9 * 86400, T0 + 200))
        assert store.clear() is True
        stats = store.stats()
        assert stats.system_rows == 0 and stats.agent_rows == 0 and stats.event_rows == 0
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. 归因引擎（合成数据）
# ---------------------------------------------------------------------------
def _seed_rising(store: TrendStore, now: int) -> None:
    store.write_bucket(now - 3600, 1000, 4000, 10, [("cursor", "Cursor", 100, 200)])
    store.write_bucket(now - 1800, 1000, 4000, 10, [("cursor", "Cursor", 200, 300)])
    store.write_bucket(now - 600, 1000, 4000, 10, [("cursor", "Cursor", 500, 600)])
    store.write_bucket(now, 1000, 4000, 10, [("cursor", "Cursor", 520, 620)])
    store.add_event(now - 590, EVENT_PROCESS_NEW, "cursor", "node.exe", "PID 42", 280)
    store.add_event(now - 580, EVENT_SCENE_SWITCH, "", "meeting", "none")
    store.add_event(now - 60, EVENT_PROCESS_NEW, "other", "other.exe", "PID 9", 5)


def test_synthetic_rise_points_to_time_adjacent_events(tmp_path):
    store = _store(tmp_path)
    try:
        now = T0 + 3600
        _seed_rising(store, now)
        report = build_report(store, "cursor", "Cursor", RANGES[0], now)
        assert report.direction == DIR_UP
        assert report.ws_start_mb == 100 and report.ws_end_mb == 520
        assert report.ws_change_mb == 420 and report.private_change_mb == 420
        assert report.peak_ws_mb == 520 and report.peak_private_mb == 620
        assert len(report.samples) == 4
        by_ts = {e.ts: e for e in report.events}
        assert now - 590 in by_ts and now - 580 in by_ts
        assert all(e.rule_id != "other" for e in report.events)
        assert dict(report.event_counts) == {EVENT_PROCESS_NEW: 1, EVENT_SCENE_SWITCH: 1}

        top = report.evidence[0]
        assert top.ts == now - 600
        assert top.primary_delta_mb == 300
        assert [e.kind for e in top.events] == [EVENT_PROCESS_NEW, EVENT_SCENE_SWITCH]
        assert top.share_pct == pytest.approx(300 / 420 * 100, abs=0.2)

        text = summary_text(report)
        assert "上升" in text and "420 MB" in text
        ev_text = format_evidence(top, report.span_sec)
        assert "相邻事件" in ev_text and "新进程：node.exe（PID 42）" in ev_text
        assert "场景切换：会议中" in ev_text
        assert "导致" not in ev_text and "因为" not in ev_text
        assert "未记录到相邻事件" in format_evidence(report.evidence[1], report.span_sec)
    finally:
        store.close()


def test_cleanup_and_settle_show_as_downward_evidence(tmp_path):
    store = _store(tmp_path)
    try:
        now = T0 + 3600
        store.write_bucket(now - 1800, 1000, 4000, 10, [("cursor", "Cursor", 600, 700)])
        store.write_bucket(now - 600, 1000, 4000, 10, [("cursor", "Cursor", 200, 300)])
        store.add_event(now - 590, EVENT_CLEANUP, "cursor", "一键优化", "", 400)
        store.add_event(now - 300, EVENT_SETTLE, "cursor", "", "400 MB", 66.7)
        report = build_report(store, "cursor", "Cursor", RANGES[0], now)
        assert report.direction == DIR_DOWN
        assert report.ws_change_mb == -400
        top = report.evidence[0]
        assert top.primary_delta_mb == -400 and top.direction == DIR_DOWN
        assert [e.kind for e in top.events] == [EVENT_CLEANUP]
        ev_text = format_evidence(top, report.span_sec)
        assert "↓" in ev_text and "清理：一键优化" in ev_text and "该 Agent 释放 400 MB" in ev_text
    finally:
        store.close()


def test_unattached_events_and_empty_agents_are_honest(tmp_path):
    store = _store(tmp_path)
    try:
        now = T0 + 7200
        # 事件离所有采样都超过 3 分钟：仍出现在时间线 / 事件计数，但不和采样强行绑定
        store.write_bucket(now - 3600, 1000, 4000, 10, [("cursor", "Cursor", 100, 100)])
        store.write_bucket(now - 1800, 1000, 4000, 10, [("cursor", "Cursor", 200, 200)])
        store.add_event(now - 900, EVENT_PROCESS_NEW, "cursor", "late.exe", "PID 7", 50)
        report = build_report(store, "cursor", "Cursor", RANGES[0], now)
        assert report.events and report.event_counts == ((EVENT_PROCESS_NEW, 1),)
        assert report.evidence
        assert all("late.exe" not in format_evidence(e, report.span_sec) for e in report.evidence)

        empty = build_report(store, "ghost", "Ghost", RANGES[0], now)
        assert empty.direction == DIR_INSUFFICIENT
        assert not empty.samples and not empty.evidence
        assert "没有这个 Agent 的采样" in summary_text(empty)
    finally:
        store.close()


def test_single_sample_with_and_without_baseline(tmp_path):
    now = T0 + 3600
    store = _store(tmp_path)
    try:
        # 只有窗口内一个点、没有窗口前基线：不足以判断趋势
        store.write_bucket(now - 60, 1000, 4000, 10, [("a", "A", 120, 130)])
        single = build_report(store, "a", "A", RANGES[0], now)
        assert single.direction == DIR_INSUFFICIENT
        assert len(single.samples) == 1 and not single.evidence
        text = summary_text(single)
        assert "仅有 1 个采样点" in text and "120 MB" in text
    finally:
        store.close()

    store2 = _store(tmp_path / "baseline")
    try:
        # 窗口前有基线、窗口内一个点：可算趋势与首点变化
        store2.write_bucket(now - 4000, 1000, 4000, 10, [("a", "A", 100, 110)])
        store2.write_bucket(now - 60, 1000, 4000, 10, [("a", "A", 250, 260)])
        store2.add_event(now - 50, EVENT_PROCESS_NEW, "a", "node.exe", "PID 1", 150)
        report = build_report(store2, "a", "A", RANGES[0], now)
        assert report.direction == DIR_UP and report.ws_change_mb == 150
        assert report.evidence and report.evidence[0].ts == now - 60
        assert [e.kind for e in report.evidence[0].events] == [EVENT_PROCESS_NEW]
    finally:
        store2.close()


def test_event_formatting_four_languages():
    events = [
        EventRecord(T0, EVENT_RULE_CHANGE, "a", "start"),
        EventRecord(T0 + 1, EVENT_RULE_CHANGE, "a", "stop"),
        EventRecord(T0 + 2, EVENT_PROCESS_NEW, "a", "node.exe", "PID 1", 10),
        EventRecord(T0 + 3, EVENT_LLM_LOAD, "a", "llama3", "Ollama", 4096),
        EventRecord(T0 + 4, EVENT_LLM_UNLOAD, "a", "llama3", "Ollama", 4096),
        EventRecord(T0 + 5, EVENT_CLEANUP, "a", "一键优化", "", 120),
        EventRecord(T0 + 6, EVENT_SETTLE, "a", "", "", 42),
        EventRecord(T0 + 7, EVENT_SCENE_SWITCH, "", "meeting", "none"),
        EventRecord(T0 + 8, EVENT_SCENE_SWITCH, "", "none", "meeting"),
    ]
    zh = [format_event(e) for e in events]
    assert zh[0] == "开始命中规则" and zh[1] == "不再命中规则"
    assert "新进程：node.exe（PID 1）" in zh[2]
    assert "加载本地模型：llama3 · Ollama" in zh[3]
    assert "卸载本地模型：llama3 · Ollama" in zh[4]
    assert "清理：一键优化 · 该 Agent 释放 120 MB" in zh[5]
    assert "60 秒回读：回落 42%" in zh[6]
    assert "场景切换：会议中" in zh[7] and "场景切换：常规场景" in zh[8]

    for locale in ("en", "ja", "zh-TW"):
        i18n.set_language(locale)
        rendered = [format_event(e) for e in events]
        assert all(rendered), locale
        if locale == "en":
            assert all(not _CJK.search(text) for text in rendered)
            assert "Rule match started" in rendered[0]
            assert "Scene switch: In a meeting" in rendered[7]
            assert "One-click optimize" in rendered[5]
        report_i18n = summary_text(build_report(_MemStore(), "a", "A", RANGES[0], T0 + 3600))
        assert report_i18n
        if locale == "en":
            assert not _CJK.search(report_i18n)
    i18n.reset()


class _MemStore:
    def agent_series(self, *args, **kwargs):
        return []

    def events_for_agent(self, *args, **kwargs):
        return []

    def agent_previous(self, *args, **kwargs):
        return None


# ---------------------------------------------------------------------------
# 3. UI 卡片与主窗口接线
# ---------------------------------------------------------------------------
def test_attribution_card_render_and_selection(config, qtbot, tmp_path):
    from PySide6.QtGui import QPixmap

    from app.core.trend_store import RecentAgent
    from app.ui import tokens as tk
    from app.ui.components.attribution import AttributionCard

    tk.set_current(tk.Tokens(config))
    card = AttributionCard()
    qtbot.addWidget(card)
    agents = [
        RecentAgent("cursor", "Cursor", 520, 620, T0),
        RecentAgent("claude", "Claude", 100, 120, T0),
    ]
    assert card.set_agents(agents) == "cursor"
    assert card.agent_combo.count() == 2
    # 保留已选 Agent，不因刷新跳回第一个
    assert card.set_agents(agents, "claude") == "claude"

    store = _store(tmp_path)
    try:
        now = T0 + 3600
        _seed_rising(store, now)
        report = build_report(store, "cursor", "Cursor", RANGES[0], now)
        card.set_report(report)
        assert "有 3 条证据" in card.chip_text()
        assert "上升" in card.lbl_summary.text()
        assert "相邻事件" in card.lbl_evidence.text()
        assert "事件记录：" in card.lbl_events.text()
        samples, events = card.chart.data()
        assert len(samples) == 4 and len(events) == 2
        card.resize(720, 560)
        pixmap = QPixmap(720, 560)
        card.render(pixmap)
        card.set_unavailable("测试原因")
        assert card.chip_text() == "等待采样"
        card.render(pixmap)  # 空态也要能画
    finally:
        store.close()


def test_dashboard_refresh_attribution_uses_store(main_window):
    dashboard = main_window.dashboard
    store = main_window.trend_store
    store.clear()
    try:
        now = int(time.time())
        _seed_rising(store, now)
        dashboard.refresh_attribution()
        card = dashboard.attribution_card
        assert card.agent_combo.count() == 1
        assert card.current_agent_id() == "cursor"
        assert card.report() is not None
        assert "相邻事件" in card.lbl_evidence.text()
        assert len(card.chart.data()[0]) >= 1
        # 关闭趋势开关：仍展示最后一次采样，但摘要前缀说明关闭
        main_window.config.set("monitor.trend_enabled", False, autosave=False)
        dashboard.refresh_attribution()
        assert card.lbl_summary.text().startswith("（趋势记录已关闭")
        main_window.config.set("monitor.trend_enabled", True, autosave=False)
        store.clear()
        dashboard.refresh_attribution()
        assert card.report() is None
        assert "还没有受管应用采样" in card.lbl_summary.text()
    finally:
        store.clear()


def _agent_status(rule_id, name, processes, running=True):
    from app.core.scanner import AgentStatus, ProcessMatch

    return AgentStatus(
        rule_id=rule_id,
        name=name,
        running=running,
        processes=[
            ProcessMatch(pid=pid, name=pname, memory_mb=mb, private_mb=mb)
            for pid, pname, mb in processes
        ],
    )


def test_main_window_records_scan_llm_cleanup_settle_and_scene_events(main_window):
    from app.core import llm as llm_core
    from app.core.presence import SCENE_MEETING, Presence
    from app.core.settle import measure

    window = main_window
    store = window.trend_store
    store.clear()
    window._attr_scan_ready = False
    window._attr_running = {}
    window._attr_processes = {}
    window._attr_llm_known = None

    # 首轮只建基线，不把启动时已有进程当成新进程
    window.statuses = [_agent_status("cursor", "Cursor", [(100, "cursor.exe", 100)])]
    assert window._record_scan_attribution_events() is False
    assert store.stats().event_rows == 0

    # 新 PID 进入已运行的 Agent → process_new
    window.statuses = [
        _agent_status("cursor", "Cursor", [(100, "cursor.exe", 100), (101, "node.exe", 240)])
    ]
    assert window._record_scan_attribution_events() is True
    rows = store.events(time.time() - 60)
    assert len(rows) == 1
    assert rows[0].kind == EVENT_PROCESS_NEW and rows[0].label == "node.exe"
    assert rows[0].rule_id == "cursor" and "PID 101" in rows[0].detail

    # Agent 停止后又启动 → rule_change stop / start
    window.statuses = [_agent_status("cursor", "Cursor", [], running=False)]
    assert window._record_scan_attribution_events() is True
    window.statuses = [_agent_status("cursor", "Cursor", [(102, "cursor.exe", 100)])]
    assert window._record_scan_attribution_events() is True
    kinds = [(e.kind, e.label) for e in store.events(time.time() - 60)]
    assert (EVENT_RULE_CHANGE, "stop") in kinds and (EVENT_RULE_CHANGE, "start") in kinds

    # 本地模型：首次只建基线，之后出现 / 消失 → llm_load / llm_unload
    def snap(model_ids):
        provider = llm_core.ProviderState(
            provider="ollama",
            name="Ollama",
            enabled=True,
            reachable=True,
            models=[
                llm_core.LoadedModel(
                    provider="ollama",
                    model_id=mid,
                    display_name=f"model-{mid}",
                    size_bytes=1024 * 1024,
                )
                for mid in model_ids
            ],
        )
        return llm_core.LlmSnapshot(enabled=True, providers=[provider])

    assert window._record_llm_attribution_events(snap(["m1"])) is False
    assert window._record_llm_attribution_events(snap(["m1", "m2"])) is True
    assert window._record_llm_attribution_events(snap([])) is True
    llm_rows = [
        e for e in store.events(time.time() - 60) if e.kind in (EVENT_LLM_LOAD, EVENT_LLM_UNLOAD)
    ]
    assert [(e.kind, e.label) for e in llm_rows] == [
        (EVENT_LLM_LOAD, "model-m2"),
        (EVENT_LLM_UNLOAD, "model-m1"),
        (EVENT_LLM_UNLOAD, "model-m2"),
    ]
    assert all(e.rule_id for e in llm_rows)

    # 清理与 60 秒回读
    assert window._record_cleanup_attribution_events(
        [{"id": "cursor", "name": "Cursor", "mb": 320.5}, {"id": "pid:9", "mb": 5}],
        "一键优化",
        time.time(),
    )
    result = measure(
        time.time(),
        {"cursor": 600.0},
        {"cursor": 280.0},
        {"cursor": "Cursor"},
        freed_mb=320.0,
    )
    assert window._record_settle_attribution_events(result, time.time())
    rows = store.events(time.time() - 70)
    cleanup = [e for e in rows if e.kind == EVENT_CLEANUP]
    settle = [e for e in rows if e.kind == EVENT_SETTLE]
    assert cleanup and cleanup[0].rule_id == "cursor" and cleanup[0].value == 320.5
    assert (
        settle
        and settle[0].rule_id == "cursor"
        and settle[0].value == pytest.approx(53.33, abs=0.1)
    )

    # 场景切换：全局事件（rule_id 为空）
    window._presence_now = Presence()
    window.presence.read = lambda: Presence(scene=SCENE_MEETING, mic=True)  # type: ignore[method-assign]
    window._refresh_presence()
    scenes = [e for e in store.events(time.time() - 60) if e.kind == EVENT_SCENE_SWITCH]
    assert len(scenes) == 1
    assert scenes[0].rule_id == "" and scenes[0].label == "meeting"

    # 关闭趋势开关后不再写事件
    window.config.set("monitor.trend_enabled", False, autosave=False)
    before = store.stats().event_rows
    assert window._record_scan_attribution_events() is False
    assert (
        window._record_cleanup_attribution_events(
            [{"id": "cursor", "mb": 10}], "一键优化", time.time()
        )
        is False
    )
    assert store.stats().event_rows == before
