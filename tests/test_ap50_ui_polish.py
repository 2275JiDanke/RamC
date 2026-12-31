"""AP50 / v0.65.0：界面精修回归测试。

覆盖：玻璃滚动条 / 日夜切换 / 玻璃标签菜单 / 规则操作轮盘 / 侧栏选中对比度 /
说明页卡片挤开与全框详情 / 新增词条四语完整度 / 动态对话框四语探针。
"""

from __future__ import annotations

import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy

from app.core import i18n

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def test_ui_m_catalog_rows_complete_and_translated():
    from app.core.i18n_catalog_ui_m import ROWS

    assert len(ROWS) == 15
    for row in ROWS:
        assert len(row) == 4
        assert all(part.strip() for part in row), row
        assert not _CJK.search(row[2]), f"英文行仍含中文：{row[0]}"
    for index, locale in enumerate(("zh-CN", "zh-TW", "en", "ja")):
        i18n.set_language(locale)
        for row in ROWS:
            assert i18n.tr(row[0]) == row[index], (locale, row[0])


def test_daynight_toggle_states_and_accessibility(qtbot):
    from app.ui.components import DayNightToggle

    toggle = DayNightToggle(False)
    qtbot.addWidget(toggle)
    assert "深色" in toggle.accessibleName() and "浅色" in toggle.accessibleName()
    assert toggle.width() >= 40 and toggle.height() >= 20
    assert not toggle.grab().isNull()
    toggle.set_dark(True, animate=False)
    assert toggle._dark and toggle._pos == 1.0
    toggle.set_dark(False, animate=False)
    assert not toggle._dark and toggle._pos == 0.0


def test_titlebar_theme_button_is_daynight_toggle(main_window):
    from app.ui.components import DayNightToggle

    button = main_window.title_bar._theme_button
    assert isinstance(button, DayNightToggle)
    assert not button.grab().isNull()


def test_glass_scrollbar_in_settings_and_font_popup(main_window):
    from app.ui.components import GlassScrollBar

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    view_bar = page.cmb_font.view().verticalScrollBar()
    assert isinstance(view_bar, GlassScrollBar)
    assert view_bar.objectName() == "GlassScrollBar"
    bars = page.findChildren(GlassScrollBar)
    assert len(bars) >= 2
    # 后台 / 关闭动效时直接落终态，不启动定时器
    bar = bars[0]
    bar._hovered = True
    bar._on_activity_changed(False)
    assert bar._hover == 0.0 and bar._alpha == 0.55
    assert not bar._idle_timer.isActive()
    assert not bar.grab().isNull() or bar.maximum() <= bar.minimum()


def test_glass_tab_menu_preserves_segmented_contract(qtbot, main_window):
    from app.ui.components import GlassTabMenu

    menu = GlassTabMenu(["外观", "运行", "规则"], 0, icons=["sliders", "monitor", "edit"])
    qtbot.addWidget(menu)
    menu.show()
    assert menu.count() == 3
    assert menu.currentIndex() == 0
    spy = QSignalSpy(menu.changed)
    menu.setCurrentIndex(1, animate=False)
    assert menu.currentIndex() == 1
    assert menu._pos == 1.0
    menu.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            __import__("PySide6.QtCore", fromlist=["QEvent"]).QEvent.KeyPress,
            Qt.Key_End,
            Qt.NoModifier,
        )
    )
    assert menu.currentIndex() == 2
    assert spy.count() >= 1
    menu.retranslate()
    assert menu.count() == 3
    assert not menu.grab().isNull()

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert isinstance(page.seg_section, GlassTabMenu)


def test_sidebar_checked_focus_keeps_high_contrast_color():
    from app.ui import tokens as tk
    from app.ui.theme import build_stylesheet

    token = tk.current()
    css = build_stylesheet(token)
    selector = "QPushButton#NavItem:checked:focus {"
    start = css.find(selector)
    assert start >= 0
    block = css[start : css.find("}", start)]
    color_line = next((line for line in block.splitlines() if "color:" in line), "")
    assert token.on_accent.lower() in color_line.lower()

    focus_selector = "QPushButton#NavItem:focus {"
    focus_start = css.find(focus_selector)
    if focus_start >= 0:
        focus_block = css[focus_start : css.find("}", focus_start)]
        assert "color:" not in focus_block


def test_model_wheel_navigation_and_dialog_actions(qtbot, main_window):
    from app.ui import motion
    from app.ui.components import ModelWheel

    wheel = ModelWheel([("a", "甲"), ("b", "乙"), ("c", "丙")])
    qtbot.addWidget(wheel)
    wheel.resize(280, 240)
    wheel.show()
    assert wheel.count() == 3 and wheel.currentKey() == "a"
    spy = QSignalSpy(wheel.activated)
    wheel.setCurrentIndex(1, animate=False)
    assert wheel.currentKey() == "b"
    wheel.activate_current()
    assert spy.count() == 1 and spy.at(0)[0] == "b"
    assert not wheel.grab().isNull()

    monkey = pytest.MonkeyPatch()
    monkey.setattr(motion, "duration", lambda ms, ambient=False: 0)
    try:
        window = main_window
        window._switch_page(2)
        page = window._settings_page
        assert page.btn_rule_wheel.objectName() == "ConsoleSecondary"
        dialog = page._make_rule_action_wheel_dialog()
        assert dialog.rule_wheel.currentKey() == "add"
        assert len(dialog.rule_button_map) == 14
        assert "add" in dialog.rule_button_map and "reset" in dialog.rule_button_map
        assert dialog.rule_wheel.count() == 14
        assert dialog.windowTitle() == "规则操作轮盘"
    finally:
        monkey.undo()


