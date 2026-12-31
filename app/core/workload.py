"""workload.py - 负载感知信号（beta0.0.9 AP154）。

只读系统 CPU / 磁盘 IO 活跃度与少量电源、音频信号，供守护与自动清理判断
「这台电脑此刻是否正在忙」。核心约束：

- 信号缺失（psutil 不可用或采样异常）时返回 failed=True，调用方 fail-closed；
- 不做推断、不读窗口标题，只使用系统计数器与已有 Presence 快照；
- 单次采样有缓存，同一轮扫描中多处判定共享同一份结果。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Callable, Dict, Optional, Tuple

# 系统级判定阈值：编译 / 渲染 / 游戏时常见 60%+ CPU 或 50 MB/s+ 磁盘 IO
SYSTEM_CPU_BUSY_PCT = 60.0
SYSTEM_IO_BUSY_MB_S = 50.0
# 活跃进程判定：单应用 CPU 连续高于该值即视为「正在编译 / 渲染 / 调试 / 游戏」
ACTIVE_APP_CPU_PCT = 15.0
ACTIVE_APP_SUSTAIN_SEC = 20.0


@dataclass(frozen=True)
class WorkloadSample:
    """一次负载快照。CPU/IO 为 None 表示未能采样。"""

    system_cpu: Optional[float] = None
    system_io_mb_s: Optional[float] = None
    audio_active: bool = False
    power_plugged: Optional[bool] = None
    failed: bool = False
    active_app: str = ""

    @property
    def system_busy(self) -> bool:
        if self.failed:
            return True
        cpu_busy = self.system_cpu is not None and self.system_cpu >= SYSTEM_CPU_BUSY_PCT
        io_busy = self.system_io_mb_s is not None and self.system_io_mb_s >= SYSTEM_IO_BUSY_MB_S
        return bool(cpu_busy or io_busy or self.active_app)

    def busy_reason(self) -> str:
        """系统级忙碌原因；不忙或信号缺失（缺失由 failed 单独表达）返回空串。"""
        if self.failed:
            return "workload_unavailable"
        if self.active_app:
            return self.active_app
        if self.system_cpu is not None and self.system_cpu >= SYSTEM_CPU_BUSY_PCT:
            return "workload_cpu"
        if self.system_io_mb_s is not None and self.system_io_mb_s >= SYSTEM_IO_BUSY_MB_S:
            return "workload_io"
        return ""


class ActivityTracker:
    """按应用持续跟踪高 CPU 秒数，避免一次瞬时峰值被当成编译 / 渲染。"""

    def __init__(self, clock: Optional[Callable[[], float]] = None) -> None:
        self._clock = clock or time.monotonic
        self._first_busy: Dict[str, float] = {}

    def update(self, statuses, foreground_pid: int = 0) -> str:
        now = self._clock()
        busy: Dict[str, Tuple[float, bool]] = {}
        for status in statuses or []:
            try:
                cpu = float(getattr(status, "cpu_percent", 0.0) or 0.0)
            except (TypeError, ValueError):
                cpu = 0.0
            if cpu < ACTIVE_APP_CPU_PCT:
                continue
            pids = {
                int(getattr(proc, "pid", 0) or 0) for proc in getattr(status, "processes", ()) or ()
            }
            is_foreground = bool(foreground_pid and foreground_pid in pids)
            key = str(getattr(status, "rule_id", "") or getattr(status, "name", "app"))
            if key:
                old = busy.get(key)
                busy[key] = (cpu, is_foreground or (old[1] if old else False))
        # 清理已不再高 CPU 的键
        for key in list(self._first_busy):
            if key not in busy:
                self._first_busy.pop(key, None)
        for key in busy:
            self._first_busy.setdefault(key, now)
        for key, (cpu, is_foreground) in busy.items():
            started = self._first_busy.get(key, now)
            threshold = ACTIVE_APP_SUSTAIN_SEC
            # 前台进程正在高 CPU 时宽容一档：用户眼前正在交互，也属于活跃负载
            if is_foreground and cpu >= 30.0:
                threshold = 3.0
            if now - started >= threshold:
                return f"active_app:{key}"
        return ""


def detect_power_plugged() -> Optional[bool]:
    """返回是否插电；无电池（台式机）视为插电；读取失败返回 None。"""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        return None
    if battery is None:
        return True
    return bool(getattr(battery, "power_plugged", True))


class WorkloadMonitor:
    """带缓存的系统负载探测器。首次调用只建立 IO 基线，不返回瞬时假高值。"""

    def __init__(
        self,
        probe: Optional[Callable[[], WorkloadSample]] = None,
        clock: Optional[Callable[[], float]] = None,
        max_age: float = 2.5,
    ) -> None:
        self._probe = probe or self._detect
        self._clock = clock or time.monotonic
        self._max_age = max(0.0, float(max_age))
        self._cached = WorkloadSample()
        self._stamp = 0.0
        self._primed = False
        self._last_io_mb: Optional[float] = None
        self._last_io_ts: Optional[float] = None
        self.activity = ActivityTracker(clock=self._clock)

    def read(
        self,
        force: bool = False,
        statuses=None,
        foreground_pid: int = 0,
    ) -> WorkloadSample:
        now = self._clock()
        if not force and self._primed and now - self._stamp < self._max_age:
            cached = self._cached
            # 扫描间隔可以低到 2 秒（小于缓存 2.5 秒）：缓存命中时系统 CPU / IO 可以复用，
            # 但活跃应用的持续时间仍必须按本轮新状态推进，否则高 CPU 活跃应用永远不会命中。
            if statuses is not None and not cached.failed:
                reason = self.activity.update(statuses, foreground_pid=foreground_pid)
                if reason != cached.active_app:
                    cached = replace(cached, active_app=reason)
                    self._cached = cached
            return cached
        try:
            value = self._probe()
            self._cached = (
                value if isinstance(value, WorkloadSample) else WorkloadSample(failed=True)
            )
        except Exception:  # noqa: BLE001 - 任何异常都按信号缺失处理
            self._cached = WorkloadSample(failed=True)
        self._stamp = now
        self._primed = True
        if statuses is not None and not self._cached.failed:
            reason = self.activity.update(statuses, foreground_pid=foreground_pid)
            self._cached = replace(self._cached, active_app=reason)
        return self._cached

    def invalidate(self) -> None:
        self._primed = False

    def _detect(self) -> WorkloadSample:
        try:
            import psutil
        except Exception:  # noqa: BLE001
            return WorkloadSample(failed=True)
        try:
            cpu = psutil.cpu_percent(interval=None)
        except Exception:  # noqa: BLE001
            return WorkloadSample(failed=True)
        io_rate: Optional[float] = None
        try:
            counters = psutil.disk_io_counters(perdisk=False)
            now = time.monotonic()
            if counters is not None:
                total_mb = (float(counters.read_bytes) + float(counters.write_bytes)) / (
                    1024.0 * 1024.0
                )
                if self._last_io_mb is not None and self._last_io_ts is not None:
                    elapsed = max(0.001, now - self._last_io_ts)
                    io_rate = max(0.0, (total_mb - self._last_io_mb) / elapsed)
                self._last_io_mb = total_mb
                self._last_io_ts = now
        except Exception:  # noqa: BLE001 - IO 是可选信号，缺失不算整体失败
            io_rate = None
        plugged = detect_power_plugged()
        audio = False
        try:
            from .presence import _capability_in_use

            audio = bool(_capability_in_use("microphone") or _capability_in_use("webcam"))
        except Exception:  # noqa: BLE001
            audio = False
        return WorkloadSample(
            system_cpu=float(cpu),
            system_io_mb_s=io_rate,
            audio_active=audio,
            power_plugged=plugged,
            failed=False,
        )
