"""insights.py - 把趋势采样翻译成结论：线性趋势 + 「近期峰值未回落」的泄漏嫌疑。

为什么不把判断写进 SQL 或控件里：
  1. 「涨了还是只是抖了一下」是业务判断，不是存储细节——放在纯函数里
     才能拿合成数据把阈值、边界、空数据逐条测透（见 test_ap32_trend_insights）；
  2. 界面只负责画和排版，不负责下结论，换图表样式不会改判定。

三条判定口径（全部只读观测值，不做任何推测性归因）：
  - 线性斜率：最小二乘拟合 MB/小时，时间轴是「距首个点的秒数」；
  - 「只涨不落」：过去 24 小时斜率 ≥ 25 MB/小时、累计涨幅 ≥ 150 MB、
    且当前值仍在峰值的 90% 以上（不是涨完就掉了）；
  - 「高位未回落」：窗口内峰值 ≥ 500 MB、峰值已过去 ≥ 30 分钟、
    最近半小时的中位值仍 ≥ 峰值的 85%，**并且**明显高于它在窗口前半段
    的中位水平（≥ 1.25 倍且高出 ≥ 200 MB）。
    最后这条是合成数据试出来的：只看「当前 ≥ 峰值 85%」的话，任何在
    自己基线附近正常波动的 Agent 都会被报——24 小时的最大值本就是噪声的
    上沿。要求「比前半段的常态高」之后，只有真的抬升上去又没下来的才报。
三条都要求：数据跨度 ≥ 1 小时、≥ 12 个桶、最近 15 分钟内仍有采样（否则
一个已经关掉的 Agent 会永远停在「高位未回落」）。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .format import fmt_mb


# ---- 图表时间范围 ----
@dataclass(frozen=True)
class RangeSpec:
    key: str
    label: str          # 分段按钮上的短标签
    window_label: str   # 句子里的说法
    span_sec: int
    bucket_sec: int


RANGES: Tuple[RangeSpec, ...] = (
    RangeSpec("1h", "1 小时", "近 1 小时", 3600, 60),
    RangeSpec("24h", "24 小时", "近 24 小时", 86400, 900),
    RangeSpec("7d", "7 天", "近 7 天", 7 * 86400, 7200),
)

DEFAULT_RANGE_INDEX = 1

# ---- 泄漏嫌疑阈值 ----
LEAK_WINDOW_HOURS = 24.0
LEAK_WINDOW_SEC = int(LEAK_WINDOW_HOURS * 3600)
LEAK_BUCKET_SEC = 300      # 24 小时按 5 分钟一桶判定：288 个点，够稳也够快
LEAK_MIN_PEAK_MB = 500.0
LEAK_RETAINED_RATIO = 0.85
LEAK_MIN_PEAK_AGE_H = 0.5
LEAK_MIN_SPAN_H = 1.0
LEAK_MIN_POINTS = 12
LEAK_MAX_STALE_SEC = 15 * 60
RISING_SLOPE_MB_PER_H = 25.0
RISING_TOTAL_MB = 150.0
RISING_NEAR_PEAK_RATIO = 0.90
# 「高位未回落」还要比窗口前半段的常态明显更高，否则正常波动会被误报
LEAK_ELEVATED_RATIO = 1.25
LEAK_ELEVATED_MIN_MB = 200.0
LEAK_CURRENT_WINDOW_SEC = 1800
LEAK_MIN_HALF_POINTS = 6

KIND_RISING = "rising"
KIND_STUCK = "stuck"
KIND_LABELS: Dict[str, str] = {KIND_RISING: "只涨不落", KIND_STUCK: "高位未回落"}

CHART_TOP_N = 4
MAX_SUSPECTS_SHOWN = 3


# ----------------------------------------------------------------------
# 图表数据模型
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class ChartPoint:
    ts: int
    used_mb: float                       # 系统已用（无 Agent 时整块都是「系统与其他」）
    system_other_mb: float               # 已用里不属于任何 Agent 的部分
    agent_mb: Tuple[Tuple[str, float], ...]   # 与 ChartData.agent_ids 一一对应，缺失记 0
    other_agents_mb: float               # Top N 之外的 Agent 合计


@dataclass(frozen=True)
class ChartData:
    start_ts: int
    end_ts: int
    points: Tuple[ChartPoint, ...]
    agent_ids: Tuple[str, ...]      # 展示的 Agent，自下而上（大块在底）
    agent_names: Tuple[str, ...]
    max_mb: float

    @property
    def empty(self) -> bool:
        return not self.points

    def stack_total(self, point: ChartPoint) -> float:
        return (
            point.system_other_mb
            + sum(value for _rule_id, value in point.agent_mb)
            + point.other_agents_mb
        )

    def last(self) -> Optional[ChartPoint]:
        return self.points[-1] if self.points else None


EMPTY_CHART = ChartData(0, 0, (), (), (), 0.0)


def build_chart(
    system_rows: Sequence[Tuple[int, float, float]],
    agent_rows: Sequence[Tuple[int, str, str, float]],
    spec: RangeSpec,
    now: Optional[float] = None,
    top_n: int = CHART_TOP_N,
) -> ChartData:
    """把 SQL 分桶结果拼成堆叠面积图数据。

    system_rows: (桶起点, 已用 MB, 占用率%)；agent_rows: (桶, rule_id, 名称, 工作集 MB)。
    时间轴固定为 [now - span, now]；桶内没有系统采样的位置直接不产点——
    那通常是程序没在运行（睡眠 / 关机），留白比强行连成一条直线诚实。
    """
    stamp = time.time() if now is None else float(now)
    start_ts = int(stamp) - int(spec.span_sec)
    end_ts = int(stamp)

    system_sorted = sorted(
        (int(bucket), max(0.0, float(used)), float(pct))
        for bucket, used, pct in system_rows
        if int(bucket) <= end_ts
    )
    per_bucket: Dict[int, Dict[str, float]] = {}
    names: Dict[str, str] = {}
    for bucket, rule_id, name, ws in agent_rows:
        key = int(bucket)
        if key > end_ts:
            continue
        rid = str(rule_id)
        per_bucket.setdefault(key, {})[rid] = max(0.0, float(ws))
        names[rid] = str(name) or rid

    # 展示哪些 Agent：窗口内「有数据的桶」的平均工作集前 top_n（同分按名字稳定）
    sums: Dict[str, float] = {}
    counts: Dict[str, int] = {}
    for _bucket, _used, _pct in system_sorted:
        for rid, ws in per_bucket.get(_bucket, {}).items():
            sums[rid] = sums.get(rid, 0.0) + ws
            counts[rid] = counts.get(rid, 0) + 1
    averages = {rid: sums[rid] / max(1, counts[rid]) for rid in sums}
    ranking = sorted(averages.items(), key=lambda kv: (-kv[1], kv[0]))
    shown = [rid for rid, _avg in ranking[: max(1, int(top_n))]]
    shown_set = set(shown)

    points: List[ChartPoint] = []
    max_mb = 0.0
    for bucket, used, _pct in system_sorted:
        bucket_agents = per_bucket.get(bucket, {})
        agent_total = sum(bucket_agents.values())
        system_other = max(0.0, used - agent_total)
        other_agents = sum(v for rid, v in bucket_agents.items() if rid not in shown_set)
        agent_values = tuple((rid, round(bucket_agents.get(rid, 0.0), 1)) for rid in shown)
        point = ChartPoint(
            ts=bucket,
            used_mb=round(used, 1),
            system_other_mb=round(system_other, 1),
            agent_mb=agent_values,
            other_agents_mb=round(other_agents, 1),
        )
        points.append(point)
        stack = point.system_other_mb + sum(v for _rid, v in agent_values) + point.other_agents_mb
        if stack > max_mb:
            max_mb = stack

    return ChartData(
        start_ts=start_ts,
        end_ts=end_ts,
        points=tuple(points),
        agent_ids=tuple(shown),
        agent_names=tuple(names.get(rid, rid) for rid in shown),
        max_mb=round(max_mb, 1),
    )


def nice_axis(max_mb: float, ticks: int = 4) -> Tuple[float, float]:
    """给纵轴挑一个好读的顶值与步长：如 21.4 GB → (30 GB, 10 GB)。"""
    try:
        value = float(max_mb)
    except (TypeError, ValueError):
        return 0.0, 0.0
    if value <= 0:
        return 0.0, 0.0
    raw_step = value / max(1, int(ticks))
    magnitude = 10 ** math.floor(math.log10(raw_step))
    step = magnitude
    # 1 / 2 / 2.5 / 5 / 10 五档进位；避免 3.7 GB 这种读不出刻度的顶
    for factor in (1.0, 2.0, 2.5, 5.0, 10.0):
        step = factor * magnitude
        if step >= raw_step - 1e-9:
            break
    top = math.ceil(value / step - 1e-9) * step
    return round(top, 6), round(step, 6)


# ----------------------------------------------------------------------
# 趋势与泄漏嫌疑
# ----------------------------------------------------------------------
def linear_slope(points: Sequence[Tuple[float, float]]) -> float:
    """最小二乘斜率（y 单位/ x 单位）；少于 2 个点或 x 无变化返回 0。"""
    count = len(points)
    if count < 2:
        return 0.0
    mean_x = sum(x for x, _y in points) / count
    mean_y = sum(y for _x, y in points) / count
    variance = sum((x - mean_x) ** 2 for x, _y in points)
    if variance <= 0:
        return 0.0
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in points)
    return covariance / variance


@dataclass(frozen=True)
class LeakSuspect:
    rule_id: str
    name: str
    kind: str
    peak_mb: float
    latest_mb: float
    retained_pct: float
    peak_age_hours: float
    slope_mb_per_hour: float
    text: str
    level: str = "warn"

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, "留意")

    def as_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "kind": self.kind,
            "kind_label": self.kind_label,
            "peak_mb": round(self.peak_mb, 1),
            "latest_mb": round(self.latest_mb, 1),
            "retained_pct": round(self.retained_pct, 1),
            "peak_age_hours": round(self.peak_age_hours, 2),
            "slope_mb_per_hour": round(self.slope_mb_per_hour, 1),
            "text": self.text,
        }


def _median(values: Sequence[float]) -> float:
    ordered = sorted(float(value) for value in values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _fmt_hours(hours: float) -> str:
    if hours >= 10:
        return f"{hours:.0f} 小时"
    return f"{hours:.1f} 小时"


def _fmt_signed_mb(delta: float) -> str:
    sign = "+" if delta >= 0 else "-"
    return f"{sign}{fmt_mb(abs(delta))}"


def detect_leaks(
    agent_rows: Sequence[Tuple[int, str, str, float]],
    now: Optional[float] = None,
    window_hours: float = LEAK_WINDOW_HOURS,
    min_peak_mb: float = LEAK_MIN_PEAK_MB,
) -> List[LeakSuspect]:
    """找「只涨不落」与「高位未回落」的 Agent；按严重度（rising 优先）+ 峰值降序。"""
    stamp = time.time() if now is None else float(now)
    window_start = stamp - window_hours * 3600.0

    series: Dict[str, List[Tuple[int, float]]] = {}
    names: Dict[str, str] = {}
    for bucket, rule_id, name, ws in agent_rows:
        key = int(bucket)
        if key < window_start or key > stamp + 60:
            continue
        rid = str(rule_id)
        series.setdefault(rid, []).append((key, max(0.0, float(ws))))
        names[rid] = str(name) or rid

    suspects: List[LeakSuspect] = []
    for rid, raw_points in series.items():
        points = sorted(raw_points)
        if len(points) < LEAK_MIN_POINTS:
            continue
        first_ts = points[0][0]
        last_ts = points[-1][0]
        if stamp - last_ts > LEAK_MAX_STALE_SEC:
            continue  # 最近没有采样：Agent 可能已经关了，不该报「高位未回落」
        span_h = (last_ts - first_ts) / 3600.0
        if span_h < LEAK_MIN_SPAN_H:
            continue
        first = points[0][1]
        latest = points[-1][1]
        peak = max(value for _ts, value in points)
        if peak <= 0:
            continue
        peak_ts = next(ts for ts, value in points if value == peak)
        peak_age_h = max(0.0, (stamp - peak_ts) / 3600.0)
        retained = latest / peak * 100.0
        slope = linear_slope([((ts - first_ts) / 3600.0, value) for ts, value in points])
        name = names.get(rid, rid)
        rise_total = slope * span_h

        rising = (
            slope >= RISING_SLOPE_MB_PER_H
            and rise_total >= RISING_TOTAL_MB
            and latest >= peak * RISING_NEAR_PEAK_RATIO
            and latest > first
        )
        # 「高位未回落」：除了「当前仍贴着峰值」，还要比自己的常态明显更高，
        # 否则任何在基线附近正常起伏的 Agent 都能满足「当前 ≥ 峰值 85%」
        half = points[: len(points) // 2]
        recent = [value for ts, value in points if ts >= last_ts - LEAK_CURRENT_WINDOW_SEC]
        elevated = False
        if len(half) >= LEAK_MIN_HALF_POINTS and len(recent) >= 2:
            baseline = _median([value for _ts, value in half])
            current = _median(recent)
            elevated = (
                current >= baseline * LEAK_ELEVATED_RATIO
                and current - baseline >= LEAK_ELEVATED_MIN_MB
            )
        stuck = (
            peak >= min_peak_mb
            and peak_age_h >= LEAK_MIN_PEAK_AGE_H
            and latest >= peak * LEAK_RETAINED_RATIO
            and elevated
        )
        if not rising and not stuck:
            continue
        if rising:
            text = (
                f"{name} 过去 {_fmt_hours(span_h)}从 {fmt_mb(first)} 涨到 {fmt_mb(latest)}"
                f"（约 {_fmt_signed_mb(slope)}/小时），仍在高位没有回落"
            )
            kind = KIND_RISING
        else:
            text = (
                f"{name} {fmt_mb(peak)} 的高位已持续 {_fmt_hours(peak_age_h)}没回落"
                f"（当前 {fmt_mb(latest)}，为峰值的 {retained:.0f}%）"
            )
            kind = KIND_STUCK
        suspects.append(
            LeakSuspect(
                rule_id=rid,
                name=name,
                kind=kind,
                peak_mb=round(peak, 1),
                latest_mb=round(latest, 1),
                retained_pct=round(retained, 1),
                peak_age_hours=round(peak_age_h, 2),
                slope_mb_per_hour=round(slope, 1),
                text=text,
            )
        )

    suspects.sort(
        key=lambda item: (0 if item.kind == KIND_RISING else 1, -item.peak_mb, item.rule_id)
    )
    return suspects


def chart_summary(chart: ChartData, spec: RangeSpec) -> str:
    """一行读懂当前范围：起点 → 终点、涨跌、峰值、Agent 合计变化。"""
    if chart.empty:
        return "还在积累数据：程序每分钟记一条，几分钟后这里会画出第一条曲线"
    first = chart.points[0]
    last = chart.points[-1]
    peak = max(point.used_mb for point in chart.points)
    delta = last.used_mb - first.used_mb
    agent_first = first.used_mb - first.system_other_mb
    agent_last = last.used_mb - last.system_other_mb
    agent_delta = agent_last - agent_first
    return (
        f"{spec.window_label}系统已用 {fmt_mb(first.used_mb)} → {fmt_mb(last.used_mb)}"
        f"（{_fmt_signed_mb(delta)}）· 峰值 {fmt_mb(peak)}"
        f" · Agent 合计 {fmt_mb(max(0.0, agent_first))} → {fmt_mb(max(0.0, agent_last))}"
        f"（{_fmt_signed_mb(agent_delta)}）"
    )


def format_suspects(suspects: Sequence[LeakSuspect], limit: int = MAX_SUSPECTS_SHOWN) -> List[str]:
    """把嫌疑整理成界面要显示的若干行；超出上限的合并成一句「还有 N 个」。"""
    lines = [f"【{item.kind_label}】{item.text}" for item in suspects[:limit]]
    rest = len(suspects) - limit
    if rest > 0:
        lines.append(f"还有 {rest} 个 Agent 也有类似迹象，可在控制台按峰值排序查看")
    return lines