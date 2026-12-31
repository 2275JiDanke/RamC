"""beta0.0.10 自查修复回归：自身占用采样、预算软降级、缓存命中活跃应用与诊断预览一致性。"""

from __future__ import annotations

import types
import zipfile

from app.core import diagnostic, outcome, workload
from app.core.config import Config
from app.core.self_usage import SelfBudgetState, SelfUsageMeter, SelfUsageSample
from app.ui.safe_text import button_text


class _FakeProcess:
    def __init__(self, rss_mb: float = 64.0, cpu: float = 6.5) -> None:
        self.rss_mb = rss_mb
        self.cpu = cpu
        self.cpu_calls = 0
        self.mem_calls = 0

    def memory_info(self):
        self.mem_calls += 1
        return types.SimpleNamespace(rss=int(self.rss_mb * 1024 * 1024))

    def cpu_percent(self, interval=None):
        _ = interval
        self.cpu_calls += 1
        return 0.0 if self.cpu_calls == 1 else self.cpu


def test_self_usage_meter_reuses_process_for_real_cpu_baseline() -> None:
    made = []

    def factory():
        proc = _FakeProcess()
        made.append(proc)
        return proc

    meter = SelfUsageMeter(process_factory=factory)
    first = meter.sample()
    second = meter.sample()
    assert first.ok and second.ok
    assert len(made) == 1
    assert made[0].mem_calls == 2
    assert made[0].cpu_calls == 3  # 首次建立基线 + 读取，第二次复用同一实例再读一次
    assert first.cpu_pct == 6.5
    assert second.cpu_pct == 6.5
    assert abs(second.memory_mb - 64.0) < 0.01


def test_self_usage_meter_resets_after_sampling_failure() -> None:
    made = []

    def factory():
        proc = _FakeProcess()

        def broken():
            raise OSError("gone")

        proc.memory_info = broken  # type: ignore[method-assign]
        made.append(proc)
        return proc

    meter = SelfUsageMeter(process_factory=factory)
    assert meter.sample().ok is False
    assert meter.sample().ok is False
    assert len(made) == 2


def test_self_budget_state_triggers_only_after_consecutive_budget_hits() -> None:
    now = [0.0]
    state = SelfBudgetState(threshold=2, cooldown_sec=180.0, clock=lambda: now[0])
    common = {
        "memory_mb": 50.0,
        "memory_budget": 120.0,
        "scan_budget": 1500.0,
    }
    assert not state.observe(cpu_pct=10.0, scan_ms=100.0, cpu_budget=3.0, now=0.0, **common)
    assert state.observe(cpu_pct=10.0, scan_ms=100.0, cpu_budget=3.0, now=5.0, **common)
    assert state.is_degraded(6.0)
    # 冷却期内保持降级，不会因为某次恢复正常就提前退出。
    assert state.observe(cpu_pct=0.0, scan_ms=50.0, cpu_budget=3.0, now=10.0, **common)
    assert state.is_degraded(184.9)
    assert not state.is_degraded(185.0)
    # 冷却期结束后需要重新连续超限；单次超限不触发。
    assert not state.observe(cpu_pct=10.0, scan_ms=100.0, cpu_budget=3.0, now=200.0, **common)
    assert not state.is_degraded(201.0)


def test_self_budget_memory_over_does_not_trigger_degrade() -> None:
    state = SelfBudgetState(threshold=1, cooldown_sec=30.0, clock=lambda: 0.0)
    over_mem = state.observe(
        cpu_pct=1.0,
        memory_mb=500.0,
        scan_ms=50.0,
        cpu_budget=3.0,
        memory_budget=120.0,
        scan_budget=1500.0,
        now=0.0,
    )
    assert over_mem is False
    assert not state.is_degraded(0.0)


def test_settings_own_usage_keeps_last_scan_and_reuses_meter(tmp_path) -> None:
    from app.ui.settings_monitor import SettingsMonitorMixin

    class _Label:
        def __init__(self) -> None:
            self.text = ""

        def setText(self, value: str) -> None:  # noqa: N802 - 模拟 Qt
            self.text = value

    page = types.SimpleNamespace(
        config=Config(str(tmp_path / "config.json")),
        lbl_own_usage=_Label(),
    )
    made = []

    def factory():
        proc = _FakeProcess(rss_mb=77.0, cpu=4.0)
        made.append(proc)
        return proc

    page._own_usage_meter = SelfUsageMeter(process_factory=factory)
    SettingsMonitorMixin.refresh_own_usage(page, 123.0)
    assert len(made) == 1
    first_text = page.lbl_own_usage.text
    assert "123" in first_text
    SettingsMonitorMixin.refresh_own_usage(page)
    assert len(made) == 1
    assert "123" in page.lbl_own_usage.text
    assert "77 MB" in page.lbl_own_usage.text


