"""skip_advisor.py - AP83 智能跳过名单：只把「清了也白清」的 Agent 推荐给你。

口径与 `advice.py` 保持一致：
  - 只统计带 60 秒回读（settle）的清理记录；
  - 至少 2 次带读清理且累计释放 >= 300 MB 才下结论；
  - 平均实测回落 < 40% 的 hot 项才是「智能跳过」建议（warm 项走省内存模式）。

除了推荐列表，这里还给出可量化指标：
  - 建议采纳率 = 已加入当前生效跳过名单的 hot 建议数 / hot 建议总数（无建议时为 None）；
  - 清理有效率 = 所有带回读记录里实测回落 / 报告释放（无回读时为 None）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence

from . import i18n
from .advice import (
    HOT_DROP_PCT,
    LEVEL_HOT,
    MIN_CLEANED_MB,
    MIN_SAMPLES,
    WARM_DROP_PCT,
    Advice,
    build_advice,
)


def _nonneg(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if number != number or number <= 0:  # NaN 或负数按 0
        return 0.0
    return number


def recommend_skips(
    records: Iterable[Dict[str, Any]],
    skip_ids: Sequence[str] = (),
    *,
    min_samples: int = MIN_SAMPLES,
    min_cleaned_mb: float = MIN_CLEANED_MB,
    hot_pct: float = HOT_DROP_PCT,
    warm_pct: float = WARM_DROP_PCT,
) -> List[Advice]:
    """返回 hot 级「清了也白清」建议；`skip_ids` 仅用于调用方对齐，不影响列表。"""
    del skip_ids  # 兼容调用方传当前名单；是否已采纳在 SkipMetrics 里统计
    items = build_advice(
        records,
        min_samples=min_samples,
        min_cleaned_mb=min_cleaned_mb,
        hot_pct=hot_pct,
        warm_pct=warm_pct,
    )
    return [item for item in items if item.level == LEVEL_HOT or item.recommendation == "skip"]


@dataclass(frozen=True)
class SkipMetrics:
    """智能跳过建议的量化结果（用于 UI、报告与 CLI 的同一口径）。"""

    recommended: int
    adopted: int
    adoption_pct: Optional[float]
    effective_pct: Optional[float]
    cleanup_count: int
    skipped_agents: int

    @property
    def adoption_text(self) -> str:
        if self.adoption_pct is None:
            return "—"
        return f"{self.adoption_pct:.0f}%"

    @property
    def effective_text(self) -> str:
        if self.effective_pct is None:
            return "—"
        return f"{self.effective_pct:.0f}%"

    @property
    def summary_text(self) -> str:
        return i18n.tr(
            "跳过建议采纳 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次带回读） · 当前跳过 {skipped} 个",
            adopted=self.adopted,
            recommended=self.recommended,
            adoption=self.adoption_text,
            effective=self.effective_text,
            settled=self.cleanup_count,
            skipped=self.skipped_agents,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "recommended": self.recommended,
            "adopted": self.adopted,
            "adoption_pct": self.adoption_pct,
            "effective_pct": self.effective_pct,
            "cleanup_count": self.cleanup_count,
            "skipped_agents": self.skipped_agents,
        }


def build_skip_metrics(
    records: Iterable[Dict[str, Any]],
    skip_ids: Sequence[str] = (),
    *,
    min_samples: int = MIN_SAMPLES,
    min_cleaned_mb: float = MIN_CLEANED_MB,
    hot_pct: float = HOT_DROP_PCT,
    warm_pct: float = WARM_DROP_PCT,
) -> SkipMetrics:
    """计算建议采纳率与清理有效率；不写盘、不碰 Qt。"""
    items_list = list(records)
    active = {str(item).strip() for item in skip_ids if str(item or "").strip()}
    recommended = recommend_skips(
        items_list,
        min_samples=min_samples,
        min_cleaned_mb=min_cleaned_mb,
        hot_pct=hot_pct,
        warm_pct=warm_pct,
    )
    adopted = sum(1 for item in recommended if item.rule_id in active)
    adoption_pct = (
        round(adopted / len(recommended) * 100.0, 1) if recommended else None
    )
    freed_total = 0.0
    dropped_total = 0.0
    settled = 0
    for record in items_list:
        if not isinstance(record, dict):
            continue
        settle = record.get("settle")
        if not isinstance(settle, dict) or not settle:
            continue
        freed = _nonneg(settle.get("freed_mb"))
        if freed <= 0:
            freed = _nonneg(record.get("freed"))
        if freed <= 0:
            continue
        settled += 1
        freed_total += freed
        dropped_total += _nonneg(settle.get("dropped_mb"))
    effective_pct: Optional[float] = None
    if settled > 0 and freed_total > 0:
        effective_pct = round(
            min(100.0, max(0.0, dropped_total / freed_total * 100.0)), 1
        )
    return SkipMetrics(
        recommended=len(recommended),
        adopted=adopted,
        adoption_pct=adoption_pct,
        effective_pct=effective_pct,
        cleanup_count=settled,
        skipped_agents=len(active),
    )
