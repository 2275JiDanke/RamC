"""主题层：颜色归一化、令牌与 QSS、主题重放、作用域。

主题这块最容易「改了看不出效果」，所以既测纯函数，也测重放机制本身。
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QLabel

from app.ui import tokens as tk
from app.ui.theme import build_stylesheet
from app.ui.theme_registry import ThemeRegistry
from app.ui.tokens import Tokens, normalize_hex


# ---------- 颜色 ----------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("#8b5cf6", "#8B5CF6"),
        ("8b5cf6", "#8B5CF6"),
        ("#abc", "#AABBCC"),
        ("abc", "#AABBCC"),
        ("  22D3EE  ", "#22D3EE"),
    ],
)
def test_normalize_hex_accepts_common_input(raw, expected):
    assert normalize_hex(raw) == expected


@pytest.mark.parametrize("raw", ["", None, "#12", "gggggg", "#12345"])
def test_normalize_hex_falls_back(raw):
    assert normalize_hex(raw, "#22D3EE") == "#22D3EE"


# ---------- 令牌 ----------
def test_tokens_derive_accent_and_contrast(config):
    config.set("ui.accent", "#FF0000")
    token = Tokens(config)

    assert token.accent == "#FF0000"
    assert token.on_accent in ("#000000", "#FFFFFF")
    assert token.accent_soft.upper().startswith("#")


def test_stylesheet_has_no_placeholders(config):
    css = build_stylesheet(Tokens(config))

    assert "__" not in css.replace("__init__", ""), "QSS 里不能残留未替换的占位符"
    assert "QWidget" in css


def test_density_scales_spacing(config):
    config.set("ui.density", "compact")
    compact = Tokens(config).sp(10)
    config.set("ui.density", "comfortable")
    comfortable = Tokens(config).sp(10)

    assert compact < comfortable


# ---------- 配色分层与对比度 ----------
def _contrast(first: str, second: str) -> float:
    la, lb = sorted((tk.relative_luminance(first), tk.relative_luminance(second)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_palette_layers_go_up_in_brightness(config, mode):
    """页面底 → 卡片面 → 悬停面，一层比一层亮（深色模式则一层比一层更亮）。

    旧配色把这三层压在同一片颜色上，卡片只能靠一根描边区分；
    这个断言把「景深」变成可测的约束，避免以后随手改回一片平色。
    """
    config.set("ui.theme_mode", mode)
    token = Tokens(config)
    contrast_side = _contrast(token.bg, token.sidebar)

    assert contrast_side >= 1.01
    if mode == "dark":
        assert tk.relative_luminance(token.bg) < tk.relative_luminance(token.surface)
        assert tk.relative_luminance(token.surface) < tk.relative_luminance(token.surface_hover)
    else:
        assert tk.relative_luminance(token.bg) <= tk.relative_luminance(token.surface)


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_body_text_keeps_aa_contrast(config, mode):
    """正文与主色文字在各自底色上都要达到 WCAG AA（4.5:1）。"""
    config.set("ui.theme_mode", mode)
    token = Tokens(config)

    assert _contrast(token.text, token.surface) >= 7.0, "正文对比度应到 AAA"
    assert _contrast(token.text_dim, token.surface) >= 4.5, "次要文字至少 AA"
    # 主色既做填充也做文字：若原始主色在表面 / 软底上不够 AA，则文字用调整后的 accent_text
    assert _contrast(token.accent_text, token.surface) >= 4.5, "主色文字至少 AA"
    if (
        _contrast(token.accent, token.surface) >= 4.6
        and _contrast(token.accent, token.accent_soft) >= 4.6
    ):
        assert token.accent_text == token.accent
    else:
        assert token.accent_text != token.accent


# ---------- 主题重放 ----------
class _Probe(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.calls = 0

    def apply_theme(self) -> None:
        self.calls += 1


class _Subscriber:
    def __init__(self) -> None:
        self.calls = 0

    def retheme(self) -> None:
        self.calls += 1


def test_replay_visits_widgets_and_subscribers(qapp):
    from PySide6.QtWidgets import QWidget

    root = QWidget()
    probe = _Probe(root)
    subscriber = _Subscriber()

    registry = ThemeRegistry()
    registry.register(subscriber)
    try:
        visited = registry.replay(root)
    finally:
        root.close()
        root.deleteLater()
        qapp.processEvents()

    assert probe.calls == 1
    assert subscriber.calls == 1
    assert visited >= 1


def test_replay_guards_recursion(qapp):
    from PySide6.QtWidgets import QWidget

    registry = ThemeRegistry()

    class _Loop(QLabel):
        def apply_theme(self) -> None:
            registry.replay(self)

    root = QWidget()
    _Loop(root)

    try:
        registry.replay(root)  # 不抛异常即通过
    finally:
        root.close()
        root.deleteLater()
        qapp.processEvents()


def test_replay_survives_broken_widget(qapp):
    from PySide6.QtWidgets import QWidget

    class _Broken(QLabel):
        def apply_theme(self) -> None:
            raise RuntimeError("故意失败")

    root = QWidget()
    _Broken(root)
    probe = _Probe(root)

    try:
        ThemeRegistry().replay(root)
    finally:
        root.close()
        root.deleteLater()
        qapp.processEvents()

    assert probe.calls == 1, "一个控件炸了不该影响其它控件"


# ---------- 令牌作用域 ----------
def test_use_scope_restores_previous(config):
    original = tk.current()
    other = Tokens(config)

    with tk.use(other):
        assert tk.current() is other
    assert tk.current() is original


# ---------- 行内按钮 / 列表控件（AP15 发现的两处漏样式） ----------
def test_row_action_button_keeps_padding_small_enough_for_two_chars(config):
    """控制台每行的「清理」按钮说明为什么 QSS 要单独给它一条规则。

    按钮宽 54px（字号 11px 时两字约 22px），而 QPushButton 默认左右内边距是 16px，
    内容区只剩 54-32-2=20px，正好比两个字窄——「清」的三点水被切掉，看起来像「育理」。
    这里守住「内边距不超过 6px」，改大就会重新裁字。
    """
    token = Tokens(config)
    css = build_stylesheet(token)
    start = css.index("QPushButton#RowAction {")
    block = css[start : css.index("}", start)]
    pad = token.sp(6)
    assert f"padding: 0 {pad}px" in block
    # 54 - 2*6 - 2(边框) 必须放得下两个字
    from PySide6.QtGui import QFontMetrics

    metrics = QFontMetrics(token.font(11, 600))
    assert token.sp(54) - 2 * pad - 2 >= metrics.horizontalAdvance("清理")


def test_stylesheet_covers_list_widgets(config):
    """QListWidget 不写样式会回落 Fusion 默认灰板（跳过名单对话框）。"""
    css = build_stylesheet(Tokens(config))
    assert "QListWidget {" in css
    assert "QListWidget::item:selected" in css
