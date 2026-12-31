"""AP101：UI 切页 / 悬停 / 定时刷新流畅度回归。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QVariantAnimation
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from app.core import i18n
from app.core.memory import MemorySnapshot
from app.ui import accessibility
from app.ui.components.glass import ConsoleBackdrop, GlassCard, TickerLabel
from app.ui.i18n_ui import translate_widget_tree


def test_table_translation_does_not_emit_item_changed():
    table = QTableWidget(1, 1)
    item = QTableWidgetItem("内置")
    table.setItem(0, 0, item)
    emitted: list[object] = []
    table.itemChanged.connect(lambda changed: emitted.append(changed))
    i18n.set_language("en")
    try:
        translate_widget_tree(table)
    finally:
        i18n.reset()
    assert item.text() == "Built-in"
    # 翻译只改显示文本，不能触发业务层的 itemChanged（规则表会因此整表写盘）
    assert emitted == []


def test_settings_build_does_not_write_rules_during_translation(config, qtbot, monkeypatch):
    write_calls: list[tuple] = []
    original = config.update_rule

    def spy(*args, **kwargs):
        write_calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(config, "update_rule", spy)
    from app.ui.settings import SettingsPage

    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert page.rules_table.rowCount() > 0
    assert write_calls == []

    emitted: list[object] = []
    page.rules_table.itemChanged.connect(lambda changed: emitted.append(changed))
    i18n.set_language("en")
    try:
        translate_widget_tree(page)
    finally:
        i18n.reset()
    assert emitted == []
    assert write_calls == []


def test_settings_page_not_translated_twice_on_first_open(main_window, monkeypatch):
    calls: list[object] = []
    original = accessibility.apply_ui_support

    def spy(root):
        calls.append(root)
        return original(root)

    monkeypatch.setattr(accessibility, "apply_ui_support", spy)
    main_window._switch_page(2, show=False)
    assert main_window._settings_page is not None
    # SettingsPage 构造时已翻译一次，_support_page 不应再遍历整棵 900+ 控件树
    assert len(calls) == 1


def test_ticker_label_can_skip_periodic_tween(qt_application):
    label = TickerLabel("8.0 GB")
    label.setText("8.4 GB", animate=False)
    assert label.text() == "8.4 GB"
    assert label._anim.state() != QVariantAnimation.State.Running
    assert label._shown == "8.4 GB"


def test_glass_card_hover_is_immediate_without_animation(qt_application):
    card = GlassCard()
    enter = QEnterEvent(QPointF(4, 4), QPointF(4, 4), QPointF(4, 4))
    card.enterEvent(enter)
    assert card._hover == 1.0
    assert not hasattr(card, "_hover_anim")
    card.leaveEvent(QEvent(QEvent.Type.Leave))
    assert card._hover == 0.0


def test_console_backdrop_caches_render_and_invalidates_on_theme(qt_application):
    from app.ui import tokens as tk

    class _StyleConfig:
        def __init__(self, style: str) -> None:
            self._values = {
                "ui.theme_mode": "light",
                "ui.theme_style": style,
                "ui.high_contrast": "off",
            }

        def get(self, key, default=None):
            return self._values.get(key, default)

    backdrop = ConsoleBackdrop()
    backdrop.resize(320, 220)
    previous = tk.current()
    try:
        tk.set_current(tk.Tokens(_StyleConfig("classic")))
        backdrop.apply_theme()
        backdrop.grab()
        first = backdrop._cache_pixmap
        assert first is not None
        first_key = backdrop._cache_key
        backdrop.grab()
        assert backdrop._cache_pixmap is first
        assert backdrop._cache_key == first_key
        backdrop.apply_theme()
        assert backdrop._cache_pixmap is None
        backdrop.grab()
        assert backdrop._cache_pixmap is not None

        # beta0.0.20 简约风：不缓存整页背景位图，直接平铺纯色
        tk.set_current(tk.Tokens(_StyleConfig("minimal")))
        backdrop.apply_theme()
        backdrop.grab()
        assert backdrop._cache_pixmap is None
    finally:
        tk.set_current(previous)


def test_dashboard_periodic_memory_refresh_does_not_tween_numbers(main_window):
    dashboard = main_window.dashboard
    dashboard.update_memory(MemorySnapshot.capture())
    assert dashboard.gauge._anim.state() != QVariantAnimation.State.Running
    assert dashboard.lbl_used._anim.state() != QVariantAnimation.State.Running
    assert dashboard.stat_avail.value._anim.state() != QVariantAnimation.State.Running
