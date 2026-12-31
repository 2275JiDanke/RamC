"""AP86：帮助一步一图、键盘导航与可操作错误提示。"""

from __future__ import annotations

import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from app.core import help_guides, i18n
from app.ui import error_guidance
from app.ui.keyboard import (
    cycle_order,
    first_focusable,
    focus_widget,
    is_tab_focusable,
    next_index,
    set_tab_chain,
)

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def test_help_guides_four_locales_complete():
    assert help_guides.supported_locales() == ("zh-CN", "zh-TW", "en", "ja")
    art_keys = set(help_guides.STEP_ART_KEYS)
    for locale in help_guides.supported_locales():
        flows = help_guides.guide_flows(locale)
        assert len(flows) == 4
        keys = {flow.key for flow in flows}
        assert keys == {"clean", "rules", "disk", "rulepack"}
        for flow in flows:
            assert flow.title.strip() and flow.summary.strip()
            assert len(flow.steps) == 4
            for step in flow.steps:
                assert step.art in art_keys
                assert step.title.strip() and step.detail.strip()
                if locale == "en":
                    assert not _CJK.search(step.title + step.detail), step.title
        panel = help_guides.panel_text(locale)
        assert panel["title"].strip() and panel["hint"].strip()
        assert "{number}" in panel["step_label"]
        if locale == "en":
            assert not _CJK.search(panel["title"] + panel["hint"] + panel["step_label"])
    assert help_guides.guide_flow("zh-CN", "clean") is not None
    assert help_guides.guide_flow("zh-CN", "missing") is None
    assert help_guides.flow_for_section("zh-CN", 0).key == "clean"
    assert help_guides.flow_for_section("zh-CN", 4).key == "rules"
    assert help_guides.flow_for_section("zh-CN", 6).key == "rulepack"
    assert help_guides.flow_for_section("zh-CN", 1) is None


def test_render_step_art_every_key_and_fallback(config):
    from app.resources import help_art
    from app.ui import tokens as tk

    tokens = tk.Tokens(config)
    assert set(help_art.step_art_keys()) == set(help_guides.STEP_ART_KEYS)
    for key in help_guides.STEP_ART_KEYS:
        image = help_art.render_step_art(key, tokens, width=220, height=120)
        assert not image.isNull()
        assert (image.width(), image.height()) == (220, 120)
    fallback = help_art.render_step_art("no-such-art", tokens, width=120, height=80)
    assert not fallback.isNull()
    assert help_art.key_for_pack_confirm() in help_guides.STEP_ART_KEYS


def test_help_guide_panel_switches_flow_and_plain_text(qtbot, config):
    from app.ui import tokens as tk
    from app.ui.help_guides import GuideFlowButton, HelpGuidePanel

    tokens = tk.Tokens(config)
    panel = HelpGuidePanel(tokens)
    qtbot.addWidget(panel)
    panel.set_flows("zh-CN", tokens)
    assert len(panel.flow_buttons) == 4
    assert len(panel.step_cards) == 4
    assert len(panel.step_art_labels) == 4
    for label in panel.findChildren(QLabel):
        assert label.textFormat() == Qt.PlainText
    for art_label in panel.step_art_labels:
        pixmap = art_label.pixmap()
        assert pixmap is not None and not pixmap.isNull()
        assert not pixmap.toImage().isNull()
    panel.select_flow(2)
    assert panel.current_flow_index == 2
    assert panel.flow_buttons[2].isChecked()
    assert len(panel.step_detail_labels) == 4
    assert all(label.text().strip() for label in panel.step_detail_labels)
    button = panel.flow_buttons[2]
    assert isinstance(button, GuideFlowButton)
    spy = QSignalSpy(button.moveRequested)
    QTest.keyClick(button, Qt.Key_Right)
    assert spy.count() == 1 and spy.at(0)[0] == 3
    panel._focus_flow(3)
    assert panel.current_flow_index == 3
    panel.apply_theme()
    assert panel.flow_buttons and panel.step_art_labels
    panel.set_flows("en", tokens)
    for label in panel.findChildren(QLabel):
        assert not _CJK.search(label.text()), label.text()
    for flow_button in panel.flow_buttons:
        assert not _CJK.search(flow_button.text()), flow_button.text()


def test_help_page_has_guide_panel_and_escape_returns(main_window):
    window = main_window
    window._switch_page(3)
    page = window.help_page
    assert page.guide_panel.flow_buttons
    assert len(page.guide_panel.flows) == 4
    page._show_detail(0)
    assert page.stack.currentWidget() is page.detail_page
    page._escape_detail()
    assert page.stack.currentWidget() is page.cards_page
    page._escape_detail()
    assert page.stack.currentWidget() is page.cards_page


