"""AP45（v0.63.0）：黑白灰高级白主题、配置迁移、通知堆叠与侧栏分隔手柄。"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt

from app.core.config import Config
from app.core.constants import CONFIG_VERSION
from app.ui import tokens as tk
from app.ui.components.controls import Segmented, Switch
from app.ui.components.gauge import MemoryGauge
from app.ui.components.glass import ConsoleBackdrop, GlassCard, IconTile, LivePill
from app.ui.components.resize_handle import SidebarResizeHandle
from app.ui.components.toast import Toast
from app.ui.tokens import Tokens


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((tk.relative_luminance(a), tk.relative_luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_default_theme_is_light_ink_monochrome(tmp_path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    token = Tokens(cfg)

    assert cfg.get("ui.theme_mode") == "light"
    assert str(cfg.get("ui.accent")).upper() == "#18181B"
    assert tk.ACCENT_PRESETS[0]["id"] == "ink"
    assert tk.ACCENT_PRESETS[0]["hex"] == "#18181B"
    assert token.mode == "light"
    assert token.accent == "#18181B"
    assert token.on_accent == "#FFFFFF"
    assert token.accent_text == token.accent
    assert _contrast(token.accent_text, token.surface) >= 4.5
    assert _contrast(token.text_dim, token.surface) >= 4.5
    # 黑白灰：页面底与卡片面几乎无彩度，只靠明度分层
    assert tk.relative_luminance(token.surface) > tk.relative_luminance(token.bg)
    assert tk.relative_luminance(token.sidebar) >= tk.relative_luminance(token.bg)
    assert token.radius("md") == 16
    assert token.radius("lg") == 22


def test_ink_accent_flips_for_dark_mode(tmp_path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("ui.theme_mode", "dark")
    cfg.set("ui.accent", "#18181B")
    token = Tokens(cfg)

    assert token.mode == "dark"
    assert token.accent == "#FAFAFA"  # 深色下墨白翻成白，保证可读
    assert token.on_accent == "#111113"
    assert _contrast(token.accent_text, token.surface) >= 4.5
    assert _contrast(token.text_dim, token.surface) >= 4.5
    assert tk.relative_luminance(token.surface) > tk.relative_luminance(token.bg)


def test_custom_accent_is_preserved(tmp_path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("ui.theme_mode", "light")
    cfg.set("ui.accent", "#F97316")
    token = Tokens(cfg)

    assert token.accent == "#F97316"
    assert token.accent_text != token.accent  # 浅底上的亮色自定义主色会压暗成可读文字色
    assert _contrast(token.accent_text, token.surface) >= 4.5


def test_migration_v11_moves_old_default_to_ink_only(tmp_path) -> None:
    assert CONFIG_VERSION == 11

    old_default = tmp_path / "old_default.json"
    old_default.write_text(
        json.dumps({"version": 10, "ui": {"theme_mode": "dark", "accent": "#22D3EE"}}),
        encoding="utf-8",
    )
    cfg = Config(str(old_default))
    assert cfg.get("version") == 11
    assert cfg.get("ui.theme_mode") == "light"
    assert str(cfg.get("ui.accent")).upper() == "#18181B"

    custom = tmp_path / "custom.json"
    custom.write_text(
        json.dumps({"version": 10, "ui": {"theme_mode": "dark", "accent": "#F97316"}}),
        encoding="utf-8",
    )
    cfg2 = Config(str(custom))
    assert cfg2.get("version") == 11
    assert cfg2.get("ui.theme_mode") == "dark"
    assert str(cfg2.get("ui.accent")).upper() == "#F97316"

    light_cyan = tmp_path / "light_cyan.json"
    light_cyan.write_text(
        json.dumps({"version": 10, "ui": {"theme_mode": "light", "accent": "#22D3EE"}}),
        encoding="utf-8",
    )
    cfg3 = Config(str(light_cyan))
    assert cfg3.get("ui.theme_mode") == "light"
    assert str(cfg3.get("ui.accent")).upper() == "#22D3EE"


def test_toast_stack_keeps_three_and_promotes_next(qtbot) -> None:
    from PySide6.QtWidgets import QWidget

    parent = QWidget()
    parent.resize(600, 420)
    parent.show()
    qtbot.addWidget(parent)
    toast = Toast(parent)
    qtbot.addWidget(toast)

    toast.show_message("第一条")
    first_h = toast.height()
    toast.show_message("第二条")
    toast.show_message("第三条")
    toast.show_message("第四条")
    qtbot.wait(300)  # 等堆叠高度动画落定

    assert len(toast._items) == 3  # 最多叠加 3 条，最旧的被挤掉
    assert toast._items[0][0] == "第四条"
    assert toast._items[-1][0] == "第二条"
    assert toast.height() > first_h  # 后面的卡片在下方露出一截

    toast._finish_dismiss()
    assert toast._items[0][0] == "第三条"
    toast._finish_dismiss()
    assert toast._items[0][0] == "第二条"
    toast._finish_dismiss()
    assert not toast.isVisible()
    assert toast._items == []
    parent.close()


def test_sidebar_handle_keyboard_and_double_click(qtbot) -> None:
    handle = SidebarResizeHandle()
    qtbot.addWidget(handle)
    steps = []
    resets = []
    handle.stepRequested.connect(steps.append)
    handle.resetRequested.connect(lambda: resets.append(True))

    qtbot.keyClick(handle, Qt.Key_Right)
    qtbot.keyClick(handle, Qt.Key_Left)
    qtbot.keyClick(handle, Qt.Key_Home)

    assert len(steps) == 2
    assert steps[0] > 0 and steps[1] < 0
    assert resets == [True]
    assert "调整侧边栏宽度" in handle.accessibleName()


def test_main_window_sidebar_resize_and_reset(main_window, qtbot) -> None:
    window = main_window
    window.resize(1280, 820)
    window.show()
    qtbot.wait(50)
    token = window.tokens
    base = token.sp(236)

    window._on_sidebar_drag_started()
    window._on_sidebar_dragged(token.sp(2000))
    assert window.sidebar.width() == token.sp(320)  # 上限保护

    window._on_sidebar_dragged(-token.sp(3000))
    assert window.sidebar.width() == token.sp(184)  # 下限保护

    window._on_sidebar_reset()
    qtbot.wait(320)
    assert window.sidebar.width() == base
    assert window._sidebar_custom is False

    window._on_sidebar_step(token.sp(12))
    assert window.sidebar.width() == base + token.sp(12)
    assert window._sidebar_custom is True


def test_clean_components_render(qtbot) -> None:
    widgets = [
        GlassCard(tone="hero"),
        ConsoleBackdrop(),
        IconTile("bolt"),
        LivePill("实时监控中", "live"),
        MemoryGauge("占用"),
    ]
    for widget in widgets:
        widget.resize(320, 180)
        qtbot.addWidget(widget)
        widget.show()
        widget.grab()

    seg = Segmented(["深色", "浅色", "跟随系统"], 1)
    qtbot.addWidget(seg)
    seg.show()
    seg.grab()
    sw = Switch(True)
    qtbot.addWidget(sw)
    sw.show()
    sw.grab()
    sw.toggle()
    assert sw.isChecked() is False