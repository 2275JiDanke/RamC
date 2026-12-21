"""schedule_controller.py - 定时清理的驱动层（Qt 侧）。

分工：
  - core/schedule.py 只回答「此刻该不该清」；
  - 这里负责「每 30 秒问一次」，并在该清的时候发 due 信号；
  - 真正执行清理、写历史、弹提示的是 MainWindow —— 因为只有它知道
    当前扫描结果里哪些 Agent 可清、清理服务是否正忙。

为什么由调用方 mark_run() 而不是控制器自己记时间：
  判定通过不等于真的清成了。清理服务正忙、或当前没有可清理的 Agent 时，
  控制器不该把「今天已经清过」写成事实，否则用户会以为自动清理生效了，
  实际上一次都没跑。只有 MainWindow 成功提交任务后，才回来打这个标记。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from ..core.schedule import (
    DEFAULT_TIME,
    ScheduleDecision,
    evaluate,
    is_on_battery,
    next_run_hint,
    system_idle_seconds,
)
from ..log import get_logger

logger = get_logger("ui.schedule")

# 30 秒一查：时刻触发最多晚 30 秒，代价是每半分钟读一次配置字典
TICK_MS = 30_000


class ScheduleController(QObject):
    due = Signal(str)          # 参数为触发条件："time" / "idle"

    def __init__(
        self,
        config,
        parent: Optional[QObject] = None,
        *,
        clock: Optional[Callable[[], float]] = None,
        idle_provider: Optional[Callable[[], float]] = None,
        battery_provider: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        # 时钟、空闲与电池探测都可注入：测试里不必等真实时间，也不必真的拔电源
        self._clock = clock or time.time
        self._idle = idle_provider or system_idle_seconds
        self._battery = battery_provider or is_on_battery
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._last_reason = ""
        # 上一次判定命中的时段（"2026-12-14 09:00"）；mark_run 用它记账。
        # 由 tick 写入、mark_run 消费，因为 MainWindow 只知道「触发了」，
        # 不知道具体命中哪个时段。
        self._pending_slot = ""

    # ---------- 生命周期 ----------
    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def sync(self) -> None:
        """跟随配置开关启停。设置页改动后由 MainWindow 调用。"""
        if bool(self.config.get("cleanup.schedule_enabled", False)):
            if not self._timer.isActive():
                self._timer.start()
                logger.info("定时清理已启用（每 %d 秒检查一次）", TICK_MS // 1000)
        elif self._timer.isActive():
            self._timer.stop()
            logger.info("定时清理已关闭")

    def stop(self) -> None:
        self._timer.stop()

    # ---------- 判定 ----------
    def _snapshot(self) -> dict:
        """把配置读成 evaluate / next_run_hint 的公参。

        两个入口必须吃同一份快照，否则「预告说会触发、实际却不触发」。
        """
        cfg = self.config.section("cleanup")
        meta = self.config.section("meta")
        raw_times = cfg.get("schedule_times", [DEFAULT_TIME])
        if not isinstance(raw_times, (list, tuple)):
            raw_times = [DEFAULT_TIME]
        return {
            "enabled": bool(cfg.get("schedule_enabled", False)),
            "times": tuple(str(item) for item in raw_times) or (DEFAULT_TIME,),
            "idle_min": int(cfg.get("schedule_idle_min", 0) or 0),
            "last_ts": float(meta.get("schedule_last_ts", 0.0) or 0.0),
            "last_slot": str(meta.get("schedule_last_slot", "") or ""),
            "cooldown_min": int(cfg.get("schedule_cooldown_min", 60) or 60),
            "weekdays_only": bool(cfg.get("schedule_weekdays_only", False)),
            "skip_on_battery": bool(cfg.get("schedule_skip_on_battery", True)),
            "skip_date": str(meta.get("schedule_skip_date", "") or ""),
        }

    def hint(self) -> str:
        """给设置页的一句「下次预计什么时候」。"""
        snapshot = self._snapshot()
        return next_run_hint(
            datetime.fromtimestamp(self._clock()),
            on_battery=bool(self._battery()),
            **snapshot,
        )

    def tick(self) -> ScheduleDecision:
        """跑一次判定。返回值便于测试直接断言，不需要连信号。"""
        snapshot = self._snapshot()
        decision = evaluate(
            datetime.fromtimestamp(self._clock()),
            idle_sec=float(self._idle()),
            on_battery=bool(self._battery()),
            **snapshot,
        )
        # 同一个原因不重复写日志：否则每 30 秒一行「还没到 9:00」把日志刷满
        if decision.reason != self._last_reason:
            self._last_reason = decision.reason
            if decision.should_run:
                logger.info("定时清理触发（%s）：%s", decision.trigger, decision.reason)
            else:
                logger.debug("定时清理未触发：%s", decision.reason)
        if decision.should_run:
            self._pending_slot = decision.slot
            self.due.emit(decision.trigger)
        return decision

    # ---------- 记账 ----------
    def mark_run(self, ts: Optional[float] = None, trigger: str = "time") -> None:
        """记录「这一次已经处理过」。清理提交成功、或确认无可清理对象后调用。

        只有时刻触发才写 schedule_last_slot：
          - 时刻触发要保证「同一个时段每天只跑一次」，所以写时段标识；
            多时段下不能写成「今天」，否则 09:00 跑过就把 22:00 吃掉了；
          - 空闲触发与「跳过」只写时间戳，让冷却 60 分钟后仍能再判一次。
        """
        stamp = self._clock() if ts is None else ts
        self.config.set("meta.schedule_last_ts", stamp, autosave=False)
        if trigger == "time" and self._pending_slot:
            self.config.set("meta.schedule_last_slot", self._pending_slot, autosave=False)
            self._pending_slot = ""
        self.config.save()