def test_keyboard_helpers(qtbot):
    assert next_index(0, 4, 1) == 1
    assert next_index(3, 4, 1) == 0
    assert next_index(0, 0, 1) is None
    assert cycle_order([0, 1, 4, 5, 2, 3], 0, 1) == 1
    assert cycle_order([0, 1, 4, 5, 2, 3], 0, -1) == 3
    assert cycle_order([0, 1, 4, 5, 2, 3], 3, 1) == 0
    assert cycle_order([], 2, 1) == 2

    host = QWidget()
    qtbot.addWidget(host)
    disabled = QPushButton("disabled", host)
    disabled.setEnabled(False)
    first = QPushButton("first", host)
    second = QPushButton("second", host)
    host.show()
    assert is_tab_focusable(first)
    assert not is_tab_focusable(disabled)
    assert first_focusable(host) is first
    assert set_tab_chain([first, second]) == 1
    assert focus_widget(first)


def test_nav_button_arrow_keys_emit_target(qtbot):
    from app.ui.components.nav import NavButton

    button = NavButton("gauge", "控制台")
    qtbot.addWidget(button)
    button.set_nav_position(1, 6)
    spy = QSignalSpy(button.navigateRequested)
    QTest.keyClick(button, Qt.Key_Down)
    QTest.keyClick(button, Qt.Key_Up)
    QTest.keyClick(button, Qt.Key_End)
    QTest.keyClick(button, Qt.Key_Home)
    assert [spy.at(i)[0] for i in range(spy.count())] == [2, 0, 5, 0]
    assert button.focusPolicy() == Qt.StrongFocus


def test_main_window_shortcuts_and_focus_targets(main_window, qtbot):
    window = main_window
    window.show()
    qtbot.wait(30)
    for key in ("F1", "Ctrl+Tab", "Ctrl+Shift+Tab", "Ctrl+F", "Ctrl+1", "Ctrl+6"):
        assert key in window._shortcut_map
        assert window._shortcut_map[key].objectName() == f"Shortcut_{key}"
    assert window._nav_page_order == [0, 1, 4, 5, 2, 3]
    window._on_nav_navigate(2)
    assert window.stack.currentIndex() == 4
    assert window.focusWidget() is window.nav_buttons[2]
    window._cycle_page(1)
    assert window.stack.currentIndex() == 5
    window._cycle_page(-1)
    assert window.stack.currentIndex() == 4
    window._switch_page(3, focus_page=True)
    assert window.stack.currentIndex() == 3
    window._focus_search()
    assert window.stack.currentIndex() == 0
    assert window.focusWidget() is window.dashboard.search


def test_error_guidance_contexts_complete_and_no_repeat():
    assert len(error_guidance.CONTEXTS) >= 18
    for locale in ("zh-CN", "zh-TW", "en", "ja"):
        for context in error_guidance.CONTEXTS:
            step = error_guidance.next_step(context, locale)
            assert step.strip()
            if locale == "en":
                assert not _CJK.search(step), (context, step)
        line = error_guidance.guide_line("export_failed", locale)
        prefix = error_guidance.next_step_prefix(locale).format(step="")
        assert line.startswith(prefix)
    first = error_guidance.with_next_step("写文件失败：拒绝访问", "export_failed", "zh-CN")
    assert "写文件失败：拒绝访问" in first
    assert first.count("下一步：") == 1
    again = error_guidance.with_next_step(first, "export_failed", "zh-CN")
    assert again.count("下一步：") == 1
    assert error_guidance.with_next_step("", "backup_failed", "zh-CN") == error_guidance.guide_line(
        "backup_failed", "zh-CN"
    )


def test_error_sites_append_next_step(monkeypatch, qtbot, config, main_window):
    from app.ui import dashboard as dashboard_mod
    from app.ui import rule_dialog as rule_dialog_mod

    captured = []

    class _FakeMessageBox:
        Yes = 1
        No = 0
        Ok = 2

        @staticmethod
        def information(_parent, _title, text):
            captured.append(("info", text))
            return _FakeMessageBox.Ok

        @staticmethod
        def warning(_parent, _title, text):
            captured.append(("warning", text))
            return _FakeMessageBox.Ok

    monkeypatch.setattr(dashboard_mod, "QMessageBox", _FakeMessageBox)
    dashboard = main_window.dashboard
    dashboard.statuses = []
    dashboard._export_scan()
    assert captured and "下一步：" in captured[-1][1]

    captured.clear()
    monkeypatch.setattr(rule_dialog_mod, "QMessageBox", _FakeMessageBox)
    dialog = rule_dialog_mod.RuleDialog()
    qtbot.addWidget(dialog)
    dialog.edt_name.setText("")
    dialog._on_accept()
    assert captured and captured[-1][0] == "warning"
    assert "下一步：" in captured[-1][1]

    disk_page = main_window.disk_page
    disk_page._on_scan_failed("boom")
    assert "下一步：" in disk_page.lbl_scan_note.text()
    startup_page = main_window.startup_page
    startup_page._on_scan_failed("boom")
    assert "下一步：" in startup_page.summary_hint.text()
