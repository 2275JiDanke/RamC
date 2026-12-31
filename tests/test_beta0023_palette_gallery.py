"""beta0.0.23：精选配色主题、配色画廊与界面文案修复回归。"""

from __future__ import annotations

import json

from app.core import i18n
from app.core.config import Config, schema
from app.core.constants import CONFIG_VERSION
from app.core.onboarding_flow import recommended_appearance
from app.ui import settings_draft
from app.ui import tokens as tk
from app.ui.theme import build_stylesheet


class _FakeConfig:
    def __init__(self, **values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


def test_theme_palettes_include_eight_curated_full_themes_without_blue() -> None:
    ids = [item["id"] for item in tk.THEME_PALETTES]
    assert ids[0] == "ink"
    assert len(ids) == 8 and len(set(ids)) == 8
    assert ids == [preset["id"] for preset in tk.ACCENT_PRESETS]
    assert all(item["id"] != "azure" for item in tk.THEME_PALETTES)
    assert all(str(item["accent"]).upper() != "#2563EB" for item in tk.THEME_PALETTES)
    assert all(str(item["spot_light"]).upper() != "#2563EB" for item in tk.THEME_PALETTES)
    # 除默认墨白外，每套主题都有独立的表面染色 tint，且主色 / 高亮点 / tint 均为合法 hex。
    for item in tk.THEME_PALETTES[1:]:
        for key in ("accent", "spot_light", "spot_dark", "tint"):
            value = str(item[key])
            assert len(value) == 7 and value.startswith("#")
            int(value[1:], 16)
        assert item["tint"].upper() != "#2563EB"
        assert item["accent"].upper() != item["spot_light"].upper()


def test_palette_schema_default_and_onboarding_recommendation() -> None:
    assert CONFIG_VERSION == 14
    assert schema.UISettings().theme_palette == "ink"
    assert settings_draft.DEFAULT_APPEARANCE["ui.theme_palette"] == "ink"
    assert "ui.theme_palette" in settings_draft.APPEARANCE_KEYS
    assert recommended_appearance()["ui.theme_palette"] == "ink"


def test_default_ink_palette_preserves_beta0022_surfaces_and_spot() -> None:
    light = tk.Tokens(
        _FakeConfig(
            **{"ui.theme_mode": "light", "ui.theme_palette": "ink", "ui.high_contrast": "off"}
        )
    )
    assert light.bg == "#F6F5F4" and light.surface == "#FFFFFF" and light.surface_alt == "#F1F0EE"
    assert light.spot == tk.SPOT_LIGHT and light.accent == "#18181B"

    dark = tk.Tokens(
        _FakeConfig(
            **{"ui.theme_mode": "dark", "ui.theme_palette": "ink", "ui.high_contrast": "off"}
        )
    )
    assert dark.bg == "#0E0D0C" and dark.surface == "#191817" and dark.surface_alt == "#232120"
    assert dark.spot == tk.SPOT_DARK


def test_every_palette_derives_tint_spot_and_readable_contrast() -> None:
    for palette in tk.THEME_PALETTES:
        for mode in ("light", "dark"):
            token = tk.Tokens(
                _FakeConfig(
                    **{
                        "ui.theme_mode": mode,
                        "ui.theme_palette": palette["id"],
                        "ui.accent": palette["accent"],
                        "ui.high_contrast": "off",
                    }
                )
            )
            assert token.theme_palette == palette["id"]
            if palette["id"] != "ink":
                surfaces = tk.palette_tinted_surfaces(palette, mode == "dark")
                assert token.bg == surfaces["bg"]
                assert token.surface == surfaces["surface"]
                expected_spot = palette["spot_dark"] if mode == "dark" else palette["spot_light"]
                assert token.spot == expected_spot
                # 主题染色必须非常轻：背景仍是接近中性的浅 / 深色，而不是整块彩色。
                bg = token.bg.lstrip("#")
                rgb = [int(bg[i : i + 2], 16) for i in (0, 2, 4)]
                assert max(rgb) - min(rgb) <= 26, (palette["id"], mode, token.bg, rgb)
            assert tk.contrast_ratio(token.accent_text, token.surface) >= 4.5
            assert tk.contrast_ratio(token.spot_text, token.surface) >= 4.5
            assert tk.contrast_ratio(token.on_accent, token.accent) >= 4.5
            qss = build_stylesheet(token)
            assert "qlineargradient" not in qss


def test_classic_style_ignores_colored_palette_tint_but_keeps_appearance() -> None:
    classic = tk.Tokens(
        _FakeConfig(
            **{
                "ui.theme_mode": "light",
                "ui.theme_style": "classic",
                "ui.theme_palette": "rose",
                "ui.accent": "#BE123C",
                "ui.high_contrast": "off",
            }
        )
    )
    assert classic.bg == "#F4F4F5"
    assert classic.spot == classic.accent
    assert "qlineargradient" in build_stylesheet(classic)


def test_old_config_without_theme_palette_loads_default_and_keeps_custom_accent(tmp_path) -> None:
    old_path = tmp_path / "old.json"
    old_path.write_text(
        json.dumps({"version": 14, "ui": {"accent": "#0EA5E9", "theme_style": "minimal"}}),
        encoding="utf-8",
    )
    cfg = Config(str(old_path))
    assert cfg.get("ui.theme_palette") == "ink"
    assert cfg.get("ui.accent") == "#0EA5E9"
    token = tk.Tokens(cfg)
    assert token.spot == token.accent
    assert token.bg == "#F6F5F4"


def test_palette_gallery_selection_signal_and_accessibility(qtbot) -> None:
    from app.ui.components import PaletteGallery

    gallery = PaletteGallery(tk.THEME_PALETTES, "ink")
    qtbot.addWidget(gallery)
    received = []
    gallery.changed.connect(received.append)
    assert gallery.current_id() == "ink"
    ink = gallery.card_for("ink")
    violet = gallery.card_for("violet")
    assert ink is not None and violet is not None and ink.isChecked()
    assert violet.accessibleName() == "霓虹紫"

    violet.click()
    assert received == ["violet"]
    assert gallery.current_id() == "violet"
    assert violet.isChecked() and not ink.isChecked()

    gallery.set_current("auto")
    assert gallery.current_id() == ""
    assert not violet.isChecked()

    previous = i18n.current_preference()
    try:
        i18n.set_language("en")
        gallery.retranslate()
        assert violet.accessibleName() == "Neon Violet"
        assert "Color theme" in violet.accessibleDescription()
        i18n.set_language("ja")
        gallery.retranslate()
        assert violet.accessibleName() == "ネオンバイオレット"
    finally:
        i18n.set_language(previous)


def test_settings_palette_click_stages_both_keys_and_preview_updates(main_window) -> None:
    page = main_window.settings_page
    cfg = main_window.config
    page.discard_appearance_draft()
    card = page.palette_gallery.card_for("violet")
    assert card is not None
    card.click()
    dirty = page._appearance_draft.dirty_keys()
    assert "ui.theme_palette" in dirty and "ui.accent" in dirty
    assert page._app_value("ui.theme_palette") == "violet"
    assert str(page._app_value("ui.accent")).upper() == "#7C3AED"
    assert page.lbl_preview_title.text().endswith("霓虹紫")
    assert page.palette_gallery.current_id() == "violet"

    page.discard_appearance_draft()
    assert page._app_value("ui.theme_palette") == cfg.get("ui.theme_palette")
    assert page.edt_accent.text().upper() == str(cfg.get("ui.accent")).upper()


def test_disk_warning_templates_translate_dynamic_text() -> None:
    from app.ui.disk_page import _localized_warnings

    previous = i18n.current_preference()
    try:
        i18n.set_language("en")
        warning = _localized_warnings(["无法读取 C:\\Temp\\x.txt：[WinError 5] 拒绝访问。"], 2)
        assert warning.startswith("Cannot read C:\\Temp\\x.txt:")
        truncated = _localized_warnings(
            ["文件数量较多，扫描结果已截断；可提高年龄阈值或减少类别后再扫"], 2
        )
        assert truncated.startswith("Many files found; scan results were truncated")
    finally:
        i18n.set_language(previous)


def test_runtime_tab_hint_matches_actual_tabs() -> None:
    previous = i18n.current_preference()
    try:
        i18n.set_language("en")
        text = i18n.tr("基本、告警、清理、维护四个运行子页")
        assert "General" in text and "Alerts" in text
        assert "Monitoring" not in text
    finally:
        i18n.set_language(previous)
