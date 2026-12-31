"""AP49 / v0.64.0：UI 重构回归测试（语言一键应用 / 潮汐仪表 / 翻面开关 /
DawnBadge 角标 / GooeyNavDock 粘滞导航 / 规则动作坞 / 控制台圆角按钮）。"""

from __future__ import annotations

import pytest

from app.core import i18n


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def test_language_apply_retranslates_without_restart(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    # 初始为简体中文
    assert "控制台" in [b.text() for b in window.nav_buttons]
    assert page.header.title.text() == "设置"

    en_index = page.cmb_language.findData("en")
    page.cmb_language.setCurrentIndex(en_index)
    page._apply_language()
    assert i18n.current_locale() == "en"
    assert window.config.get("ui.language") == "en"
    assert page.header.title.text() == "Settings"
    assert "Console" in [b.text() for b in window.nav_buttons]
    assert "设置" not in [b.text() for b in window.nav_buttons]

    zh_index = page.cmb_language.findData("zh-CN")
    page.cmb_language.setCurrentIndex(zh_index)
    page._apply_language()
    assert i18n.current_locale() == "zh-CN"
    assert page.header.title.text() == "设置"
    assert "控制台" in [b.text() for b in window.nav_buttons]
    assert "Console" not in [b.text() for b in window.nav_buttons]


def test_language_apply_button_exists_next_to_combo(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page.btn_lang_apply.text() == "应用"
    assert page.btn_lang_apply.isEnabled()
    assert "无需重启" in page.btn_lang_apply.toolTip()


def test_memory_gauge_default_and_tide_style(main_window):
    window = main_window
    assert window.config.get("ui.memory_gauge") == "ring"
    assert window.dashboard.gauge.gauge_style() == "ring"
    window.config.set("ui.memory_gauge", "tide")
    window._apply_theme()
    assert window.dashboard.gauge.gauge_style() == "tide"
    # 潮汐渲染不能抛异常
    window.dashboard.gauge.setFixedSize(150, 150)
    window.dashboard.gauge.set_value(64.0, animate=False)
    pixmap = window.dashboard.gauge.grab()
    assert not pixmap.isNull()
    assert pixmap.width() == 150


def test_memory_gauge_setting_present_in_appearance(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page.seg_memory_gauge.count() == 2
    assert page.seg_memory_gauge.currentIndex() == 0
    page.seg_memory_gauge.setCurrentIndex(1)
    page.seg_memory_gauge.changed.emit(1)
    assert window.config.get("ui.memory_gauge") == "ring"
    assert page._apply_appearance_draft() is True
    assert window.config.get("ui.memory_gauge") == "tide"


def test_rules_action_dock_groups_and_collapses_file_actions(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    page._switch_section(2)
    dock = page.rules_action_dock
    assert dock.objectName() == "GlassToolbar"
    assert page.btn_rule_import_menu.objectName() == "ConsoleSecondary"
    assert page.btn_rule_export_menu.objectName() == "ConsoleSecondary"
    import_labels = [a.text() for a in page.btn_rule_import_menu.menu().actions()]
    export_labels = [a.text() for a in page.btn_rule_export_menu.menu().actions()]
    assert import_labels == ["导入模板", "导入规则包", "重载 rules.json", "恢复内置规则"]
    assert export_labels == ["导出 rules.json", "导出模板", "导出规则包"]
    # 原按钮对象仍保留（逻辑与测试兼容），但不再占据可见动作区
    assert page.btn_export_pack.text() == "导出规则包"
    assert page.btn_import_pack.text() == "导入规则包"
    assert page._hidden_rule_actions.isHidden()


def test_console_buttons_are_always_rounded_in_stylesheet(main_window):
    from app.ui import tokens as tk
    from app.ui.theme import build_stylesheet

    css = build_stylesheet(tk.current())
    for selector in (
        "QPushButton#ConsolePrimary {",
        "QPushButton#ConsolePrimary:disabled {",
        "QPushButton#ConsoleSecondary {",
        "QPushButton#ConsoleSecondary:hover {",
        "QPushButton#ConsoleSecondary:disabled {",
        "QPushButton#ConsoleGhost {",
        "QPushButton#ConsoleGhost:hover {",
    ):
        start = css.find(selector)
        assert start >= 0, selector
        block = css[start : css.find("}", start)]
        assert "border-radius" in block, selector
        assert "999px" not in block, selector
    # 实测像素：启用态的「清理选中」左上角必须已被圆角裁掉，不能再是直角描边
    button = main_window.dashboard.btn_selected
    button.setEnabled(True)
    image = button.grab().toImage()
    corner = image.pixelColor(0, 0).name().lower()
    assert corner not in ("#d4d4d8", "#e5e5e8")


def test_dawn_badge_counts_and_clear(qtbot, monkeypatch):
    from app.ui import motion
    from app.ui import tokens as tk
    from app.ui.components import DawnBadge

    token = tk.current()
    monkeypatch.setattr(token, "motion_level", "full")
    monkeypatch.setattr(token, "animations", True)
    motion.hub.set_foreground(True)
    badge = DawnBadge()
    qtbot.addWidget(badge)
    badge.set_count(3, animate=False)
    assert badge.text() == "3"
    assert not badge.isHidden()
    badge.set_count(120, animate=False)
    assert badge.text() == "99+"
    badge.set_count(0, animate=False)
    assert badge.isHidden()
    motion.hub.set_foreground(True)


def test_gooey_nav_dock_follows_page_switch(main_window):
    window = main_window
    dock = window.nav_dock
    assert dock._current == 0
    window._switch_page(2)
    assert window.nav_buttons[dock._current].isChecked()
    assert window.nav_buttons[dock._current].text() == "设置"
    window._switch_page(5)
    assert window.nav_buttons[dock._current].isChecked()
    assert window.nav_buttons[dock._current].text() == "磁盘清理"
    # 后台 / 关闭动效时直接落终态
    dock._on_motion_changed(False)
    assert dock._t == 1.0


def test_flip_knob_switch_states(qtbot):
    from app.ui.components import Switch

    switch = Switch(False)
    qtbot.addWidget(switch)
    assert not switch.isChecked()
    switch.setChecked(True, animate=False)
    assert switch.isChecked()
    switch.toggle()
    assert not switch.isChecked()
    assert not switch.grab().isNull()