def test_help_card_strip_hover_choose_and_back(qtbot, monkeypatch):
    from app.ui import motion
    from app.ui import tokens as tk
    from app.ui.help import HelpPage

    monkeypatch.setattr(motion, "duration", lambda ms, ambient=False: 0)
    page = HelpPage(tk.current())
    qtbot.addWidget(page)
    page.resize(1280, 860)
    page.show()
    qtbot.wait(60)

    strip = page.strip
    assert strip.height() <= tk.current().sp(460)
    assert strip.height() >= tk.current().sp(420)
    weights = strip._hover_targets(2)
    assert weights[2] > weights[0] * 1.8

    strip._hover = 2
    strip._animate_to(weights, 0)
    assert strip._weights[2] > strip._weights[0]

    spy = QSignalSpy(strip.chosen)
    strip._choose(2)
    assert spy.count() == 1 and spy.at(0)[0] == 2
    assert page.stack.currentWidget() is page.detail_page
    assert page._detail_index == 2
    assert page.lbl_detail_title.text() == page._sections[2].title
    assert page.btn_back.objectName() == "ConsoleSecondary"
    assert "层级" in page.lbl_detail_title.text()

    page.btn_back.click()
    assert page.stack.currentWidget() is page.cards_page
    assert page._detail_index == -1
    assert strip._weights[0] == pytest.approx(1.0 / len(strip._sections), abs=0.02)


def test_help_sections_four_locales_have_localized_content():
    from app.ui import tokens as tk
    from app.ui.help import build_help_sections

    token = tk.current()
    for locale in ("zh-CN", "zh-TW", "en", "ja"):
        i18n.set_language(locale)
        sections = build_help_sections(locale, token)
        assert len(sections) == 8, locale
        for index, section in enumerate(sections):
            assert section.number == f"{index + 1:02d}"
            assert section.title.strip() and section.summary.strip() and section.html.strip()
        if locale == "en":
            for section in sections:
                assert not _CJK.search(section.title), section.title
                assert not _CJK.search(section.summary), section.summary
                assert not _CJK.search(section.html), section.title


def test_help_page_english_has_no_cjk(qtbot, monkeypatch):
    from PySide6.QtWidgets import QAbstractButton, QLabel

    from app.ui import motion
    from app.ui import tokens as tk
    from app.ui.accessibility import apply_ui_support
    from app.ui.help import HelpPage

    monkeypatch.setattr(motion, "duration", lambda ms, ambient=False: 0)
    i18n.set_language("en")
    page = HelpPage(tk.current())
    qtbot.addWidget(page)
    apply_ui_support(page)
    page.resize(1280, 860)
    page.show()
    qtbot.wait(40)
    for widget in page.findChildren(QLabel) + page.findChildren(QAbstractButton):
        text = widget.text() if hasattr(widget, "text") else ""
        if text:
            assert not _CJK.search(text), f"英文说明页含中文：{text}"


@pytest.mark.parametrize("locale", ["zh-CN", "zh-TW", "en", "ja"])
def test_dynamic_dialogs_four_locale_probe(qtbot, config, locale):
    from PySide6.QtWidgets import QAbstractButton, QLabel, QLineEdit

    from app.ui.accessibility import apply_ui_support
    from app.ui.disk_page import DiskCleanConfirmDialog
    from app.ui.ignore_dialog import IgnoreListDialog
    from app.ui.report_dialog import ReportDialog
    from app.ui.rule_dialog import RuleDialog
    from app.ui.rule_template_dialog import RuleTemplateDialog
    from app.ui.rule_tester import RuleTesterDialog
    from app.ui.rule_wizard import RuleWizardDialog
    from app.ui.scan_compare_dialog import ScanCompareDialog
    from app.ui.settings_dialogs import CleanupSkipDialog, ProtectListDialog

    i18n.set_language(locale)
    factories = [
        lambda: CleanupSkipDialog(config),
        lambda: ProtectListDialog(config),
        lambda: IgnoreListDialog([]),
        lambda: RuleDialog(),
        lambda: RuleWizardDialog([]),
        lambda: RuleTemplateDialog(),
        lambda: RuleTesterDialog([]),
        lambda: ScanCompareDialog(),
        lambda: ReportDialog(config),
        lambda: DiskCleanConfirmDialog(2, 3 * 1024 * 1024, ["用户临时文件"], 7),
    ]
    for index, factory in enumerate(factories):
        dialog = factory()
        qtbot.addWidget(dialog)
        apply_ui_support(dialog)
        texts = [dialog.windowTitle()]
        texts.extend(w.text() for w in dialog.findChildren(QLabel) if w.text())
        texts.extend(w.text() for w in dialog.findChildren(QAbstractButton) if w.text())
        texts.extend(
            w.placeholderText() for w in dialog.findChildren(QLineEdit) if w.placeholderText()
        )
        assert all(text.strip() for text in texts if text is not None)
        if locale == "en":
            for text in texts:
                if text:
                    assert not _CJK.search(text), (
                        f"英文对话框 {type(dialog).__name__} #{index} 含中文：{text}"
                    )
        if index == len(factories) - 1:
            # 磁盘清理确认框的动态标题 / 摘要 / 说明必须跟随语言
            title = next(
                w.text() for w in dialog.findChildren(QLabel) if w.objectName() == "CardTitle"
            )
            if locale == "en":
                assert title == "Clean up the 2 selected files?"
            elif locale == "zh-TW":
                assert "確認清理選取的 2 個檔案" in title
            elif locale == "ja":
                assert "選択した 2 ファイル" in title
            else:
                assert "确认清理选中的 2 个文件" in title
