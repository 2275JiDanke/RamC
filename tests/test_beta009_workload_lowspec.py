"""beta0.0.9（AP154–AP158）负载感知、时段避让、低配模式、结果解释与诊断预览回归。"""

from __future__ import annotations

import types
import zipfile
from datetime import datetime
from pathlib import Path

from app.core import diagnostic, outcome, time_policy, workload
from app.core.config import Config
from app.core.memory import MemorySnapshot
from app.core.memory_guard import GuardConfig, MemoryGuardEngine, ProcessView
from app.core.report import (
    REPORT_WEEK,
    build_report,
    render_html,
    render_markdown,
    value_explanation,
)
from app.core.scanner import AgentStatus
from app.ui.alert_manager import AlertManager


def _status(rule_id: str = "matlab", pid: int = 100, name: str = "MATLAB") -> object:
    return types.SimpleNamespace(
        rule_id=rule_id,
        name=name,
        running=True,
        processes=[types.SimpleNamespace(pid=pid)],
    )


def _target_status(pid: int = 100, memory_mb: float = 500.0) -> AgentStatus:
    return AgentStatus(
        rule_id="matlab",
        name="MATLAB",
        running=True,
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        idle_sec=999,
        alert_mb=0,
        auto_trim=True,
        auto_trim_allowed=True,
        trim_skip_foreground=False,
        trim_idle_sustain_sec=0,
    )


def _sample(pid: int = 100, memory_mb: float = 500.0) -> ProcessView:
    return ProcessView(
        pid=pid,
        name="matlab.exe",
        ppid=1,
        memory_mb=memory_mb,
        private_mb=memory_mb,
        rule_id="matlab",
        can_clean=True,
        create_time=1.0,
    )


# ---------------------------------------------------------------------------
# AP154：负载感知守护信号
# ---------------------------------------------------------------------------
def test_workload_sample_busy_reasons_and_fail_closed() -> None:
    assert workload.WorkloadSample(system_cpu=10, system_io_mb_s=1).busy_reason() == ""
    assert workload.WorkloadSample(system_cpu=60).busy_reason() == "workload_cpu"
    assert workload.WorkloadSample(system_cpu=10, system_io_mb_s=50).busy_reason() == "workload_io"
    active = workload.WorkloadSample(system_cpu=10, active_app="active_app:matlab")
    assert active.system_busy and active.busy_reason() == "active_app:matlab"
    failed = workload.WorkloadSample(failed=True)
    assert failed.system_busy and failed.busy_reason() == "workload_unavailable"


def test_activity_tracker_sustain_and_foreground_grace() -> None:
    now = [0.0]
    tracker = workload.ActivityTracker(clock=lambda: now[0])
    background = types.SimpleNamespace(
        rule_id="matlab", cpu_percent=20.0, processes=[types.SimpleNamespace(pid=1)]
    )
    foreground = types.SimpleNamespace(
        rule_id="vscode", cpu_percent=35.0, processes=[types.SimpleNamespace(pid=2)]
    )
    assert tracker.update([background, foreground], foreground_pid=2) == ""
    now[0] = 3.0
    assert tracker.update([background, foreground], foreground_pid=2) == "active_app:vscode"
    now[0] = 19.9
    assert tracker.update([background, foreground], foreground_pid=0) == ""
    now[0] = 20.0
    assert tracker.update([background, foreground], foreground_pid=0) == "active_app:matlab"
    now[0] = 21.0
    assert tracker.update([], foreground_pid=0) == ""


