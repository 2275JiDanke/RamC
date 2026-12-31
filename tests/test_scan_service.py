"""扫描调度：GUI 线程取的忽略名单必须原样交给工作线程。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.scan_service import _ScanTask


class FakeScanner:
    def __init__(self) -> None:
        self.kwargs = {}
        self.last_unmatched = []
        self.last_scan_ms = 1.5
        self.last_timings = "timing-snapshot"

    def scan(
        self,
        rules,
        idle_cpu_max=None,
        collect_unmatched=False,
        unmatched_ignore=None,
        collect_all_processes=False,
    ):
        self.kwargs = {
            "rules": rules,
            "idle_cpu_max": idle_cpu_max,
            "collect_unmatched": collect_unmatched,
            "unmatched_ignore": unmatched_ignore,
            "collect_all_processes": collect_all_processes,
        }
        return []


class FakeSignal:
    def __init__(self) -> None:
        self.calls = []

    def emit(self, *args) -> None:
        self.calls.append(args)


def test_scan_task_forwards_unmatched_ignore():
    scanner = FakeScanner()
    signals = SimpleNamespace(done=FakeSignal(), failed=FakeSignal())

    _ScanTask(scanner, [], 5.0, ["newagent.exe"], signals).run()

    assert scanner.kwargs["collect_unmatched"] is True
    assert scanner.kwargs["unmatched_ignore"] == ["newagent.exe"]
    assert signals.done.calls and signals.done.calls[0][2] == 1.5
    assert signals.done.calls[0][3] == "timing-snapshot", "分阶段耗时随扫描结果一起回传"
