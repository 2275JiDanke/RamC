"""beta0.0.17 / Phase U：UI 优化专项回归测试。

覆盖：FlowLayout 自动折行、Segmented 多行与逐段宽度、GlassTabMenu 尺寸契约、
设置页顶部工具条/两级页签/外观双列响应式重排、滚动内容与视口对齐、大字号提示收敛。
"""

from __future__ import annotations

from PySide6.QtWidgets import QPushButton, QScrollArea, QWidget

from app.ui import tokens as tk
from app.ui.components import GlassTabMenu, Segmented
from app.ui.components.flow import FlowLayout, make_flow_host


class _FakeConfig:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def test_flow_layout_wraps_and_reports_height_for_width(qt_application):
    host = QWidget()
    flow = FlowLayout(host)
    for text in ("One", "Two", "Three", "Four"):
        button = QPushButton(text)
        button.setFixedSize(140, 32)
        flow.addWidget(button)
    host.resize(360, 200)
    host.show()
    qt_application.processEvents()

    wide = flow.heightForWidth(700)
    narrow = flow.heightForWidth(320)
    assert narrow > wide
    assert narrow >= 64  # 320 宽下至少排成两行
    host.close()


def test_make_flow_host_exposes_height_for_width(qt_application):
    child = QPushButton("long option button")
    child.setFixedSize(180, 30)
    host = make_flow_host([child])
    assert host.sizePolicy().hasHeightForWidth()
    assert host.layout().heightForWidth(200) >= 30
    assert host.layout().count() == 1
    host.deleteLater()


def test_segmented_wrap_columns_rows_and_hit_testing(qt_application):
    seg = Segmented(["General", "Alerts", "Cleanup", "Maintenance"], 0, wrap_columns=2)
    plain = Segmented(["General", "Alerts", "Cleanup", "Maintenance"], 0)
    assert seg.height() > plain.height()
    assert len(seg._rows) == 2
    assert seg._rows[0] == [0, 1]
    assert seg._rows[1] == [2, 3]
    second_row_center = seg._h + seg._row_gap + seg._h // 2
    assert seg._index_at(8, second_row_center) == 2
    assert seg._index_at(seg._row_bounds[1][1] + 8, second_row_center) == 3


def test_segmented_var_widths_keep_long_option_compact(qt_application):
    seg = Segmented(["A", "A much longer option"], 0)
    widths = seg._seg_widths
    assert widths[1] > widths[0]
    assert seg.minimumWidth() == int(sum(widths) + tk.current().sp(6))


def test_glass_tab_menu_reports_fixed_size_hint(qt_application):
    menu = GlassTabMenu(["A", "B", "C"], 0, icons=["sliders", "monitor", "edit"])
    hint = menu.sizeHint()
    assert hint.width() == menu.minimumWidth() == menu.width()
    assert hint.height() == menu.minimumHeight() == menu.height()


def test_settings_toolbar_stacks_when_too_narrow(main_window):
    window = main_window
    window._switch_page(2)
    page = window.settings_page
    original = page.size()
    page.resize(900, original.height())
    page._reflow_settings_toolbar(force=True)
    assert page._toolbar_stacked is False
    page.resize(500, original.height())
    page._reflow_settings_toolbar(force=True)
    assert page._toolbar_stacked is True
    assert page.search_edit.maximumWidth() > tk.current().sp(300)
    page.resize(original)


def test_appearance_columns_follow_width_and_font_scale(main_window):
    window = main_window
    window._switch_page(2)
    page = window.settings_page
    page._reflow_appearance_columns(force=True)
    # 980 宽主窗内设置页约 735，逻辑宽度不足 1040，默认就应单列避免裁切
    assert page._appearance_vertical is True
    page.resize(1200, page.height())
    page._reflow_appearance_columns(force=True)
    assert page._appearance_vertical is False
    config = _FakeConfig(**{"ui.font_scale": 160})
    with tk.use(tk.Tokens(config)):
        page._reflow_appearance_columns(force=True)
    assert page._appearance_vertical is True


def test_settings_scroll_body_width_tracks_viewport(main_window, qtbot):
    window = main_window
    window.show()
    window._switch_page(2)
    page = window.settings_page
    page._sync_scroll_hosts()
    qtbot.wait(80)
    scrolls = page.findChildren(QScrollArea)
    assert scrolls
    for scroll in scrolls[:2]:
        body = scroll.widget()
        assert body.width() == scroll.viewport().width()


def test_settings_hints_collapse_at_large_font(main_window):
    window = main_window
    window._switch_page(2)
    page = window.settings_page
    page._refresh_section_hint(0)
    page._refresh_runtime_hint(0)
    assert not page.lbl_section_hint.isHidden()
    assert not page.lbl_runtime_hint.isHidden()
    config = _FakeConfig(**{"ui.font_scale": 160})
    with tk.use(tk.Tokens(config)):
        page._refresh_section_hint(0)
        page._refresh_runtime_hint(0)
    assert page.lbl_section_hint.isHidden()
    assert page.lbl_runtime_hint.isHidden()
    # 文本仍保留供读屏/测试读取
    assert page.lbl_section_hint.text()
    assert page.lbl_runtime_hint.text()
