"""beta0.0.22：黑白主色 + 参考图紫系高亮点配色回归。"""

from __future__ import annotations

import colorsys
import json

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


def _count_pixels(image, hex_color: str) -> int:
    rgb = int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if (color.red(), color.green(), color.blue()) == rgb:
                count += 1
    return count


def test_default_is_ink_and_violet_spot_is_from_reference_palette() -> None:
    assert CONFIG_VERSION == 14
    assert tk.DEFAULT_ACCENT == "#18181B"
    assert tk.MONO_ACCENT == "#18181B"
    assert schema.UISettings().accent == tk.DEFAULT_ACCENT
    assert settings_draft.DEFAULT_APPEARANCE["ui.accent"] == tk.DEFAULT_ACCENT
    assert recommended_appearance()["ui.accent"] == tk.DEFAULT_ACCENT

    assert tk.ACCENT_PRESETS[0]["id"] == "ink"
    assert tk.ACCENT_PRESETS[0]["hex"] == "#18181B"
    assert all(preset["id"] != "azure" for preset in tk.ACCENT_PRESETS)
    assert all(str(preset["hex"]).upper() != "#2563EB" for preset in tk.ACCENT_PRESETS)

    # 参考图取色的紫系高亮点：色相在紫罗兰区间，不是电光蓝
    assert tk.SPOT_LIGHT == "#7C3AED"
    assert tk.SPOT_DARK == "#C4B5FD"
    h, s, v = colorsys.rgb_to_hsv(0x7C / 255, 0x3A / 255, 0xED / 255)
    assert 0.68 < h < 0.80, h
    assert s >= 0.75 and v >= 0.85


def test_minimal_surfaces_are_warm_neutral_black_and_white() -> None:
    light = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
    dark = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "dark", "ui.high_contrast": "off"}))
    assert light.flat and dark.flat
    assert light.bg == "#F6F5F4" and light.surface == "#FFFFFF" and light.surface_alt == "#F1F0EE"
    assert dark.bg == "#0E0D0C" and dark.surface == "#191817" and dark.surface_alt == "#232120"

    # 暖调黑白：各表面与边框的红通道不低于蓝通道，不再走冷蓝底
    for token in (light, dark):
        for color in (token.bg, token.sidebar, token.surface, token.surface_alt, token.border):
            assert int(color[1:3], 16) >= int(color[5:7], 16), (token.mode, color)

    # 主色黑白，高亮点紫系分别取自参考图的浅/深色
    assert light.accent == "#18181B" and dark.accent == "#FAFAFA"
    assert light.spot == tk.SPOT_LIGHT and dark.spot == tk.SPOT_DARK
    assert light.spot_soft != light.accent_soft
    assert dark.spot_soft != dark.accent_soft
    assert light.spot_glow != light.surface_alt
    assert tk.contrast_ratio(light.spot_text, light.surface) >= 4.5
    assert tk.contrast_ratio(dark.spot_text, dark.surface) >= 4.5
    assert light.focus == light.spot
    assert dark.focus == dark.spot


def test_classic_and_custom_accent_keep_their_original_derivation() -> None:
    classic = tk.Tokens(
        _FakeConfig(
            **{
                "ui.theme_mode": "light",
                "ui.theme_style": "classic",
                "ui.high_contrast": "off",
            }
        )
    )
    assert classic.flat is False
    assert classic.bg == "#F4F4F5"
    assert classic.spot == classic.accent
    assert classic.spot_soft == classic.accent_soft
    assert "qlineargradient" in build_stylesheet(classic)

    custom = tk.Tokens(
        _FakeConfig(
            **{
                "ui.theme_mode": "light",
                "ui.theme_style": "minimal",
                "ui.accent": "#7C3AED",
                "ui.high_contrast": "off",
            }
        )
    )
    assert custom.accent == "#7C3AED"
    assert custom.spot == custom.accent
    assert custom.spot_soft == custom.accent_soft


def test_qss_uses_ink_for_primary_and_violet_spot_for_soft_highlights() -> None:
    token = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
    qss = build_stylesheet(token)
    assert "qlineargradient" not in qss
    assert (
        f"QLabel#CardIcon {{\n    background: {token.spot_soft}; "
        f"border: 1px solid {token.spot_line};" in qss
    )
    assert f"QLabel#Chip {{\n    background: {token.spot_soft}; color: {token.spot_text};" in qss
    assert (
        f"QPushButton#Primary {{\n    background: {token.accent}; color: {token.on_accent};" in qss
    )
    assert (
        f"QWidget#GlassWell {{\n    background: {token.surface}; "
        f"border: 1px solid {token.border};" in qss
    )
    assert tk.contrast_ratio(token.on_accent, token.accent) >= 4.5
    assert tk.contrast_ratio(token.spot_text, token.spot_soft) >= 4.5


def test_segmented_remains_ink_while_gauge_and_live_pill_use_violet_spot(qtbot) -> None:
    from app.ui.components.controls import Segmented
    from app.ui.components.gauge import MemoryGauge
    from app.ui.components.glass import LivePill

    token = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
    previous = tk.current()
    try:
        tk.set_current(token)

        seg = Segmented(["外观", "运行"])
        qtbot.addWidget(seg)
        seg.resize(240, 36)
        seg.show()
        seg_image = seg.grab().toImage()
        assert _count_pixels(seg_image, token.accent) > 300
        assert _count_pixels(seg_image, token.on_accent) > 50
        assert _count_pixels(seg_image, token.spot) == 0

        gauge = MemoryGauge("占用")
        qtbot.addWidget(gauge)
        gauge.resize(150, 150)
        gauge.set_value(64, token.spot, animate=False)
        gauge.show()
        gauge_image = gauge.grab().toImage()
        assert _count_pixels(gauge_image, token.spot) > 100

        pill = LivePill("实时监控中", "live")
        qtbot.addWidget(pill)
        pill.resize(128, 30)
        pill.show()
        pill_image = pill.grab().toImage()
        assert _count_pixels(pill_image, token.spot) > 20
        assert _count_pixels(pill_image, tk.mix(token.surface, token.spot, 0.16)) > 50
    finally:
        tk.set_current(previous)


def test_config_v14_retires_electric_blue_and_keeps_custom_colors(tmp_path) -> None:
    fresh = Config(str(tmp_path / "fresh.json"))
    assert fresh.get("version") == 14
    assert fresh.get("ui.accent") == "#18181B"

    blue_path = tmp_path / "v13_blue.json"
    blue_path.write_text(
        json.dumps({"version": 13, "ui": {"accent": "#2563EB", "theme_style": "minimal"}}),
        encoding="utf-8",
    )
    blue = Config(str(blue_path))
    assert blue.get("version") == 14
    assert blue.get("ui.accent") == "#18181B"

    violet_path = tmp_path / "v13_violet.json"
    violet_path.write_text(
        json.dumps({"version": 13, "ui": {"accent": "#7C3AED", "theme_style": "minimal"}}),
        encoding="utf-8",
    )
    violet = Config(str(violet_path))
    assert violet.get("version") == 14
    assert violet.get("ui.accent") == "#7C3AED"
