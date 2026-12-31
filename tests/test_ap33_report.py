"""AP33（v0.52.0）：周报 / 月报与本地导出。

覆盖：
  1. 周期边界（本周 = 周一 00:00 至此刻，本月 = 1 号 00:00 至此刻）；
  2. build_report 的汇总口径（来源分类、报告 / 实测、有效回落率、结论分档、每日行、Top Agent）；
  3. 跳过名单建议采纳、定时清理账本与成功率；
  4. 「内存·时长」保守估算（趋势库分钟采样、回升即停、缺采样即停）；
  5. Markdown / HTML 渲染（含转义）与落盘；
  6. 对话框 UI、控制台入口、主窗口与 CLI 的定时账本写入。
"""

from __future__ import annotations

import types
from datetime import date, datetime

import pytest

from app.core.report import (
    REPORT_MONTH,
    REPORT_WEEK,
    SCHEDULE_LOG_MAX,
    append_schedule_event,
    build_report,
    conclusion_text,
    default_export_name,
    period_for,
    render_html,
    render_markdown,
    write_html,
    write_markdown,
)
from app.core.trend_store import TrendStore

# 2026-12-18 周五 15:30（本地时区）——本周从 12-14 周一开始，共 5 天
NOW = datetime(2026, 12, 18, 15, 30).timestamp()
DAY0 = datetime(2026, 12, 18, 9, 0).timestamp()


def _record(
    ts: float,
    scope: str = "一键优化",
    freed: float = 800.0,
    dropped: float | None = None,
    agents: list | None = None,
    settle_agents: list | None = None,
    **extra,
) -> dict:
    record = {
        "ts": ts,
        "scope": scope,
        "freed": freed,
        "reclaimed": freed,
        "refaults": 0,
        "io_read": 0.0,
        "io_write": 0.0,
        "agents": agents or [],
    }
    if dropped is not None:
        settle: dict = {"freed_mb": freed, "dropped_mb": dropped}
        if settle_agents is not None:
            settle["agents"] = settle_agents
        record["settle"] = settle
    record.update(extra)
    return record


# ---------------------------------------------------------------------------
# 1. 周期
# ---------------------------------------------------------------------------
def test_period_for_week_and_month():
    week = period_for(REPORT_WEEK, NOW)
    assert week.kind == REPORT_WEEK
    assert week.start == datetime(2026, 12, 14).timestamp()
    assert week.end == NOW
    assert week.start_date == "2026-12-14" and week.end_date == "2026-12-18"
    assert week.days == ("2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18")
    assert "周一" in week.label and "周五" in week.label

    month = period_for(REPORT_MONTH, NOW)
    assert month.kind == REPORT_MONTH
    assert month.start == datetime(2026, 12, 1).timestamp()
    assert month.start_date == "2026-12-01"
    assert len(month.days) == 18
    assert month.days[0] == "2026-12-01" and month.days[-1] == "2026-12-18"


def test_period_for_monday_midnight_is_single_day():
    monday = datetime(2026, 12, 14, 0, 0).timestamp()
    week = period_for(REPORT_WEEK, monday)
    assert week.start == monday
    assert week.days == ("2026-12-14",)


def test_classify_scope_treats_scheduled_fallback_as_schedule():
    from app.core.history_store import classify_scope

    assert classify_scope("定时清理（计划任务兜底）") == "schedule"
    assert classify_scope("清理大师 定时清理") == "other"


# ---------------------------------------------------------------------------
# 2. build_report 汇总
# ---------------------------------------------------------------------------
def test_build_report_empty():
    report = build_report([], kind=REPORT_WEEK, now=NOW)
    assert report.empty and report.verdict == "empty" and report.verdict_label == "暂无记录"
    assert report.cleanups == 0 and report.effective_pct is None
    assert len(report.daily) == 5 and all(row.cleanups == 0 for row in report.daily)
    assert report.top_agents == [] and report.advice == []
    assert report.saved_mb_min is None and report.memory is None
    assert report.schedule.total == 0 and report.schedule.success_pct is None
    assert "还没有清理记录" in conclusion_text(report)
    markdown = render_markdown(report)
    assert "# RamC 本周周报" in markdown and "## 每日明细" in markdown
    assert "本期没有可归到具体 Agent 的清理释放记录" in markdown


