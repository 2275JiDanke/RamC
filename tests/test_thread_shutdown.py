"""退出阶段线程收尾：清理可被取消事件提前唤醒，shutdown 返回是否安全结束。"""

from __future__ import annotations

import threading
import time

from app.core import memory
from app.services import cleanup_service as cs


def test_cleanup_cancel_event_aborts_before_processing_pids() -> None:
    cancel = threading.Event()
    cancel.set()
    result = memory.cleanup([999999], {"process_working_set": True}, True, cancel=cancel)
    assert result.cleaned_processes == 0
    assert any("中止" in note for note in result.notes)


def test_cleanup_cancel_interrupts_cost_sampling(monkeypatch) -> None:
    """取消事件要能打断 cost_sample_ms 长等待（否则退出会卡满 3 秒）。"""

    class _FakeProc:
        pid = 424242

        def name(self):
            return "fake-agent.exe"

        def create_time(self):
            return 100.0

    monkeypatch.setattr(memory.psutil, "Process", lambda pid: _FakeProc())
    monkeypatch.setattr(memory, "_rss_bytes", lambda proc: 200 * memory.MB)
    monkeypatch.setattr(memory, "process_counters", lambda proc: (0, 0, 0))
    monkeypatch.setattr(
        memory, "empty_process_working_set", lambda pid, expected_create_time=None: (True, "OK")
    )
    cancel = threading.Event()

    def trigger():
        time.sleep(0.1)
        cancel.set()

    threading.Thread(target=trigger, daemon=True).start()
    started = time.monotonic()
    result = memory.cleanup(
        [(424242, 100.0)],
        {
            "process_working_set": True,
            "min_process_memory_mb": 0,
            "cost_sample_ms": 3000,
            "system_cache_enabled": False,
        },
        True,
        cancel=cancel,
    )
    assert time.monotonic() - started < 1.5, "取消事件应立即打断代价采样等待"
    assert result.cleaned_processes == 1


def test_cleanup_service_shutdown_cancels_and_waits(qt_application) -> None:
    service = cs.CleanupService()
    started = threading.Event()
    released = threading.Event()

    def fake_cleanup(pids, options, respect_min_size=True, cancel=None):
        started.set()
        while not cancel.is_set():
            time.sleep(0.02)
        released.set()
        return memory.CleanupResult(success=False, notes=["cancelled"])

    original = cs.cleanup
    cs.cleanup = fake_cleanup
    try:
        assert service.run([1], {}, "测试", True) is True
        assert started.wait(2.0)
        t0 = time.monotonic()
        assert service.shutdown(3000) is True
        assert time.monotonic() - t0 < 1.5
        assert released.is_set()
    finally:
        cs.cleanup = original


def test_cleanup_service_busy_flag_stays_true_until_result_processed(qt_application) -> None:
    service = cs.CleanupService()
    seen: list[bool] = []

    def fake_cleanup(pids, options, respect_min_size=True, cancel=None):
        return memory.CleanupResult(success=True, freed_mb=1.0)

    original = cs.cleanup
    cs.cleanup = fake_cleanup
    try:
        assert service.run([1], {}, "A", True) is True
        assert service.busy is True
        # 第二个请求在线程尚未结束前必须被拒绝
        assert service.run([2], {}, "B", True) is False
        assert service._pids == [1]
    finally:
        cs.cleanup = original
    # 让队列把结果送回来，_on_result 之后 busy 才释放
    qt_application.processEvents()
    deadline = time.monotonic() + 3
    while service.busy and time.monotonic() < deadline:
        qt_application.processEvents()
        time.sleep(0.02)
    assert service.busy is False
    assert seen == []
