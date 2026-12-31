"""baseline.py - 按 Agent + 本地小时时段学习内存基线，只报显著偏离（AP80 / v0.68.0）。

为什么要有这一层：
  旧告警只看「绝对内存超过 800 MB」或「固定冗余阈值」，常驻高占用但一直稳定的
  Agent 会天天弹，而原本 300 MB、突然涨到 650 MB 的异常却因为没到 800 MB 被漏掉。
  这里用本地趋势库的历史样本，按「Agent × 一天 24 个小时段」学习稳健基线：
    - 中位数（median）描述常态，避免被历史尖峰带偏；
    - MAD（中位数绝对偏差）描述波动，换算成稳健标准差 1.4826 × MAD；
    - 只用「今天之前」的样本，至少 3 个不同日期、3 条样本，避免冷启动误报，
      也避免今天正在发生的异常反过来抬高基线；
    - 只有同时满足「≥ 基线中位数的 1.5 倍」「绝对高出 ≥ 150 MB」
      「高出 ≥ 4 倍稳健标准差」才标记，三个条件缺一不可。

误报率对比（旧固定阈值 vs 新时段基线）：
  `run_backtest()` 用固定随机种子生成带注入异常的 10 天合成数据，前 6 天训练、
  后 4 天评估，输出样本级误报率 / 召回率；结果可复现，不是写死的宣传数字。
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

HOURS_PER_DAY = 24
DEFAULT_LOOKBACK_DAYS = 14
DEFAULT_MIN_DAYS = 3
DEFAULT_CACHE_TTL_SEC = 300.0

MIN_BASELINE_MEDIAN_MB = 50.0
MIN_DELTA_MB = 150.0
MIN_RATIO = 1.5
MAD_SCALE = 1.4826
MAD_K = 4.0

# 旧版固定阈值（与 v0.37 起默认单 Agent 限值 / 冗余阈值一致）
LEGACY_THRESHOLD_MB = 800.0


@dataclass(frozen=True)
class SlotBaseline:
    """某个 Agent 在某个本地小时段的稳健基线。"""

    rule_id: str
    name: str
    hour: int
    median_mb: float
    mad_mb: float
    days: int
    samples: int

    @property
    def sigma_mb(self) -> float:
        return self.mad_mb * MAD_SCALE

    @property
    def trigger_mb(self) -> float:
        """高于此值才算显著偏离：同时覆盖倍数、绝对增量与稳健波动。"""
        base = max(0.0, self.median_mb)
        if base < MIN_BASELINE_MEDIAN_MB:
            return math.inf
        robust_delta = max(MIN_DELTA_MB, MAD_K * self.sigma_mb)
        return max(base * MIN_RATIO, base + robust_delta)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "hour": self.hour,
            "median_mb": round(self.median_mb, 1),
            "mad_mb": round(self.mad_mb, 1),
            "trigger_mb": round(self.trigger_mb, 1) if math.isfinite(self.trigger_mb) else None,
            "days": self.days,
            "samples": self.samples,
        }


@dataclass(frozen=True)
class BaselineAnomaly:
    rule_id: str
    name: str
    current_mb: float
    median_mb: float
    threshold_mb: float
    delta_mb: float
    ratio: float
    hour: int
    days: int
    samples: int

    @property
    def text(self) -> str:
        return (
            f"{self.name} 当前 {self.current_mb:.0f} MB，"
            f"高于 {self.hour:02d} 点基线 {self.median_mb:.0f} MB "
            f"（{self.ratio:.1f} 倍，阈值 {self.threshold_mb:.0f} MB）"
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "current_mb": round(self.current_mb, 1),
            "median_mb": round(self.median_mb, 1),
            "threshold_mb": round(self.threshold_mb, 1),
            "delta_mb": round(self.delta_mb, 1),
            "ratio": round(self.ratio, 2),
            "hour": self.hour,
            "days": self.days,
            "samples": self.samples,
        }


@dataclass(frozen=True)
class BaselineModel:
    slots: Dict[Tuple[str, int], SlotBaseline]
    names: Dict[str, str]
    learned_at: float

    def for_rule(self, rule_id: str, hour: int) -> Optional[SlotBaseline]:
        return self.slots.get((str(rule_id), int(hour) % HOURS_PER_DAY))

    def slots_for(self, rule_id: str) -> List[SlotBaseline]:
        return sorted(
            (slot for (rid, _hour), slot in self.slots.items() if rid == str(rule_id)),
            key=lambda slot: slot.hour,
        )

    @property
    def empty(self) -> bool:
        return not self.slots


EMPTY_MODEL = BaselineModel({}, {}, 0.0)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(float(value) for value in values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _local_date(ts: float) -> Tuple[int, int, int]:
    parts = time.localtime(float(ts))
    return (parts.tm_year, parts.tm_mon, parts.tm_mday)


def _local_hour(ts: float) -> int:
    return int(time.localtime(float(ts)).tm_hour) % HOURS_PER_DAY


def build_model(
    rows: Iterable[Tuple[int, str, str, float]],
    now: Optional[float] = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_days: int = DEFAULT_MIN_DAYS,
) -> BaselineModel:
    """从历史行 (ts, rule_id, name, ws_mb) 学习时段基线。

    只使用 [now - lookback_days, now) 且「本地日期早于今天」的样本；
    同一时段至少要有 min_days 个不同日期，否则该时段视为数据不足、不告警。
    """
    stamp = time.time() if now is None else float(now)
    today = _local_date(stamp)
    cutoff = stamp - max(1, int(lookback_days)) * 86400.0
    need_days = max(1, int(min_days))

    values: Dict[Tuple[str, int], List[float]] = {}
    dates: Dict[Tuple[str, int], set[Tuple[int, int, int]]] = {}
    names: Dict[str, str] = {}

    for raw_ts, raw_rid, raw_name, raw_mb in rows:
        try:
            ts = float(raw_ts)
            mb = float(raw_mb)
        except (TypeError, ValueError):
            continue
        rid = str(raw_rid or "").strip()
        if not rid or not math.isfinite(mb) or mb < 0:
            continue
        if ts < cutoff or ts > stamp:
            continue
        date_key = _local_date(ts)
        if date_key >= today:
            continue  # 排除今天：正在发生的异常不能反过来污染基线
        key = (rid, _local_hour(ts))
        values.setdefault(key, []).append(mb)
        dates.setdefault(key, set()).add(date_key)
        if raw_name:
            names[rid] = str(raw_name)

    slots: Dict[Tuple[str, int], SlotBaseline] = {}
    for (rid, hour), samples in values.items():
        if len(samples) < need_days or len(dates[(rid, hour)]) < need_days:
            continue
        median_mb = _median(samples)
        deviations = [abs(value - median_mb) for value in samples]
        mad_mb = _median(deviations)
        slots[(rid, hour)] = SlotBaseline(
            rule_id=rid,
            name=names.get(rid, rid),
            hour=hour,
            median_mb=median_mb,
            mad_mb=mad_mb,
            days=len(dates[(rid, hour)]),
            samples=len(samples),
        )
    return BaselineModel(slots, names, stamp)


def detect(
    model: BaselineModel,
    rule_id: str,
    name: str,
    current_mb: float,
    now: Optional[float] = None,
) -> Optional[BaselineAnomaly]:
    """按当前本地小时段判断是否显著偏离；无基线 / 未达阈值返回 None。"""
    try:
        value = float(current_mb)
    except (TypeError, ValueError):
        return None
    if not model.slots or not math.isfinite(value) or value <= 0:
        return None
    stamp = time.time() if now is None else float(now)
    hour = _local_hour(stamp)
    slot = model.for_rule(rule_id, hour)
    if slot is None or not math.isfinite(slot.trigger_mb):
        return None
    if value < slot.trigger_mb:
        return None
    return BaselineAnomaly(
        rule_id=str(rule_id),
        name=name or slot.name or str(rule_id),
        current_mb=value,
        median_mb=slot.median_mb,
        threshold_mb=slot.trigger_mb,
        delta_mb=value - slot.median_mb,
        ratio=value / max(1.0, slot.median_mb),
        hour=hour,
        days=slot.days,
        samples=slot.samples,
    )


class BaselineTracker:
    """带 TTL 缓存的基线检测器；供 AlertManager 每轮扫描调用。"""

    def __init__(
        self,
        store: Any = None,
        now_fn: Any = time.time,
        ttl_sec: float = DEFAULT_CACHE_TTL_SEC,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        min_days: int = DEFAULT_MIN_DAYS,
    ) -> None:
        self.store = store
        self._now = now_fn
        self.ttl_sec = max(0.0, float(ttl_sec))
        self.lookback_days = max(1, int(lookback_days))
        self.min_days = max(1, int(min_days))
        self._model: Optional[BaselineModel] = None

    def invalidate(self) -> None:
        self._model = None

    def model(self, now: Optional[float] = None, force: bool = False) -> BaselineModel:
        stamp = float(self._now() if now is None else now)
        cached = self._model
        if not force and cached is not None and stamp - cached.learned_at < self.ttl_sec:
            return cached
        store = self.store
        if store is None:
            model = BaselineModel({}, {}, stamp)
        else:
            cutoff = stamp - self.lookback_days * 86400.0
            try:
                rows = store.agent_memory_rows(cutoff, stamp)
            except Exception:  # noqa: BLE001 - 趋势库打不开时只是不启用基线，不影响告警
                rows = []
            model = build_model(
                rows, now=stamp, lookback_days=self.lookback_days, min_days=self.min_days
            )
        self._model = model
        return model

    def check_statuses(
        self, statuses: Sequence[Any], now: Optional[float] = None
    ) -> List[BaselineAnomaly]:
        stamp = float(self._now() if now is None else now)
        model = self.model(stamp)
        if model.empty:
            return []
        found: List[BaselineAnomaly] = []
        for status in statuses:
            if not getattr(status, "running", False):
                continue
            anomaly = detect(
                model,
                str(getattr(status, "rule_id", "")),
                str(getattr(status, "name", "")),
                float(getattr(status, "total_memory_mb", 0.0) or 0.0),
                stamp,
            )
            if anomaly is not None:
                found.append(anomaly)
        found.sort(key=lambda item: (-item.delta_mb, item.rule_id))
        return found


# ---------------------------------------------------------------------------
# 误报率回放对比：旧固定阈值 vs 新时段基线
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BenchmarkSample:
    ts: int
    rule_id: str
    name: str
    ws_mb: float
    anomaly: bool


@dataclass(frozen=True)
class BacktestResult:
    total: int
    positives: int
    negatives: int
    old_fp: int
    old_tp: int
    new_fp: int
    new_tp: int
    legacy_threshold_mb: float = LEGACY_THRESHOLD_MB

    @property
    def old_fp_rate(self) -> float:
        return self.old_fp / self.negatives if self.negatives else 0.0

    @property
    def new_fp_rate(self) -> float:
        return self.new_fp / self.negatives if self.negatives else 0.0

    @property
    def old_tp_rate(self) -> float:
        return self.old_tp / self.positives if self.positives else 0.0

    @property
    def new_tp_rate(self) -> float:
        return self.new_tp / self.positives if self.positives else 0.0

    @property
    def fp_rate_drop_pct_points(self) -> float:
        return (self.old_fp_rate - self.new_fp_rate) * 100.0

    @property
    def fp_relative_reduction_pct(self) -> float:
        if self.old_fp_rate <= 0:
            return 0.0
        return (self.old_fp_rate - self.new_fp_rate) / self.old_fp_rate * 100.0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "total": self.total,
            "positives": self.positives,
            "negatives": self.negatives,
            "legacy_threshold_mb": self.legacy_threshold_mb,
            "old_fp": self.old_fp,
            "old_fp_rate": round(self.old_fp_rate, 6),
            "old_tp": self.old_tp,
            "old_tp_rate": round(self.old_tp_rate, 6),
            "new_fp": self.new_fp,
            "new_fp_rate": round(self.new_fp_rate, 6),
            "new_tp": self.new_tp,
            "new_tp_rate": round(self.new_tp_rate, 6),
            "fp_rate_drop_pct_points": round(self.fp_rate_drop_pct_points, 3),
            "fp_relative_reduction_pct": round(self.fp_relative_reduction_pct, 3),
        }


def synthetic_benchmark_samples(
    now: Optional[float] = None,
) -> List[BenchmarkSample]:
    """生成确定性的 10 天 × 4 Agent × 96 点/天基准数据。

    - 前 6 天训练，后 4 天评估；
    - 正常样本带时段形态：白天高占用（超过旧 800 MB 阈值）、夜间低占用；
    - 后 4 天在固定时段注入 12 段异常（涨幅同时满足 ≥1.5 倍且 ≥150 MB）；
    - 随机噪声用固定种子，任何时候运行结果一致。
    """
    rng = random.Random(80)
    stamp = time.time() if now is None else float(now)
    local_now = time.localtime(stamp)
    # 以本地今天 00:00 为结束锚点，往前铺 10 天，避免跨日相位漂移
    day_start = time.mktime(
        (local_now.tm_year, local_now.tm_mon, local_now.tm_mday, 0, 0, 0, 0, 0, -1)
    )
    start = day_start - 10 * 86400.0

    agents = [
        # rule_id, name, 白天基线, 夜间基线, 夜间异常?
        ("agent-a", "常驻高占用 Agent", 820.0, 260.0),
        ("agent-b", "夜间批处理 Agent", 300.0, 900.0),
        ("agent-c", "轻量工具 Agent", 280.0, 180.0),
        ("agent-d", "后台索引 Agent", 420.0, 220.0),
    ]
    # 评估期（后 4 天）注入异常：(第几天 0-3, 起始小时, 持续小时, 峰值涨幅)
    episodes = [
        (0, 10, 2, 520.0),
        (0, 21, 2, 380.0),
        (1, 8, 2, 460.0),
        (1, 14, 1, 650.0),
        (1, 22, 2, 420.0),
        (2, 9, 2, 560.0),
        (2, 16, 2, 360.0),
        (2, 23, 1, 500.0),
        (3, 11, 2, 600.0),
        (3, 15, 1, 400.0),
        (3, 19, 2, 480.0),
        (3, 23, 1, 700.0),
    ]
    episode_rules = [
        "agent-a",
        "agent-c",
        "agent-c",
        "agent-b",
        "agent-d",
        "agent-a",
        "agent-d",
        "agent-c",
        "agent-b",
        "agent-a",
        "agent-c",
        "agent-d",
    ]

    rows: List[BenchmarkSample] = []
    step_sec = 15 * 60
    for day in range(10):
        for slot in range(96):
            ts = int(start + day * 86400 + slot * step_sec)
            hour = time.localtime(ts).tm_hour
            daytime = 8 <= hour < 20
            for rid, name, day_mb, night_mb in agents:
                base = day_mb if daytime else night_mb
                noise = rng.gauss(0.0, base * 0.035)
                value = max(40.0, base + noise)
                injected = False
                if day >= 6:
                    eval_day = day - 6
                    for idx, (ep_day, start_h, hours, delta) in enumerate(episodes):
                        if ep_day != eval_day or episode_rules[idx] != rid:
                            continue
                        if start_h <= hour < start_h + hours:
                            injected = True
                            # 异常期也有波动，但涨幅保持显著
                            value = max(value, base) + delta + rng.gauss(0.0, delta * 0.08)
                            value = max(40.0, value)
                            break
                rows.append(
                    BenchmarkSample(
                        ts=ts,
                        rule_id=rid,
                        name=name,
                        ws_mb=round(value, 1),
                        anomaly=injected,
                    )
                )
    return rows


def run_backtest(samples: Optional[Sequence[BenchmarkSample]] = None) -> BacktestResult:
    """在基准样本上对比旧固定阈值与新时段基线的误报率 / 召回率。"""
    data = list(synthetic_benchmark_samples() if samples is None else samples)
    if not data:
        return BacktestResult(0, 0, 0, 0, 0, 0, 0)

    ordered = sorted(data, key=lambda item: item.ts)
    eval_start_ts = None
    train_rows: List[Tuple[int, str, str, float]] = []
    eval_rows: List[BenchmarkSample] = []

    if samples is None:
        # 固定切分：按时间排序后前 60% 训练、后 40% 评估；
        # 基准数据 10 天 → 6 天训练、4 天评估。
        split = int(len(ordered) * 0.6)
        train = ordered[:split]
        eval_rows = ordered[split:]
        eval_start_ts = float(eval_rows[0].ts)
        train_rows = [(item.ts, item.rule_id, item.name, item.ws_mb) for item in train]
    else:
        # 外部样本：用前 60% 训练，后 40% 评估，保证各时段至少有历史天数
        split = int(len(ordered) * 0.6)
        train = ordered[:split]
        eval_rows = ordered[split:]
        eval_start_ts = float(eval_rows[0].ts) if eval_rows else 0.0
        train_rows = [(item.ts, item.rule_id, item.name, item.ws_mb) for item in train]

    model = build_model(
        train_rows,
        now=eval_start_ts,
        lookback_days=30,
        min_days=DEFAULT_MIN_DAYS,
    )

    old_fp = old_tp = new_fp = new_tp = 0
    positives = negatives = 0
    for item in eval_rows:
        old_flag = item.ws_mb >= LEGACY_THRESHOLD_MB
        new_flag = detect(model, item.rule_id, item.name, item.ws_mb, now=item.ts) is not None
        if item.anomaly:
            positives += 1
            if old_flag:
                old_tp += 1
            if new_flag:
                new_tp += 1
        else:
            negatives += 1
            if old_flag:
                old_fp += 1
            if new_flag:
                new_fp += 1

    return BacktestResult(
        total=len(eval_rows),
        positives=positives,
        negatives=negatives,
        old_fp=old_fp,
        old_tp=old_tp,
        new_fp=new_fp,
        new_tp=new_tp,
    )
