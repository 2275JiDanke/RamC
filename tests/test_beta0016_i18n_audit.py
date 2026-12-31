"""beta0.0.16（AP-181）：四语言全量审计、动态拼接与关键流程回归。"""

from __future__ import annotations

import re
from types import SimpleNamespace

from app.core import i18n, i18n_audit, outcome
from app.core.config import Config

_CJK = re.compile(r"[\u4e00-\u9fff]")
_ALLOWED_NATIVE = {
    "简体中文 (Simplified Chinese)",
    "繁體中文 (Traditional Chinese)",
    "日本語 (Japanese)",
    "简体中文",
    "繁體中文",
    "日本語",
}
_LOCALES = ("zh-CN", "zh-TW", "en", "ja")


def test_i18n_audit_is_clean_and_new_rows_are_complete() -> None:
    report = i18n_audit.audit_repository()
    assert report["ok"] is True, report.get("issues", [])[:5]
    assert report["issue_count"] == 0
    from app.core import i18n_catalog_ui_at as shard

    for row in shard.ROWS:
        assert len(row) == 4
        assert all(str(part).strip() for part in row), row
        assert not _CJK.search(row[2]), row[2]


def test_join_list_uses_locale_specific_separator() -> None:
    expected = {"zh-CN": "、", "zh-TW": "、", "en": ", ", "ja": "、"}
    for locale in _LOCALES:
        i18n.set_language(locale)
        assert i18n.list_separator() == expected[locale]
        assert i18n.join_list(["A", "B", "C"]) == expected[locale].join(["A", "B", "C"])
        assert i18n.join_list([]) == ""


def test_dynamic_joined_messages_are_translated_in_english() -> None:
    i18n.set_language("en")
    joined = i18n.tr("已保护：{names}", names=i18n.join_list(["A", "B"]))
    assert joined == "Protected: A, B"
    skipped = i18n.tr(
        "已跳过：{names}（在一键优化跳过名单）",
        names=i18n.join_list(["A", "B"]),
    )
    assert skipped == "Skipped: A, B (in the one-click cleanup skip list)"
    assert not _CJK.search(joined + skipped)


def test_outcome_skip_explanation_uses_localized_list_in_english() -> None:
    i18n.set_language("en")
    out = outcome.Outcome(
        ts=0.0,
        freed_mb=0.0,
        dropped_mb=0.0,
        rebound_mb=0.0,
        drop_pct=None,
        refaults=0,
        io_mb=0.0,
        verdict=outcome.VERDICT_EMPTY,
        title="x",
        explanation="x",
        suggestion="x",
        skipped_names=("Alpha", "Beta"),
    )
    text = outcome.skip_explanation(out)
    assert text == "Skipped: Alpha, Beta (in the one-click cleanup skip list)"
    assert not _CJK.search(text)


def test_welcome_dialog_retranslates_across_four_locales(qtbot, tmp_path) -> None:
    from app.ui.welcome_dialog import STEPS, WelcomeDialog

    cfg = Config(str(tmp_path / "config.json"))
    dialog = WelcomeDialog(cfg, scene_recommender=lambda _c: "study")
    qtbot.addWidget(dialog)
    seen_titles = {}
    for locale in _LOCALES:
        i18n.set_language(locale)
        dialog.stack.setCurrentIndex(0)
        dialog.retranslate()
        title = dialog.lbl_title.text()
        seen_titles[locale] = title
        assert title == i18n.tr("欢迎使用 {name}", name="RamC")
        assert dialog.lbl_step.text() == i18n.tr(
            "第 {index} 步 / 共 {total} 步 · {title}",
            index=1,
            total=len(STEPS),
            title=i18n.tr(STEPS[0].title),
        )
        for widget in (dialog.lbl_intro, dialog.btn_back, dialog.btn_skip, dialog.btn_next):
            text = widget.text()
            if locale == "en":
                assert not _CJK.search(text), text
        for index in range(dialog.stack.count()):
            dialog.stack.setCurrentIndex(index)
            dialog.retranslate()
            if locale == "en":
                assert not _CJK.search(dialog.lbl_step.text()), dialog.lbl_step.text()
                for label, _source in dialog._static_labels:
                    text = label.text()
                    if text not in _ALLOWED_NATIVE:
                        assert not _CJK.search(text), text
                for button, _source in dialog._static_buttons:
                    text = button.text()
                    if text not in _ALLOWED_NATIVE:
                        assert not _CJK.search(text), text
    assert seen_titles["zh-CN"] != seen_titles["zh-TW"]
    assert seen_titles["zh-CN"] != seen_titles["ja"]


def test_main_window_live_language_switch_updates_dashboard_and_tray(main_window, qtbot) -> None:
    win = main_window
    raw_labels = getattr(win.dashboard, "_onboard_step_labels", [])
    assert len(raw_labels) == 3
    labels = [label for label, _headline, _detail in raw_labels]
    i18n.set_language("zh-CN")
    win._on_language_applied()
    assert any(_CJK.search(label.text()) for label in labels)

    i18n.set_language("en")
    win._on_language_applied()
    qtbot.wait(20)
    for label in labels:
        assert label.text()
        assert not _CJK.search(label.text()), label.text()

    menu_texts = [
        action.text() for action in win.tray_controller._menu.actions() if not action.isSeparator()
    ]
    assert menu_texts
    assert not any(_CJK.search(text) for text in menu_texts), menu_texts
    assert win.dashboard._onboard_step_labels is raw_labels
    assert raw_labels[0][0] is labels[0]
    captured: list[str] = []
    win.tray_controller.tray = SimpleNamespace(setToolTip=captured.append)
    try:
        win.tray_controller.set_scan_summary(2, 8, 512.0, 5, 128.0)
        win.tray_controller.set_guard_status(SimpleNamespace(state="active", mode="global"))
        assert captured
        assert not _CJK.search(captured[-1]), captured[-1]
    finally:
        win.tray_controller.tray = None


def test_settings_key_flows_are_translated_in_english(qtbot, tmp_path) -> None:
    from app.ui.i18n_ui import translate_widget_tree
    from app.ui.settings import SettingsPage

    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    i18n.set_language("en")
    translate_widget_tree(page)
    page.refresh_language_labels()
    page.retranslate_dynamic()

    assert page.search_edit.placeholderText() == i18n.tr("搜索设置（Ctrl+F）")
    assert not _CJK.search(page.search_edit.placeholderText())
    assert not _CJK.search(page.lbl_mcp_mode.text()), page.lbl_mcp_mode.text()
    for button in (
        page.btn_mcp_copy_claude,
        page.btn_mcp_copy_cursor,
        page.btn_mcp_copy_vscode,
    ):
        assert not _CJK.search(button.text()), button.text()

    for combo in (page.cmb_boot_delay,):
        assert combo.count() > 0
        for index in range(combo.count()):
            text = combo.itemText(index)
            assert text
            assert not _CJK.search(text), text
