"""trend_writer.py - 趋势与归因事件的单线程后台写入队列（beta0.0.2 / AP114）。

为什么单独一条线程：
  SQLite 写入在磁盘忙或库变大时会偶发几十到上百毫秒的阻塞；扫描回调运行在
  GUI 线程，直接写库会让界面在每分钟落盘那一下「卡一下」。这里用一个懒启动
  的后台线程持有独立的 `TrendStore` 连接，按提交顺序串行写入；GUI 侧只负责
  入队，写完通过 `written` 信号通知界面按需刷新卡片。

线程契约：
  - 队列只由本模块的后台线程消费，每次写入都使用同一连接，保证顺序；
  - 写失败只记录日志 / 发出 `failed`，绝不向 GUI 线程抛异常；
  - 退出时 `shutdown()` 先排空已提交的任务再关闭连接，尽量避免丢掉最后一分钟；
  - 线程懒启动：没有写入时不会为它付出任何启动成本。
"""

from __future__ import annotations

import contextlib
import queue
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

from PySide6.QtCore import QObject, Signal

from ..core.trend_store import TrendStore, clamp_retention
from ..log import get_logger

logger = get_logger("services.trend_writer")


class TrendWriter(QObject):
    """后台串行写入趋势采样与归因事件；完成后发出 `written(kind)`。"""

    written = Signal(str)  # "trend" | "event"
    failed = Signal(str)

    def __init__(self, path: Path | str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._path = Path(path)
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._closed = False

    # ------------------------------------------------------------------
    # 对外提交
    # ------------------------------------------------------------------
    def submit_record(
        self,
        snapshot: Any,
        statuses: Iterable[Any],
        retention_days: Any,
    ) -> bool:
        """提交一轮内存趋势采样；返回是否成功入队。"""
        if not self._ensure_thread():
            return False
        self._queue.put(("record", snapshot, list(statuses), clamp_retention(retention_days)))
        return True

    def submit_event(
        self,
        ts: float,
        kind: str,
        rule_id: str,
        label: str,
        detail: str,
        value: float,
        retention_days: Any,
    ) -> bool:
        """提交一条归因事件；返回是否成功入队。"""
        if not self._ensure_thread():
            return False
        self._queue.put(
            (
                "event",
                ts,
                kind,
                rule_id,
                label,
                detail,
                value,
                clamp_retention(retention_days),
            )
        )
        return True

    def flush(self, timeout: float = 2.0) -> bool:
        """等待调用前已提交的任务全部处理完（供测试 / 退出检查使用）。"""
        if self._closed:
            return self._thread is None or not self._thread.is_alive()
        thread = self._thread
        if thread is None or not thread.is_alive():
            return True
        done = threading.Event()
        self._queue.put(("flush", done))
        return done.wait(max(0.0, timeout))

    def shutdown(self, timeout: float = 1.0) -> bool:
        """停止后台线程：先处理完队列中的任务，再关闭连接；可重复调用。"""
        with self._lock:
            thread = self._thread
            if not self._closed:
                self._closed = True
                self._queue.put(None)
        if thread is None:
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    # ------------------------------------------------------------------
    # 后台线程
    # ------------------------------------------------------------------
    def _ensure_thread(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._thread is not None and self._thread.is_alive():
                return True
            thread = threading.Thread(target=self._run, name="ramc-trend-writer", daemon=True)
            self._thread = thread
            thread.start()
            return True

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        # 窗口已销毁时后台线程可能还在收尾；静默放弃通知即可
        with contextlib.suppress(RuntimeError):
            signal.emit(*args)

    def _run(self) -> None:
        store = TrendStore(str(self._path))
        try:
            while True:
                item: Any = self._queue.get()
                try:
                    if item is None:
                        return
                    kind = item[0]
                    if kind == "flush":
                        item[1].set()
                        continue
                    if kind == "record":
                        _, snapshot, statuses, retention = item
                        store.retention_days = clamp_retention(retention)
                        if store.record(snapshot, statuses):
                            self._safe_emit(self.written, "trend")
                    elif kind == "event":
                        _, ts, event_kind, rule_id, label, detail, value, retention = item
                        store.retention_days = clamp_retention(retention)
                        if store.add_event(ts, event_kind, rule_id, label, detail, value):
                            self._safe_emit(self.written, "event")
                except Exception as exc:  # noqa: BLE001 - 后台写入绝不向上抛
                    logger.warning("后台趋势写入失败：%s", exc)
                    self._safe_emit(self.failed, str(exc))
                finally:
                    self._queue.task_done()
        finally:
            store.close()
