"""
tokens.py - 设计令牌（Design Tokens）

把「颜色 / 字体 / 间距 / 圆角」从界面代码里抽出来，集中定义：

  1. 配色：深色与浅色两套中性色阶 + 由主色派生的状态色（hover / pressed / soft）。
     主色只负责 5 类落点：主按钮、选中态、仪表弧线、关键数值、开关开启态。
  2. 字体：UI 字体与等宽字体均可替换为系统内任意字体，字号整体可缩放。
  3. 间距与圆角：由密度档位（紧凑 / 标准 / 舒适）统一缩放。

约定：所有组件只从 Tokens 取值，不得硬编码颜色或字号，
这样设置页改一个值即可全局同步，避免「局部好看、整体不一致」。
"""

from __future__ import annotations

import threading
from contextlib import contextmanager, suppress
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from PySide6.QtGui import QFont, QFontDatabase

from ..core import a11y_prefs

# ---------------------------------------------------------------------------
# 主色预设
# v0.63.0 起默认「墨白」黑白灰：界面以中性色为主，主色只落在关键控件；
# 其余低饱和颜色保留给需要个人化配色的用户。
# ---------------------------------------------------------------------------
MONO_ACCENT = "#18181B"

ACCENT_PRESETS: List[Dict[str, str]] = [
    {"id": "ink", "name": "墨白", "hex": MONO_ACCENT},
    {"id": "aurora", "name": "极光青", "hex": "#22D3EE"},
    {"id": "azure", "name": "电光蓝", "hex": "#3B82F6"},
    {"id": "violet", "name": "霓虹紫", "hex": "#8B5CF6"},
    {"id": "emerald", "name": "薄荷绿", "hex": "#10B981"},
    {"id": "amber", "name": "琥珀金", "hex": "#F59E0B"},
    {"id": "rose", "name": "蔷薇粉", "hex": "#F43F5E"},
    {"id": "graphite", "name": "石墨灰", "hex": "#94A3B8"},
]

# 密度：只缩放间距与控件内边距，不缩放字号（字号由 font_scale 独立控制）
DENSITY_FACTORS: Dict[str, float] = {
    "compact": 0.84,
    "standard": 1.0,
    "comfortable": 1.16,
}

DENSITY_LABELS: Dict[str, str] = {
    "compact": "紧凑",
    "standard": "标准",
    "comfortable": "舒适",
}

THEME_MODE_LABELS: Dict[str, str] = {
    "dark": "深色",
    "light": "浅色",
    "system": "跟随系统",
}

UI_FONT_FALLBACKS = [
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "Segoe UI Variable Text",
    "Segoe UI",
    "Noto Sans SC",
    "PingFang SC",
]

MONO_FONT_FALLBACKS = [
    "Cascadia Mono",
    "JetBrains Mono",
    "Consolas",
    "Sarasa Mono SC",
    "Courier New",
]


# ---------------------------------------------------------------------------
# 颜色工具
# ---------------------------------------------------------------------------
def _to_rgb(value: str) -> Tuple[int, int, int]:
    text = str(value).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return (34, 211, 238)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return (34, 211, 238)


def _to_hex(rgb: Sequence[float]) -> str:
    red, green, blue = (max(0, min(255, int(round(value)))) for value in rgb)
    return f"#{red:02X}{green:02X}{blue:02X}"


def mix(first: str, second: str, ratio: float) -> str:
    """线性混合：ratio=0 返回 first，ratio=1 返回 second。"""
    ratio = max(0.0, min(1.0, float(ratio)))
    a, b = _to_rgb(first), _to_rgb(second)
    return _to_hex([a[i] + (b[i] - a[i]) * ratio for i in range(3)])


def lighten(value: str, ratio: float) -> str:
    return mix(value, "#FFFFFF", ratio)


def darken(value: str, ratio: float) -> str:
    return mix(value, "#000000", ratio)


def relative_luminance(value: str) -> float:
    """WCAG 相对亮度，用于决定主色上的文字用深色还是浅色。"""
    channels = []
    for raw in _to_rgb(value):
        c = raw / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def readable_on(background: str) -> str:
    """返回在该背景上对比度更高的前景色（纯黑或纯白）。

    AP92：旧实现用亮度 0.45 阈值直接选近黑 / 白，橙色等中等亮度主色上
    白字只有 2.8:1；改为比较黑 / 白两者的实际对比度，任意颜色至少 4.58:1。
    """
    dark_ratio = contrast_ratio("#000000", background)
    light_ratio = contrast_ratio("#FFFFFF", background)
    return "#000000" if dark_ratio >= light_ratio else "#FFFFFF"


