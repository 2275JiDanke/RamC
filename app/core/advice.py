"""advice.py - 从「清理后 60 秒回读」里算谁值得清、谁清了也白清。

为什么需要：
  记录页已经能看见单次回弹，但用户不会自己把 20 条记录按 Agent 相加。
  这里把「报告释放」和「实测回落」按 Agent 累计，直接给出结论：
  回弹率长期偏高的 Agent，再清也只是把同一批页面搬走又读回来。

口径：
  - 只统计带 `settle` 的清理记录（没有回读就等于没有实测，不能拿来评价）；
  - 一次清理的回读比例（dropped / freed）按该次参与 Agent 的释放量分摊，
    参与越多、释放越多，分摊到的实测回落也越多；
  - 样本太少（默认 <2 次）或累计释放太小（默认 <300 MB）不下结论，
    避免一次偶然把常驻 Agent 永久标成「白清」。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

from . import i18n
from .format import fmt_mb

LEVEL_HOT = "hot"  # 回弹过半：基本白清
LEVEL_WARM = "warm"  # 回弹明显：降频观察

MIN_SAMPLES = 2
MIN_CLEANED_MB = 300.0
HOT_DROP_PCT = 40.0  # 实测回落不足 40% → hot
WARM_DROP_PCT = 70.0  # 实测回落不足 70% → warm
MAX_ADVICE_RECORDS = 2000
MAX_ADVICE_AGENTS = 128
MAX_ADVICE_TEXT_CHARS = 128


@dataclass(frozen=True)
class Advice:
    rule_id: str
    name: str
    cleanups: int
    cleaned_mb: float
    effective_mb: float
    drop_pct: float
    level: str
    latest_drop_pct: float = 0.0
    latest_effective: bool = False

    @property
    def wasted_mb(self) -> float:
        return max(0.0, self.cleaned_mb - self.effective_mb)

    @property
    def recommendation(self) -> str:
        """AP76 推荐动作：hot → 跳过；warm → 省内存模式。"""
        return "skip" if self.level == LEVEL_HOT else "eco"

    @property
    def explain_text(self) -> str:
        """可解释依据：样本量、平均有效率、最近一次回落与分档阈值。"""
        return i18n.tr(
            "依据：{cleanups} 次带回读清理共 {cleaned}，实测有效回落 {effective}（{pct}%），约 {wasted} 被回填；最近一次回落 {latest}%。分档阈值：<40% 建议跳过、40–70% 建议省内存模式、≥70% 不提醒。",
            cleanups=self.cleanups,
            cleaned=fmt_mb(self.cleaned_mb),
            effective=fmt_mb(self.effective_mb),
            pct=f"{self.drop_pct:.0f}",
            wasted=fmt_mb(self.wasted_mb),
            latest=f"{self.latest_drop_pct:.0f}",
        )

    @property
    def text(self) -> str:
        if self.level == LEVEL_HOT:
            return i18n.tr(
                "「{name}」{cleanups} 次清理共 {cleaned}，60 秒实测只回落 {pct}%（约 {effective}）；清了也白清，建议降低清理频率。",
                name=self.name,
                cleanups=self.cleanups,
                cleaned=fmt_mb(self.cleaned_mb),
                pct=f"{self.drop_pct:.0f}",
                effective=fmt_mb(self.effective_mb),
            )
        return i18n.tr(
            "「{name}」{cleanups} 次清理共 {cleaned}，60 秒实测只回落 {pct}%（约 {effective}）；回弹明显，清前先确认它在不在忙。",
            name=self.name,
            cleanups=self.cleanups,
            cleaned=fmt_mb(self.cleaned_mb),
            pct=f"{self.drop_pct:.0f}",
            effective=fmt_mb(self.effective_mb),
        )


def _settle_ratio(record: Dict[str, Any]) -> Optional[float]:
    # 没有 settle 就没有实测：不能拿「报告释放」冒充「回落」，否则等于判 0 分
    settle = record.get("settle")
    if not isinstance(settle, dict) or not settle:
        return None
    try:
        freed = float(settle.get("freed_mb") or record.get("freed") or 0.0)
        dropped = float(settle.get("dropped_mb") or 0.0)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(freed) or not math.isfinite(dropped) or freed <= 0:
        return None
    return min(1.0, max(0.0, dropped / freed))


def build_advice(
    records: Iterable[Dict[str, Any]],
    min_samples: int = MIN_SAMPLES,
    min_cleaned_mb: float = MIN_CLEANED_MB,
    hot_pct: float = HOT_DROP_PCT,
    warm_pct: float = WARM_DROP_PCT,
) -> List[Advice]:
    """按 Agent 汇总回读比例；只返回值得提醒的（回弹 > 100 - warm_pct）。"""
    totals: Dict[str, Dict[str, Any]] = {}
    for index, record in enumerate(records):
        if index >= MAX_ADVICE_RECORDS:
            break
        if not isinstance(record, dict):
            continue
        ratio = _settle_ratio(record)
        if ratio is None:
            continue
        agents = record.get("agents")
        if not isinstance(agents, list):
            continue
        for agent in agents[:MAX_ADVICE_AGENTS]:
            if not isinstance(agent, dict):
                continue
            try:
                mb = float(agent.get("mb") or 0.0)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(mb) or mb <= 0:
                continue
            key = str(agent.get("id") or agent.get("name") or "").strip()[:MAX_ADVICE_TEXT_CHARS]
            if not key:
                continue
            entry = totals.setdefault(
                key,
                {
                    "name": str(agent.get("name") or key)[:MAX_ADVICE_TEXT_CHARS],
                    "cleanups": 0,
                    "cleaned": 0.0,
                    "effective": 0.0,
                    "latest_ts": None,
                    "latest_ratio": ratio,
                },
            )
            entry["cleanups"] += 1
            entry["cleaned"] += mb
            entry["effective"] += mb * ratio
            try:
                record_ts = float(record.get("ts") or 0.0)
            except (TypeError, ValueError, OverflowError):
                record_ts = 0.0
            if not math.isfinite(record_ts):
                record_ts = 0.0
            latest_ts = entry["latest_ts"]
            if latest_ts is None or record_ts >= latest_ts:
                entry["latest_ts"] = record_ts
                entry["latest_ratio"] = ratio

    rows: List[Advice] = []
    for key, entry in totals.items():
        cleanups = int(entry["cleanups"])
        cleaned = float(entry["cleaned"])
        if cleanups < min_samples or cleaned < min_cleaned_mb:
            continue
        drop_pct = (float(entry["effective"]) / cleaned) * 100 if cleaned else 0.0
        if drop_pct >= warm_pct:
            continue
        level = LEVEL_HOT if drop_pct < hot_pct else LEVEL_WARM
        latest_ratio = float(entry.get("latest_ratio") or 0.0)
        latest_pct = min(100.0, max(0.0, latest_ratio * 100.0))
        rows.append(
            Advice(
                rule_id=key,
                name=str(entry["name"]),
                cleanups=cleanups,
                cleaned_mb=round(cleaned, 1),
                effective_mb=round(float(entry["effective"]), 1),
                drop_pct=round(drop_pct, 1),
                level=level,
                latest_drop_pct=round(latest_pct, 1),
                latest_effective=latest_pct >= warm_pct,
            )
        )
    rows.sort(key=lambda item: -item.wasted_mb)
    return rows


@dataclass(frozen=True)
class AdviceEvaluation:
    """建议质量 / 误报检查（AP76）。

    误报口径：多条带 60 秒回读的记录里，建议按平均值给出；如果某 Agent
    最近一次带回读清理的有效回落已经 ≥ warm_pct（默认 70%），说明它可能
    已经恢复，记为一次「可能误报」。这只是可测质量指标，不自动撤销建议，
    也不会改用户已设置的跳过 / 省内存模式。
    """

    advised: int
    recent_effective: int

    @property
    def false_positive_pct(self) -> float:
        if self.advised <= 0:
            return 0.0
        return round(self.recent_effective / self.advised * 100.0, 1)


def evaluate_advice(
    records: Iterable[Dict[str, Any]],
    min_samples: int = MIN_SAMPLES,
    min_cleaned_mb: float = MIN_CLEANED_MB,
    hot_pct: float = HOT_DROP_PCT,
    warm_pct: float = WARM_DROP_PCT,
) -> AdviceEvaluation:
    """统计当前建议里有多少条「最近一次已恢复」——让误报率可测。"""
    items = build_advice(
        records,
        min_samples=min_samples,
        min_cleaned_mb=min_cleaned_mb,
        hot_pct=hot_pct,
        warm_pct=warm_pct,
    )
    recent = sum(1 for item in items if item.latest_effective)
    return AdviceEvaluation(advised=len(items), recent_effective=recent)


def summary_text(items: List[Advice], limit: int = 3) -> str:
    """给界面用的一行 / 多行文案；没有建议时返回空串。"""
    if not items:
        return ""
    return "\n".join(item.text for item in items[:limit])
