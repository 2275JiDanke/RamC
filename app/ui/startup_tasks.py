"""startup_tasks.py - 启动与露头阶段单次任务的错峰队列（AP117）。

启动后 0–3 秒内原本散落着多条 `QTimer.singleShot`（策略检查、本地模型探测、
欢迎弹窗、迁移提示、更新检查）。它们各自计时，容易在同一帧叠加造成卡顿。
这里用单一 QTimer + 单调时钟队列把它们排成错峰时间线，并保证同名任务不会
重复排队；回调异常不会中断后续任务。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Set

from PySide6.QtCore import QObject, QTimer

from ..log import get_logger

logger = get_logger("ui.startup")


@dataclass
class _Task:
    name: str
    due: float
    callback: Callable[[], object]


class StartupTaskQueue(QObject):
    """单定时器错峰执行队列（GUI 线程）。"""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._tasks: List[_Task] = []
        self._names: Set[str] = set()
        self._clock = time.monotonic
        self._stopped = False

    def set_clock(self, clock: Callable[[], float]) -> None:
        """注入时钟（测试用）；切换前应先清空队列。"""
        self._clock = clock

    def schedule(
        self,
        name: str,
        delay_ms: int,
        callback: Callable[[], object],
    ) -> bool:
        """排入同名单次任务；同名任务仍在队列中时返回 False。"""
        if self._stopped or name in self._names:
            return False
        delay_s = max(0.0, float(delay_ms) / 1000.0)
        self._tasks.append(_Task(name=name, due=self._clock() + delay_s, callback=callback))
        self._names.add(name)
        self._tasks.sort(key=lambda task: task.due)
        self._arm()
        return True

    def cancel(self, name: str) -> None:
        self._tasks = [task for task in self._tasks if task.name != name]
        self._names.discard(name)
        self._arm()

    def clear(self) -> None:
        """停止并丢弃所有等待任务（退出/销毁时调用）。"""
        self._timer.stop()
        self._tasks.clear()
        self._names.clear()

    def stop(self) -> None:
        """永久停用队列：窗口退出后不再触发任何启动任务。"""
        self._stopped = True
        self.clear()

    def pending_names(self) -> List[str]:
        return [task.name for task in self._tasks]

    def is_pending(self, name: str) -> bool:
        return name in self._names

    def pending_delay_ms(self, name: str) -> Optional[float]:
        for task in self._tasks:
            if task.name == name:
                return max(0.0, (task.due - self._clock()) * 1000.0)
        return None

    def run_due(self) -> int:
        """执行当前所有已到期任务，返回执行数量（测试/排空用）。"""
        ran = 0
        while self._tasks:
            task = self._tasks[0]
            if task.due > self._clock():
                break
            self._tasks.pop(0)
            self._names.discard(task.name)
            if self._stopped:
                break
            try:
                task.callback()
            except Exception:  # noqa: BLE001 - 单个启动任务失败不影响后续
                logger.exception("启动任务执行失败：%s", task.name)
            ran += 1
        self._arm()
        return ran

    # ---------- 内部 ----------
    def _arm(self) -> None:
        if self._stopped or not self._tasks:
            self._timer.stop()
            return
        delay_ms = int((self._tasks[0].due - self._clock()) * 1000.0)
        self._timer.start(max(0, delay_ms))

    def _on_timeout(self) -> None:
        self.run_due()
