"""rule_check.py - 用一条假想进程试算「会归到谁」（纯逻辑，零 Qt）。

设置页的规则编辑器改完只能等下一轮扫描才知道对不对；这里把 matcher 的纯函数
包一层，给 UI 一个稳定的结果对象，同时让「只命中已禁用规则」「命中了但要保留」
这两种容易误会的情况能单独说出来。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

from .matcher import classify_process, first_match


@dataclass
class RuleCheckResult:
    rule_id: str = ""
    rule_name: str = ""
    reason: str = ""
    disabled_rule_name: str = ""
    disabled_reason: str = ""
    keep_hint: str = ""

    @property
    def hit(self) -> bool:
        return bool(self.rule_id)


def check_process(
    rules: Sequence[Dict[str, Any]],
    process_name: str,
    cmdline: str = "",
    exe_hint: str = "",
    parent_name: str = "",
    publisher: str = "",
) -> RuleCheckResult:
    """按当前规则顺序试算：启用规则优先，未命中再解释是否只命中禁用规则。"""
    name_lower = (process_name or "").strip().lower()
    cmd_lower = (cmdline or "").strip().lower()
    exe_lower = (exe_hint or "").strip().lower()
    parent_lower = (parent_name or "").strip().lower()
    publisher_lower = (publisher or "").strip().lower()
    result = RuleCheckResult()
    if not (name_lower or cmd_lower or exe_lower or parent_lower or publisher_lower):
        return result

    enabled: List[Dict[str, Any]] = [r for r in rules if r.get("enabled", True)]
    rule, reason = first_match(
        enabled, name_lower, cmd_lower, exe_lower, parent_lower, publisher_lower
    )
    if rule is not None:
        result.rule_id = str(rule.get("id", ""))
        result.rule_name = str(rule.get("name", result.rule_id))
        result.reason = reason

    if name_lower:
        can_clean, hint = classify_process(name_lower)
        if not can_clean:
            result.keep_hint = hint

    if not result.hit:
        disabled = [r for r in rules if not r.get("enabled", True)]
        off_rule, off_reason = first_match(
            disabled, name_lower, cmd_lower, exe_lower, parent_lower, publisher_lower
        )
        if off_rule is not None:
            result.disabled_rule_name = str(off_rule.get("name", off_rule.get("id", "")))
            result.disabled_reason = off_reason
    return result
