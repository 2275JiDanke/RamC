"""outcome.py - 把一次清理的「报告值 / 60 秒实测 / 回弹」翻译成人能看懂的结论。

为什么单独一层：
  历史记录与回读结果已经躺在 history.jsonl / settles.json 里，但用户不会自己把
  「报告释放 1.2 GB」和「60 秒后实测回落 300 MB」放在一起判断值不值。
  这里只做纯计算（不碰 Qt / 文件），UI 和 CLI / 诊断包都能复用同一套口径。

口径：
  - 只以同一条记录上挂的 `settle` 作为实测依据；没有回读就是「等待回读 / 无法实测」，
    绝不拿报告值冒充实测；
  - `freed_mb` 优先取 settle.freed_mb（与回读同一基准），否则取记录里的 freed；
  - `dropped_mb` 为逐 Agent 非负回落之和，可能因 Agent 自然退出略高于 freed，
    展示时把有效率钳在 0–100%，并在解释里说明「含自然退出」；
  - 结论分档：有效率 ≥ 70% 为有效，40%–70% 为部分有效，< 40% 为回弹偏高。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import i18n

VERDICT_GOOD = "good"
VERDICT_PARTIAL = "partial"
VERDICT_REBOUND = "rebound"
VERDICT_PENDING = "pending"
VERDICT_EMPTY = "empty"

GOOD_PCT = 70.0
PARTIAL_PCT = 40.0

EXPLAIN_REBOUND = (
    "回弹不是清理失败：应用重新工作时会把页面读回内存，这是 Windows 的正常行为；"
    "判断这次清理值不值，要看 60 秒后真正回落了多少。"
)

VERDICT_LABELS = {
    VERDICT_GOOD: "有效",
    VERDICT_PARTIAL: "部分有效",
    VERDICT_REBOUND: "回弹偏高",
    VERDICT_PENDING: "等待回读",
    VERDICT_EMPTY: "暂无记录",
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _nonneg(value: Any) -> float:
    return max(0.0, _num(value))


def _optional_num(value: Any) -> Optional[float]:
    """只接受有限数值；旧记录 / 空字段返回 None，不用 0 冒充采样。"""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def active_skip_names(
    skip_ids: Iterable[str],
    running_names: Dict[str, str],
    *,
    limit: int = 8,
) -> Tuple[str, ...]:
    """本轮实际被跳过名单放过、且当时正在运行的应用名（用于结果解释）。

    旧口径直接把整份跳过名单都写进记录，哪怕那些应用根本没运行、或本轮是
    「选中清理」压根没参考跳过名单，结果解释会误报「已跳过」。这里统一按
    调用方给出的名单集合与清理开始时的运行快照过滤，保持名单顺序并去重。
    """
    names: List[str] = []
    seen_ids = set()
    seen_names = set()
    max_items = max(0, int(limit))
    if max_items == 0:
        return ()
    for raw in skip_ids or ():
        rule_id = str(raw or "").strip()
        if not rule_id or rule_id in seen_ids:
            continue
        seen_ids.add(rule_id)
        name = str(running_names.get(rule_id) or "").strip()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        names.append(name)
        if len(names) >= max_items:
            break
    return tuple(names)


@dataclass(frozen=True)
class Outcome:
    ts: float
    freed_mb: float
    dropped_mb: float
    rebound_mb: float
    drop_pct: Optional[float]  # 0–100；没有回读时为 None
    refaults: int
    io_mb: float
    verdict: str
    title: str
    explanation: str
    suggestion: str
    top_agent: str = ""
    # AP76 清理价值 2.0：回读价值分解（有效回落 / 回填 / 代价 / 系统可用内存变化）
    refill_mb: float = 0.0
    system_avail_before_mb: Optional[float] = None
    system_avail_after_mb: Optional[float] = None
    system_delta_mb: Optional[float] = None
    # beta0.0.9（AP157）：跳过 / 未继续清理的可读原因与限时跳过建议目标
    skipped_count: int = 0
    skipped_names: Tuple[str, ...] = ()
    top_agent_id: str = ""

    @property
    def has_settle(self) -> bool:
        return self.drop_pct is not None

    @property
    def verdict_label(self) -> str:
        return VERDICT_LABELS.get(self.verdict, "")

    @property
    def cost_text(self) -> str:
        if not (self.refaults or self.io_mb):
            return "这次没有采样到缺页 / 磁盘代价"
        return f"代价：缺页 {self.refaults:,} 次 · 磁盘 {self.io_mb:.1f} MB"

    @property
    def effective_mb(self) -> float:
        """有效回落（与 dropped_mb 同义，提供语义化别名给价值分解调用方）。"""
        return round(float(self.dropped_mb), 1)

    @property
    def breakdown(self) -> Dict[str, Optional[float]]:
        """结构化价值分解：有效回落 / 回填 / 代价 / 系统可用内存变化。"""
        return {
            "effective_mb": self.effective_mb,
            "refill_mb": round(float(self.refill_mb), 1),
            "cost_refaults": float(self.refaults),
            "cost_io_mb": round(float(self.io_mb), 1),
            "system_avail_before_mb": self.system_avail_before_mb,
            "system_avail_after_mb": self.system_avail_after_mb,
            "system_delta_mb": self.system_delta_mb,
        }


def _top_agent(record: Dict[str, Any], settle: Dict[str, Any]) -> str:
    rows = settle.get("agents")
    if isinstance(rows, list) and rows:
        first = rows[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
    agents = record.get("agents")
    if isinstance(agents, list) and agents:
        first = agents[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
    return ""


def _top_agent_id(record: Dict[str, Any], settle: Dict[str, Any]) -> str:
    for source in (settle.get("agents"), record.get("agents"), record.get("skip_agents")):
        if isinstance(source, list):
            for item in source:
                if isinstance(item, dict) and (item.get("id") or item.get("rule_id")):
                    return str(item.get("id") or item.get("rule_id"))
                if isinstance(item, str) and item.strip():
                    return item.strip()
    return str(record.get("top_agent_id") or "")


def _skipped_names(record: Dict[str, Any]) -> Tuple[str, ...]:
    raw = record.get("skip_names")
    if not isinstance(raw, (list, tuple)):
        return ()
    names: List[str] = []
    for item in raw:
        value = str(item or "").strip()
        if value and value not in names:
            names.append(value)
    return tuple(names[:8])


def build_outcome(record: Optional[Dict[str, Any]]) -> Outcome:
    """根据一条历史记录（可能带 settle）生成对比结论。"""
    if not isinstance(record, dict) or not record:
        return Outcome(
            ts=0.0,
            freed_mb=0.0,
            dropped_mb=0.0,
            rebound_mb=0.0,
            drop_pct=None,
            refaults=0,
            io_mb=0.0,
            verdict=VERDICT_EMPTY,
            title="还没有清理记录",
            explanation="执行一次清理后，这里会显示报告释放、60 秒实测回落与回弹情况。",
            suggestion="先点「一键优化」试试；不必等内存爆满才清。",
        )

    ts = _nonneg(record.get("ts"))
    freed_record = _nonneg(record.get("freed"))
    settle = record.get("settle") if isinstance(record.get("settle"), dict) else None
    refaults = int(max(0.0, _num(record.get("refaults"), 0.0)))
    io_mb = max(0.0, _num(record.get("io_read"), 0.0)) + max(0.0, _num(record.get("io_write"), 0.0))
    top = _top_agent(record, settle or {})
    top_id = _top_agent_id(record, settle or {})
    skipped_count = int(max(0.0, _num(record.get("skipped"), 0.0)))
    skipped_names = _skipped_names(record)

    if not settle:
        title = f"报告释放 {freed_record:.0f} MB"
        if freed_record <= 0:
            explanation = "这次清理没有报告可回收的内存，可能进程已经在空闲前退出。"
            suggestion = "换一个时间或选中具体 Agent 再试一次。"
        else:
            explanation = (
                f"已回收 {freed_record:.0f} MB，但还没有 60 秒回读结果；"
                "没有实测就不下「有效 / 回弹」的结论。"
            )
            suggestion = "回读完成后这里会自动更新；纯系统缓存清理不会安排回读。"
        return Outcome(
            ts=ts,
            freed_mb=round(freed_record, 1),
            dropped_mb=0.0,
            rebound_mb=0.0,
            drop_pct=None,
            refaults=refaults,
            io_mb=round(io_mb, 1),
            verdict=VERDICT_PENDING,
            title=title,
            explanation=explanation,
            suggestion=suggestion,
            top_agent=top,
            skipped_count=skipped_count,
            skipped_names=skipped_names,
            top_agent_id=top_id,
        )

    freed = _nonneg(settle.get("freed_mb"))
    if freed <= 0:
        freed = freed_record
    dropped = _nonneg(settle.get("dropped_mb"))
    rebound = settle.get("rebound_mb")
    rebound_mb = _nonneg(rebound) if rebound is not None else max(0.0, freed - dropped)
    sys_before = _optional_num(settle.get("system_avail_before_mb"))
    sys_after = _optional_num(settle.get("system_avail_after_mb"))
    sys_delta = _optional_num(settle.get("system_delta_mb"))
    if sys_delta is None and sys_before is not None and sys_after is not None:
        sys_delta = round(sys_after - sys_before, 1)
    refill_mb = round(max(0.0, freed - dropped), 1)
    if freed <= 0:
        return Outcome(
            ts=ts,
            freed_mb=0.0,
            dropped_mb=round(dropped, 1),
            rebound_mb=round(rebound_mb, 1),
            drop_pct=None,
            refaults=refaults,
            io_mb=round(io_mb, 1),
            verdict=VERDICT_PENDING,
            title="这次清理没有可对比的报告值",
            explanation="记录里的报告释放为 0，无法计算有效回落率；仍可参考实测回落数字。",
            suggestion="下一次清理后再看对比卡。",
            top_agent=top,
            refill_mb=0.0,
            system_avail_before_mb=sys_before,
            system_avail_after_mb=sys_after,
            system_delta_mb=sys_delta,
            skipped_count=skipped_count,
            skipped_names=skipped_names,
            top_agent_id=top_id,
        )

    pct = max(0.0, min(100.0, (dropped / freed) * 100.0))
    title = f"报告 {freed:.0f} MB → 60 秒实测 {dropped:.0f} MB"
    extra = ""
    if dropped > freed + 0.5:
        extra = "（回落超过报告值，含 Agent 自然退出）"
    if pct >= GOOD_PCT:
        verdict = VERDICT_GOOD
        explanation = (
            f"这次清理有效：60 秒后仍有 {pct:.0f}% 的释放量留在系统里{extra}。" + EXPLAIN_REBOUND
        )
        suggestion = "这次清理有效，可以继续按当前频率清理。"
    elif pct >= PARTIAL_PCT:
        verdict = VERDICT_PARTIAL
        explanation = (
            f"60 秒后约 {pct:.0f}% 的释放量保留下来，其余被应用重新取回{extra}。" + EXPLAIN_REBOUND
        )
        suggestion = "回弹明显：等 Agent 空闲时再清，或降低该 Agent 的清理频率。"
    else:
        verdict = VERDICT_REBOUND
        who = f"「{top}」" if top else "这些 Agent"
        explanation = (
            f"60 秒后只剩 {pct:.0f}% 的释放量，大部分被 {who} 重新取回{extra}。" + EXPLAIN_REBOUND
        )
        suggestion = (
            f"可把 {who} 加入「一键优化跳过名单」减少无效清理，或在告警卡上「稍后提醒」等它空闲。"
        )
    return Outcome(
        ts=ts,
        freed_mb=round(freed, 1),
        dropped_mb=round(dropped, 1),
        rebound_mb=round(rebound_mb, 1),
        drop_pct=round(pct, 1),
        refaults=refaults,
        io_mb=round(io_mb, 1),
        verdict=verdict,
        title=title,
        explanation=explanation,
        suggestion=suggestion,
        top_agent=top,
        refill_mb=refill_mb,
        system_avail_before_mb=sys_before,
        system_avail_after_mb=sys_after,
        system_delta_mb=sys_delta,
        skipped_count=skipped_count,
        skipped_names=skipped_names,
        top_agent_id=top_id,
    )


def skip_explanation(outcome: Outcome) -> str:
    """AP157：本次为什么跳过 / 未继续清理的可读说明。"""
    if outcome.skipped_names:
        return i18n.tr(
            "已跳过：{names}（在一键优化跳过名单）", names=i18n.join_list(outcome.skipped_names)
        )
    if outcome.skipped_count > 0:
        return f"本次有 {outcome.skipped_count} 个进程被跳过（正在占用、受保护或忙碌中）"
    return ""


def limited_skip_suggestion(outcome: Outcome, hours: int = 24) -> str:
    """对「清了也白清」的应用给出限时跳过建议。"""
    if outcome.verdict != VERDICT_REBOUND:
        return ""
    who = f"「{outcome.top_agent}」" if outcome.top_agent else "该应用"
    return f"建议对 {who} 限时跳过 {int(hours)} 小时，减少无效清理"


def latest_outcome(records: Iterable[Dict[str, Any]]) -> Outcome:
    """取最新一条清理记录（记录按时间倒序或正序都可，按 ts 取最大）。"""
    best: Optional[Dict[str, Any]] = None
    best_ts = float("-inf")
    for record in records:
        if not isinstance(record, dict):
            continue
        ts = _num(record.get("ts"), 0.0)
        if ts >= best_ts:
            best, best_ts = record, ts
    return build_outcome(best)


def rebound_series(records: Iterable[Dict[str, Any]], limit: int = 12) -> List[Tuple[float, float]]:
    """最近 N 次「带回读且报告值 > 0」的有效回落率，按时间升序，供折线图使用。"""
    points: List[Tuple[float, float]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        settle = record.get("settle")
        if not isinstance(settle, dict):
            continue
        freed = _nonneg(settle.get("freed_mb"))
        if freed <= 0:
            freed = _nonneg(record.get("freed"))
        if freed <= 0:
            continue
        dropped = _nonneg(settle.get("dropped_mb"))
        pct = max(0.0, min(100.0, dropped / freed * 100.0))
        points.append((_num(record.get("ts"), 0.0), round(pct, 1)))
    points.sort(key=lambda item: item[0])
    limit = max(1, int(limit))
    return points[-limit:]


def agent_rebound_summary(
    records: Iterable[Dict[str, Any]], limit: int = 3
) -> List[Dict[str, Any]]:
    """按 Agent 汇总最近带回读记录的平均有效回落率（升序 = 回弹最狠的在前）。

    只统计至少 2 次、累计释放 ≥ 300 MB 的 Agent，避免一次偶然下结论。
    """
    totals: Dict[str, Dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        settle = record.get("settle")
        if not isinstance(settle, dict):
            continue
        freed = _nonneg(settle.get("freed_mb"))
        if freed <= 0:
            freed = _nonneg(record.get("freed"))
        if freed <= 0:
            continue
        dropped = _nonneg(settle.get("dropped_mb"))
        ratio = max(0.0, min(1.0, dropped / freed))
        agents = record.get("agents")
        if not isinstance(agents, list):
            continue
        for agent in agents:
            if not isinstance(agent, dict):
                continue
            mb = _nonneg(agent.get("mb"))
            key = str(agent.get("id") or agent.get("name") or "")
            if not key or mb <= 0:
                continue
            entry = totals.setdefault(
                key,
                {
                    "name": str(agent.get("name") or key),
                    "cleanups": 0,
                    "cleaned": 0.0,
                    "effective": 0.0,
                },
            )
            entry["cleanups"] += 1
            entry["cleaned"] += mb
            entry["effective"] += mb * ratio
    rows: List[Dict[str, Any]] = []
    for entry in totals.values():
        cleaned = float(entry["cleaned"])
        if int(entry["cleanups"]) < 2 or cleaned < 300.0:
            continue
        pct = max(0.0, min(100.0, float(entry["effective"]) / cleaned * 100.0))
        rows.append(
            {
                "name": entry["name"],
                "cleanups": int(entry["cleanups"]),
                "cleaned_mb": round(cleaned, 1),
                "drop_pct": round(pct, 1),
            }
        )
    rows.sort(key=lambda row: row["drop_pct"])
    return rows[: max(1, int(limit))]
