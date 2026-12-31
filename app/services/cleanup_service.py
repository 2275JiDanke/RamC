"""cleanup_service.py - 清理任务的后台执行与生命周期。

为什么单独一层：
  清理包含系统调用，可能耗时几百毫秒。之前这段逻辑（QThread 子类、信号连接、
  结果回传、线程释放、退出时等待）全都堆在 MainWindow 里，既难复用也容易漏
  释放。现在统一收在这里：调用方只看到 run() / finished 信号 / busy。

线程契约（踩过的坑）：
  信号必须连到 QObject 的绑定方法。连 lambda 时没有接收者对象，Qt 不会按
  接收者线程排队，槽会在工作线程里执行，从非 GUI 线程碰控件就会出问题。
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QObject, QThread, Signal

from ..core.memory import (
    CleanupResult,
    acquire_file_cache_critical_guard,
    cleanup,
    release_file_cache_critical_guard,
)
from ..log import get_logger

logger = get_logger("services.cleanup")


class _CleanupWorker(QThread):
    finishedSignal = Signal(object)

    def __init__(
        self,
        pids: List[Any],
        options: Dict,
        respect_min_size: bool = True,
        cancel: Optional[Any] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.pids = list(pids)
        self._options = dict(options)
        self._respect_min_size = respect_min_size
        self._cancel = cancel

    def run(self) -> None:
        try:
            result = cleanup(self.pids, self._options, self._respect_min_size, cancel=self._cancel)
        except Exception as exc:  # noqa: BLE001 - 任何异常都要变成一条可读错误
            result = CleanupResult(success=False, errors=[str(exc)])
        self.finishedSignal.emit(result)


class CleanupService(QObject):
    started = Signal(int, str)  # 进程数, 范围
    finished = Signal(object, object, str)  # CleanupResult, pids, scope

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[_CleanupWorker] = None
        self._pids: List[int] = []
        self._scope = "清理"
        # 用显式状态位而不是仅看 QThread.isRunning()：线程 run() 结束到 GUI 线程
        # 处理完 finishedSignal 之间有窗口，旧实现会在这时放进第二个请求并覆盖
        # _pids/_scope，导致旧结果配新范围。
        self._busy = False
        self._cancel = threading.Event()

    @property
    def busy(self) -> bool:
        return self._busy

    def run(
        self,
        pids: List[int],
        options: Dict,
        scope: str = "清理",
        respect_min_size: bool = True,
        *,
        targets: Optional[Sequence[Tuple[int, float]]] = None,
    ) -> bool:
        """启动一次清理。已有任务在跑时返回 False，由调用方提示用户。

        respect_min_size：一键优化传 True，用户手动指定的清理传 False。
        targets：扫描阶段捕获的 (pid, create_time)；缺省时退回 pids（裸 PID 会被
        memory.cleanup 按身份缺失 fail-closed 跳过）。
        """
        if self._busy:
            return False
        self._busy = True
        self._cancel.clear()
        self._pids = list(pids)
        raw_targets: List[Any] = list(targets) if targets is not None else list(pids)
        self._scope = scope
        worker = _CleanupWorker(
            raw_targets, options, respect_min_size, cancel=self._cancel, parent=self
        )
        # 绑定方法 → Qt 队列到 GUI 线程；不要改成 lambda
        worker.finishedSignal.connect(self._on_result)
        worker.finished.connect(self._on_thread_finished)
        self._worker = worker
        self.started.emit(len(self._pids), scope)
        worker.start()
        return True

    def request_cancel(self) -> None:
        """只发出取消信号、不阻塞等待；退出时先调用它让清理线程与扫描等待重叠。"""
        self._cancel.set()

    def shutdown(self, wait_ms: int = 2500) -> bool:
        """请求取消并等待清理线程结束；返回是否已安全结束。"""
        worker = self._worker
        if worker is None:
            return True
        if not worker.isRunning():
            return True
        self._cancel.set()
        if worker.wait(wait_ms):
            return True
        logger.error("清理线程在 %d ms 内未结束（PID 数 %d）", wait_ms, len(self._pids))
        return False

    def force_terminate(self, wait_ms: int = 500) -> bool:
        """退出等待超时后的最后兜底：强制终止已取消的清理线程并等待收尾。

        仅在 `shutdown()` 已等待超时、窗口即将销毁时调用；`QThread` 运行中被父对象
        析构会直接 abort 整个进程，比强制终止更糟。返回线程是否已停止。
        """
        worker = self._worker
        if worker is None or not worker.isRunning():
            return True
        # 清理线程可能正处在「系统文件缓存上限清零 → 恢复」的临界区；
        # QThread.terminate() 不会执行 finally，此时强杀会把全机缓存上限永久留 0。
        # 先拿到同一把保护锁（临界区最多约 0.1 秒）再终止，或等它自然退出。
        if not acquire_file_cache_critical_guard(1.0):
            logger.error(
                "清理线程仍在恢复系统文件缓存上限，拒绝强制终止（PID 数 %d）",
                len(self._pids),
            )
            return False
        try:
            logger.error("清理线程已取消但仍在运行，强制终止（PID 数 %d）", len(self._pids))
            worker.terminate()
            stopped = worker.wait(max(0, int(wait_ms)))
        finally:
            release_file_cache_critical_guard()
        if stopped:
            if self._worker is worker:
                self._worker = None
            self._busy = False
            return True
        logger.error("清理线程强制终止后仍未结束")
        return False

    # ---------- 内部 ----------
    def _on_result(self, result: CleanupResult) -> None:
        try:
            self.finished.emit(result, list(self._pids), self._scope)
        finally:
            self._busy = False

    def _on_thread_finished(self) -> None:
        worker = self.sender()
        if isinstance(worker, _CleanupWorker):
            worker.deleteLater()
        if self._worker is worker:
            self._worker = None
