"""attribution.py - 内存归因 2.0：把 Agent 时间线与事件放到同一条时间轴上。

口径（v0.68.0 / AP75）：
  - 只读本地趋势库 trend.db：工作集 / 私有提交的分钟采样 + 事件表；
  - 「归因」不是因果推断，而是「某次变化发生前后，时间线上有哪些事件」；
    所以界面文案固定标注「时间相邻」，不写「导致 / 因为」；
  - 事件只记短语义数据（进程名、模型名、场景、清理量等），不存完整命令行 / 路径；
  - 证据按相邻采样点的变化幅度排序，最多给 3 条 Top 证据。

为什么单独成模块：
  1. 合成数据可以在不启动 Qt 的情况下逐条测边界（无数据、单点、无事件、多事件）；
  2. 存储层只管 SQLite，展示层只管画图 / 排版，换图表样式不会改判定。
"""

from __future__ import annotations

import bisect
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from . import i18n
from .format import fmt_mb, fmt_time
from .insights import RANGES, RangeSpec
from .presence import SCENE_LABELS, SCENE_NONE
from .trend_store import AgentPoint, EventRecord, TrendStore

# ---- 事件类型 ----
EVENT_RULE_CHANGE = "rule_change"       # 规则命中变化：开始 / 不再命中
EVENT_PROCESS_NEW = "process_new"       # 新进程进入某个 Agent
EVENT_LLM_LOAD = "llm_load"             # 本地模型加载
EVENT_LLM_UNLOAD = "llm_unload"         # 本地模型卸载
EVENT_CLEANUP = "cleanup"               # 清理（按 Agent 记录释放量）
EVENT_SETTLE = "settle"                 # 清理后 60 秒回读
EVENT_SCENE_SWITCH = "scene_switch"     # 场景切换（全局事件）

EVENT_ALL_KINDS: Tuple[str, ...] = (
    EVENT_RULE_CHANGE,
    EVENT_PROCESS_NEW,
    EVENT_LLM_LOAD,
    EVENT_LLM_UNLOAD,
    EVENT_CLEANUP,
    EVENT_SETTLE,
    EVENT_SCENE_SWITCH,
)

EVENT_KIND_LABEL_KEYS: Dict[str, str] = {
    EVENT_RULE_CHANGE: "规则命中",
    EVENT_PROCESS_NEW: "新进程",
    EVENT_LLM_LOAD: "模型加载",
    EVENT_LLM_UNLOAD: "模型卸载",
    EVENT_CLEANUP: "清理",
    EVENT_SETTLE: "回读",
    EVENT_SCENE_SWITCH: "场景",
}

# 事件与最近采样的最大对齐距离：自动扫描每 5 秒一轮，正常会落在同一分钟；
# 放宽到 3 分钟是为了容忍用户暂停监控 / 手动扫描间隔。
EVENT_MAX_GAP_SEC = 180
MIN_EVIDENCE_MB = 10.0
MAX_EVIDENCE = 3
TREND_THRESHOLD_MB = 30.0

DIR_UP = "up"
DIR_DOWN = "down"
DIR_FLAT = "flat"
DIR_INSUFFICIENT = "insufficient"


@dataclass(frozen=True)
class Evidence:
    """某次采样变化 + 时间相邻事件组成的证据条目。"""

    ts: int
    ws_delta_mb: float
    private_delta_mb: float
    primary_delta_mb: float
    share_pct: float = 0.0
    events: Tuple[EventRecord, ...] = ()

    @property
    def direction(self) -> str:
        if self.primary_delta_mb > 0:
            return DIR_UP
        if self.primary_delta_mb < 0:
            return DIR_DOWN
        return DIR_FLAT


@dataclass(frozen=True)
class AttributionReport:
    rule_id: str
    name: str
    range_key: str
    range_label: str
    span_sec: int
    since_ts: int
    until_ts: int
    samples: Tuple[AgentPoint, ...] = ()
    events: Tuple[EventRecord, ...] = ()
    evidence: Tuple[Evidence, ...] = ()
    ws_start_mb: float = 0.0
    ws_end_mb: float = 0.0
    ws_change_mb: float = 0.0
    private_start_mb: float = 0.0
    private_end_mb: float = 0.0
    private_change_mb: float = 0.0
    peak_ws_mb: float = 0.0
    peak_private_mb: float = 0.0
    direction: str = DIR_INSUFFICIENT
    event_counts: Tuple[Tuple[str, int], ...] = ()

    @property
    def has_samples(self) -> bool:
        return bool(self.samples)

    @property
    def has_events(self) -> bool:
        return bool(self.events)

    @property
    def top_event_kind(self) -> str:
        return self.evidence[0].events[0].kind if self.evidence and self.evidence[0].events else ""


def _signed_mb(value: float) -> str:
    sign = "+" if value >= 0 else "-"
    return f"{sign}{abs(value):.0f} MB"


def event_kind_label(kind: str) -> str:
    return i18n.tr(EVENT_KIND_LABEL_KEYS.get(kind, kind))


