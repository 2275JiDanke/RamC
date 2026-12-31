"""rule_conflict.py - 新规则保存前的「会不会抢归属」预检（纯逻辑，零 Qt）。

为什么需要：
  两条规则同时能匹配同一个进程时，扫描只按顺序取第一条命中——后加的规则
  可能整条形同虚设，而界面上它显示为「已启用」，用户完全看不出问题。
  这里在保存前把可疑的重叠算出来，让用户有意识地决定是否继续。

判定只做「可能重叠」，不做「一定重叠」：
  - 进程名完全相同 → 同一进程必然两规则都命中（可按进程名分支，需明确提示）
  - 进程名不同但路径/命令行关键字相互包含 → 某类进程可能同时命中
  宁可多提示一条，也不要在保存后才发现规则不生效。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence

KIND_NAME = "进程名重叠"
KIND_PATH = "路径关键字重叠"
KIND_CMD = "命令行关键字重叠"
KIND_PARENT = "父进程重叠"
KIND_PUBLISHER = "发布者重叠"
KIND_PATTERN = "命令行通配符重叠"
KIND_MCP = "MCP 通道重叠"


@dataclass(frozen=True)
class RuleConflict:
    rule_id: str
    rule_name: str
    kind: str
    detail: str
    position: int = 0  # 现有规则在列表里的序号（1 起），0 表示未提供

    @property
    def text(self) -> str:
        prefix = f"第 {self.position} 条 " if self.position else ""
        return f"{prefix}「{self.rule_name}」· {self.kind}（{self.detail}）"


def _terms(rule: Dict[str, Any], key: str) -> List[str]:
    values: Iterable[Any] = rule.get(key, []) or []
    return [str(item).strip().lower() for item in values if str(item).strip()]


def _overlaps(left: Sequence[str], right: Sequence[str]) -> List[str]:
    """两组词里「一方是另一方子串」的配对：命令行走包含匹配，嵌套即会双命中。

    但太短的词（如 "ai"）几乎和任何路径都「包含」，那是噪音而不是冲突，
    所以只有较短的一方至少有 3 个字符时才比较。
    """
    pairs: List[str] = []
    for first in left:
        for second in right:
            if first == second:
                pairs.append(first)
                break
            if len(first) < 3 or len(second) < 3:
                continue
            if first in second or second in first:
                pairs.append(f"{first} / {second}")
                break
    return pairs


def find_conflicts(
    candidate: Dict[str, Any],
    rules: Sequence[Dict[str, Any]],
    ignore_id: str = "",
) -> List[RuleConflict]:
    """候选规则与现有规则的重叠项；`ignore_id` 用于编辑时跳过自己。"""
    conflicts: List[RuleConflict] = []
    names = set(_terms(candidate, "process_names"))
    paths = _terms(candidate, "exe_keywords")
    keywords = _terms(candidate, "cmdline_keywords")
    parents = _terms(candidate, "parent_names")
    publishers = _terms(candidate, "publishers")
    patterns = set(_terms(candidate, "cmdline_patterns"))
    uses_mcp = bool(candidate.get("mcp", False))

    for index, rule in enumerate(rules, start=1):
        rule_id = str(rule.get("id", ""))
        if ignore_id and rule_id == ignore_id:
            continue
        rule_name = str(rule.get("name", rule_id))

        shared_names = names & set(_terms(rule, "process_names"))
        if shared_names:
            conflicts.append(
                RuleConflict(rule_id, rule_name, KIND_NAME, "、".join(sorted(shared_names)), index)
            )

        path_pairs = _overlaps(paths, _terms(rule, "exe_keywords"))
        if path_pairs:
            conflicts.append(
                RuleConflict(rule_id, rule_name, KIND_PATH, "、".join(path_pairs[:3]), index)
            )

        cmd_pairs = _overlaps(keywords, _terms(rule, "cmdline_keywords"))
        if cmd_pairs:
            conflicts.append(
                RuleConflict(rule_id, rule_name, KIND_CMD, "、".join(cmd_pairs[:3]), index)
            )

        shared_parents = set(parents) & set(_terms(rule, "parent_names"))
        if shared_parents:
            conflicts.append(
                RuleConflict(
                    rule_id, rule_name, KIND_PARENT, "、".join(sorted(shared_parents)), index
                )
            )

        shared_publishers = set(publishers) & set(_terms(rule, "publishers"))
        if shared_publishers:
            conflicts.append(
                RuleConflict(
                    rule_id,
                    rule_name,
                    KIND_PUBLISHER,
                    "、".join(sorted(shared_publishers)),
                    index,
                )
            )

        shared_patterns = patterns & set(_terms(rule, "cmdline_patterns"))
        if shared_patterns:
            conflicts.append(
                RuleConflict(
                    rule_id,
                    rule_name,
                    KIND_PATTERN,
                    "、".join(sorted(shared_patterns)[:3]),
                    index,
                )
            )

        if uses_mcp and bool(rule.get("mcp", False)):
            conflicts.append(
                RuleConflict(rule_id, rule_name, KIND_MCP, "两条规则都启用了 MCP 识别", index)
            )
    return conflicts


def format_conflicts(conflicts: Sequence[RuleConflict], limit: int = 5) -> str:
    """把冲突列表变成对话框正文；过多时只列前几条并说明总数。"""
    if not conflicts:
        return ""
    lines = [f"新规则可能与以下 {len(conflicts)} 处重叠；列表顺序就是匹配优先级，谁在前谁生效："]
    for item in conflicts[:limit]:
        lines.append(f"· {item.text}")
    if len(conflicts) > limit:
        lines.append(f"……另有 {len(conflicts) - limit} 处")
    lines.append("")
    lines.append(
        "仍要保存吗？新规则默认排在最后；保存后可在规则表用「上移」提前，或用「规则试算」验证归属。"
    )
    return "\n".join(lines)