def test_build_report_filters_period_and_aggregates():
    last_week = datetime(2026, 12, 10, 9, 0).timestamp()
    records = [
        _record(
            DAY0, "一键优化", 800.0, 700.0, [{"id": "cursor", "name": "Cursor IDE", "mb": 800.0}]
        ),
        _record(DAY0 + 3600, "定时清理（计划任务兜底）", 200.0, None),
        _record(last_week, "一键优化", 999.0, 999.0),
    ]
    report = build_report(records, kind=REPORT_WEEK, now=NOW)
    assert report.cleanups == 2
    assert report.by_scope == {"optimize": 1, "schedule": 1}
    assert report.scope_text == "一键优化 1 · 定时清理 1"
    assert report.freed_mb == 1000.0
    assert report.dropped_mb == 700.0
    assert report.settled == 1 and report.unsettled == 1
    # 有效回落率只看带回读的那几次：700 / 800 = 87.5%，未回读的 200 MB 不稀释它
    assert report.effective_pct == 87.5 and report.verdict == "good"
    assert report.verdict_label == "有效"
    today = report.daily[-1]
    assert today.short == "12-18" and today.weekday == "周五"
    assert today.cleanups == 2 and today.freed_mb == 1000.0 and today.dropped_mb == 700.0
    assert all(row.cleanups == 0 for row in report.daily[:-1])
    assert "大多数清理是有效的" in conclusion_text(report)


def test_build_report_verdict_partial_rebound_pending():
    partial = build_report([_record(DAY0, freed=1000.0, dropped=500.0)], kind=REPORT_WEEK, now=NOW)
    assert partial.effective_pct == 50.0 and partial.verdict == "partial"
    assert "部分有效" in conclusion_text(partial)

    rebound = build_report([_record(DAY0, freed=800.0, dropped=200.0)], kind=REPORT_WEEK, now=NOW)
    assert rebound.effective_pct == 25.0 and rebound.verdict == "rebound"
    assert "回弹偏高" in conclusion_text(rebound)

    pending = build_report([_record(DAY0, freed=800.0)], kind=REPORT_WEEK, now=NOW)
    assert pending.effective_pct is None and pending.verdict == "pending"
    assert "还没有 60 秒回读结果" in conclusion_text(pending)


def test_build_report_effective_pct_is_clamped_when_dropped_exceeds_freed():
    report = build_report(
        [
            _record(DAY0, freed=100.0, dropped=150.0),
            _record(DAY0 + 60, freed=100.0, dropped=100.0),
        ],
        kind=REPORT_WEEK,
        now=NOW,
    )
    assert report.effective_pct == 100.0 and report.verdict == "good"


def test_build_report_top_agents_allocates_dropped_by_ratio():
    agents = [
        {"id": "cursor", "name": "Cursor IDE", "mb": 600.0},
        {"id": "doubao", "name": "豆包桌面端", "mb": 400.0},
    ]
    records = [
        _record(DAY0, freed=1000.0, dropped=500.0, agents=agents),
        _record(
            DAY0 + 3600,
            "选中清理",
            freed=200.0,
            dropped=None,
            agents=[{"id": "doubao", "name": "豆包桌面端", "mb": 200.0}],
        ),
    ]
    report = build_report(records, kind=REPORT_WEEK, now=NOW, top_n=5)
    assert [row.name for row in report.top_agents] == ["Cursor IDE", "豆包桌面端"]
    cursor, doubao = report.top_agents
    assert cursor.cleaned_mb == 600.0 and cursor.dropped_mb == 300.0 and cursor.drop_pct == 50.0
    assert cursor.cleanups == 1
    assert doubao.cleaned_mb == 600.0 and doubao.cleanups == 2
    # 豆包只有 400 MB 来自带回读那一次（比例 50%），另外 200 MB 没有回读不进分母
    assert doubao.dropped_mb == 200.0 and doubao.drop_pct == 50.0
    assert cursor.drop_text == "50%"

    top1 = build_report(records, kind=REPORT_WEEK, now=NOW, top_n=1)
    assert len(top1.top_agents) == 1 and top1.top_agents[0].name == "Cursor IDE"