def contrast_ratio(first: str, second: str) -> float:
    high, low = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def ensure_contrast_multi(color: str, backgrounds: Sequence[str], target: float = 3.2) -> str:
    """确保 color 与所有给定背景的对比度都达到 target（用于焦点环）。"""
    if all(contrast_ratio(color, bg) >= target for bg in backgrounds):
        return color
    toward = "#FFFFFF" if sum(relative_luminance(bg) for bg in backgrounds) / max(1, len(backgrounds)) < 0.5 else "#000000"
    value = color
    for step in range(1, 21):
        value = mix(color, toward, step * 0.05)
        if all(contrast_ratio(value, bg) >= target for bg in backgrounds):
            return value
    candidates = ("#FFFFFF", "#000000")
    return max(candidates, key=lambda item: min(contrast_ratio(item, bg) for bg in backgrounds))


def ensure_contrast(color: str, background: str, target: float = 4.6) -> str:
    """把 color 朝背景的反方向混合，直到与 background 的对比度达到 target。

    深色背景向白色混合、浅色背景向黑色混合：旧实现一律压黑，深色主题下
    紫色等中等亮度主色会越压越暗，最终变成纯黑文字（1.16:1 不可读）。
    """
    if contrast_ratio(color, background) >= target:
        return color
    toward = "#FFFFFF" if relative_luminance(background) < 0.5 else "#000000"
    value = color
    for step in range(1, 21):
        value = mix(color, toward, step * 0.05)
        if contrast_ratio(value, background) >= target:
            return value
    # 极端情况下返回与背景对比度更高的极端色
    return "#FFFFFF" if contrast_ratio("#FFFFFF", background) >= contrast_ratio("#000000", background) else "#000000"


def normalize_hex(value: Optional[str], fallback: str = "#18181B") -> str:
    """把用户输入归一成 #RRGGBB。

    接受 #RRGGBB / RRGGBB / #RGB / RGB：以前只认带 # 的 7 位，
    用户直接输入 8B5CF6 会被静默当成「没改」，看起来像主题色失效。
    """
    text = str(value or "").strip().upper()
    body = text[1:] if text.startswith("#") else text
    if len(body) == 6 and all(ch in "0123456789ABCDEF" for ch in body):
        return "#" + body
    if len(body) == 3 and all(ch in "0123456789ABCDEF" for ch in body):
        return "#" + "".join(ch * 2 for ch in body)
    return str(fallback).upper()


def system_prefers_light() -> bool:
    """读取 Windows 个性化设置中的应用主题偏好。"""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(value)
        finally:
            winreg.CloseKey(key)
    except Exception:  # noqa: BLE001 - 非 Windows 或读取失败时默认深色
        return False


# ---------------------------------------------------------------------------
# 字体可用性
# ---------------------------------------------------------------------------
_family_cache: Optional[List[str]] = None


def available_families() -> List[str]:
    """系统字体族列表（缓存，避免每次重建弹窗都查询）。"""
    global _family_cache
    if _family_cache is None:
        try:
            _family_cache = list(QFontDatabase.families())
        except Exception:  # noqa: BLE001
            _family_cache = []
    return _family_cache


def resolve_family(preferred: str, fallbacks: List[str], monospace: bool = False) -> str:
    """优先使用用户选择；不存在则按回退链取值，最后用系统默认。"""
    families = available_families()
    lowered = {name.lower(): name for name in families}
    if preferred and preferred.lower() in lowered:
        return lowered[preferred.lower()]
    for candidate in fallbacks:
        if candidate.lower() in lowered:
            return lowered[candidate.lower()]
    if families:
        return families[0]
    try:
        style = QFontDatabase.Monospace if monospace else QFontDatabase.GeneralFont
        return QFontDatabase.systemFont(style).family()
    except Exception:  # noqa: BLE001
        return "Segoe UI"


