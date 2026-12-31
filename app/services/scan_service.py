"""scan_service.py - 后台扫描调度。

为什么单独一层：
  旧版 refresh() 直接在 GUI 线程调用 scanner.scan()：首次启动要为几百个进程
  读命令行，界面会卡一下；后台每 5 秒也在抢主线程。这里把扫描放进线程池，
  结果通过信号回到 GUI 线程，UI 只负责渲染。

线程契约：
  - AgentScanner 只允许本服务的工作线程使用，外部不要直接调用它；
  - 信号由 GUI 线程里的 _ScanSignals 发出，Qt 自动排队到主线程；
  - 同一时刻只跑一个扫描；扫描期间的新请求被合并成一次「补扫」，
    避免进程数多时请求排队雪崩。
"""

from __future__ import annotations

import contextlib
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from ..core.scanner import AgentScanner
from ..log import get_logger

logger = get_logger("services.scan")


class _ScanSignals(QObject):
    done = Signal(
        object, object, float, object, object
    )  # statuses, unmatched, elapsed_ms, timings, context
    samples = Signal(object)  # List[ProcessSample]，仅守护启用时采集
    failed = Signal(str)


class _ScanTask(QRunnable):
    def __init__(
        self,
        scanner: AgentScanner,
        rules: Optional[List[Dict[str, Any]]],
        idle_cpu_max: Optional[float],
        unmatched_ignore: List[str],
        signals: _ScanSignals,
        context_provider: Optional[Callable[[], Any]] = None,
        collect_all_processes: bool = False,
    ) -> None:
        super().__init__()
        self._scanner = scanner
        self._rules = rules  # GUI 线程取的规则快照，工作线程只读
        self._idle_cpu_max = idle_cpu_max
        self._unmatched_ignore = unmatched_ignore
        self._signals = signals
        self._context_provider = context_provider
        self._collect_all_processes = bool(collect_all_processes)
        self.setAutoDelete(True)

    def run(self) -> None:  # 在工作线程执行
        try:
            statuses = self._scanner.scan(
                self._rules,
                self._idle_cpu_max,
                collect_unmatched=True,
                unmatched_ignore=self._unmatched_ignore,
                collect_all_processes=self._collect_all_processes,
            )
        except Exception as exc:  # noqa: BLE001 - 扫描失败不应终止后台循环
            with contextlib.suppress(RuntimeError):
                self._signals.failed.emit(str(exc))
            return
        # AP114：场景 / 内存 / 电池等只读快照顺手在扫描线程里取，随结果一并回传，
        # 把 Win32 / 注册表 / 性能计数器探测从 GUI 线程移走。探测失败降级为
        # None，由 GUI 侧按原有兜底路径处理，不能影响扫描结果本身。
        context: Any = None
        if self._context_provider is not None:
            try:
                context = self._context_provider()
            except Exception as exc:  # noqa: BLE001 - 快照失败不影响扫描
                logger.debug("扫描上下文采集失败：%s", exc)
                context = None
        with contextlib.suppress(RuntimeError):
            self._signals.done.emit(
                statuses,
                list(self._scanner.last_unmatched),
                self._scanner.last_scan_ms,
                self._scanner.last_timings,
                context,
            )
            if self._collect_all_processes:
                self._signals.samples.emit(list(self._scanner.last_process_samples))