def test_build_report_advice_adoption_and_lines():
    agents = [{"id": "cursor", "name": "Cursor IDE", "mb": 800.0}]
    records = [
        _record(DAY0, freed=800.0, dropped=200.0, agents=agents),
        _record(DAY0 + 3600, freed=800.0, dropped=200.0, agents=agents),
    ]
    without = build_report(records, kind=REPORT_WEEK, now=NOW)
    assert [row.rule_id for row in without.advice] == ["cursor"]
    assert without.advice_total == 1 and without.advice_adopted == 0
    assert not without.advice[0].adopted
    assert "建议加入一键优化跳过名单" in render_markdown(without)

    adopted = build_report(records, skip_ids=["cursor"], kind=REPORT_WEEK, now=NOW)
    assert adopted.advice[0].adopted and adopted.advice_adopted == 1
    assert adopted.skip_total == 1
    markdown = render_markdown(adopted)
    assert "已加入一键优化跳过名单" in markdown
    assert "1 个已加入跳过名单" in markdown


# ---------------------------------------------------------------------------
# 3. 定时账本
# ---------------------------------------------------------------------------
def test_append_schedule_event_caps_and_persists(config):
    for index in range(SCHEDULE_LOG_MAX + 5):
        assert append_schedule_event(
            config,
            ts=1000.0 + index,
            trigger="time",
            slot=f"slot-{index}",
            ok=index % 2 == 1,
            freed_mb=100.0 + index,
            cleaned=2,
            save=False,
        )
    entries = config.get("meta.schedule_log", [])
    assert len(entries) == SCHEDULE_LOG_MAX
    assert entries[-1]["slot"] == f"slot-{SCHEDULE_LOG_MAX + 4}"
    assert entries[-1]["ok"] is False and entries[-1]["cleaned"] == 2
    assert entries[-1]["freed_mb"] == 100.0 + SCHEDULE_LOG_MAX + 4
    assert entries[0]["slot"] == "slot-5"

    assert append_schedule_event(
        config, ts=9999.0, trigger="idle", ok=True, freed_mb=12.5, cleaned=1
    )
    import json

    raw = json.loads(config.path.read_text(encoding="utf-8"))
    saved = raw["meta"]["schedule_log"]
    assert len(saved) == SCHEDULE_LOG_MAX
    assert saved[-1]["trigger"] == "idle" and saved[-1]["ok"] is True


def test_build_report_schedule_summary_filters_period():
    log = [
        {"ts": DAY0, "ok": True},
        {"ts": DAY0 + 10, "ok": True},
        {"ts": DAY0 + 20, "ok": False},
        {"ts": datetime(2026, 12, 10).timestamp(), "ok": True},
    ]
    report = build_report([], schedule_log=log, kind=REPORT_WEEK, now=NOW)
    assert report.schedule.total == 3 and report.schedule.ok == 2 and report.schedule.fail == 1
    assert report.schedule.success_pct == pytest.approx(66.7, abs=0.05)
    assert "执行 3 次" in report.schedule.text and "成功率 67%" in report.schedule.text


# ---------------------------------------------------------------------------
# 4. 内存·时长估算与系统内存
# ---------------------------------------------------------------------------
def _bucket(ts: float) -> int:
    return int(ts // 60) * 60


def test_saved_mb_min_stops_when_working_set_recovers(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    ts = NOW - 3600
    base = _bucket(ts)
    for step in (1, 2, 3):
        store.write_bucket(
            base + step * 60, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 500.0, 400.0)]
        )
    store.write_bucket(base + 240, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 950.0, 900.0)])
    record = _record(
        ts + 10,
        freed=800.0,
        dropped=800.0,
        agents=[{"id": "cursor", "name": "Cursor IDE", "mb": 800.0}],
        settle_agents=[
            {"id": "cursor", "name": "Cursor IDE", "before_mb": 1000.0, "dropped_mb": 800.0}
        ],
    )
    report = build_report([record], kind=REPORT_WEEK, now=NOW, trend_store=store)
    assert report.saved_mb_min == 2400.0  # 800 MB × 3 分钟
    assert "40.0 MB·h" in report.saved_text
    store.close()