# ---------------------------------------------------------------------------
# 令牌主体
# ---------------------------------------------------------------------------
class Tokens:
    """一次主题计算的全部结果。界面只读，不修改。"""

    def __init__(self, config) -> None:
        self.mode = self._resolve_mode(str(config.get("ui.theme_mode", "light")))
        accent_raw = normalize_hex(config.get("ui.accent", MONO_ACCENT))
        self.density = str(config.get("ui.density", "standard"))
        if self.density not in DENSITY_FACTORS:
            self.density = "standard"
        self.density_factor = DENSITY_FACTORS[self.density]
        self.font_scale = max(0.8, min(1.6, float(config.get("ui.font_scale", 100) or 100) / 100.0))
        level = str(config.get("ui.motion_level", "full") or "full").lower()
        if level not in ("full", "low", "off"):
            level = "full"
        self.configured_motion_level = level
        # 兼容旧键：旧配置 / 外部脚本只写过 ui.show_animations=False 时仍按关闭动效处理
        if config.get("ui.show_animations", True) is False:
            self.configured_motion_level = "off"
        self.high_contrast = a11y_prefs.high_contrast_active(config.get("ui.high_contrast", "auto"))
        self.system_reduce_motion = a11y_prefs.reduce_motion_active()
        self.motion_level = self.configured_motion_level
        self.motion_reduced_by_system = False
        if self.system_reduce_motion and self.motion_level != "off":
            self.motion_level = "off"
            self.motion_reduced_by_system = True
        if self.high_contrast:
            # 高对比模式要求信息密度最低，动效统一关闭
            self.motion_level = "off"
        self.motion_low = self.motion_level == "low"
        self.animations = self.motion_level != "off"

        self.font_ui = resolve_family(str(config.get("ui.font_family", "") or ""), UI_FONT_FALLBACKS)
        self.font_mono = resolve_family(
            str(config.get("ui.mono_family", "") or ""), MONO_FONT_FALLBACKS, monospace=True
        )

        self._build_palette(accent_raw)

    # ---------- 构建 ----------
    @staticmethod
    def _resolve_mode(value: str) -> str:
        if value == "system":
            return "light" if system_prefers_light() else "dark"
        return "light" if value == "light" else "dark"

    def _build_palette(self, accent: str) -> None:
        """黑白灰高级白配色（v0.63.0 起，对齐组件库 affectUI clean 体系）。

        浅色：暖白页面底 + 纯白卡片 + 发丝级灰边；
        深色：近黑页面底 + 炭黑卡片 + 极淡白边；
        层次依靠中性明度差与细线，不靠彩色光晕。彩色只留给告警 / 成功状态，
        以及用户主动选择的非默认主色。
        """
        dark = self.mode == "dark"
        if self.high_contrast:
            self._build_high_contrast_palette()
            return
        if dark:
            self.bg = "#111113"
            self.sidebar = "#151517"
            self.surface = "#1C1C1F"
            self.surface_alt = "#242428"
            self.surface_hover = "#2C2C31"
            self.input = "#161618"
            self.border = "#34343B"
            self.border_strong = "#7A7A86"
            self.text = "#F4F4F5"
            self.text_dim = "#B8B8C2"
            self.text_faint = "#8B8B95"
            self.shadow = "#000000"
            accent_soft_ratio = 0.12
        else:
            self.bg = "#F4F4F5"
            self.sidebar = "#FAFAFA"
            self.surface = "#FFFFFF"
            self.surface_alt = "#F6F6F7"
            self.surface_hover = "#EFEFF1"
            self.input = "#FBFBFC"
            self.border = "#D9D9DE"
            self.border_strong = "#85858F"
            self.text = "#09090B"
            self.text_dim = "#52525B"
            self.text_faint = "#686871"
            self.shadow = "#D4D4D8"
            accent_soft_ratio = 0.075

        if accent.upper() == MONO_ACCENT:
            # 墨白：浅色用黑、深色自动翻转为白，保证同一种「黑白灰」配置在两种模式都可读
            effective = "#FAFAFA" if dark else MONO_ACCENT
            self.accent = effective
            self.accent_hover = "#FFFFFF" if dark else "#2E2E33"
            self.accent_press = "#D4D4D8" if dark else "#09090B"
            soft = 0.10 if dark else 0.075
            self.accent_soft = mix(self.surface, effective, soft)
            self.accent_soft_hover = mix(self.surface, effective, soft + 0.05)
            self.accent_line = mix(self.surface, effective, 0.28 if dark else 0.22)
            self.on_accent = "#111113" if dark else "#FFFFFF"
            self.accent_text = effective if dark else MONO_ACCENT
            self.accent_glow = mix(self.sidebar, effective, 0.045 if dark else 0.035)
        else:
            # 用户自定义主色：保持原派生逻辑
            self.accent = accent
            self.accent_hover = lighten(accent, 0.14) if dark else darken(accent, 0.08)
            self.accent_press = darken(accent, 0.14) if dark else darken(accent, 0.16)
            self.accent_soft = mix(self.surface, accent, accent_soft_ratio)
            self.accent_soft_hover = mix(self.surface, accent, accent_soft_ratio + 0.08)
            self.accent_line = mix(self.surface, accent, 0.34)
            self.on_accent = readable_on(accent)
            self.accent_text = ensure_contrast_multi(
                accent, (self.surface, self.accent_soft), target=4.6
            )
            self.accent_glow = mix(self.sidebar, accent, 0.10 if dark else 0.07)

        # 语义色：只用于状态，不参与装饰
        self.success = "#4ADE80" if dark else "#15803D"
        self.warning = "#FBBF24" if dark else "#B45309"
        self.danger = "#F87171" if dark else "#DC2626"
        self.success_soft = mix(self.surface, self.success, 0.14)
        self.warning_soft = mix(self.surface, self.warning, 0.14)
        self.danger_soft = mix(self.surface, self.danger, 0.14)
        # AP92：焦点环必须与页面底 / 卡片 / 次级面板都至少 3:1（WCAG 1.4.11）
        self.focus = ensure_contrast_multi(
            self.accent, (self.bg, self.surface, self.surface_alt), target=3.2
        )

    def _build_high_contrast_palette(self) -> None:
        """Windows 高对比 / 用户强制：纯黑底、白字、亮黄焦点与主色。

        该模式不走用户主色派生，避免低对比配色破坏可读性；所有文本 ≥ 7:1，
        边框与焦点环 ≥ 7:1，语义色使用高亮版本，且动效已统一关闭。
        """
        self.bg = "#000000"
        self.sidebar = "#000000"
        self.surface = "#000000"
        self.surface_alt = "#111111"
        self.surface_hover = "#1F1F1F"
        self.input = "#000000"
        self.border = "#FFFFFF"
        self.border_strong = "#FFFFFF"
        self.text = "#FFFFFF"
        self.text_dim = "#F2F2F2"
        self.text_faint = "#E0E0E0"
        self.shadow = "#000000"
        self.accent = "#FFFF00"
        self.accent_hover = "#FFFF66"
        self.accent_press = "#E6E600"
        self.accent_soft = "#1A1A00"
        self.accent_soft_hover = "#333300"
        self.accent_line = "#FFFF00"
        self.on_accent = "#000000"
        self.accent_text = "#FFFF00"
        self.accent_glow = "#000000"
        self.focus = "#FFFF00"
        self.success = "#00FF7F"
        self.warning = "#FFFF00"
        self.danger = "#FF8080"
        self.success_soft = "#002200"
        self.warning_soft = "#222200"
        self.danger_soft = "#220000"

    # ---------- 度量 ----------
    def fs(self, size: float) -> int:
        """字号（px），随用户缩放。"""
        return max(9, int(round(size * self.font_scale)))

    def sp(self, base: float) -> int:
        """间距（px），随密度缩放。"""
        return max(2, int(round(base * self.density_factor)))

    def radius(self, tier: str = "md") -> int:
        # v0.63.0：对齐 Aui clean 卡片的大圆角，卡片 16、控件 10、面板 22
        return {"sm": 10, "md": 16, "lg": 22, "pill": 999}[tier]

    def font(self, size: float = 13, weight: int = 400, mono: bool = False) -> QFont:
        font = QFont(self.font_mono if mono else self.font_ui)
        font.setPixelSize(self.fs(size))
        font.setWeight(QFont.Weight(weight))
        return font

    # ---------- 派生 ----------
    @property
    def is_dark(self) -> bool:
        return self.high_contrast or self.mode == "dark"


