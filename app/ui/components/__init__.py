"""components - 通用控件库（按职责分文件，导入路径保持不变）。

原则：
  1. 视觉表现统一由 tokens + QSS 决定，组件自身不硬编码颜色；
  2. 需要动画/自绘的控件在 paintEvent 里读取当前令牌，主题切换后无需重建；
  3. 所有控件都提供一致的 hover / focus / disabled 观感。

以前这些控件全挤在一个 900 行的 components.py 里，现在按「容器 / 导航 /
输入 / 仪表 / 提示」拆开；对外仍然 `from .components import Card, Switch`
即可，调用方无需改动。
"""

from __future__ import annotations

from .alert import AlertPopup
from .attribution import AttributionCard, AttributionChart
from .base import (
    Card,
    EmptyState,
    PageHeader,
    SettingRow,
    chip,
    divider,
    icon_button,
    icon_label,
    layout_of,
    t,
)
from .controls import (
    Combo,
    DawnBadge,
    DawnTiltSlider,
    FontCombo,
    Segmented,
    SwatchRow,
    Switch,
    search_box,
)
from .daylight import DayNightToggle
from .flow import FlowLayout, make_flow_host
from .gauge import MemoryGauge, StatBlock
from .glass import (
    ConsoleBackdrop,
    ConsoleHeader,
    GlassCard,
    IconTile,
    LivePill,
    TickerLabel,
)
from .llm_card import LlmCard
from .nav import GooeyNavDock, NavButton
from .outcome import OutcomeCard, ReboundCurve
from .palette_picker import PaletteGallery
from .resize_handle import SidebarResizeHandle
from .rewind import RewindUndoBar
from .scroll import GlassScrollBar, install_glass_scrollbar
from .tabs import GlassTabMenu
from .toast import Toast
from .trend import TrendCard, TrendChart
from .wheel import ModelWheel

__all__ = [
    "AlertPopup",
    "AttributionCard",
    "AttributionChart",
    "Card",
    "Combo",
    "ConsoleBackdrop",
    "ConsoleHeader",
    "DawnBadge",
    "DawnTiltSlider",
    "DayNightToggle",
    "EmptyState",
    "FlowLayout",
    "FontCombo",
    "GlassCard",
    "GlassScrollBar",
    "GlassTabMenu",
    "GooeyNavDock",
    "IconTile",
    "LivePill",
    "LlmCard",
    "MemoryGauge",
    "ModelWheel",
    "NavButton",
    "OutcomeCard",
    "PageHeader",
    "PaletteGallery",
    "TickerLabel",
    "ReboundCurve",
    "RewindUndoBar",
    "Segmented",
    "SettingRow",
    "SidebarResizeHandle",
    "StatBlock",
    "SwatchRow",
    "Switch",
    "Toast",
    "TrendCard",
    "TrendChart",
    "chip",
    "divider",
    "icon_button",
    "icon_label",
    "install_glass_scrollbar",
    "layout_of",
    "make_flow_host",
    "search_box",
    "t",
]
