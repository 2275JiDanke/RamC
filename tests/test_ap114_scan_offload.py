"""AP114：扫描回调减负、后台趋势写入与省内存账本缓存回归。"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.core import safe_fs
from app.core.eco import EcoEntry, EcoStore
from app.core.memory import MemorySnapshot
from app.core.presence import SCENE_FULLSCREEN, Presence, PresenceMonitor
from app.core.scanner import AgentStatus, ProcessMatch
from app.services.scan_service import ScanService, _ScanTask


class FakeScanner:
    def __init__(self) -> None:
        self.last_unmatched = []
        self.last_scan_ms = 2.5
        self.last_timings = "timing-snapshot"

    def scan(
        self,
        rules,
        idle_cpu_max=None,
        collect_unmatched=False,
        unmatched_ignore=None,
        collect_all_processes=False,
    ):
        return []


class FakeSignal:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def emit(self, *args) -> None:
        self.calls.append(args)


def _status(rule_id: str = "cursor", pid: int = 100, running: bool = True) -> AgentStatus:
    processes = [
        ProcessMatch(pid=pid, name="node.exe", memory_mb=240.0, private_mb=160.0, can_clean=True)
    ]
    return AgentStatus(
        rule_id=rule_id,
        name="Cursor",
        running=running,
        processes=processes if running else [],
        total_memory_mb=240.0 if running else 0.0,
        total_private_mb=160.0 if running else 0.0,
    )


def test_scan_task_emits_context_fifth_argument() -> None:
    scanner = FakeScanner()
    signals = SimpleNamespace(done=FakeSignal(), failed=FakeSignal())
    context = {"memory": MemorySnapshot(), "presence": Presence(), "on_battery": False}

    _ScanTask(
        scanner,
        [],
        5.0,
        [],
        signals,
        context_provider=lambda: context,
    ).run()

    assert signals.done.calls
    assert signals.done.calls[0][2] == 2.5
    assert signals.done.calls[0][3] == "timing-snapshot"
    assert signals.done.calls[0][4] == context


def test_scan_task_context_failure_does_not_fail_scan() -> None:
    scanner = FakeScanner()
    signals = SimpleNamespace(done=FakeSignal(), failed=FakeSignal())

    def boom():
        raise RuntimeError("probe failed")

    _ScanTask(scanner, [], 5.0, [], signals, context_provider=boom).run()

    assert signals.done.calls
    assert signals.done.calls[0][4] is None
    assert not signals.failed.calls


def test_scan_service_forwards_context_provider(qtbot) -> None:
    service = ScanService(
        FakeScanner(),  # type: ignore[arg-type]
        lambda: [],
        context_provider=lambda: {"ok": True},
    )
    seen: list[tuple] = []
    service.statusesReady.connect(
        lambda statuses, ms, context: seen.append((statuses, ms, context))
    )
    try:
        service.request_scan()
        qtbot.waitUntil(lambda: bool(seen), timeout=3000)
        assert seen[0][2] == {"ok": True}
    finally:
        service.shutdown()


def test_main_window_uses_precomputed_scan_context(main_window, monkeypatch) -> None:
    window = main_window
    snapshot = MemorySnapshot(total_mb=16000.0, available_mb=8000.0, used_mb=8000.0, percent=50.0)
    presence = Presence(scene=SCENE_FULLSCREEN, foreground_pid=321)

    def must_not_probe(*_args, **_kwargs):
        raise AssertionError("提供了扫描上下文时 GUI 线程不应重新探测")

    monkeypatch.setattr(window.presence, "read", must_not_probe)
    monkeypatch.setattr("app.ui.main_window.MemorySnapshot.capture", must_not_probe)
    monkeypatch.setattr("app.ui.main_window.is_on_battery", must_not_probe)

    window._on_statuses(
        [],
        3.0,
        {"memory": snapshot, "presence": presence, "on_battery": True},
    )

    assert window._last_memory_snapshot is snapshot
    assert window._presence_now is presence
    assert window._on_battery is True


def test_main_window_falls_back_when_context_missing(main_window, monkeypatch) -> None:
    window = main_window
    calls = {"capture": 0, "presence": 0, "battery": 0}
    snapshot = MemorySnapshot(total_mb=16000.0, available_mb=9000.0, used_mb=7000.0, percent=43.8)

    def fake_capture():
        calls["capture"] += 1
        return snapshot

    def fake_probe():
        calls["presence"] += 1
        return Presence()

    def fake_battery():
        calls["battery"] += 1
        return False

    monkeypatch.setattr("app.ui.main_window.MemorySnapshot.capture", fake_capture)
    window.presence = PresenceMonitor(probe=fake_probe)
    monkeypatch.setattr("app.ui.main_window.is_on_battery", fake_battery)

    window._on_statuses([], 1.0)

    assert calls == {"capture": 1, "presence": 1, "battery": 1}
    assert window._last_memory_snapshot is snapshot


def test_async_trend_write_persists_and_emits_written(main_window, qtbot) -> None:
    window = main_window
    window.trend_store.clear()
    window.trend_store._last_bucket = 0
    window.statuses = [_status()]
    snapshot = MemorySnapshot(total_mb=16000.0, available_mb=8000.0, used_mb=8000.0, percent=50.0)
    seen: list[str] = []
    window.trend_writer.written.connect(seen.append)

    assert window._record_trend(snapshot, async_write=True) is True
    assert window.trend_writer.flush(2.0) is True
    stats = window.trend_store.stats()
    assert stats.system_rows == 1
    assert stats.agent_rows == 1
    qtbot.waitUntil(lambda: "trend" in seen, timeout=2000)


def test_async_scan_attribution_event_is_queued_then_persisted(main_window, qtbot) -> None:
    window = main_window
    window.trend_store.clear()
    window._attr_scan_ready = False
    window._attr_running = {}
    window._attr_processes = {}
    window.statuses = [_status(pid=100)]
    assert window._record_scan_attribution_events(async_write=True) is False

    window.statuses = [_status(pid=101)]
    assert window._record_scan_attribution_events(async_write=True) is True
    assert window.trend_writer.flush(2.0) is True
    rows = window.trend_store.events(time.time() - 60)
    assert len(rows) == 1
    assert rows[0].label == "node.exe"
    assert rows[0].rule_id == "cursor"


def test_eco_store_cache_reuses_load_until_file_changes(tmp_path, monkeypatch) -> None:
    path = str(tmp_path / "eco.json")
    EcoStore(path).save([EcoEntry(pid=1, name="a.exe", rule_id="cursor", create_time=1.0)])
    store = EcoStore(path)
    raw_reads = {"count": 0}
    original = safe_fs.read_bounded_no_follow

    def counting_read(*args, **kwargs):
        raw_reads["count"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr("app.core.eco.safe_fs.read_bounded_no_follow", counting_read)
    assert [entry.pid for entry in store.load()] == [1]
    assert [entry.pid for entry in store.load()] == [1]
    assert raw_reads["count"] == 1, "相同文件状态应命中内存缓存"

    # 外部改写文件：mtime / size 变化后必须重新读取
    store.path.write_text('{"version": 1, "records": []}', encoding="utf-8")
    assert store.load() == []
    assert raw_reads["count"] == 2


def test_eco_store_elevated_never_uses_cache(tmp_path, monkeypatch) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    store.save([EcoEntry(pid=1, name="a.exe", rule_id="cursor", create_time=1.0)])
    assert store.load()
    monkeypatch.setattr("app.core.eco.is_elevated", lambda: True)
    assert store.load() == []


@pytest.mark.parametrize("value", [None, "bad-context"])
def test_bad_scan_context_falls_back_safely(main_window, monkeypatch, value) -> None:
    window = main_window
    snapshot = MemorySnapshot(total_mb=100.0, available_mb=50.0, used_mb=50.0, percent=50.0)
    monkeypatch.setattr("app.ui.main_window.MemorySnapshot.capture", lambda: snapshot)
    window.presence = PresenceMonitor(probe=lambda: Presence())
    monkeypatch.setattr("app.ui.main_window.is_on_battery", lambda: False)
    window._on_statuses([], 1.0, value)
    assert window._last_memory_snapshot is snapshot


def test_visible_non_dashboard_page_defers_dashboard_rebuild(main_window, qtbot) -> None:
    window = main_window
    snapshot = MemorySnapshot(total_mb=16000.0, available_mb=8000.0, used_mb=8000.0, percent=50.0)
    context = {"memory": snapshot, "presence": Presence(), "on_battery": False}
    window.show()
    qtbot.wait(30)
    window._switch_page(2)
    qtbot.wait(20)
    window._on_statuses([_status()], 2.0, context)
    assert window._status_ui_dirty is True
    assert not window.dashboard.statuses, "非控制台页面可见时不应同步重建 Agent 表"

    window._switch_page(0)
    qtbot.wait(20)
    assert window._status_ui_dirty is False
    assert [item.rule_id for item in window.dashboard.statuses] == ["cursor"]