# ---------------------------------------------------------------------------
# 当前主题
#
# 为什么仍是模块级：本程序是单实例单窗口（main.py 里有 QLocalServer 兜底），
# 自绘控件在 paintEvent 里读令牌，逐控件传参只会把参数串一路铺到叶子控件，
# 收益为零。要支持「多窗口各自主题」才需要窗口级注入，那属于另一个设计。
#
# 能做的、也确实有用的一步：给测试和批量渲染提供作用域 t.use(tokens)，
# 作用域内 current() 返回指定令牌，退出后自动还原，不必改动全局单例。
# ---------------------------------------------------------------------------
_CURRENT: Optional[Tokens] = None
_SCOPE = threading.local()


def set_current(tokens: Tokens) -> None:
    global _CURRENT
    _CURRENT = tokens
    from ..resources import vector

    vector.clear_cache()


@contextmanager
def use(tokens: Tokens) -> Iterator[Tokens]:
    """在作用域内把 current() 固定为给定令牌（测试 / 离屏渲染用）。"""
    previous = getattr(_SCOPE, "tokens", None)
    _SCOPE.tokens = tokens
    try:
        yield tokens
    finally:
        if previous is None:
            with suppress(AttributeError):
                del _SCOPE.tokens
        else:
            _SCOPE.tokens = previous


def current() -> Tokens:
    scoped = getattr(_SCOPE, "tokens", None)
    if scoped is not None:
        return scoped

    global _CURRENT
    if _CURRENT is None:
        from ..core.config import Config

        _CURRENT = Tokens(Config())
    return _CURRENT