def test_workload_monitor_cache_failure_and_activity_merge() -> None:
    now = [0.0]
    calls = []

    def probe():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("psutil unavailable")
        return workload.WorkloadSample(system_cpu=5.0)

    monitor = workload.WorkloadMonitor(probe=probe, clock=lambda: now[0], max_age=2.5)
    high = types.SimpleNamespace(
        rule_id="matlab", cpu_percent=25.0, processes=[types.SimpleNamespace(pid=7)]
    )
    first = monitor.read(statuses=[high], foreground_pid=7)
    assert first.system_cpu == 5.0 and first.failed is False
    assert monitor.read(statuses=[high]) is first  # 2.5 秒内复用缓存
    now[0] = 3.0
    failed = monitor.read()
    assert failed.failed is True
    assert monitor.read().failed is True  # 缓存失败样本，不反复打探针
    monitor.invalidate()
    now[0] = 4.0
    again = monitor.read()
    assert again.failed is False and again.system_cpu == 5.0


def test_guard_evaluate_pauses_on_workload_audio_battery_and_time() -> None:
    config = GuardConfig(
        enabled=True,
        mode="guard",
        target_rule_ids=("matlab",),
        pause_on_audio=True,
        pause_on_battery=True,
        workload_aware=True,
    )
    statuses = [_status()]
    samples = [_sample()]
    cases = [
        ({"presence_failed": True}, "presence_unavailable"),
        ({"time_pause": "work_hours"}, "work_hours"),
        ({"power_plugged": False}, "battery"),
        ({"audio_active": True}, "audio"),
        ({"workload_failed": True}, "workload_unavailable"),
        ({"active_app": "active_app:matlab"}, "workload_active"),
        ({"workload_cpu": 61.0}, "workload_cpu"),
        ({"workload_io_mb_s": 51.0}, "workload_io"),
    ]
    for kwargs, reason in cases:
        engine = MemoryGuardEngine()
        decision = engine.evaluate(
            config,
            statuses,
            samples,
            now=10.0,
            foreground_pid=100,
            **kwargs,
        )
        assert decision.state == "paused", (kwargs, decision)
        assert decision.blocked_reason == reason, (kwargs, decision.blocked_reason)
        assert decision.actions == []


def test_guard_evaluate_respects_disabled_workload_aware() -> None:
    config = GuardConfig(
        enabled=True,
        mode="guard",
        target_rule_ids=("matlab",),
        workload_aware=False,
        pause_on_audio=False,
        pause_on_battery=True,
        per_app_cap_enabled=True,
        per_app_cap_mb=100,
    )
    other = ProcessView(
        pid=200,
        name="chrome.exe",
        ppid=1,
        memory_mb=500.0,
        private_mb=500.0,
        rule_id="chrome",
        can_clean=True,
        create_time=2.0,
    )
    engine = MemoryGuardEngine()
    decision = engine.evaluate(
        config,
        [_status()],
        [_sample(), other],
        now=10.0,
        foreground_pid=0,
        workload_cpu=90.0,
        audio_active=True,
        power_plugged=True,
    )
    assert decision.state == "active"
    assert [a.pid for a in decision.actions] == [200]
    assert decision.actions[0].reason == "per_app_cap"


def test_alert_manager_blocks_auto_trim_when_workload_busy(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("monitor.agent_limit_enabled", False)
    cfg.set("monitor.agent_limit_mb", 400)
    manager = AlertManager(cfg)
    cleaned: list[str] = []
    manager.cleanRequested.connect(cleaned.append)
    snapshot = MemorySnapshot(total_mb=16000, available_mb=8000, used_mb=8000, percent=50)

    manager.workload_provider = lambda: workload.WorkloadSample(system_cpu=80.0)
    manager.check([_target_status()], snapshot)
    assert cleaned == []

    manager.workload_provider = lambda: workload.WorkloadSample(failed=True)
    manager.check([_target_status()], snapshot)
    assert cleaned == []

    manager.workload_provider = lambda: workload.WorkloadSample(system_cpu=5.0)
    manager.check([_target_status()], snapshot)
    assert cleaned == ["matlab"]


def test_alert_manager_avoids_time_windows(tmp_path: Path, monkeypatch) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("cleanup.work_hours_enabled", True)
    cfg.set("cleanup.work_hours_start", "09:00")
    cfg.set("cleanup.work_hours_end", "18:00")
    cfg.set("cleanup.work_hours_weekdays_only", True)
    manager = AlertManager(cfg)

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 10, 30)  # 周四

    monkeypatch.setattr(time_policy, "datetime", _FakeDateTime)
    assert "工作时段" in manager.avoid_reason()

    class _Weekend(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 10, 30)  # 周六

    monkeypatch.setattr(time_policy, "datetime", _Weekend)
    assert manager.avoid_reason() == ""


