"""规则冲突预检：保存前发现「两条规则抢同一进程」。

这里只验判定与文案，不验界面流程（界面在 test_ui_smoke 里）。
判定原则：宁可多提示，也不要让一条规则保存后悄悄失效。
"""

from __future__ import annotations

from app.core.rule_conflict import (
    KIND_CMD,
    KIND_NAME,
    KIND_PATH,
    find_conflicts,
    format_conflicts,
)


def _rule(rule_id: str, name: str, **kwargs) -> dict:
    base = {
        "id": rule_id,
        "name": name,
        "process_names": [],
        "exe_keywords": [],
        "cmdline_keywords": [],
    }
    base.update(kwargs)
    return base


def test_same_process_name_is_reported() -> None:
    candidate = _rule("new", "新工具", process_names=["Cursor.exe"])
    conflicts = find_conflicts(candidate, [_rule("cursor", "Cursor", process_names=["cursor.exe"])])
    assert len(conflicts) == 1
    assert conflicts[0].kind == KIND_NAME
    assert "cursor.exe" in conflicts[0].detail
    assert "Cursor" in conflicts[0].text


def test_nested_cmdline_keyword_is_reported() -> None:
    candidate = _rule("new", "新工具", cmdline_keywords=["codex-cli"])
    conflicts = find_conflicts(candidate, [_rule("codex", "Codex", cmdline_keywords=["codex"])])
    assert [item.kind for item in conflicts] == [KIND_CMD]


def test_nested_exe_keyword_is_reported() -> None:
    candidate = _rule("new", "新工具", exe_keywords=["trae"])
    conflicts = find_conflicts(candidate, [_rule("trae", "Trae", exe_keywords=["trae cn"])])
    assert [item.kind for item in conflicts] == [KIND_PATH]


def test_editing_skips_itself() -> None:
    rule = _rule("self", "自己", process_names=["a.exe"], cmdline_keywords=["a"])
    assert find_conflicts(rule, [rule]) != []
    assert find_conflicts(rule, [rule], ignore_id="self") == []


def test_unrelated_rules_pass() -> None:
    candidate = _rule("new", "新工具", process_names=["new.exe"], cmdline_keywords=["--serve"])
    assert find_conflicts(candidate, [_rule("other", "别家", process_names=["old.exe"])]) == []


def test_format_truncates_and_asks() -> None:
    candidate = _rule("new", "新工具", process_names=["a.exe"])
    rules = [_rule(f"r{index}", f"规则{index}", process_names=["a.exe"]) for index in range(7)]
    text = format_conflicts(find_conflicts(candidate, rules), limit=3)
    assert "7 处重叠" in text
    assert "另有 4 处" in text
    assert "仍要保存吗" in text


def test_short_keyword_does_not_count_as_substring() -> None:
    """2 字符的关键词（如 "ai"）几乎和任何命令行都「包含」，不该报冲突。"""
    candidate = _rule("new", "新工具", cmdline_keywords=["ai"])
    other = _rule("other", "别家", cmdline_keywords=["main.py --serve"])
    assert find_conflicts(candidate, [other]) == []


def test_exact_short_keyword_still_conflicts() -> None:
    candidate = _rule("new", "新工具", cmdline_keywords=["ai"])
    other = _rule("other", "别家", cmdline_keywords=["ai"])
    conflicts = find_conflicts(candidate, [other])
    assert [item.kind for item in conflicts] == [KIND_CMD]


def test_format_states_order_priority() -> None:
    candidate = _rule("new", "新工具", process_names=["a.exe"])
    rules = [_rule("r1", "规则一", process_names=["a.exe"])]
    text = format_conflicts(find_conflicts(candidate, rules))
    assert "谁在前谁生效" in text
    assert "第 1 条" in text
    assert "默认排在最后" in text


def test_format_empty_returns_empty() -> None:
    assert format_conflicts([]) == ""
