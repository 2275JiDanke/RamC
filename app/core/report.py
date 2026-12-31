"""report.py - 周报 / 月报：把本地记录汇总成一页可导出的「这周到底帮我省了多少」。

数据来源（全部本地文件，不联网）：
  - history.jsonl + settles.json（Config.history() 已把回读挂到记录上）；
  - trend.db（v0.51.0）：系统已用内存 + 每个 Agent 的分钟采样；
  - cleanup.skip_rule_ids：一键优化跳过名单，用来算建议采纳；
  - meta.schedule_log（v0.52.0 新增）：定时清理每次执行的成败账本。

口径与 outcome.py / advice.py 保持一致：
  - 报告值取记录里的 freed；实测取同一条记录上的 settle.dropped_mb，
    没有回读的记录只计入「待回读」，不进有效回落率；
  - 有效回落率 = 实测回落合计 / 报告释放合计（只算带回读且报告值 > 0 的记录），
    钳在 0–100%；
  - Top Agent 的实测回落按该次清理的回读比例分摊到参与 Agent（与 advice.build_advice 同口径）；
  - 「内存·时长」为保守估算：清理后从下一分钟起，参与 Agent 的工作集之和仍低于清理前
    90% 的连续分钟数 × 实测回落；缺采样（关机 / 关趋势）即停止计时，单次最多算 6 小时。
"""

from __future__ import annotations

import html
import math
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import i18n
from .advice import LEVEL_HOT, Advice, build_advice
from .diagnostic import redact as _redact_diagnostic
from .format import fmt_mb, fmt_time
from .history_store import classify_scope
from .outcome import (
    GOOD_PCT,
    PARTIAL_PCT,
    VERDICT_EMPTY,
    VERDICT_GOOD,
    VERDICT_PARTIAL,
    VERDICT_PENDING,
    VERDICT_REBOUND,
)
from .trend_store import TrendStore

REPORT_WEEK = "week"
REPORT_MONTH = "month"
REPORT_KINDS: Tuple[Tuple[str, str], ...] = (
    (REPORT_WEEK, "本周周报"),
    (REPORT_MONTH, "本月月报"),
)
REPORT_TITLES: Dict[str, str] = dict(REPORT_KINDS)
PERIOD_OPTIONS: Tuple[str, ...] = ("本周", "本月")
PERIOD_INDEX: Dict[str, int] = {REPORT_WEEK: 0, REPORT_MONTH: 1}

# 定时清理账本：只留最近 200 条（每天 1–6 个时段，够 1–2 个月）
SCHEDULE_LOG_KEY = "meta.schedule_log"
SCHEDULE_LOG_MAX = 200
# L-1：报告统计预算，避免损坏历史记录 / 超大配置拖慢汇总。
MAX_REPORT_RECORDS = 2000
MAX_REPORT_AGENTS_PER_RECORD = 128
MAX_REPORT_STRING_CHARS = 256
MAX_REPORT_SKIP_IDS = 512

# 「内存·时长」估算上限：单次清理最多计 6 小时（360 分钟）
SAVED_MAX_MINUTES = 360
SAVED_LOW_RATIO = 0.9

_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_SCOPE_ORDER = ("optimize", "schedule", "alert", "manual", "other")
_SCOPE_NAMES = {
    "optimize": "一键优化",
    "schedule": "定时清理",
    "alert": "提醒清理",
    "manual": "选中清理",
    "other": "其他来源",
}
VERDICT_LABELS = {
    VERDICT_GOOD: "有效",
    VERDICT_PARTIAL: "部分有效",
    VERDICT_REBOUND: "回弹偏高",
    VERDICT_PENDING: "等待回读",
    VERDICT_EMPTY: "暂无记录",
}

REPORT_ACCENT = "#0e7490"


def report_title(kind: str) -> str:
    return REPORT_TITLES.get(kind, REPORT_TITLES[REPORT_WEEK])