def test_saved_mb_min_stops_on_sampling_gap(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    ts = NOW - 3600
    base = _bucket(ts)
    store.write_bucket(base + 60, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 500.0, 400.0)])
    store.write_bucket(base + 120, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 500.0, 400.0)])
    # 中间断档后即使再低也不计入：缺采样不能假设「一直省着」
    store.write_bucket(base + 300, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 500.0, 400.0)])
    record = _record(
        ts + 10,
        freed=800.0,
        dropped=800.0,
        settle_agents=[
            {"id": "cursor", "name": "Cursor IDE", "before_mb": 1000.0, "dropped_mb": 800.0}
        ],
    )
    report = build_report([record], kind=REPORT_WEEK, now=NOW, trend_store=store)
    assert report.saved_mb_min == 1600.0  # 800 × 2 分钟
    store.close()


def test_saved_mb_min_none_and_zero_cases(tmp_path):
    record = _record(
        DAY0,
        freed=800.0,
        dropped=800.0,
        settle_agents=[
            {"id": "cursor", "name": "Cursor IDE", "before_mb": 1000.0, "dropped_mb": 800.0}
        ],
    )
    assert build_report([record], kind=REPORT_WEEK, now=NOW).saved_mb_min is None

    store = TrendStore(str(tmp_path / "trend.db"))
    base = _bucket(DAY0)
    for step in (1, 2):
        store.write_bucket(
            base + step * 60, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 990.0, 900.0)]
        )
    report = build_report([record], kind=REPORT_WEEK, now=NOW, trend_store=store)
    assert report.saved_mb_min == 0.0
    assert "≈ 0 MB·min" in report.saved_text
    # 没有带回读的记录：即使库里有数据也不估
    assert (
        build_report(
            [_record(DAY0, freed=800.0)], kind=REPORT_WEEK, now=NOW, trend_store=store
        ).saved_mb_min
        is None
    )
    store.close()


