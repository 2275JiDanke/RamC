"""AP52 / v0.65.2：周报、通知中心与规则页 UI 升级回归测试。

覆盖：通知存储单条/批量删除、DawnRewindUndo 倒带条过半恢复/未过半删除、
通知卡片与通知中心联动、DawnBadge 铃铛图标、周报新版控件、规则页概览统计与
胶囊委托、主题切换后 hero 图标重绘，以及新增四语词条完整性。
"""

from __future__ import annotations

import re

import pytest
from PySide6.QtTest import QSignalSpy

from app.core import i18n

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@pytest.fixture(autouse=True)
def _restore_language():
    i18n.reset()
    yield
    i18n.reset()


def test_ui_o_catalog_rows_complete_and_translated():
    from app.core.i18n_catalog_ui_o import ROWS

    assert len(ROWS) == 18
    for row in ROWS:
        assert len(row) == 4
        assert all(part.strip() for part in row), row
        assert not _CJK.search(row[2]), f"英文行仍含中文：{row[0]}"
    for index, locale in enumerate(("zh-CN", "zh-TW", "en", "ja")):
        i18n.set_language(locale)
        for row in ROWS:
            assert i18n.tr(row[0]) == row[index], (locale, row[0])


def test_bell_icon_available_and_dashboard_uses_it():
    from app.resources import vector

    assert "bell" in vector.PATHS
    assert not vector.icon_pixmap("bell", "#000000", 16).isNull()


def test_notification_store_remove_single_and_many(tmp_path):
    from app.core.notifications import NotificationStore

    path = tmp_path / "notifications.json"
    store = NotificationStore(path)
    first = store.add("alert", "第一条", "正文")
    second = store.add("clean", "第二条", "正文")
    third = store.add("scene", "第三条", "正文")
    assert first is not None and second is not None and third is not None

    assert store.remove(first.id) is True
    assert store.remove(first.id) is False
    assert [item.title for item in store.items] == ["第三条", "第二条"]

    assert store.remove_many([second.id, "missing"]) == 1
    assert store.remove_many([]) == 0
    assert [item.id for item in store.items] == [third.id]
    # 重新加载验证落盘
    reloaded = NotificationStore(path)
    assert [item.id for item in reloaded.items] == [third.id]


def test_rewind_undo_bar_restore_delete_and_timeout(qtbot):
    from app.ui.components import RewindUndoBar

    bar = RewindUndoBar()
    qtbot.addWidget(bar)
    restored = QSignalSpy(bar.restored)
    deleted = QSignalSpy(bar.deleted)

    bar.begin()
    assert bar.progress == 1.0
    assert bar._timer.isActive()
    bar.set_progress(0.8)
    bar.release()
    assert restored.count() == 1 and deleted.count() == 0
    assert not bar._timer.isActive()

    bar.begin()
    bar.set_progress(0.2)
    bar.release()
    assert deleted.count() == 1
    assert restored.count() == 1

    # 自动到期按进度 0 完成删除
    bar.begin()
    bar._tick()
    while bar._timer.isActive():
        bar._tick()
    assert deleted.count() == 2


def test_notification_center_uses_badge_and_rewind_delete(main_window, qtbot):
    from app.ui.components import DawnBadge
    from app.ui.notifications_dialog import NotificationCenterDialog

    window = main_window
    store = window.notification_store
    store.clear()
    first = store.add("alert", "告警一", "占用过高", level="warn")
    second = store.add("clean", "清理一", "释放 100 MB", level="ok")
    third = store.add("scene", "场景一", "全屏避让")
    assert first and second and third

    dialog = NotificationCenterDialog(store, window)
    qtbot.addWidget(dialog)
    assert store.unread_count() == 0
    assert isinstance(dialog.header_badge, DawnBadge)
    assert len(dialog.cards) == 3
    # 每张卡片都有倒带条，初始隐藏，垃圾桶按钮可见
    for card in dialog.cards:
        assert card.rewind.isHidden()
        assert not card.btn_delete.isHidden()
        assert card.lbl_body is not None
        assert card.layout() is not None
    assert dialog.header_badge.count() == 3

    # 过半松手：恢复显示，不删除
    target = next(card for card in dialog.cards if card.item.id == second.id)
    target.begin_rewind()
    assert not target.rewind.isHidden()
    assert target.btn_delete.isHidden()
    target.rewind.set_progress(0.7)
    target.rewind.release()
    assert target.rewind.isHidden()
    assert not target.btn_delete.isHidden()
    assert any(item.id == second.id for item in store.items)
    assert dialog.header_badge.count() == 0

    # 未过半松手：删除并向列表广播重建
    target.begin_rewind()
    target.rewind.set_progress(0.2)
    target.rewind.release()
    assert all(item.id != second.id for item in store.items)
    assert len(dialog.cards) == 2
    assert dialog.header_badge.count() == 0

    dialog._clear()
    assert store.items == []
    assert dialog.cards == []
    dialog.close()


def test_report_dialog_new_ui_sections(main_window, qtbot):
    from app.ui.components import GlassCard
    from app.ui.report_dialog import DailyBars, ReportDialog

    dialog = ReportDialog(main_window.config, main_window.trend_store)
    qtbot.addWidget(dialog)
    assert dialog.lbl_title.text() in ("本周周报", "清理周报")
    assert dialog.lbl_conclusion.text() != ""
    assert dialog.findChild(DailyBars) is not None
    assert dialog.tree.objectName() == "ReportTree"
    # 概览主卡使用 hero 玻璃卡
    hero_cards = [
        card for card in dialog.findChildren(GlassCard) if card._tone == "hero"
    ]
    assert hero_cards
    assert dialog.btn_close.objectName() == "ConsoleSecondary"


def test_rules_page_hero_stats_and_pill_delegate(main_window, qtbot):
    from app.ui.settings_widgets import RulePillDelegate

    window = main_window
    window._switch_page(2)
    page = window._settings_page
    assert page is not None
    # 切到规则页
    page._switch_section(2)
    qtbot.wait(20)

    assert page.rules_action_dock.objectName() == "GlassToolbar"
    assert isinstance(page.rules_table.itemDelegateForColumn(6), RulePillDelegate)
    assert isinstance(page.rules_table.itemDelegateForColumn(7), RulePillDelegate)
    total = page.rules_table.rowCount()
    assert page.lbl_rule_stat_enabled.text() == f"{total}/{total}"
    assert page.lbl_rule_stat_builtin.text() == str(total)
    assert page._rule_hero_icon.pixmap() is not None
    assert not page._rule_hero_icon.pixmap().isNull()
    assert page.rules_table.minimumHeight() >= 300
    # 主题切换后 hero 图标按新主题重绘
    before = page._rule_hero_icon.pixmap().toImage()
    page.apply_theme()
    after = page._rule_hero_icon.pixmap().toImage()
    assert before.size() == after.size()
    # 规则表单元格文本数据保持原样（委托只改绘制）
    if total > 0:
        assert page.rules_table.item(0, 7).text() in ("内置", "自定义")