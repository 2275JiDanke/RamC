"""self_usage.py - 本程序自身占用采样与预算软降级状态（beta0.0.10）。

为什么单独一层：
  - psutil 的 ``Process.cpu_percent(interval=None)`` 依赖同一个 Process 实例保存上次
    采样基线；每次新建实例都会永远返回 0.0，设置页曾经因此一直显示 0%。
  - 自身预算不能只做展示：连续两次采样超过 CPU 或扫描耗时预算时，进入一个有期限的
    软降级窗口，让主窗口降低扫描频率并暂停趋势 / 归因这类非核心刷新；窗口到期自动
    恢复，不修改用户配置，也不影响核心守护、手动清理与告警。

本模块只做纯逻辑与采样，不依赖 Qt，不写文件。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Optional

DEFAULT_COOLDOWN_SEC = 180.0
DEFAULT_THRESHOLD = 2


@dataclass(frozen=True)
class SelfUsageSample:
    cpu_pct: float = 0.0
    memory_mb: float = 0.0
    ok: bool = False


class SelfUsageMeter:
    """复用同一个 psutil.Process 实例，保证 CPU 百分比有真实基线。"""

    def __init__(self, process_factory: Optional[Callable[[], object]] = None) -> None:
        self._process_factory = process_factory
        self._process: Optional[object] = None

    def _make_process(self) -> object:
        if self._process_factory is not None:
            return self._process_factory()
        import psutil

        return psutil.Process(os.getpid())

    def sample(self) -> SelfUsageSample:
        try:
            proc = self._process
            if proc is None:
                proc = self._make_process()
                self._process = proc
                # 第一次调用只建立基线；紧接着的第二次读取当前 CPU 百分比。
                proc.cpu_percent(interval=None)  # type: ignore[attr-defined]
            mem_mb = float(proc.memory_info().rss) / (1024.0 * 1024.0)  # type: ignore[attr-defined]
            cpu_pct = float(proc.cpu_percent(interval=None) or 0.0)  # type: ignore[attr-defined]
            return SelfUsageSample(cpu_pct=max(0.0, cpu_pct), memory_mb=max(0.0, mem_mb), ok=True)
        except Exception:  # noqa: BLE001 - 采样失败时释放实例，下一次重建
            self.reset()
            return SelfUsageSample()

    def reset(self) -> None:
        self._process = None


class SelfBudgetState:
    """连续超预算触发软降级，冷却期内保持，到期自动恢复。"""

    def __init__(
        self,
        *,
        threshold: int = DEFAULT_THRESHOLD,
        cooldown_sec: float = DEFAULT_COOLDOWN_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = max(1, int(threshold))
        self._cooldown_sec = max(1.0, float(cooldown_sec))
        self._clock = clock
        self._hits = 0
        self._degraded_until = 0.0

    def is_degraded(self, now: Optional[float] = None) -> bool:
        stamp = self._clock() if now is None else float(now)
        return stamp < self._degraded_until

    def observe(
        self,
        *,
        cpu_pct: float,
        memory_mb: float,
        scan_ms: float,
        cpu_budget: float,
        memory_budget: float,
        scan_budget: float,
        now: Optional[float] = None,
    ) -> bool:
        """记录一次自身占用；返回本次采样后是否处于软降级窗口。

        CPU 或扫描耗时超预算才触发降级；内存超出只在设置页 / 诊断里显示，不靠降级
        刷新来自欺欺人。冷却期内不累计命中，到期后需要重新连续超限才会再次触发。
        """
        _ = memory_mb, memory_budget
        stamp = self._clock() if now is None else float(now)
        if stamp < self._degraded_until:
            return True
        over = False
        if cpu_budget > 0 and cpu_pct > cpu_budget:
            over = True
        if scan_budget > 0 and scan_ms > scan_budget:
            over = True
        if over:
            self._hits += 1
        else:
            self._hits = max(0, self._hits - 1)
        if self._hits >= self._threshold:
            self._degraded_until = stamp + self._cooldown_sec
            self._hits = 0
            return True
        return False