def test_memory_summary_from_trend_store(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    for offset, used in ((0, 9000.0), (60, 11000.0), (120, 10000.0)):
        store.write_bucket(_bucket(DAY0) + offset, used, 20000.0, used / 32000.0 * 100.0)
    report = build_report([], kind=REPORT_WEEK, now=NOW, trend_store=store)
    memory = report.memory
    assert memory is not None
    assert memory.samples == 3
    assert memory.start_used_mb == 9000.0 and memory.end_used_mb == 10000.0
    assert memory.peak_used_mb == 11000.0 and memory.avg_used_mb == 10000.0
    assert memory.delta_mb == 1000.0
    assert "→" in memory.text and "峰值" in memory.text and not memory.text.startswith("系统已用")
    store.close()


# ---------------------------------------------------------------------------
# 5. 渲染与落盘
# ---------------------------------------------------------------------------
def test_render_html_escapes_agent_names():
    evil = "<script>alert(1)</script>"
    record = _record(
        DAY0,
        freed=500.0,
        dropped=480.0,
        agents=[{"id": "evil", "name": evil, "mb": 500.0}],
    )
    report = build_report([record], kind=REPORT_WEEK, now=NOW)
    html = render_html(report)
    assert "<!DOCTYPE html>" in html and "RamC 本周周报" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert evil not in html
    assert "未联网" in html


def test_markdown_escapes_pipe_in_agent_name():
    record = _record(
        DAY0,
        freed=500.0,
        dropped=480.0,
        agents=[{"id": "x", "name": "A | B", "mb": 500.0}],
    )
    report = build_report([record], kind=REPORT_WEEK, now=NOW)
    assert "A \\| B" in render_markdown(report)


def test_export_names_and_writers(tmp_path):
    report = build_report([], kind=REPORT_WEEK, now=NOW)
    assert default_export_name(report, "html") == "RamC-周报-2026-12-14_2026-12-18.html"
    assert default_export_name(report, ".md") == "RamC-周报-2026-12-14_2026-12-18.md"
    month = build_report([], kind=REPORT_MONTH, now=NOW)
    assert default_export_name(month, "png") == "RamC-月报-2026-12-01_2026-12-18.png"

    html_path = write_html(report, tmp_path / "r.html")
    md_path = write_markdown(report, tmp_path / "r.md")
    assert html_path.exists() and html_path.read_text(encoding="utf-8").startswith(
        "<!DOCTYPE html>"
    )
    assert md_path.exists() and md_path.read_text(encoding="utf-8").startswith("# RamC 本周周报")


# ---------------------------------------------------------------------------
# 6. 对话框、控制台入口与定时账本接线
# ---------------------------------------------------------------------------
def _seed_window(window) -> None:
    config = window.config
    store = window.trend_store
    assert store is not None
    store.clear()
    ts = NOW
    for index in range(2):
        config.add_history(
            _record(
                ts - index * 1800,
                "一键优化",
                freed=800.0,
                dropped=200.0,
                agents=[{"id": "cursor", "name": "Cursor IDE", "mb": 800.0}],
                settle_agents=[
                    {
                        "id": "cursor",
                        "name": "Cursor IDE",
                        "before_mb": 1000.0,
                        "dropped_mb": 200.0,
                    }
                ],
            )
        )
    base = _bucket(ts - 3600)
    for step in (1, 2):
        store.write_bucket(
            base + step * 60, 10000.0, 20000.0, 30.0, [("cursor", "Cursor IDE", 600.0, 500.0)]
        )
    append_schedule_event(
        config, ts=ts - 600, trigger="time", slot="2026-12-18 15:00", ok=True, freed_mb=800.0
    )
    config.set("cleanup.skip_rule_ids", ["cursor"])


def test_report_dialog_shows_report_and_switches_kind(main_window, qtbot, monkeypatch):
    from app.core import report as report_mod
    from app.ui.report_dialog import DailyBars, ReportDialog

    original_period_for = report_mod.period_for
    monkeypatch.setattr(
        report_mod,
        "period_for",
        lambda kind, now=None: original_period_for(kind, NOW if now is None else now),
    )
    window = main_window
    _seed_window(window)
    dialog = ReportDialog(window.config, window.trend_store)
    qtbot.addWidget(dialog)
    assert dialog.current_kind() == REPORT_WEEK
    assert dialog.lbl_title.text() == "本周周报"
    assert dialog.m_cleanups.text() == "2"
    assert dialog.m_dropped.text() == "400 MB"
    assert dialog.m_rate.text() == "25%"
    assert dialog.chip_verdict.text() == "回弹偏高"
    assert dialog.tree.topLevelItemCount() == 1
    assert dialog.tree.topLevelItem(0).text(0) == "Cursor IDE"
    assert "已加入跳过名单" in dialog.lbl_advice.text()
    assert "执行 1 次" in dialog.lbl_schedule.text()
    assert "系统已用内存" in dialog.lbl_memory.text()
    bars = dialog.findChild(DailyBars)
    assert bars is not None and len(bars.rows()) == len(dialog.report().daily)

    dialog.set_kind(REPORT_MONTH)
    assert dialog.current_kind() == REPORT_MONTH and dialog.lbl_title.text() == "本月月报"
    report = dialog.report()
    assert report is not None and report.kind == REPORT_MONTH

    dialog.apply_theme()
    assert dialog.lbl_title.text() == "本月月报"


def test_report_dialog_exports_html_md_png(main_window, qtbot, tmp_path, monkeypatch):
    from app.core import report as report_mod
    from app.ui.report_dialog import ReportDialog

    original_period_for = report_mod.period_for
    monkeypatch.setattr(
        report_mod,
        "period_for",
        lambda kind, now=None: original_period_for(kind, NOW if now is None else now),
    )
    window = main_window
    _seed_window(window)
    dialog = ReportDialog(window.config, window.trend_store)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.wait(120)

    html_path = dialog.export_html(tmp_path / "out.html")
    md_path = dialog.export_markdown(tmp_path / "out.md")
    png_path = dialog.export_png(tmp_path / "out.png")
    assert html_path.read_text(encoding="utf-8").count("Cursor IDE") >= 1
    assert "Top Agent" in md_path.read_text(encoding="utf-8")
    assert png_path.stat().st_size > 2000
    assert dialog.last_export_path == png_path
    # PNG 头：\x89PNG
    assert png_path.read_bytes()[:4] == b"\x89PNG"


def test_dashboard_report_button_opens_dialog(main_window, monkeypatch):
    from app.ui import report_dialog as rd

    window = main_window
    button = window.dashboard.btn_report
    assert button is not None and "周报" in button.toolTip()
    shown: list[object] = []
    monkeypatch.setattr(rd.ReportDialog, "exec", lambda self: shown.append(self) or 0)
    button.click()
    assert len(shown) == 1
    assert isinstance(shown[0], rd.ReportDialog)


def test_cleanup_finished_records_schedule_ledger_only_for_scheduled(main_window):
    from dataclasses import replace

    from app.core.memory import CleanupResult

    window = main_window
    window.config.set("meta.schedule_log", [], autosave=False)
    window._schedule_last_trigger = "time"
    window._schedule_last_slot = "2026-12-18 09:00"
    result = CleanupResult(
        success=True,
        cleaned_processes=2,
        reclaimed_mb=300.0,
        cache_freed_mb=0.0,
        freed_mb=300.0,
        system_actions=[],
        per_process_mb={},
    )
    window._on_cleanup_finished(result, [1, 2], "一键优化")
    assert window.config.get("meta.schedule_log", []) == []

    window._on_cleanup_finished(result, [1, 2], "定时清理")
    entries = window.config.get("meta.schedule_log", [])
    assert len(entries) == 1
    entry = entries[0]
    assert entry["ok"] is True and entry["trigger"] == "time"
    assert entry["slot"] == "2026-12-18 09:00"
    assert entry["freed_mb"] == 300.0 and entry["cleaned"] == 2

    failed = replace(result, success=False)
    window._schedule_last_trigger = "idle"
    window._schedule_last_slot = ""
    window._on_cleanup_finished(failed, [1], "定时清理")
    entries = window.config.get("meta.schedule_log", [])
    assert len(entries) == 2 and entries[-1]["ok"] is False and entries[-1]["trigger"] == "idle"


def test_cli_scheduled_clean_appends_ledger(config, monkeypatch):
    from app.core.cli import run_scheduled_clean
    from app.core.presence import Presence
    from app.core.scanner import AgentStatus, ProcessMatch

    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr("app.core.presence.detect", lambda: Presence())
    config.set("cleanup.schedule_enabled", True)
    config.set("cleanup.schedule_times", ["09:00"])
    proc = ProcessMatch(pid=4321, name="doubao.exe", memory_mb=1500.0, private_mb=1500.0)
    status = AgentStatus(
        rule_id="doubao",
        name="doubao",
        running=True,
        processes=[proc],
        total_memory_mb=1500.0,
        total_private_mb=1500.0,
        cpu_percent=1.0,
        idle_sec=600.0,
    )
    monkeypatch.setattr("app.core.cli.AgentScanner.scan", lambda self, rules: [status])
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
    entries = config.get("meta.schedule_log", [])
    assert len(entries) == 1
    assert entries[0]["ok"] is True and entries[0]["trigger"] == "time"
    assert entries[0]["slot"].startswith(date.today().isoformat())
    assert entries[0]["freed_mb"] == 512.0 and entries[0]["cleaned"] == 1