def _num(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _nonneg(value: Any) -> float:
    return max(0.0, _num(value))


def _short_text(value: Any, limit: int = MAX_REPORT_STRING_CHARS) -> str:
    return str(value or "").strip()[:limit]


# ----------------------------------------------------------------------
# 周期
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Period:
    kind: str
    start: float  # 含
    end: float  # 含（= 生成时刻）
    start_date: str  # 2026-12-14
    end_date: str  # 2026-12-18
    label: str  # 2026-12-14（周一）– 2026-12-18（周五）
    days: Tuple[str, ...]  # 周期内每一天的 YYYY-MM-DD（含今天）

    def localized_label(self) -> str:
        """按当前语言重新生成周期标签，避免构建后再切语言时残留旧语言星期名。"""
        try:
            first = datetime.strptime(self.start_date, "%Y-%m-%d").date()
            last = datetime.strptime(self.end_date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return self.label
        return i18n.tr(
            "{start}（{weekday_start}）– {end}（{weekday_end}）",
            start=self.start_date,
            weekday_start=i18n.tr(_WEEKDAYS[first.weekday()]),
            end=self.end_date,
            weekday_end=i18n.tr(_WEEKDAYS[last.weekday()]),
        )


def period_for(kind: str, now: Optional[float] = None) -> Period:
    """本周 = 周一 00:00 至此刻；本月 = 1 号 00:00 至此刻（本地时区）。"""
    stamp = time.time() if now is None else float(now)
    moment = datetime.fromtimestamp(stamp)
    today = moment.date()
    if kind == REPORT_MONTH:
        first = today.replace(day=1)
        kind = REPORT_MONTH
    else:
        kind = REPORT_WEEK
        first = today - timedelta(days=today.weekday())
    start = datetime.combine(first, dtime.min).timestamp()
    days = tuple(
        (first + timedelta(days=offset)).isoformat() for offset in range((today - first).days + 1)
    )
    label = i18n.tr(
        "{start}（{weekday_start}）– {end}（{weekday_end}）",
        start=first.strftime("%Y-%m-%d"),
        weekday_start=i18n.tr(_WEEKDAYS[first.weekday()]),
        end=today.strftime("%Y-%m-%d"),
        weekday_end=i18n.tr(_WEEKDAYS[today.weekday()]),
    )
    return Period(
        kind=kind,
        start=start,
        end=stamp,
        start_date=first.isoformat(),
        end_date=today.isoformat(),
        label=label,
        days=days,
    )


# ----------------------------------------------------------------------
# 汇总数据结构
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class DailyRow:
    date: str
    short: str
    weekday: str
    cleanups: int
    freed_mb: float
    dropped_mb: float

    @property
    def label(self) -> str:
        return f"{self.short} {i18n.tr(self.weekday)}"


@dataclass(frozen=True)
class TopAgent:
    rule_id: str
    name: str
    cleanups: int
    cleaned_mb: float
    dropped_mb: float
    drop_pct: Optional[float]  # None = 本期没有该 Agent 的带回读记录

    @property
    def drop_text(self) -> str:
        return "—" if self.drop_pct is None else f"{self.drop_pct:.0f}%"


@dataclass(frozen=True)
class AdviceRow:
    rule_id: str
    name: str
    level: str
    drop_pct: float
    cleaned_mb: float
    effective_mb: float
    adopted: bool


@dataclass(frozen=True)
class ScheduleSummary:
    total: int = 0
    ok: int = 0
    fail: int = 0

    @property
    def success_pct(self) -> Optional[float]:
        if self.total <= 0:
            return None
        return round(self.ok / self.total * 100.0, 1)

    @property
    def text(self) -> str:
        if self.total <= 0:
            return i18n.tr("本期没有定时清理执行记录（开启定时清理后才会记账）")
        return i18n.tr(
            "执行 {total} 次：成功 {ok} · 失败 {fail} · 成功率 {pct}%",
            total=self.total,
            ok=self.ok,
            fail=self.fail,
            pct=f"{self.success_pct:.0f}",
        )


@dataclass(frozen=True)
class MemorySummary:
    samples: int
    start_used_mb: float
    end_used_mb: float
    peak_used_mb: float
    avg_used_mb: float

    @property
    def delta_mb(self) -> float:
        return round(self.end_used_mb - self.start_used_mb, 1)

    @property
    def text(self) -> str:
        return i18n.tr(
            "{start} → {end}（{delta} MB）· 峰值 {peak} · 均值 {avg}",
            start=fmt_mb(self.start_used_mb),
            end=fmt_mb(self.end_used_mb),
            delta=f"{self.delta_mb:+.0f}",
            peak=fmt_mb(self.peak_used_mb),
            avg=fmt_mb(self.avg_used_mb),
        )


@dataclass(frozen=True)
class Report:
    kind: str
    title: str
    period: Period
    generated_ts: float
    cleanups: int
    by_scope: Dict[str, int]
    freed_mb: float
    dropped_mb: float
    settled: int
    unsettled: int
    effective_pct: Optional[float]
    refaults: int
    io_mb: float
    verdict: str
    daily: List[DailyRow]
    top_agents: List[TopAgent]
    advice: List[AdviceRow]
    skip_total: int
    saved_mb_min: Optional[float]
    schedule: ScheduleSummary
    memory: Optional[MemorySummary]

    @property
    def empty(self) -> bool:
        return self.cleanups <= 0

    @property
    def verdict_label(self) -> str:
        return i18n.tr(VERDICT_LABELS.get(self.verdict, ""))

    @property
    def advice_total(self) -> int:
        return len(self.advice)

    @property
    def advice_adopted(self) -> int:
        return sum(1 for row in self.advice if row.adopted)

    @property
    def advice_adoption_pct(self) -> Optional[float]:
        """建议采纳率：已加入跳过名单的条数 / 本期建议总数；无建议返回 None。"""
        if self.advice_total <= 0:
            return None
        return round(self.advice_adopted / self.advice_total * 100.0, 1)

    @property
    def scope_text(self) -> str:
        parts = [
            f"{i18n.tr(_SCOPE_NAMES[key])} {self.by_scope[key]}"
            for key in _SCOPE_ORDER
            if self.by_scope.get(key)
        ]
        return " · ".join(parts) if parts else i18n.tr("无")

    @property
    def saved_text(self) -> str:
        if self.saved_mb_min is None:
            return i18n.tr("—（本期没有带回读的清理或趋势数据）")
        if self.saved_mb_min <= 0:
            return i18n.tr("≈ 0 MB·min（清理后很快回升或缺少后续采样）")
        return i18n.tr(
            "约 {hours} MB·h（{minutes} MB·min）",
            hours=f"{self.saved_mb_min / 60.0:.1f}",
            minutes=f"{self.saved_mb_min:.0f}",
        )


# ----------------------------------------------------------------------
# 定时账本写入
# ----------------------------------------------------------------------
def append_schedule_event(
    config: Any,
    *,
    ts: Optional[float] = None,
    trigger: str = "time",
    slot: str = "",
    ok: bool = True,
    freed_mb: float = 0.0,
    cleaned: int = 0,
    save: bool = True,
) -> bool:
    """往 meta.schedule_log 追加一条定时清理执行结果，只留最近 200 条。

    只记「真的执行了」的清理（UI 定时器与 `--scheduled-clean` 两条路径都写），
    推迟 / 跳过不记——不然场景避让期间每 30 秒一条，账本很快被「推迟」淹没。
    """
    stamp = _num(time.time() if ts is None else ts, 0.0)
    if stamp <= 0:
        stamp = time.time()
    try:
        entries = config.get(SCHEDULE_LOG_KEY, [])
    except Exception:  # noqa: BLE001 - 配置读到一半也不该拖垮清理流程
        entries = []
    # 先只取末尾上限条再过滤，避免配置里塞入超长旧数组时全量拷贝。
    recent = entries[-SCHEDULE_LOG_MAX:] if isinstance(entries, list) else []
    rows = [row for row in recent if isinstance(row, dict)]
    try:
        cleaned_count = max(0, min(1_000_000, int(cleaned)))
    except (TypeError, ValueError, OverflowError):
        cleaned_count = 0
    rows.append(
        {
            "ts": round(stamp, 1),
            "trigger": _short_text(trigger, 64),
            "slot": _short_text(slot, 128),
            "ok": bool(ok),
            "freed_mb": round(_nonneg(freed_mb), 1),
            "cleaned": cleaned_count,
        }
    )
    rows = rows[-SCHEDULE_LOG_MAX:]
    changed = bool(config.set(SCHEDULE_LOG_KEY, rows, autosave=False))
    if save:
        config.save()
    return changed


# ----------------------------------------------------------------------
# 派生统计
# ----------------------------------------------------------------------
def _settle_pair(record: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """(报告释放, 实测回落)；没有回读或报告值 ≤ 0 返回 None。"""
    settle = record.get("settle")
    if not isinstance(settle, dict) or not settle:
        return None
    freed = _nonneg(settle.get("freed_mb"))
    if freed <= 0:
        freed = _nonneg(record.get("freed"))
    if freed <= 0:
        return None
    return freed, _nonneg(settle.get("dropped_mb"))


def _memory_summary(store: Optional[TrendStore], period: Period) -> Optional[MemorySummary]:
    if store is None:
        return None
    try:
        points = store.system_series(period.start, period.end)
    except Exception:  # noqa: BLE001 - 趋势库异常不该拖垮报告
        return None
    if not points:
        return None
    used = [point.used_mb for point in points]
    return MemorySummary(
        samples=len(points),
        start_used_mb=round(used[0], 1),
        end_used_mb=round(used[-1], 1),
        peak_used_mb=round(max(used), 1),
        avg_used_mb=round(sum(used) / len(used), 1),
    )


def _saved_mb_min(
    store: Optional[TrendStore],
    records: Sequence[Dict[str, Any]],
    period_end: float,
) -> Optional[float]:
    """按趋势库分钟采样保守估算「节省内存·时长」（MB·min）。

    对每条带回读、实测回落 > 0 的清理：从清理后的下一分钟桶开始，
    逐分钟看参与 Agent 的工作集之和是否仍低于清理前（before_mb 合计）的 90%；
    连续满足的分钟数 × 实测回落 即这一条的收益。缺桶（关机 / 关趋势 / 采样断档）
    或回升到 90% 以上就停；单次最多计 SAVED_MAX_MINUTES 分钟。
    """
    if store is None:
        return None
    targets: List[Tuple[float, List[str], float, float]] = []
    for record in records:
        pair = _settle_pair(record)
        if pair is None:
            continue
        _freed, dropped = pair
        if dropped <= 0:
            continue
        settle = record.get("settle")
        rows = settle.get("agents") if isinstance(settle, dict) else None
        if not isinstance(rows, list):
            continue
        ids: List[str] = []
        base = 0.0
        for row in rows[:MAX_REPORT_AGENTS_PER_RECORD]:
            if not isinstance(row, dict):
                continue
            if _nonneg(row.get("dropped_mb")) < 0.5:
                continue
            before = _nonneg(row.get("before_mb"))
            if before <= 0:
                continue
            rule_id = _short_text(row.get("id"))
            if not rule_id:
                continue
            ids.append(rule_id)
            base += before
        if not ids or base <= 0:
            continue
        ts = _num(record.get("ts"), 0.0)
        if ts <= 0:
            continue
        targets.append((ts, ids, base, dropped))
    if not targets:
        return None
    earliest = min(ts for ts, _ids, _base, _dropped in targets)
    try:
        rows = store.agent_buckets(earliest, 60, period_end)
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return None
    by_bucket: Dict[int, Dict[str, float]] = {}
    for bucket, rule_id, _name, ws in rows:
        by_bucket.setdefault(int(bucket), {})[rule_id] = float(ws)
    total_saved = 0.0
    for ts, ids, base, dropped in targets:
        start_bucket = int(ts // 60) * 60 + 60
        stop_bucket = int(min(period_end, ts + SAVED_MAX_MINUTES * 60))
        minutes = 0
        bucket = start_bucket
        threshold = base * SAVED_LOW_RATIO
        while bucket <= stop_bucket:
            sample = by_bucket.get(bucket)
            if sample is None:
                break
            current = sum(sample.get(rule_id, 0.0) for rule_id in ids)
            if current <= threshold:
                minutes += 1
                bucket += 60
            else:
                break
        if minutes > 0:
            total_saved += dropped * minutes
    return round(total_saved, 1)


def _build_daily(period: Period, records: Sequence[Dict[str, Any]]) -> List[DailyRow]:
    buckets: Dict[str, Dict[str, float]] = {
        day: {"cleanups": 0, "freed_mb": 0.0, "dropped_mb": 0.0} for day in period.days
    }
    for record in records:
        ts = _num(record.get("ts"), 0.0)
        if ts <= 0:
            continue
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        bucket = buckets.get(day)
        if bucket is None:
            continue
        bucket["cleanups"] += 1
        bucket["freed_mb"] += _nonneg(record.get("freed"))
        pair = _settle_pair(record)
        if pair is not None:
            bucket["dropped_mb"] += pair[1]
    rows: List[DailyRow] = []
    for day in period.days:
        bucket = buckets[day]
        try:
            weekday = _WEEKDAYS[datetime.strptime(day, "%Y-%m-%d").weekday()]
        except ValueError:
            weekday = ""
        rows.append(
            DailyRow(
                date=day,
                short=day[5:],
                weekday=weekday,
                cleanups=int(bucket["cleanups"]),
                freed_mb=round(float(bucket["freed_mb"]), 1),
                dropped_mb=round(float(bucket["dropped_mb"]), 1),
            )
        )
    return rows


def _build_top_agents(records: Sequence[Dict[str, Any]], top_n: int) -> List[TopAgent]:
    totals: Dict[str, Dict[str, Any]] = {}
    for record in records:
        pair = _settle_pair(record)
        agent_rows = record.get("agents")
        if not isinstance(agent_rows, list):
            continue
        for row in agent_rows[:MAX_REPORT_AGENTS_PER_RECORD]:
            if not isinstance(row, dict):
                continue
            mb = _nonneg(row.get("mb"))
            key = _short_text(row.get("id") or row.get("name"))
            if not key or mb <= 0:
                continue
            entry = totals.setdefault(
                key,
                {
                    "name": _short_text(row.get("name") or key),
                    "cleanups": 0,
                    "cleaned": 0.0,
                    "settled_cleaned": 0.0,
                    "dropped": 0.0,
                },
            )
            entry["cleanups"] += 1
            entry["cleaned"] += mb
            if pair is not None:
                freed, dropped = pair
                ratio = min(1.0, max(0.0, dropped / freed))
                entry["settled_cleaned"] += mb
                entry["dropped"] += mb * ratio
    out: List[TopAgent] = []
    for key, entry in totals.items():
        settled_cleaned = float(entry["settled_cleaned"])
        pct: Optional[float] = None
        if settled_cleaned > 0:
            pct = round(min(100.0, float(entry["dropped"]) / settled_cleaned * 100.0), 1)
        out.append(
            TopAgent(
                rule_id=key,
                name=str(entry["name"]),
                cleanups=int(entry["cleanups"]),
                cleaned_mb=round(float(entry["cleaned"]), 1),
                dropped_mb=round(float(entry["dropped"]), 1),
                drop_pct=pct,
            )
        )
    out.sort(key=lambda row: (-row.cleaned_mb, row.name))
    return out[: max(1, int(top_n))]


def _schedule_summary(schedule_log: Sequence[Dict[str, Any]], period: Period) -> ScheduleSummary:
    ok = 0
    fail = 0
    for entry in schedule_log[-SCHEDULE_LOG_MAX:]:
        if not isinstance(entry, dict):
            continue
        ts = _num(entry.get("ts"), 0.0)
        if not (period.start <= ts <= period.end):
            continue
        if bool(entry.get("ok", False)):
            ok += 1
        else:
            fail += 1
    return ScheduleSummary(total=ok + fail, ok=ok, fail=fail)


def build_report(
    records: Sequence[Dict[str, Any]],
    *,
    skip_ids: Sequence[str] = (),
    schedule_log: Sequence[Dict[str, Any]] = (),
    trend_store: Optional[TrendStore] = None,
    kind: str = REPORT_WEEK,
    now: Optional[float] = None,
    top_n: int = 5,
) -> Report:
    """汇总指定周期（本周 / 本月）的周报 / 月报。纯计算，不碰磁盘与 Qt。"""
    period = period_for(kind, now)
    items: List[Dict[str, Any]] = []
    for index, record in enumerate(records):
        if index >= MAX_REPORT_RECORDS:
            break
        if not isinstance(record, dict):
            continue
        ts = _num(record.get("ts"), 0.0)
        if ts <= 0 or not (period.start <= ts <= period.end):
            continue
        items.append(record)

    by_scope: Dict[str, int] = {}
    freed_total = 0.0
    freed_settled = 0.0
    dropped_settled = 0.0
    settled = 0
    unsettled = 0
    refaults = 0
    io_mb = 0.0
    for record in items:
        scope = classify_scope(_short_text(record.get("scope")))
        by_scope[scope] = by_scope.get(scope, 0) + 1
        freed_total += _nonneg(record.get("freed"))
        refaults += int(max(0.0, _num(record.get("refaults"), 0.0)))
        io_mb += _nonneg(record.get("io_read")) + _nonneg(record.get("io_write"))
        pair = _settle_pair(record)
        if pair is None:
            unsettled += 1
            continue
        settled += 1
        freed, dropped = pair
        freed_settled += freed
        dropped_settled += dropped

    effective_pct: Optional[float] = None
    if settled > 0 and freed_settled > 0:
        effective_pct = round(min(100.0, dropped_settled / freed_settled * 100.0), 1)

    if not items:
        verdict = VERDICT_EMPTY
    elif effective_pct is None:
        verdict = VERDICT_PENDING
    elif effective_pct >= GOOD_PCT:
        verdict = VERDICT_GOOD
    elif effective_pct >= PARTIAL_PCT:
        verdict = VERDICT_PARTIAL
    else:
        verdict = VERDICT_REBOUND

    skip_set = {
        _short_text(item) for item in list(skip_ids)[:MAX_REPORT_SKIP_IDS] if _short_text(item)
    }
    advice_rows: List[AdviceRow] = []
    for item in build_advice(items):
        advice_rows.append(_advice_row(item, skip_set))

    return Report(
        kind=period.kind,
        title=report_title(period.kind),
        period=period,
        generated_ts=period.end,
        cleanups=len(items),
        by_scope=by_scope,
        freed_mb=round(freed_total, 1),
        dropped_mb=round(dropped_settled, 1),
        settled=settled,
        unsettled=unsettled,
        effective_pct=effective_pct,
        refaults=refaults,
        io_mb=round(io_mb, 1),
        verdict=verdict,
        daily=_build_daily(period, items),
        top_agents=_build_top_agents(items, top_n),
        advice=advice_rows,
        skip_total=len(skip_set),
        saved_mb_min=_saved_mb_min(trend_store, items, period.end),
        schedule=_schedule_summary(schedule_log, period),
        memory=_memory_summary(trend_store, period),
    )


def _advice_row(item: Advice, skip_set: Set[str]) -> AdviceRow:
    return AdviceRow(
        rule_id=item.rule_id,
        name=item.name,
        level=item.level,
        drop_pct=item.drop_pct,
        cleaned_mb=item.cleaned_mb,
        effective_mb=item.effective_mb,
        adopted=item.rule_id in skip_set,
    )


# ----------------------------------------------------------------------
# 文案
# ----------------------------------------------------------------------
def conclusion_text(report: Report) -> str:
    """一句话结论：先给数字，再下判断，空 / 待回读如实说。"""
    if report.empty:
        return i18n.tr("本期还没有清理记录：执行一次清理后，这里会统计释放、回读与 Top Agent。")
    if report.effective_pct is None:
        return i18n.tr(
            "本期清理 {n} 次，报告释放 {freed}；还没有 60 秒回读结果，暂不下「有没有效」的结论。",
            n=report.cleanups,
            freed=fmt_mb(report.freed_mb),
        )
    if report.verdict == VERDICT_GOOD:
        key = "本期清理 {n} 次，报告释放 {freed}，60 秒实测回落 {dropped}（有效回落率 {pct}%）。大多数清理是有效的。"
    elif report.verdict == VERDICT_PARTIAL:
        key = "本期清理 {n} 次，报告释放 {freed}，60 秒实测回落 {dropped}（有效回落率 {pct}%）。部分有效，回弹明显，可参考下方跳过名单建议。"
    else:
        key = "本期清理 {n} 次，报告释放 {freed}，60 秒实测回落 {dropped}（有效回落率 {pct}%）。回弹偏高：部分 Agent 清了也容易被读回，建议参考下方跳过名单建议。"
    return i18n.tr(
        key,
        n=report.cleanups,
        freed=fmt_mb(report.freed_mb),
        dropped=fmt_mb(report.dropped_mb),
        pct=f"{report.effective_pct:.0f}",
    )


def value_explanation(report: Report) -> str:
    """AP157：用回弹率 / 代价 / 有效率解释本期清理价值。"""
    if report.empty:
        return ""
    if report.effective_pct is None:
        return i18n.tr(
            "价值解释：本期有 {n} 次清理，代价 {cost}；尚无 60 秒回读，暂不知道有效回落率与回弹率。",
            n=report.cleanups,
            cost=_cost_text(report),
        )
    rebound_pct = max(0.0, min(100.0, 100.0 - report.effective_pct))
    return i18n.tr(
        "价值解释：有效回落率 {eff}%，回弹率约 {rebound}%，代价 {cost}。"
        "有效率越高、回弹与缺页代价越低，本周清理越值。",
        eff=f"{report.effective_pct:.0f}",
        rebound=f"{rebound_pct:.0f}",
        cost=_cost_text(report),
    )


def advice_line(row: AdviceRow) -> str:
    shape = "清了也容易白清" if row.level == LEVEL_HOT else "回弹明显"
    if row.adopted:
        key = (
            f"「{{name}}」{shape}：{{cleaned}} MB 报告释放，60 秒实测只回落 {{pct}}%"
            "（约 {effective} MB） —— 已加入一键优化跳过名单"
        )
    else:
        key = (
            f"「{{name}}」{shape}：{{cleaned}} MB 报告释放，60 秒实测只回落 {{pct}}%"
            "（约 {effective} MB） —— 建议加入一键优化跳过名单（控制台右键或设置页可加）"
        )
    return i18n.tr(
        key,
        name=row.name,
        cleaned=f"{row.cleaned_mb:.0f}",
        pct=f"{row.drop_pct:.0f}",
        effective=f"{row.effective_mb:.0f}",
    )


_EXPORT_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\[^\s|`\"']+")
_EXPORT_UNC_PATH_RE = re.compile(r"\\\\[^\s|`\"']+")
_EXPORT_POSIX_PATH_RE = re.compile(r"(?<![\w<])/(?:[\w.-]+/)+[\w.-]*")
_EXPORT_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EXPORT_URL_USER_RE = re.compile(r"(https?://)[^/\s@]+@")


def redact_export_text(text: Any) -> str:
    """导出脱敏：去掉路径、邮箱、URL 凭据与诊断已知的本机用户名 / 主机名。

    只处理明确像路径或凭据的片段，不影响普通 Agent 名称与 HTML 尖括号文本。
    """
    value = _redact_diagnostic(str(text or ""))
    value = _EXPORT_URL_USER_RE.sub(r"\1<CREDENTIALS>@", value)
    value = _EXPORT_EMAIL_RE.sub("<EMAIL>", value)
    value = _EXPORT_WIN_PATH_RE.sub("<PATH>", value)
    value = _EXPORT_UNC_PATH_RE.sub("<PATH>", value)
    value = _EXPORT_POSIX_PATH_RE.sub("<PATH>", value)
    return value


def redact_report(report: Report) -> Report:
    """导出前脱敏：Agent / 规则名里若混入路径、邮箱、用户名等，统一替换为占位符。"""
    return replace(
        report,
        top_agents=[replace(row, name=redact_export_text(row.name)) for row in report.top_agents],
        advice=[replace(row, name=redact_export_text(row.name)) for row in report.advice],
    )


def evidence_lines(report: Report) -> List[str]:
    """「证据」分节的固定条目：每条结论都能对应到可复算的数字。"""
    eff = "—" if report.effective_pct is None else f"{report.effective_pct:.1f}%"
    lines = [
        i18n.tr(
            "清理次数：{n}（{scope}）",
            n=report.cleanups,
            scope=report.scope_text,
        ),
        i18n.tr(
            "报告释放 {freed}；60 秒实测回落 {dropped}（{settled} 次带回读，{unsettled} 次待回读）",
            freed=fmt_mb(report.freed_mb),
            dropped=fmt_mb(report.dropped_mb),
            settled=report.settled,
            unsettled=report.unsettled,
        ),
        i18n.tr("有效回落率：{pct}（{verdict}）", pct=eff, verdict=report.verdict_label),
        i18n.tr("代价：{cost}", cost=_cost_text(report)),
        i18n.tr("内存·时长（估算）：{saved}", saved=report.saved_text),
    ]
    if report.memory is not None:
        lines.append(i18n.tr("系统已用内存：{used}", used=report.memory.text))
    else:
        lines.append(i18n.tr("系统已用内存：{used}", used=i18n.tr("—（本期没有趋势采样）")))
    return lines


def suggestion_lines(report: Report) -> List[str]:
    """「建议」分节的固定条目：跳过名单、回弹建议与定时清理现状。"""
    lines = [i18n.tr("当前一键优化跳过名单：{n} 个 Agent。", n=report.skip_total)]
    if report.advice:
        adoption_pct = report.advice_adoption_pct
        lines.append(
            i18n.tr(
                "本期回弹偏高（60 秒有效回落率 < 70%）的 Agent 有 {total} 个，其中 {adopted} 个已加入跳过名单（采纳率 {pct}%）。",
                total=report.advice_total,
                adopted=report.advice_adopted,
                pct=f"{adoption_pct if adoption_pct is not None else 0.0:.0f}",
            )
        )
        lines.extend(advice_line(item) for item in report.advice)
    else:
        lines.append(i18n.tr("本期没有回弹偏高的 Agent。"))
    return lines


def _avatar_svg() -> str:
    """导出页眉的内联 SVG 品牌头像（无脚本、无外链）。"""
    return (
        '<svg class="avatar" viewBox="0 0 40 40" width="36" height="36" '
        'role="img" aria-label="RamC">'
        '<rect x="1" y="1" width="38" height="38" rx="11" fill="#0e7490"/>'
        '<text x="20" y="25" text-anchor="middle" font-size="14" font-weight="700" '
        'fill="#ffffff" font-family="Segoe UI, sans-serif">RC</text></svg>'
    )


# ----------------------------------------------------------------------
# 导出：Markdown / HTML
# ----------------------------------------------------------------------
def export_basename(report: Report) -> str:
    short = i18n.tr("周报" if report.kind == REPORT_WEEK else "月报")
    return f"RamC-{short}-{report.period.start_date}_{report.period.end_date}"


def default_export_name(report: Report, ext: str) -> str:
    suffix = ext if ext.startswith(".") else f".{ext}"
    return export_basename(report) + suffix


def _md_escape(value: Any, *, cell: bool = False) -> str:
    """把外部可控字段安全放进 Markdown：HTML 转义 + 行内 Markdown 标点转义。"""
    text = html.escape(str(value), quote=False)
    text = text.replace("\r", " ").replace("\n", " ")
    specials = "\\`*_[]" + ("|" if cell else "")
    escaped = "".join("\\" + ch if ch in specials else ch for ch in text)
    return escaped.strip()


def _md_cell(value: Any) -> str:
    return _md_escape(value, cell=True)


def _cost_text(report: Report) -> str:
    if not (report.refaults or report.io_mb):
        return i18n.tr("未采样到缺页 / 磁盘代价")
    return i18n.tr(
        "缺页 {refaults} 次 · 磁盘 {io} MB",
        refaults=f"{report.refaults:,}",
        io=f"{report.io_mb:.1f}",
    )


def render_markdown(report: Report) -> str:
    """导出 Markdown：固定「结论 + 证据 + 建议」，脱敏并带品牌水印。"""
    report = redact_report(report)
    period = report.period
    lines: List[str] = []
    lines.append(f"# RamC {_md_escape(i18n.tr(report.title))}")
    lines.append("")
    lines.append(
        "> **◈ RamC** · " + _md_escape(i18n.tr("RamC · 本地离线生成 · 路径与用户名已脱敏"))
    )
    lines.append(">")
    lines.append(
        "> "
        + _md_escape(
            i18n.tr(
                "周期：{label} · 生成时间：{time}",
                label=period.localized_label(),
                time=fmt_time(report.generated_ts, "%Y-%m-%d %H:%M"),
            )
        )
    )
    lines.append("")
    lines.append(f"## {_md_escape(i18n.tr('结论'))}")
    lines.append("")
    lines.append(_md_escape(conclusion_text(report)))
    value_text = value_explanation(report)
    if value_text:
        lines.append("")
        lines.append(_md_escape(value_text))
    lines.append("")
    lines.append(f"## {_md_escape(i18n.tr('证据'))}")
    lines.append("")
    for item in evidence_lines(report):
        lines.append(f"- {_md_escape(item)}")
    lines.append("")
    lines.append(f"### {_md_escape(i18n.tr('关键数字'))}")
    lines.append("")
    lines.append(f"| {_md_escape(i18n.tr('指标'))} | {_md_escape(i18n.tr('数值'))} |")
    lines.append("| --- | --- |")
    lines.append(
        f"| {_md_escape(i18n.tr('清理次数'))} | {report.cleanups}（{_md_cell(report.scope_text)}） |"
    )
    lines.append(f"| {_md_escape(i18n.tr('报告释放'))} | {fmt_mb(report.freed_mb)} |")
    lines.append(
        f"| {_md_escape(i18n.tr('60 秒实测回落'))} | {fmt_mb(report.dropped_mb)}"
        f"（{_md_escape(i18n.tr('{settled} 次带回读 · {unsettled} 次待回读', settled=report.settled, unsettled=report.unsettled))}） |"
    )
    eff = "—" if report.effective_pct is None else f"{report.effective_pct:.1f}%"
    lines.append(
        f"| {_md_escape(i18n.tr('有效回落率'))} | {eff}（{_md_cell(report.verdict_label)}） |"
    )
    lines.append(f"| {_md_escape(i18n.tr('代价'))} | {_md_cell(_cost_text(report))} |")
    lines.append(f"| {_md_escape(i18n.tr('内存·时长（估算）'))} | {_md_cell(report.saved_text)} |")
    if report.memory is not None:
        lines.append(f"| {_md_escape(i18n.tr('系统已用内存'))} | {_md_cell(report.memory.text)} |")
    else:
        lines.append(
            f"| {_md_escape(i18n.tr('系统已用内存'))} | {_md_cell(i18n.tr('—（本期没有趋势采样）'))} |"
        )
    lines.append("")
    lines.append(f"### {_md_escape(i18n.tr('每日明细'))}")
    lines.append("")
    lines.append(
        f"| {_md_escape(i18n.tr('日期'))} | {_md_escape(i18n.tr('清理次数'))} | "
        f"{_md_escape(i18n.tr('报告释放'))} | {_md_escape(i18n.tr('60 秒实测'))} |"
    )
    lines.append("| --- | ---: | ---: | ---: |")
    for row in report.daily:
        lines.append(
            f"| {_md_cell(row.short)} {_md_cell(i18n.tr(row.weekday))} | {row.cleanups} | {fmt_mb(row.freed_mb)}"
            f" | {fmt_mb(row.dropped_mb)} |"
        )
    lines.append("")
    lines.append(f"### {_md_escape(i18n.tr('Top Agent'))}")
    lines.append("")
    if report.top_agents:
        lines.append(
            f"| {_md_escape(i18n.tr('Agent'))} | {_md_escape(i18n.tr('清理次数'))} | "
            f"{_md_escape(i18n.tr('报告清理'))} | {_md_escape(i18n.tr('60 秒实测'))} | "
            f"{_md_escape(i18n.tr('有效率'))} |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for agent_row in report.top_agents:
            lines.append(
                f"| {_md_cell(agent_row.name)} | {agent_row.cleanups} | {fmt_mb(agent_row.cleaned_mb)}"
                f" | {fmt_mb(agent_row.dropped_mb)} | {_md_cell(agent_row.drop_text)} |"
            )
    else:
        lines.append(_md_escape(i18n.tr("本期没有可归到具体 Agent 的清理释放记录。")))
    lines.append("")
    lines.append(f"## {_md_escape(i18n.tr('建议'))}")
    lines.append("")
    for item in suggestion_lines(report):
        lines.append(f"- {_md_escape(item)}")
    lines.append("")
    lines.append(f"### {_md_escape(i18n.tr('定时清理'))}")
    lines.append("")
    lines.append(f"- {_md_escape(report.schedule.text)}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(_md_escape(i18n.tr("由 RamC 在本地生成，未联网、未上传任何数据。")))
    lines.append("")
    lines.append("> ◈ " + _md_escape(i18n.tr("RamC · 本地离线生成 · 路径与用户名已脱敏")))
    lines.append("")
    return "\n".join(lines)


_HTML_CSS = """
* { box-sizing: border-box; }
body { margin: 0; padding: 28px 16px; background: #f2f5f8; color: #16202c;
  font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
  font-size: 14px; line-height: 1.6; }
.wrap { max-width: 760px; margin: 0 auto; }
header { margin-bottom: 18px; }
.brand { display: flex; align-items: center; gap: 10px; }
.avatar { flex: 0 0 auto; display: block; }
h1 { margin: 0 0 6px; font-size: 24px; font-weight: 700; letter-spacing: 0.3px; }
h3 { margin: 16px 0 8px; font-size: 13px; font-weight: 700; color: #34455c; }
.meta { color: #5b6b7f; font-size: 12px; }
.watermark { color: #7b8a9c; font-size: 11px; margin-top: 8px; }
.card { background: #ffffff; border: 1px solid #e3e8ef; border-radius: 14px;
  padding: 18px 20px; margin-top: 14px; box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04); }
h2 { margin: 0 0 12px; font-size: 15px; font-weight: 700; color: #243247; }
.conclusion { margin: 0; font-size: 15px; }
.grid { display: flex; flex-wrap: wrap; gap: 10px; }
.stat { flex: 1 1 150px; background: #f6f9fb; border: 1px solid #e8eef3; border-radius: 10px;
  padding: 10px 12px; }
.stat .k { color: #5b6b7f; font-size: 12px; }
.stat .v { font-size: 18px; font-weight: 700; margin-top: 2px;
  font-variant-numeric: tabular-nums; }
.stat .s { color: #6b7b8f; font-size: 11px; margin-top: 2px; }
.accent { color: #0e7490; }
.warn { color: #b45309; }
.bad { color: #b91c1c; }
.good { color: #047857; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 6px 8px; border-bottom: 1px solid #edf1f5; text-align: left; }
th { color: #5b6b7f; font-weight: 600; font-size: 12px; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.chart { width: 100%; height: auto; display: block; }
.legend { color: #5b6b7f; font-size: 12px; margin: 0 0 6px; }
ul { margin: 6px 0 0; padding-left: 18px; }
li { margin: 4px 0; }
footer { color: #7b8a9c; font-size: 12px; text-align: center; margin-top: 18px; }
@media print { body { background: #ffffff; padding: 0; } .card { break-inside: avoid; } }
"""


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _verdict_class(verdict: str) -> str:
    if verdict == VERDICT_GOOD:
        return "good"
    if verdict == VERDICT_PARTIAL:
        return "warn"
    if verdict == VERDICT_REBOUND:
        return "bad"
    return "meta"


def _daily_svg(report: Report) -> str:
    """每日「报告释放 vs 60 秒实测」成对柱图（纯内联 SVG，不依赖脚本）。"""
    rows = report.daily
    count = max(1, len(rows))
    pad_left, pad_bottom, pad_top = 44, 26, 10
    slot = max(26, min(64, 600 // count))
    width = max(360, pad_left + slot * count + 10)
    height = 150
    plot_h = height - pad_top - pad_bottom
    peak = max([max(row.freed_mb, row.dropped_mb) for row in rows] or [0.0])
    if peak <= 0:
        peak = 1.0
    parts: List[str] = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{_esc(i18n.tr("每日清理释放与实测回落"))}">'
    ]
    for tick in (0.0, 0.5, 1.0):
        y = pad_top + plot_h * (1.0 - tick)
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width - 6}" y2="{y:.1f}" '
            'stroke="#e3e8ef" stroke-width="1"/>'
        )
        label = "0" if tick == 0 else fmt_mb(peak * tick)
        parts.append(
            f'<text x="{pad_left - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="10" fill="#7b8a9c">{_esc(label)}</text>'
        )
    bar_w = max(5.0, min(12.0, slot * 0.28))
    for index, row in enumerate(rows):
        center = pad_left + slot * index + slot / 2.0
        for offset, value, color in (
            (-bar_w - 1.0, row.freed_mb, "#b9dde6"),
            (1.0, row.dropped_mb, REPORT_ACCENT),
        ):
            bar_h = 0.0 if peak <= 0 else plot_h * max(0.0, min(1.0, value / peak))
            x = center + offset
            y = pad_top + plot_h - bar_h
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" '
                f'rx="2" fill="{color}"/>'
            )
        parts.append(
            f'<text x="{center:.1f}" y="{height - 8}" text-anchor="middle" '
            f'font-size="10" fill="#5b6b7f">{_esc(i18n.tr(row.short))}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def render_html(report: Report) -> str:
    """导出单文件 HTML：样式内联、无脚本、无外链、CSP 锁定，脱敏并带品牌水印。"""
    report = redact_report(report)
    period = report.period
    verdict_cls = _verdict_class(report.verdict)
    stats: List[Tuple[str, str, str, str]] = [
        (i18n.tr("清理次数"), f"{report.cleanups}", _esc(report.scope_text), ""),
        (
            i18n.tr("报告释放"),
            _esc(fmt_mb(report.freed_mb)),
            _esc(
                i18n.tr(
                    "{settled} 次带回读 · {unsettled} 次待回读",
                    settled=report.settled,
                    unsettled=report.unsettled,
                )
            ),
            "",
        ),
        (
            i18n.tr("60 秒实测回落"),
            _esc(fmt_mb(report.dropped_mb)),
            _esc(i18n.tr("按回读结果，不是报告值")),
            "accent",
        ),
        (
            i18n.tr("有效回落率"),
            "—" if report.effective_pct is None else f"{report.effective_pct:.1f}%",
            _esc(report.verdict_label),
            verdict_cls,
        ),
    ]
    stat_html = "".join(
        f'<div class="stat"><div class="k">{_esc(key)}</div>'
        f'<div class="v {cls}">{value}</div><div class="s">{sub}</div></div>'
        for key, value, sub, cls in stats
    )

    daily_rows = "".join(
        f"<tr><td>{_esc(day_row.short)} {_esc(i18n.tr(day_row.weekday))}</td>"
        f'<td class="num">{day_row.cleanups}</td>'
        f'<td class="num">{_esc(fmt_mb(day_row.freed_mb))}</td>'
        f'<td class="num">{_esc(fmt_mb(day_row.dropped_mb))}</td></tr>'
        for day_row in report.daily
    )
    if report.top_agents:
        top_rows = "".join(
            f'<tr><td>{_esc(agent_row.name)}</td><td class="num">{agent_row.cleanups}</td>'
            f'<td class="num">{_esc(fmt_mb(agent_row.cleaned_mb))}</td>'
            f'<td class="num">{_esc(fmt_mb(agent_row.dropped_mb))}</td>'
            f'<td class="num">{_esc(agent_row.drop_text)}</td></tr>'
            for agent_row in report.top_agents
        )
        top_html = (
            f"<table><thead><tr><th>{_esc(i18n.tr('Agent'))}</th>"
            f'<th class="num">{_esc(i18n.tr("清理次数"))}</th>'
            f'<th class="num">{_esc(i18n.tr("报告清理"))}</th>'
            f'<th class="num">{_esc(i18n.tr("60 秒实测"))}</th>'
            f'<th class="num">{_esc(i18n.tr("有效率"))}</th></tr></thead>'
            f"<tbody>{top_rows}</tbody></table>"
        )
    else:
        top_html = (
            f'<p class="meta">{_esc(i18n.tr("本期没有可归到具体 Agent 的清理释放记录。"))}</p>'
        )

    evidence_html = "".join(f"<li>{_esc(item)}</li>" for item in evidence_lines(report))
    advice_items: List[str] = [
        f"<li>{_esc(i18n.tr('当前一键优化跳过名单：{n} 个 Agent。', n=report.skip_total))}</li>"
    ]
    if report.advice:
        adoption_pct = report.advice_adoption_pct
        advice_items.append(
            "<li>"
            + _esc(
                i18n.tr(
                    "本期回弹偏高（60 秒有效回落率 < 70%）的 Agent 有 {total} 个，其中 {adopted} 个已加入跳过名单（采纳率 {pct}%）。",
                    total=report.advice_total,
                    adopted=report.advice_adopted,
                    pct=f"{adoption_pct if adoption_pct is not None else 0.0:.0f}",
                )
            )
            + "</li>"
        )
        for item in report.advice:
            cls = "good" if item.adopted else "warn"
            advice_items.append(f'<li class="{cls}">{_esc(advice_line(item))}</li>')
    else:
        advice_items.append(f"<li>{_esc(i18n.tr('本期没有回弹偏高的 Agent。'))}</li>")

    cost_text = _cost_text(report)
    locale_code = i18n.current_locale()
    watermark = _esc(i18n.tr("RamC · 本地离线生成 · 路径与用户名已脱敏"))
    footer_text = _esc(i18n.tr("由 RamC 在本地生成，未联网、未上传任何数据。"))

    return f"""<!DOCTYPE html>
<html lang="{_esc(locale_code)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>RamC {_esc(i18n.tr(report.title))} · {_esc(period.start_date)} ~ {_esc(period.end_date)}</title>
<style>{_HTML_CSS}</style>
</head>
<body>
<div class="wrap">
<header>
<div class="brand">{_avatar_svg()}
<div>
<h1>RamC {_esc(i18n.tr(report.title))}</h1>
<div class="meta">{_esc(i18n.tr("周期：{label} · 生成时间：{time}", label=period.localized_label(), time=fmt_time(report.generated_ts, "%Y-%m-%d %H:%M")))}</div>
</div>
</div>
<div class="watermark">◈ {watermark}</div>
</header>

<section class="card" data-section="conclusion">
<h2>{_esc(i18n.tr("结论"))}</h2>
<p class="conclusion">{_esc(conclusion_text(report))}</p>
<p class="hint">{_esc(value_explanation(report))}</p>
</section>

<section class="card" data-section="evidence">
<h2>{_esc(i18n.tr("证据"))}</h2>
<ul>{evidence_html}</ul>
<h3>{_esc(i18n.tr("关键数字"))}</h3>
<div class="grid">{stat_html}</div>
<p class="meta" style="margin:12px 0 0">{_esc(i18n.tr("代价：{cost} · 内存·时长（估算）：{saved}", cost=cost_text, saved=report.saved_text))}</p>
<p class="meta" style="margin:4px 0 0">{_esc(i18n.tr("系统已用内存：{used}", used=(report.memory.text if report.memory is not None else i18n.tr("—（本期没有趋势采样）"))))}</p>
<h3>{_esc(i18n.tr("每日明细"))}</h3>
<p class="legend">{_esc(i18n.tr("浅色 = 报告释放 · 深色 = 60 秒实测回落"))}</p>
{_daily_svg(report)}
<table><thead><tr><th>{_esc(i18n.tr("日期"))}</th><th class="num">{_esc(i18n.tr("清理次数"))}</th><th class="num">{_esc(i18n.tr("报告释放"))}</th><th class="num">{_esc(i18n.tr("60 秒实测"))}</th></tr></thead>
<tbody>{daily_rows}</tbody></table>
<h3>{_esc(i18n.tr("Top Agent"))}</h3>
{top_html}
</section>

<section class="card" data-section="advice">
<h2>{_esc(i18n.tr("建议"))}</h2>
<ul>{"".join(advice_items)}</ul>
<h3>{_esc(i18n.tr("定时清理"))}</h3>
<p style="margin:0">{_esc(report.schedule.text)}</p>
</section>

<footer>{footer_text}<br><span class="watermark">◈ {watermark}</span></footer>
</div>
</body>
</html>
"""


def write_markdown(report: Report, path: Path) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(report), encoding="utf-8")
    return target


def write_html(report: Report, path: Path) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(report), encoding="utf-8")
    return target


def schedule_log_of(config: Any) -> List[Dict[str, Any]]:
    """从配置读定时账本（坏值当空列表，不让报告炸掉）。"""
    try:
        raw = config.get(SCHEDULE_LOG_KEY, [])
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(raw, list):
        return []
    recent = raw[-SCHEDULE_LOG_MAX:]
    return [row for row in recent if isinstance(row, dict)]


def build_for_config(
    config: Any,
    *,
    trend_store: Optional[TrendStore] = None,
    kind: str = REPORT_WEEK,
    now: Optional[float] = None,
) -> Report:
    """从 Config 取齐所有数据源（历史 / 跳过名单 / 定时账本 / 趋势）生成报告。"""
    records = config.history()
    skip_ids = config.cleanup_skip_ids()
    return build_report(
        records,
        skip_ids=skip_ids,
        schedule_log=schedule_log_of(config),
        trend_store=trend_store,
        kind=kind,
        now=now,
    )


__all__ = [
    "REPORT_MONTH",
    "REPORT_WEEK",
    "AdviceRow",
    "DailyRow",
    "MemorySummary",
    "Period",
    "Report",
    "SCHEDULE_LOG_MAX",
    "ScheduleSummary",
    "TopAgent",
    "append_schedule_event",
    "build_for_config",
    "build_report",
    "conclusion_text",
    "default_export_name",
    "export_basename",
    "period_for",
    "render_html",
    "render_markdown",
    "report_title",
    "schedule_log_of",
    "write_html",
    "write_markdown",
]
