"""规则试算：纯函数决定「会归到谁」，UI 只负责显示。"""

from __future__ import annotations

from app.core.rule_check import check_process

RULES = [
    {
        "id": "doubao",
        "name": "豆包",
        "enabled": True,
        "process_names": ["Doubao.exe"],
        "cmdline_keywords": ["doubao"],
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "enabled": True,
        "cmdline_keywords": ["cursor-agent"],
        "exclude_keywords": ["--server"],
    },
    {
        "id": "trae",
        "name": "Trae",
        "enabled": True,
        "cmdline_keywords": ["trae"],
    },
    {
        "id": "off",
        "name": "已停用的工具",
        "enabled": False,
        "process_names": ["off.exe"],
    },
]


def test_process_name_hit_explains_reason() -> None:
    result = check_process(RULES, "Doubao.exe")
    assert result.hit
    assert result.rule_name == "豆包"
    assert result.reason == "进程名 Doubao.exe"


def test_cmdline_hit_uses_boundary_matching() -> None:
    hit = check_process(RULES, "node.exe", "node cursor-agent run")
    assert hit.rule_name == "Cursor"
    assert hit.reason == "关键字 cursor-agent"

    # trae 不能被更长的单词包住：traefik.exe 不应归到 Trae
    assert not check_process(RULES, "x.exe", "traefik.exe").hit
    assert check_process(RULES, "x.exe", "trae run").rule_name == "Trae"


def test_exclude_keyword_blocks_rule() -> None:
    result = check_process(RULES, "node.exe", "cursor-agent --server")
    assert not result.hit
    assert result.disabled_rule_name == ""
    assert "不会命中" not in result.reason


def test_disabled_rule_is_reported_separately() -> None:
    result = check_process(RULES, "off.exe")
    assert not result.hit
    assert result.disabled_rule_name == "已停用的工具"
    assert result.disabled_reason == "进程名 off.exe"


def test_keep_hint_is_attached_even_without_rule_hit() -> None:
    result = check_process(RULES, "msedgewebview2.exe")
    assert result.keep_hint
    assert "WebView" in result.keep_hint


def test_blank_input_is_not_a_hit() -> None:
    result = check_process(RULES, "  ", "")
    assert not result.hit
    assert result.keep_hint == ""