# ---------------------------------------------------------------------------
# AP155：工作时段 / 游戏时段避让
# ---------------------------------------------------------------------------
def test_time_policy_windows_overnight_and_weekdays(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 10, 0)) == ""
    cfg.set("cleanup.work_hours_enabled", True)
    cfg.set("cleanup.work_hours_start", "09:00")
    cfg.set("cleanup.work_hours_end", "18:00")
    cfg.set("cleanup.work_hours_weekdays_only", True)
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 9, 0)) == "work_hours"
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 18, 0)) == ""
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 26, 10, 0)) == ""

    cfg.set("cleanup.work_hours_start", "22:00")
    cfg.set("cleanup.work_hours_end", "06:00")
    cfg.set("cleanup.work_hours_weekdays_only", False)
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 23, 30)) == "work_hours"
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 25, 5, 59)) == "work_hours"
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 25, 6, 0)) == ""

    cfg.set("cleanup.game_hours_enabled", True)
    cfg.set("cleanup.game_hours_start", "20:00")
    cfg.set("cleanup.game_hours_end", "23:00")
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 21, 0)) == "game_hours"
    assert time_policy.pause_reason(cfg, datetime(2026, 12, 24, 19, 0)) == ""


def test_time_policy_parse_and_defaults(tmp_path: Path) -> None:
    assert time_policy.parse_hhmm("7:05") == 7 * 60 + 5
    assert time_policy.parse_hhmm("bad", "18:30") == 18 * 60 + 30
    assert time_policy.parse_hhmm("25:00") == 9 * 60
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.get("cleanup.work_hours_enabled") is False
    assert cfg.get("cleanup.game_hours_enabled") is False
    assert cfg.get("cleanup.work_hours_start") == "09:00"
    assert time_policy.describe(cfg, datetime(2026, 12, 24, 10, 0)) == ""


