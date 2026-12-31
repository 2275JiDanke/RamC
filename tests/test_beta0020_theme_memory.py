"""beta0.0.20：简约/经典双视觉风格与页面休眠省内存回归测试。"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent

from app.core.a11y_audit import audit_tokens
from app.core.config import Config, schema
from app.ui import settings_draft
from app.ui import tokens as tk
from app.ui.theme import build_stylesheet


class _FakeConfig:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def test_minimal_theme_is_default_and_has_no_gradient_qss() -> None:
    assert schema.UISettings().theme_style == "minimal"
    assert "ui.theme_style" in settings_draft.APPEARANCE_KEYS
    assert settings_draft.DEFAULT_APPEARANCE["ui.theme_style"] == "minimal"

    minimal = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
    assert minimal.theme_style == "minimal"
    assert minimal.flat is True
    assert minimal.bg == "#F6F5F4" and minimal.surface == "#FFFFFF"
    assert minimal.accent == "#18181B"
    assert minimal.spot == "#7C3AED"
    assert minimal.spot_soft != minimal.surface_alt
    assert minimal.accent_soft != minimal.surface_alt
    qss = build_stylesheet(minimal)
    assert "qlineargradient" not in qss

    classic = tk.Tokens(
        _FakeConfig(
            **{
                "ui.theme_mode": "light",
                "ui.theme_style": "classic",
                "ui.high_contrast": "off",
            }
        )
    )
    assert classic.theme_style == "classic"
    assert classic.flat is False
    assert classic.bg == "#F4F4F5"
    classic_qss = build_stylesheet(classic)
    assert "qlineargradient" in classic_qss

    # 两套视觉风格的浅/深/高对比都满足 WCAG 对比度门槛
    for mode in ("light", "dark"):
        for style in ("minimal", "classic"):
            token = tk.Tokens(
                _FakeConfig(
                    **{
                        "ui.theme_mode": mode,
                        "ui.theme_style": style,
                        "ui.high_contrast": "off",
                    }
                )
            )
            report = audit_tokens(token)
            assert report["passed"], (mode, style, report["failures"])


def test_settings_theme_style_control_stages_classic(tmp_path) -> None:
    from app.ui.settings import SettingsPage

    config = Config(str(tmp_path / "config.json"))
    page = SettingsPage(config)
    try:
        assert page.seg_theme_style.count() == 2
        assert page.seg_theme_style.currentIndex() == 0
        page._on_theme_style_changed(1)
        draft = page._appearance_draft
        assert draft.value("ui.theme_style") == "classic"
        assert "ui.theme_style" in draft.dirty_keys()
        assert config.get("ui.theme_style") == "minimal"
    finally:
        page.deleteLater()


def test_minimal_backdrop_does_not_cache_whole_page_pixmap(qapp) -> None:
    from app.ui.components.glass import ConsoleBackdrop

    token = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
    previous = tk.current()
    try:
        tk.set_current(token)
        backdrop = ConsoleBackdrop()
        backdrop.resize(640, 420)
        pixmap = backdrop.grab()
        assert not pixmap.isNull()
        assert backdrop._cache_pixmap is None
        backdrop.deleteLater()
    finally:
        tk.set_current(previous)


def test_hidden_window_hibernates_inactive_pages_and_rebuilds_on_demand(main_window) -> None:
    window = main_window
    window._switch_page(3, show=False)
    window._switch_page(1, show=False)
    assert window._help_page is not None and window._history_page is not None

    # 切到控制台并隐藏：非当前页可以被释放
    window._switch_page(0, show=False)
    released = window._hibernate_inactive_pages()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert released >= 2
    assert window._help_page is None
    assert window._history_page is None

    # 再访问时重新走懒加载，不留下空壳
    window._switch_page(3, show=False)
    assert window._help_page is not None


def test_hibernate_keeps_settings_page_with_unsaved_appearance_draft(main_window) -> None:
    window = main_window
    window._switch_page(2, show=False)
    page = window._settings_page
    assert page is not None
    page._on_theme_style_changed(1)
    window._switch_page(0, show=False)

    assert window._hibernate_page(2) is False
    assert window._settings_page is page

    page._appearance_draft.reset()
    assert window._hibernate_page(2) is True
    assert window._settings_page is None