def _scene_name(token: str) -> str:
    text = str(token or "").strip()
    if not text or text == SCENE_NONE or text == "none":
        return i18n.tr("常规场景")
    return i18n.tr(SCENE_LABELS.get(text, text))


def format_event(event: EventRecord) -> str:
    """把一条事件翻译成当前语言的一行证据描述；只使用事件里已有的观测字段。"""
    kind = event.kind
    label = (event.label or "").strip()
    detail = (event.detail or "").strip()
    if kind == EVENT_RULE_CHANGE:
        token = label.lower()
        if token == "start":
            return i18n.tr("开始命中规则")
        if token == "stop":
            return i18n.tr("不再命中规则")
        return i18n.tr("规则命中变化：{name}", name=label or i18n.tr("未知状态"))
    if kind == EVENT_PROCESS_NEW:
        name = label or i18n.tr("未知进程")
        if detail:
            return i18n.tr("新进程：{name}（{detail}）", name=name, detail=detail)
        return i18n.tr("新进程：{name}", name=name)
    if kind == EVENT_LLM_LOAD:
        model = label or i18n.tr("未知模型")
        text = i18n.tr("加载本地模型：{model}", model=model)
        return f"{text} · {detail}" if detail else text
    if kind == EVENT_LLM_UNLOAD:
        model = label or i18n.tr("未知模型")
        text = i18n.tr("卸载本地模型：{model}", model=model)
        return f"{text} · {detail}" if detail else text
    if kind == EVENT_CLEANUP:
        scope = i18n.tr(label) if label else i18n.tr("清理")
        return i18n.tr("清理：{scope} · 该 Agent 释放 {mb}", scope=scope, mb=f"{event.value:.0f} MB")
    if kind == EVENT_SETTLE:
        return i18n.tr("60 秒回读：回落 {pct}%", pct=f"{event.value:.0f}")
    if kind == EVENT_SCENE_SWITCH:
        return i18n.tr("场景切换：{scene}", scene=_scene_name(label))
    fallback = label or event_kind_label(kind)
    return f"{event_kind_label(kind)}：{fallback}" if label else fallback


def format_evidence(evidence: Evidence, span_sec: int = 86400) -> str:
    """格式化一条 Top 证据；明确写出时间相邻关系，不做因果措辞。"""
    pattern = "%m-%d %H:%M" if span_sec > 86400 else "%H:%M:%S"
    when = fmt_time(evidence.ts, pattern)
    arrow = "↑" if evidence.primary_delta_mb > 0 else "↓" if evidence.primary_delta_mb < 0 else "→"
    delta = i18n.tr(
        "工作集 {ws} / 私有提交 {priv}",
        ws=_signed_mb(evidence.ws_delta_mb),
        priv=_signed_mb(evidence.private_delta_mb),
    )
    parts = [f"{when} {arrow} {delta}"]
    if evidence.share_pct > 0:
        parts.append(i18n.tr("占正向变化 {pct}%", pct=f"{evidence.share_pct:.0f}"))
    if evidence.events:
        shown = evidence.events[:3]
        joined = "；".join(format_event(item) for item in shown)
        if len(evidence.events) > len(shown):
            joined += i18n.tr(" 等 {n} 个事件", n=len(evidence.events))
        parts.append(i18n.tr("相邻事件：{events}", events=joined))
    else:
        parts.append(i18n.tr("未记录到相邻事件"))
    return " · ".join(parts)


def summary_text(report: AttributionReport) -> str:
    if not report.samples:
        return i18n.tr("窗口内没有这个 Agent 的采样，暂时无法归因")
    if report.direction == DIR_INSUFFICIENT:
        sample = report.samples[-1]
        return i18n.tr(
            "窗口内仅有 1 个采样点：工作集 {ws}、私有提交 {priv}，暂不足以判断趋势",
            ws=fmt_mb(sample.ws_mb),
            priv=fmt_mb(sample.private_mb),
        )
    range_label = i18n.tr(report.range_label)
    if report.direction == DIR_UP:
        direction = i18n.tr("上升")
    elif report.direction == DIR_DOWN:
        direction = i18n.tr("回落")
    else:
        direction = i18n.tr("基本持平")
    return i18n.tr(
        "{range}：工作集 {ws0} → {ws1}（{wsd}），私有提交 {p0} → {p1}（{pd}），{direction}",
        range=range_label,
        ws0=fmt_mb(report.ws_start_mb),
        ws1=fmt_mb(report.ws_end_mb),
        wsd=_signed_mb(report.ws_change_mb),
        p0=fmt_mb(report.private_start_mb),
        p1=fmt_mb(report.private_end_mb),
        pd=_signed_mb(report.private_change_mb),
        direction=direction,
    )


