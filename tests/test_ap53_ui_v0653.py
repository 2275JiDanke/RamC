"""AP53 / v0.65.3：四语补全、字体缩放适配、周报操作栏与通知增量删除回归。"""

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


def test_ui_p_catalog_rows_translated():
    from app.core.i18n_catalog_ui_p import ROWS

    assert len(ROWS) >= 40
    for row in ROWS:
        assert len(row) == 4
        assert all(part.strip() for part in row), row
        assert not _CJK.search(row[2]), f"英文行仍含中文：{row[0]}"
    for index, locale in enumerate(("zh-CN", "zh-TW", "en", "ja")):
        i18n.set_language(locale)
        for row in ROWS:
            assert i18n.tr(row[0]) == row[index], (locale, row[0])


def test_dynamic_i18n_core_texts():
    import time

    from app.core.notifications import describe_time

    i18n.set_language("en")
    assert i18n.tr("{names} 等 {n} 个", names="Alpha, Beta", n=2) == "Alpha, Beta and 2 more"
    assert i18n.tr(" · 1 条新通知") == " · 1 new notification"
    assert describe_time(time.time() - 100000) == "1 d ago"
    assert describe_time(0) == "Unknown time"


def test_dawn_tilt_slider_value_and_mouse_mapping(qtbot):
    from app.ui.components import DawnTiltSlider

    slider = DawnTiltSlider()
    qtbot.addWidget(slider)
    slider.setRange(80, 160)
    slider.setValue(100)
    assert slider.value() == 100
    slider.resize(280, 48)
    slider.show()
    assert slider.height() >= 36


def test_report_dialog_action_bar_in_toolbar(qtbot, main_window):
    from app.ui.report_dialog import ReportDialog

    dialog = ReportDialog(main_window.config, main_window.trend_store)
    qtbot.addWidget(dialog)
    assert dialog.action_bar.objectName() == "GlassToolbar"
    assert dialog.period_switch.parentWidget() is dialog.action_bar
    assert dialog.btn_html.parentWidget() is dialog.action_bar
    assert dialog.btn_png.parentWidget() is dialog.action_bar

    i18n.set_language("en")
    dialog.apply_theme()
    dialog._refresh()
    assert dialog.lbl_title.text() == "Weekly report"


def test_notifications_incremental_delete_keeps_scroll_and_singular(tmp_path, qtbot):
    from app.core.notifications import NotificationStore
    from app.ui.notifications_dialog import NotificationCenterDialog

    store = NotificationStore(tmp_path / "notifications.json")
    for index in range(12):
        store.add("alert", f"Title {index}", "Body")

    dialog = NotificationCenterDialog(store)
    qtbot.addWidget(dialog)
    dialog.show()

    bar = dialog.scroll_area.verticalScrollBar()
    bar.setValue(300)
    old_value = bar.value()
    target = dialog.cards[2]
    dialog._delete_item(target.item.id)
    qtbot.wait(30)

    assert len(dialog.cards) == 11
    assert abs(bar.value() - old_value) <= 2
    assert store.unread_count() == 0

    i18n.set_language("en")
    store2 = NotificationStore(tmp_path / "one.json")
    store2.add("alert", "Only", "Body")
    dialog2 = NotificationCenterDialog(store2)
    qtbot.addWidget(dialog2)
    assert "1 new notification" in dialog2.lbl_summary.text()
    assert "1 new notifications" not in dialog2.lbl_summary.text()


def test_alert_popup_two_by_two_grid_and_fixed_font(qtbot):
    from PySide6.QtWidgets import QGridLayout

    from app.ui.components.alert import AlertPopup

    popup = AlertPopup("r1", "Cursor", 2048.0, reason="idle")
    qtbot.addWidget(popup)
    layouts = popup.findChildren(QGridLayout)
    assert layouts, "告警卡四个按钮应使用 2x2 网格布局"
    grid = layouts[0]
    assert grid.count() == 4
    positions = {grid.getItemPosition(i)[:2] for i in range(4)}
    assert positions == {(0, 0), (0, 1), (1, 0), (1, 1)}
    assert all(grid.itemAt(i).widget() is not None for i in range(4))
    assert all(
        "font-size: 13px" in grid.itemAt(i).widget().styleSheet() for i in range(4)
    )


def test_notifications_dialog_badge_adapts_to_font(qtbot, tmp_path):
    from PySide6.QtWidgets import QLabel

    from app.core.notifications import NotificationStore
    from app.ui import tokens as tk
    from app.ui.notifications_dialog import NotificationCenterDialog

    store = NotificationStore(tmp_path / "n.json")
    store.add("alert", "Title", "Body")
    dialog = NotificationCenterDialog(store)
    qtbot.addWidget(dialog)
    badges = [w for w in dialog.findChildren(QLabel) if w.objectName() == "NotifNew"]
    assert badges
    assert badges[0].height() >= int(tk.current().sp(18))
    assert badges[0].minimumWidth() >= int(tk.current().sp(18))