"""beta0.0.11 Phase A（AP-170~AP-173）回归测试。"""

from __future__ import annotations

import re
from typing import List

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QComboBox, QPushButton, QScrollArea, QSlider, QWidget

from app.core import i18n
from app.resources import icons
from app.ui import hover_guard, wheel_guard
from app.ui.components.nav import GooeyNavDock, NavButton

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def test_ap170_boot_delay_uses_choices_and_rolls_back(main_window, monkeypatch) -> None:
    page = main_window.settings_page
    combo = page.cmb_boot_delay
    assert isinstance(combo, QComboBox)
    assert combo.findData(0) >= 0 and combo.findData(60) >= 0 and combo.findData(600) >= 0
    assert combo.currentData() == 0

    idx = combo.findData(60)
    combo.setCurrentIndex(idx)
    page._on_boot_delay_changed(idx)
    assert main_window.config.get("monitor.start_delay_seconds") == 60
    assert page._boot_delay_committed == 60

    import app.core.config as config_mod

    def fail_save(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(config_mod.store, "save", fail_save)
    target = combo.findData(180)
    combo.setCurrentIndex(target)
    page._on_boot_delay_changed(target)
    assert main_window.config.get("monitor.start_delay_seconds") == 60
    assert combo.currentData() == 60

    # 旧配置里的非标准值仍以稳定的四语模板展示
    i18n.set_language("en")
    try:
        text = page._boot_delay_label(120)
        assert "120" in text and not _CJK.search(text)
    finally:
        i18n.set_language("zh-CN")


def test_ap171_appearance_draft_apply_reset_and_single_save(main_window) -> None:
    page = main_window.settings_page
    cfg = main_window.config
    page.discard_appearance_draft()
    assert not page._appearance_draft.has_changes
    assert not page.btn_appearance_apply.isEnabled()
    assert not page.btn_appearance_reset.isEnabled()

    old_mode = cfg.get("ui.theme_mode")
    old_accent = str(cfg.get("ui.accent")).upper()
    old_scale = int(cfg.get("ui.font_scale") or 100)
    target_mode = 0 if old_mode != "dark" else 1
    page._on_mode_changed(target_mode)
    page._apply_accent("#22D3EE")
    page.sld_scale.setValue(125 if old_scale != 125 else 130)

    # 拖动/切换期间不写盘、不换肤，只更新草稿与提示条
    assert cfg.get("ui.theme_mode") == old_mode
    assert str(cfg.get("ui.accent")).upper() == old_accent
    assert int(cfg.get("ui.font_scale") or 100) == old_scale
    assert len(page._appearance_draft.dirty_keys()) == 3
    assert page.btn_appearance_apply.isEnabled()
    assert "3" in page.lbl_appearance_dirty.text()

    themes: List[int] = []
    page.themeChanged.connect(lambda: themes.append(1))
    import app.core.config as config_mod

    real_save = config_mod.store.save
    calls: List[int] = []

    def counted_save(*args, **kwargs):
        calls.append(1)
        return real_save(*args, **kwargs)

    import app.core.config as config_mod_inner

    config_mod_inner.store.save = counted_save
    try:
        assert page._apply_appearance_draft() is True
    finally:
        config_mod_inner.store.save = real_save
    assert calls == [1], "外观应用必须只落盘一次"
    assert cfg.get("ui.theme_mode") == ("dark", "light", "system")[target_mode]
    assert str(cfg.get("ui.accent")).upper() == "#22D3EE"
    assert int(cfg.get("ui.font_scale") or 100) == (125 if old_scale != 125 else 130)
    assert themes == [1]
    assert not page._appearance_draft.has_changes
    assert not page.btn_appearance_apply.isEnabled()

    # 暂存后再点「重置」：丢弃草稿，不写盘
    cfg_before = str(cfg.get("ui.accent")).upper()
    page._apply_accent("#F97316")
    assert page._appearance_draft.has_changes
    page._reset_appearance_draft()
    assert not page._appearance_draft.has_changes
    assert str(cfg.get("ui.accent")).upper() == cfg_before
    assert page.swatches._current.upper() == cfg_before


def test_ap171_wheel_guard_blocks_value_change_on_wheel(qtbot) -> None:
    host = QWidget()
    area = QScrollArea(host)
    area.setWidget(QWidget())
    area.resize(300, 200)
    area.verticalScrollBar().setRange(0, 500)
    slider = QSlider(Qt.Horizontal, host)
    slider.setRange(0, 100)
    slider.setValue(50)
    qtbot.addWidget(host)

    guard = wheel_guard.ensure_installed()
    assert guard is not None
    event = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    assert guard.eventFilter(slider, event) is True
    assert slider.value() == 50


def test_ap172_icon_fallback_meets_contrast_on_dark_tile() -> None:
    for accent in ("#18181B", "#000000", "#0F172A", "#FFFFFF"):
        rgb = icons._hex_to_rgb(accent)
        glyph = icons._ensure_contrast(rgb, icons._ICON_BASE_RGB)
        ratio = icons.contrast_ratio(glyph, icons._ICON_BASE_RGB)
        assert ratio >= 4.5, f"{accent} -> {glyph} contrast {ratio}"
    image = icons.create_icon_image(64, "#18181B")
    assert image.size == (64, 64)
    tray = icons.create_tray_image(32, "#18181B")
    assert tray.size == (32, 32)


def test_ap173_hover_cleared_on_select_and_during_animation(qtbot) -> None:
    # 标准 QSS 控件的残留 hover 属性可被清掉
    btn = QPushButton("x")
    qtbot.addWidget(btn)
    btn.setAttribute(Qt.WA_UnderMouse, True)
    hover_guard.clear_qss_hover(btn)
    assert not btn.testAttribute(Qt.WA_UnderMouse)

    dock = GooeyNavDock()
    qtbot.addWidget(dock)
    for i in range(3):
        dock.add_button(NavButton("dashboard", f"P{i}"))
    dock.resize(180, 240)
    dock.show()
    qtbot.wait(20)
    dock.select(0, animate=False)
    dock._set_hover_index(1)
    assert dock._hover_index == 1

    # 选中另一个页面时必须清掉悬浮层；动画进行中也不允许显示悬浮
    dock.select(1, animate=False)
    assert dock._hover_index == -1
    dock._t = 0.5
    dock._set_hover_index(2)
    assert dock._hover_index == -1
    dock._t = 1.0
    dock._set_hover_index(2)
    assert dock._hover_index == 2
    hover_guard.clear_all_now()
    assert dock._hover_index == -1
