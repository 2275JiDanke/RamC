"""AP48 / v0.63.3：设置页全分区、四语目录与动态文案回归测试。"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLabel,
    QTableWidget,
    QWidget,
)

from app.core import i18n

_CJK = re.compile(r"[\u4e00-\u9fff]")
_ROOT = Path(__file__).resolve().parents[1]
# 语言下拉里的原生名与内置规则中的中文产品品牌名属于专有名词，不做翻译
_ALLOWED_LITERALS = {
    "简体中文 (Simplified Chinese)",
    "繁體中文 (Traditional Chinese)",
    "日本語 (Japanese)",
    "通义灵码",
    "文心快码 Comate",
    "腾讯元宝",
    "豆包",
}


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def _missing_tr_keys(locale: str) -> list[str]:
    i18n.set_language(locale)
    missing: list[str] = []
    for folder in ("app/ui", "app/core"):
        for path in (_ROOT / folder).glob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr != "tr" or not node.args:
                    continue
                first = node.args[0]
                if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
                    continue
                key = first.value
                if _CJK.search(key) and i18n.tr(key) == key:
                    missing.append(f"{path.name}: {key[:40]}")
    return missing


def test_all_i18n_tr_keys_have_english_translation():
    assert _missing_tr_keys("en") == []


def test_doctor_conclusions_translated_to_english():
    from app.core import doctor

    i18n.set_language("en")
    checks = doctor.diagnose(
        doctor.Inputs(
            is_admin=False,
            scan_ok=True,
            scan_ms=12.0,
            agent_count=2,
            reclaimable_mb=120.0,
            memory_percent=91.0,
            total_mb=16000.0,
            available_mb=1440.0,
            working_total_mb=300.0,
            private_total_mb=500.0,
            rules_total=5,
            rules_enabled=5,
            skip_count=1,
            protected_extra=2,
            schedule_enabled=True,
            history_count=3,
            median_drop_pct=30.0,
        )
    )
    text = (
        doctor.summary_text(checks)
        + "\n"
        + "\n".join(f"{c.title} {c.why} {c.next_step}" for c in checks)
    )
    assert not _CJK.search(text)
    assert "Administrator privileges" in text or "Standard privileges" in text


def test_schedule_hint_translated_to_english_and_japanese():
    from datetime import datetime

    from app.core import schedule_task
    from app.core.schedule import next_run_hint

    i18n.set_language("en")
    hint = next_run_hint(
        datetime(2026, 12, 19, 8, 30),
        enabled=True,
        times=("09:00", "22:00"),
        idle_min=15,
        last_ts=0.0,
        last_slot="",
        cooldown_min=60,
        weekdays_only=False,
        on_battery=False,
        skip_on_battery=True,
        skip_date="",
    )
    assert not _CJK.search(hint)
    assert "Next expected" in hint
    text, ready = schedule_task.describe(True, ["09:00"], False, False)
    assert ready is False
    assert not _CJK.search(text)

    i18n.set_language("ja")
    hint_ja = next_run_hint(
        datetime(2026, 12, 19, 8, 30),
        enabled=True,
        times=("09:00",),
        last_ts=0.0,
        last_slot="",
        idle_min=0,
        cooldown_min=60,
        weekdays_only=False,
        on_battery=False,
        skip_on_battery=True,
        skip_date="",
    )
    assert "次回予定" in hint_ja


def _collect_texts(root: QWidget) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for widget in [root] + root.findChildren(QWidget):
        if hasattr(widget, "_source_text") and hasattr(widget, "_text"):
            out.append((type(widget).__name__, widget._text))
        if isinstance(widget, (QLabel, QAbstractButton)):
            text = widget.text()
            if text:
                out.append((type(widget).__name__, text))
        elif isinstance(widget, QComboBox):
            for idx in range(widget.count()):
                out.append(("QComboBox", widget.itemText(idx)))
        elif isinstance(widget, QTableWidget):
            for col in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(col)
                if item is not None and item.text():
                    out.append(("Header", item.text()))
            for row in range(widget.rowCount()):
                for col in range(widget.columnCount()):
                    item = widget.item(row, col)
                    if item is not None and item.text():
                        out.append(("Cell", item.text()))
    return out


def test_settings_all_sections_have_no_english_residual_chinese(main_window):
    from app.ui.accessibility import apply_ui_support

    page = main_window.settings_page
    i18n.set_language("en")
    apply_ui_support(page)
    assert page.header.title.text() == "Settings"

    for index in range(page.pages.count()):
        scroll = page.pages.widget(index)
        for kind, text in _collect_texts(scroll):
            if text in _ALLOWED_LITERALS:
                continue
            # 启动项指向的真实 exe 路径里可能含用户目录的中文；这是路径而非界面文案
            if "Registered:" in text and "RamC" in text:
                continue
            assert not _CJK.search(text), f"section {index} {kind}: {text[:80]}"