def _assign_events(
    samples: Sequence[AgentPoint], events: Sequence[EventRecord]
) -> Dict[int, List[EventRecord]]:
    """把每条事件挂到时间最近的采样点；超过 EVENT_MAX_GAP_SEC 的只留时间线标记。"""
    out: Dict[int, List[EventRecord]] = {}
    if not samples:
        return out
    stamps = [point.ts for point in samples]
    for event in events:
        idx = bisect.bisect_left(stamps, event.ts)
        candidates: List[int] = []
        if idx < len(samples):
            candidates.append(idx)
        if idx > 0:
            candidates.append(idx - 1)
        if not candidates:
            continue
        best = min(candidates, key=lambda i: (abs(samples[i].ts - event.ts), i))
        if abs(samples[best].ts - event.ts) <= EVENT_MAX_GAP_SEC:
            out.setdefault(best, []).append(event)
    for bucket in out.values():
        bucket.sort(key=lambda item: (item.ts, item.kind))
    return out


def build_report(
    store: TrendStore,
    rule_id: str,
    name: str = "",
    range_spec: Optional[RangeSpec] = None,
    now: Optional[float] = None,
) -> AttributionReport:
    """从趋势库生成某个 Agent 在指定窗口内的归因报告（纯读，不写库）。"""
    spec = range_spec or RANGES[1]
    now_ts = int(now if now is not None else time.time())
    since = now_ts - spec.span_sec
    samples = tuple(store.agent_series(rule_id, since, now_ts, bucket_sec=0))
    events = tuple(store.events_for_agent(rule_id, since, now_ts))
    baseline = store.agent_previous(rule_id, since) if samples else None
    display_name = name or (samples[-1].name if samples else rule_id)

    counts: Dict[str, int] = {}
    for event in events:
        counts[event.kind] = counts.get(event.kind, 0) + 1
    ordered_counts = tuple(
        (kind, counts[kind]) for kind in EVENT_ALL_KINDS if counts.get(kind)
    )

    if not samples:
        return AttributionReport(
            rule_id=rule_id,
            name=display_name,
            range_key=spec.key,
            range_label=spec.label,
            span_sec=spec.span_sec,
            since_ts=since,
            until_ts=now_ts,
            events=events,
            event_counts=ordered_counts,
            direction=DIR_INSUFFICIENT,
        )

    # 逐采样点算与上一点的差；首点用窗口前基线（没有基线才按 0）。
    steps: List[Tuple[int, float, float]] = []
    for index, point in enumerate(samples):
        previous = baseline if index == 0 else samples[index - 1]
        if previous is None:
            ws_delta = 0.0
            private_delta = 0.0
        else:
            ws_delta = point.ws_mb - previous.ws_mb
            private_delta = point.private_mb - previous.private_mb
        steps.append((index, ws_delta, private_delta))

    assigned = _assign_events(samples, events)
    primaries = [
        ws_delta if abs(ws_delta) >= abs(private_delta) else private_delta
        for _index, ws_delta, private_delta in steps
    ]
    total_positive = sum(value for value in primaries if value > 0)
    evidence_items: List[Evidence] = []
    for index, ws_delta, private_delta in steps:
        near_events = tuple(assigned.get(index, ()))
        primary = primaries[index]
        magnitude = max(abs(ws_delta), abs(private_delta))
        if magnitude < MIN_EVIDENCE_MB and not near_events:
            continue
        share = (primary / total_positive * 100.0) if primary > 0 and total_positive > 0 else 0.0
        evidence_items.append(
            Evidence(
                ts=samples[index].ts,
                ws_delta_mb=ws_delta,
                private_delta_mb=private_delta,
                primary_delta_mb=primary,
                share_pct=share,
                events=near_events,
            )
        )
    evidence_items.sort(key=lambda item: (abs(item.primary_delta_mb), item.ts), reverse=True)
    top_evidence = tuple(evidence_items[:MAX_EVIDENCE])

    first_point = samples[0]
    last_point = samples[-1]
    if len(samples) == 1 and baseline is not None:
        first_point = baseline
    ws_change = last_point.ws_mb - first_point.ws_mb
    private_change = last_point.private_mb - first_point.private_mb
    if len(samples) == 1 and baseline is None:
        direction = DIR_INSUFFICIENT
        ws_change = 0.0
        private_change = 0.0
    elif max(ws_change, private_change) >= TREND_THRESHOLD_MB:
        direction = DIR_UP
    elif min(ws_change, private_change) <= -TREND_THRESHOLD_MB:
        direction = DIR_DOWN
    else:
        direction = DIR_FLAT

    return AttributionReport(
        rule_id=rule_id,
        name=display_name,
        range_key=spec.key,
        range_label=spec.label,
        span_sec=spec.span_sec,
        since_ts=since,
        until_ts=now_ts,
        samples=samples,
        events=events,
        evidence=top_evidence,
        ws_start_mb=first_point.ws_mb,
        ws_end_mb=last_point.ws_mb,
        ws_change_mb=ws_change,
        private_start_mb=first_point.private_mb,
        private_end_mb=last_point.private_mb,
        private_change_mb=private_change,
        peak_ws_mb=max(point.ws_mb for point in samples),
        peak_private_mb=max(point.private_mb for point in samples),
        direction=direction,
        event_counts=ordered_counts,
    )