# ---------------------------------------------------------------------------
# AP156：低配 / 省电模式预算
# ---------------------------------------------------------------------------
def test_low_spec_config_defaults_and_budgets(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.get("monitor.low_spec_mode") is False
    assert cfg.get("monitor.own_cpu_budget_pct") == 3.0
    assert cfg.get("monitor.own_memory_budget_mb") == 120
    assert cfg.get("monitor.scan_time_budget_ms") == 1500
    assert cfg.set("monitor.low_spec_mode", True)
    assert cfg.get("monitor.low_spec_mode") is True


def test_low_spec_scan_interval_doubles_when_hidden(main_window) -> None:
    main_window.config.set("monitor.scan_interval_sec", 10)
    main_window.config.set("monitor.low_spec_mode", True)
    visible_ms = main_window._effective_scan_interval_ms()
    assert visible_ms >= 15000
    main_window.hide()
    assert main_window._effective_scan_interval_ms() >= visible_ms
    main_window.config.set("monitor.low_spec_mode", False)
    assert main_window._effective_scan_interval_ms() <= 20000


# ---------------------------------------------------------------------------
# AP157：结果解释卡与本地价值报告
# ---------------------------------------------------------------------------
def test_outcome_skip_explanation_and_limited_suggestion() -> None:
    record = {
        "ts": 1000.0,
        "freed": 500.0,
        "skipped": 3,
        "skip_names": ["Chrome", "WeChat"],
        "agents": [{"id": "matlab", "name": "MATLAB"}],
        "settle": {"freed_mb": 500.0, "dropped_mb": 100.0},
    }
    result = outcome.build_outcome(record)
    assert result.verdict == outcome.VERDICT_REBOUND
    assert result.top_agent_id == "matlab"
    assert result.skipped_count == 3
    assert result.skipped_names == ("Chrome", "WeChat")
    skip_text = outcome.skip_explanation(result)
    assert "Chrome" in skip_text and "WeChat" in skip_text
    suggestion = outcome.limited_skip_suggestion(result)
    assert "24" in suggestion and "MATLAB" in suggestion

    good = outcome.build_outcome(
        {"ts": 1001.0, "freed": 500.0, "settle": {"freed_mb": 500.0, "dropped_mb": 450.0}}
    )
    assert outcome.limited_skip_suggestion(good) == ""
    assert outcome.skip_explanation(good) == ""

    counted = outcome.build_outcome({"ts": 1002.0, "freed": 100.0, "skipped": 2})
    assert "2 个进程被跳过" in outcome.skip_explanation(counted)


def test_report_value_explanation_and_exports() -> None:
    now = datetime(2026, 12, 18, 15, 30).timestamp()
    day = datetime(2026, 12, 17, 9, 0).timestamp()
    records = [
        {
            "ts": day,
            "scope": "一键优化",
            "freed": 800.0,
            "reclaimed": 800.0,
            "refaults": 10,
            "io_read": 2.0,
            "io_write": 1.0,
            "agents": [{"id": "matlab", "name": "MATLAB"}],
            "settle": {"freed_mb": 800.0, "dropped_mb": 600.0},
        }
    ]
    report = build_report(records, kind=REPORT_WEEK, now=now)
    text = value_explanation(report)
    assert "价值解释" in text and "有效率" in text or "有效回落率" in text
    assert "回弹率" in text and "缺页" in text
    md = render_markdown(report)
    html = render_html(report)
    assert "价值解释" in md
    assert "价值解释" in html

    pending = build_report(
        [
            {
                "ts": day,
                "scope": "一键优化",
                "freed": 300.0,
                "reclaimed": 300.0,
                "refaults": 0,
                "io_read": 0.0,
                "io_write": 0.0,
                "agents": [],
            }
        ],
        kind=REPORT_WEEK,
        now=now,
    )
    pending_text = value_explanation(pending)
    assert "尚无 60 秒回读" in pending_text


# ---------------------------------------------------------------------------
# AP158：诊断包导出前预览
# ---------------------------------------------------------------------------
def test_diagnostic_preview_items_match_members_and_include_filter(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    items = diagnostic.preview_items(cfg)
    names = [item.name for item in items]
    assert len(names) == len(set(names)) == 13
    assert "summary.txt" in names and "README.txt" in names and "config.json" in names
    assert any(item.contains_paths for item in items)

    filtered = diagnostic.build_pack(
        cfg,
        tmp_path / "filtered.zip",
        scan=False,
        include={"summary.txt", "README.txt"},
    )
    with zipfile.ZipFile(filtered) as bundle:
        assert sorted(bundle.namelist()) == ["README.txt", "summary.txt"]

    full = diagnostic.build_pack(cfg, tmp_path / "full.zip", scan=False)
    with zipfile.ZipFile(full) as bundle:
        full_names = set(bundle.namelist())
    assert {"summary.txt", "README.txt"} <= full_names
    assert "config.json" in full_names

    none = diagnostic.build_pack(cfg, tmp_path / "none.zip", scan=False, include=set())
    with zipfile.ZipFile(none) as bundle:
        assert bundle.namelist() == []


def test_diagnostic_preview_items_translated_in_english() -> None:
    from app.core import i18n

    old = i18n.current_locale()
    try:
        i18n.set_language("en")
        items = diagnostic.preview_items()
        assert all(item.title and item.description for item in items)
        assert not any("\u4e00" <= ch <= "\u9fff" for item in items for ch in item.title)
    finally:
        i18n.set_language(old)
