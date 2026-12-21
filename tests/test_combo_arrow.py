"""下拉框箭头热区：点箭头要弹出列表，点文字区仍是编辑。

回归用户反馈「字体下拉的小箭头按了没反应，点了只是进了编辑那一栏」：
根因是 QSS 把 `QComboBox::drop-down` 的宽度写成 0 —— 箭头区没有一个可点的像素，
点右侧只会把鼠标事件落到编辑框上；可编辑下拉（字体 / 等宽字体）表现就是只进编辑、列表不弹。
"""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle, QStyleOptionComboBox


def _arrow_rect(combo) -> QRect:
    opt = QStyleOptionComboBox()
    opt.initFrom(combo)
    return combo.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxArrow, combo)


def test_font_combos_arrow_click_opens_list(main_window) -> None:
    from PySide6.QtCore import Qt

    window = main_window
    window.show()
    window._switch_page(2)
    window.settings_page._switch_section(0)
    QTest.qWait(220)      # 等页面淡入结束

    page = window.settings_page
    for combo in (page.cmb_font, page.cmb_mono):
        assert combo.isVisible(), "外观页的两个字体下拉应当可见"

        arrow = _arrow_rect(combo)
        assert arrow.width() >= 16, f"箭头热区只有 {arrow.width()}px 宽，用户点不到"
        line = combo.lineEdit()
        assert line is not None
        assert not line.geometry().intersects(arrow), "编辑框不该盖住箭头热区"

        QTest.mouseClick(combo, Qt.LeftButton, Qt.NoModifier, arrow.center())
        QTest.qWait(80)
        assert combo.view().isVisible(), "点箭头应当弹出字体列表"
        combo.hidePopup()
        QTest.qWait(30)


def test_editable_combo_text_area_still_edits(main_window) -> None:
    """点文字区不弹列表，只把焦点给编辑框（原有输入字体名的用法不能丢）。"""
    from PySide6.QtCore import QPoint, Qt

    window = main_window
    window.show()
    window._switch_page(2)
    window.settings_page._switch_section(0)
    QTest.qWait(220)

    combo = window.settings_page.cmb_font
    QTest.mouseClick(combo, Qt.LeftButton, Qt.NoModifier, QPoint(30, combo.height() // 2))
    QTest.qWait(60)
    assert not combo.view().isVisible(), "点文字区不该弹列表"
    assert combo.lineEdit() is not None and combo.lineEdit().hasFocus()
    combo.hidePopup()


def test_startup_state_hint_is_shown(main_window) -> None:
    """常规页「开机自动启动」下方要有一行真实的 Run 项登记情况。"""
    page = main_window.settings_page
    text = page.lbl_startup_state.text()
    assert text.strip(), "状态行不能是空的"
    assert ("已登记" in text) or ("尚未写入" in text) or ("仅 Windows" in text)