def test_workload_cache_hit_still_advances_active_app_duration() -> None:
    now = [0.0]
    calls = []

    def probe():
        calls.append(1)
        return workload.WorkloadSample(system_cpu=5.0)

    monitor = workload.WorkloadMonitor(probe=probe, clock=lambda: now[0], max_age=30.0)
    high = types.SimpleNamespace(
        rule_id="matlab", cpu_percent=25.0, processes=[types.SimpleNamespace(pid=7)]
    )
    first = monitor.read(statuses=[high], foreground_pid=0)
    assert first.active_app == ""
    now[0] = 21.0
    second = monitor.read(statuses=[high], foreground_pid=0)
    assert second.active_app == "active_app:matlab"
    assert len(calls) == 1  # 系统 CPU / IO 仍然复用缓存，没有重复探测


def test_active_skip_names_filters_to_running_apps_in_order() -> None:
    names = outcome.active_skip_names(
        ["chrome", "vscode", "chrome", "wechat", "notepad"],
        {"chrome": "Chrome", "wechat": "WeChat", "vscode": "VS Code", "notepad": "Notepad"},
        limit=3,
    )
    assert names == ("Chrome", "VS Code", "WeChat")
    assert outcome.active_skip_names(["chrome"], {}) == ()


def test_diagnostic_preview_matches_scan_flag_and_empty_scan_still_has_csv(
    tmp_path, monkeypatch
) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.data["agent_rules"] = []
    without_scan = diagnostic.preview_items(config, scan=False)
    assert "scan.csv" not in {item.name for item in without_scan}
    with_scan = diagnostic.preview_items(config, scan=True)
    scan_item = next(item for item in with_scan if item.name == "scan.csv")
    assert scan_item.default_include is True

    saved = diagnostic.build_pack(
        config, tmp_path / "no_scan.zip", scan=False, include=["scan.csv"]
    )
    assert "scan.csv" not in diagnostic.pack_members(saved)

    class _EmptyScanner:
        def __init__(self, _config) -> None:
            self.last_scan_ms = 1.0
            self.last_timings = None

        def scan(self, _rules):
            return []

    monkeypatch.setattr(diagnostic, "AgentScanner", _EmptyScanner)
    saved = diagnostic.build_pack(
        config, tmp_path / "empty_scan.zip", scan=True, include=["scan.csv"]
    )
    assert "scan.csv" in diagnostic.pack_members(saved)
    with zipfile.ZipFile(saved) as bundle:
        header = bundle.read("scan.csv").decode("utf-8").splitlines()[0]
    assert "process_name" in header


def test_button_text_escapes_ampersand_for_qt_buttons() -> None:
    assert button_text("A & B") == "A && B"
    assert button_text(None) == ""


def test_main_window_self_budget_degrades_scan_interval_and_trend(main_window) -> None:
    main_window.config.set("monitor.low_spec_mode", False)
    main_window.config.set("monitor.scan_interval_sec", 10)
    base_ms = main_window._effective_scan_interval_ms()
    main_window._self_usage_meter = types.SimpleNamespace(
        sample=lambda: SelfUsageSample(cpu_pct=10.0, memory_mb=64.0, ok=True)
    )
    main_window._self_budget = SelfBudgetState(threshold=2, cooldown_sec=60.0)
    main_window._note_self_budget(10.0)
    assert not main_window._self_budget_degraded()
    main_window._note_self_budget(10.0)
    assert main_window._self_budget_degraded()
    assert main_window._effective_scan_interval_ms() >= base_ms * 2
    assert main_window._record_trend(None) is False  # type: ignore[arg-type]
    assert main_window._attribution_enabled() is False


def test_self_usage_sample_defaults() -> None:
    sample = SelfUsageSample()
    assert sample.ok is False and sample.cpu_pct == 0.0 and sample.memory_mb == 0.0
