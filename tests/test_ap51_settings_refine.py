"""AP51 / v0.65.1：设置页 UI 二次精修回归测试。

覆盖：外观实时预览画布与摘要联动 / 透明分区导航 / 四张分组卡与窄列堆叠行 /
运行子页摘要随页签切换 / 卡片末行去底线 / 新词条四语完整度 / 英文动态摘要无残留中文。
"""

from __future__ import annotations

import re

import pytest

from app.core import i18n

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def test_ui_n_catalog_rows_complete_and_translated():
    from app.core.i18n_catalog_ui_n import ROWS

    assert len(ROWS) == 16
    for row in ROWS:
        assert len(row) == 4
        assert all(part.strip() for part in row), row
        assert not _CJK.search(row[2]), f"英文行仍含中文：{row[0]}"
    for index, locale in enumerate(("zh-CN", "zh-TW", "en", "ja")):
        i18n.set_language(locale)
        for row in ROWS:
            assert i18n.tr(row[0]) == row[index], (locale, row[0])


def test_settings_navigation_is_single_transparent_row(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    assert page._section_toolbar.objectName() == "SettingsNavRow"
    assert page.seg_section.parentWidget() is page._section_toolbar
    assert not page._section_toolbar.findChildren(
        type(page._section_toolbar), "GlassToolbar"
    )
    runtime_row = page.seg_runtime.parentWidget()
    assert runtime_row is not None
    assert runtime_row.objectName() == "SettingsSubNavRow"


def test_runtime_tab_hint_updates_with_tab(main_window):
    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    assert page.lbl_runtime_hint.text() == "窗口行为、扫描性能与场景避让"
    page.seg_runtime.setCurrentIndex(1, animate=False)
    page._switch_runtime_tab(1)
    assert page.lbl_runtime_hint.text() == "扫描频率、内存告警与提醒冷却"
    page.seg_runtime.setCurrentIndex(3, animate=False)
    page._switch_runtime_tab(3)
    assert page.lbl_runtime_hint.text() == "配置备份、自检、诊断包与软件更新"


def test_appearance_split_into_four_cards_with_icons(main_window):
    from PySide6.QtWidgets import QLabel

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    page.seg_section.setCurrentIndex(0, animate=False)
    page._switch_section(0)
    appearance = page.pages.widget(0)
    titles = {label.text() for label in appearance.findChildren(QLabel, "CardTitle")}
    assert {"主题与配色", "字体与排版", "界面与动效", "语言与重置"} <= titles
    # 四张外观卡都带图标徽标；标题仍保留 CardTitle 对象名兼顾既有测试
    icons = appearance.findChildren(QLabel, "CardIcon")
    assert len(icons) >= 4
    assert all(not icon.pixmap().isNull() for icon in icons)


def test_wide_segmented_rows_use_stacked_layout(main_window):
    from app.ui.components import SettingRow

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None

    def _row_of(widget):
        parent = widget.parentWidget()
        while parent is not None and not isinstance(parent, SettingRow):
            parent = parent.parentWidget()
        return parent

    for control in (page.seg_memory_gauge, page.seg_motion, page.cmb_language):
        row = _row_of(control)
        assert isinstance(row, SettingRow)
        assert row._stacked is True
    # 左列能放下的行仍保持左右排布，密度行在「字体与排版」卡里
    density_row = _row_of(page.seg_density)
    assert isinstance(density_row, SettingRow)
    assert density_row._stacked is False


def test_appearance_preview_exists_and_reacts(main_window):
    from app.ui.settings_appearance import AppearancePreviewCanvas

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    page.seg_section.setCurrentIndex(0, animate=False)
    page._switch_section(0)
    assert isinstance(page._preview_canvas, AppearancePreviewCanvas)
    assert page._preview_canvas.width() >= 200
    assert not page._preview_canvas.grab().isNull()
    assert page.lbl_preview_title.text() == "浅色 · 墨白"
    assert "环形" in page.lbl_preview_meta.text()
    assert "系统字体" in page.lbl_preview_meta.text()

    old_mode = window.config.get("ui.theme_mode", "light")
    old_gauge = window.config.get("ui.memory_gauge", "ring")
    old_accent = window.config.get("ui.accent", "#18181B")
    old_density = window.config.get("ui.density", "standard")
    try:
        window.config.set("ui.theme_mode", "dark", autosave=False)
        window.config.set("ui.memory_gauge", "tide", autosave=False)
        window.config.set("ui.accent", "#0EA5E9", autosave=False)
        window.config.set("ui.density", "compact", autosave=False)
        page.apply_theme()
        assert page.lbl_preview_title.text() == "深色 · #0EA5E9"
        meta = page.lbl_preview_meta.text()
        assert "潮汐" in meta and "紧凑" in meta
        assert page._preview_canvas._gauge == "tide"
        assert page._preview_canvas._density == "compact"
        assert not page._preview_canvas.grab().isNull()
    finally:
        window.config.set("ui.theme_mode", old_mode, autosave=False)
        window.config.set("ui.memory_gauge", old_gauge, autosave=False)
        window.config.set("ui.accent", old_accent, autosave=False)
        window.config.set("ui.density", old_density, autosave=False)
        page.apply_theme()


def test_preview_canvas_paints_all_gauge_modes():
    from app.ui.settings_appearance import AppearancePreviewCanvas

    canvas = AppearancePreviewCanvas()
    canvas.setFixedSize(300, 116)
    for gauge in ("ring", "tide"):
        for motion in ("full", "low", "off"):
            canvas.update_preferences("standard", gauge, motion)
            pixmap = canvas.grab()
            assert not pixmap.isNull()
            assert (pixmap.width(), pixmap.height()) == (300, 116)


def test_last_setting_row_is_marked(main_window):
    from app.ui.components import SettingRow

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    rows = page.findChildren(SettingRow)
    marked = [row for row in rows if bool(row.property("last"))]
    assert marked, "每张有设置行的卡片末行应标记 last=true 以去掉底线"
    assert all(isinstance(row, SettingRow) for row in marked)


def test_english_settings_dynamic_hints_have_no_chinese(main_window):
    from app.ui.accessibility import apply_ui_support

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    page.seg_section.setCurrentIndex(0, animate=False)
    page._switch_section(0)
    i18n.set_language("en")
    apply_ui_support(page)
    assert page.lbl_preview_title.text() == "Light · Ink"
    for text in (
        page.lbl_preview_eyebrow.text(),
        page.lbl_preview_title.text(),
        page.lbl_preview_meta.text(),
        page.lbl_preview_hint.text(),
        page.lbl_section_hint.text(),
        page.lbl_runtime_hint.text(),
    ):
        assert text.strip()
        assert not _CJK.search(text), text
    assert "Ring" in page.lbl_preview_meta.text()
    assert "System font" in page.lbl_preview_meta.text()