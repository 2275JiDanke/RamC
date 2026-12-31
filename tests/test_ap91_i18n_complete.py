"""AP91：四语目录审计、动态文案补齐与帮助正文无中文回退。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_CJK = re.compile(r"[\u4e00-\u9fff]")
_KANA = re.compile(r"[\u3040-\u30ff]")
_SIMPLIFIED_ONLY = set(
    "简扫选设录权规还这为个时说话实际应务单双云端络错误发现价趋势结论证据议档导读页签删库费击尽优静"
)


def test_audit_repository_is_clean():
    from app.core import i18n_audit

    report = i18n_audit.audit_repository(_ROOT)
    assert report["ok"] is True, report["issues"][:5]
    assert report["issue_count"] == 0
    assert report["stats"]["catalog_keys"] >= 1700
    assert report["stats"]["literal_calls"] >= 800


def test_audit_catalog_detects_missing_empty_and_placeholder_problems():
    from app.core import i18n_audit

    broken = {
        "缺失": {"zh-TW": "遺失", "en": "missing"},
        "空值": {"zh-TW": " ", "en": "ok", "ja": "ok"},
        "占位符": {"zh-TW": "{n} 項", "en": "{count} items", "ja": "{n} 件"},
        "{bad": {"zh-TW": "{bad", "en": "x", "ja": "x"},
    }
    issues = i18n_audit.audit_catalog(broken)
    codes = {issue.code for issue in issues}
    assert "missing_locale" in codes
    assert "empty_value" in codes
    assert "placeholder_mismatch" in codes
    assert "format_syntax" in codes


def test_audit_shard_conflicts_and_placeholders():
    from app.core import i18n_audit

    conflicts = i18n_audit.audit_ui_shard_conflicts(
        (
            ("甲", "甲", "A", "A"),
            ("甲", "甲", "B", "A"),
            ("乙", "乙", "B", "B"),
        )
    )
    assert len(conflicts) == 1
    assert conflicts[0].code == "conflicting_duplicate"
    assert i18n_audit.extract_placeholders("值 {n} 与 {name}") == ("n", "name")
    assert i18n_audit.extract_placeholders("{bad") is None


def test_new_dynamic_catalog_entries_cover_four_locales():
    from app.core import i18n

    keys = (
        "限时跳过 7 天",
        "{count} / {max} 条",
        "\u3000显示 {n} 条",
        "失败",
        "保存失败",
        " · 本轮淘汰 {n} 条",
    )
    for key in keys:
        entry = i18n.CATALOG[key]
        assert entry["zh-TW"].strip() and entry["en"].strip() and entry["ja"].strip()
    i18n.set_language("en")
    try:
        assert i18n.tr("限时跳过 7 天") == "Skip for 7 days"
        assert i18n.tr("{count} / {max} 条", count=2, max=10) == "2 / 10 entries"
        assert i18n.tr("保存失败") == "Save failed"
    finally:
        i18n.set_language("zh-CN")


def test_help_sections_zh_tw_and_ja_no_simplified_fallback():
    from app.core import i18n
    from app.ui import tokens as tk
    from app.ui.help import build_help_sections

    token = tk.current()
    try:
        for locale in ("zh-CN", "zh-TW", "en", "ja"):
            i18n.set_language(locale)
            sections = build_help_sections(locale, token)
            assert len(sections) == 8, locale
            for section in sections:
                assert section.title.strip()
                assert section.summary.strip()
                assert section.html.strip()
            if locale == "en":
                for section in sections:
                    assert not _CJK.search(section.html), section.title
            elif locale == "ja":
                for section in sections:
                    assert _KANA.search(section.html), section.title
                    assert "簡體中文" not in section.html
            elif locale == "zh-TW":
                for section in sections:
                    assert not (set(section.html) & _SIMPLIFIED_ONLY), section.title
                    assert "簡體中文" not in section.html
    finally:
        i18n.set_language("zh-CN")


def test_help_has_locale_specific_guide_flow_for_key_sections():
    from app.core import i18n
    from app.ui import tokens as tk
    from app.ui.help import build_help_sections

    token = tk.current()
    try:
        for locale, flow_word in (("zh-TW", "快速清理"), ("ja", "クイック")):
            i18n.set_language(locale)
            sections = build_help_sections(locale, token)
            assert flow_word in sections[0].html
    finally:
        i18n.set_language("zh-CN")


def test_message_box_dynamic_prompts_are_localized():
    from app.core import i18n
    from app.ui.i18n_ui import _translate_message_args

    i18n.set_language("en")
    try:
        items, kwargs = _translate_message_args(
            (None, "导出完成", "已导出 3 天到：\nC:\\out.csv"), {}
        )
        assert items[1] == "Export complete"
        assert items[2].startswith("Exported")
        assert "C:\\out.csv" in items[2]
        items, kwargs = _translate_message_args(
            (), {"title": "没有可导出的规则", "text": "请先添加至少一条自定义规则，再导出规则包。"}
        )
        assert kwargs["title"] == "No rules to export"
        assert kwargs["text"].startswith("Add at least one custom rule")
        assert items == []
    finally:
        i18n.set_language("zh-CN")


def test_message_box_static_literals_are_all_in_catalog():
    import ast

    from app.core import i18n

    missing = []
    for path in sorted((_ROOT / "app" / "ui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("information", "warning", "critical", "question")
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "QMessageBox"
            ):
                continue
            for arg in node.args[1:3]:
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and _CJK.search(arg.value)
                    and arg.value not in i18n.CATALOG
                ):
                    missing.append((path.name, node.lineno, arg.value[:80]))
    assert not missing, missing


def test_i18n_audit_cli_json():
    result = subprocess.run(
        [sys.executable, str(_ROOT / "tools" / "i18n_audit.py"), "--json"],
        cwd=str(_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["schema"] == "ramc/i18n-audit"
    assert payload["ok"] is True
    assert payload["issue_count"] == 0