class ScanService(QObject):
    """按间隔驱动扫描，并把结果以信号形式交给 UI。"""

    statusesReady = Signal(object, float, object)  # List[AgentStatus], 耗时 ms, 上下文快照
    timingsReady = Signal(object)  # ScanTimings：分阶段耗时诊断
    unmatchedReady = Signal(object)  # List[ProcessMatch]：未识别的高内存进程
    processSamplesReady = Signal(object)  # List[ProcessSample]：守护用全进程快照
    failed = Signal(str)
    busyChanged = Signal(bool)

    def __init__(
        self,
        scanner: AgentScanner,
        rules_provider: Callable[[], List[Dict[str, Any]]],
        monitor_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        parent: Optional[QObject] = None,
        *,
        context_provider: Optional[Callable[[], Any]] = None,
        guard_provider: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(parent)
        self._scanner = scanner
        self._rules_provider = rules_provider  # 必须只在 GUI 线程调用
        # 扫描要用的监控参数（目前只有「空闲 CPU 上限」）同样在 GUI 线程取快照，
        # 否则工作线程会在扫描途中直接读 Config —— 违反「Config 仅 GUI 线程读写」。
        self._monitor_provider = monitor_provider
        self._context_provider = context_provider
        self._guard_provider = guard_provider
        self._signals = _ScanSignals(self)
        self._signals.done.connect(self._on_done)
        self._signals.samples.connect(self.processSamplesReady.emit)
        self._signals.failed.connect(self._on_failed)

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.request_scan)

        self._busy = False
        self._pending = False
        self._shutdown = False

    # ---------- 对外 ----------
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def is_running(self) -> bool:
        """定时扫描是否处于激活状态（用于避免重复 start 触发额外扫描）。"""
        return self._timer.isActive()

    @property
    def last_scan_ms(self) -> float:
        return self._scanner.last_scan_ms

    def start(self, interval_ms: int) -> None:
        self._timer.start(max(500, int(interval_ms)))
        self.request_scan()

    def stop(self) -> None:
        self._timer.stop()
        self._pending = False

    def set_interval(self, interval_ms: int) -> None:
        self._timer.setInterval(max(500, int(interval_ms)))

    def request_scan(self) -> None:
        """请求一次扫描；正在扫描时只记一个待办，不再重复提交。"""
        if self._busy:
            self._pending = True
            return
        self._busy = True
        self._pending = False
        self.busyChanged.emit(True)
        rules = self._rules_provider()  # 在 GUI 线程取快照，交给工作线程只读
        idle_cpu_max: Optional[float] = None
        unmatched_ignore: List[str] = []
        if self._monitor_provider is not None:
            monitor = self._monitor_provider() or {}
            value = monitor.get("alert_idle_cpu_max")
            if isinstance(value, (int, float)):
                idle_cpu_max = float(value)
            ignored = monitor.get("unmatched_ignore")
            if isinstance(ignored, list):
                unmatched_ignore = [str(item) for item in ignored if str(item).strip()]
        collect_all_processes = False
        if self._guard_provider is not None:
            try:
                collect_all_processes = bool(self._guard_provider())
            except Exception:  # noqa: BLE001 - 守护状态读取失败不影响普通扫描
                collect_all_processes = False
        self._pool.start(
            _ScanTask(
                self._scanner,
                rules,
                idle_cpu_max,
                unmatched_ignore,
                self._signals,
                self._context_provider,
                collect_all_processes=collect_all_processes,
            )
        )

    def shutdown(self, wait_ms: int = 2500) -> bool:
        """停止定时器并等待在途扫描结束；返回是否已安全结束。"""
        self._shutdown = True
        self._pending = False
        self._timer.stop()
        if self._pool.waitForDone(wait_ms):
            return True
        logger.warning("扫描线程在 %d ms 内未结束", wait_ms)
        return False

    # ---------- 内部 ----------
    def _on_done(
        self,
        statuses: object,
        unmatched: object,
        elapsed_ms: float,
        timings: object,
        context: object = None,
    ) -> None:
        if self._shutdown:
            return
        self._finish()
        self.statusesReady.emit(statuses, elapsed_ms, context)
        self.timingsReady.emit(timings)
        self.unmatchedReady.emit(unmatched)

    def _on_failed(self, message: str) -> None:
        if self._shutdown:
            return
        self._finish()
        self.failed.emit(message)

    def _finish(self) -> None:
        self._busy = False
        self.busyChanged.emit(False)
        # 待办无条件补扫：手动刷新（定时器未启动）时也不能丢掉最后一次请求
        if self._pending and not self._shutdown:
            self._pending = False
            self.request_scan()
