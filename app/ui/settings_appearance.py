"""
settings_appearance.py - 设置页「外观」卡

v0.31.0 从 settings.py 拆出的第六块。这里管的是「看起来什么样」：
明暗模式、主题色（预设 + HEX）、界面字体与等宽字体、字号缩放、密度、动效。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性与装配方法；
控件属性名与信号契约不变（apply_theme 与主窗口的调用照旧）。
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n, onboarding
from ..core.config import Config
from . import tokens as tk
from .components import (
    Card,
    Combo,
    DawnTiltSlider,
    GlassCard,
    PaletteGallery,
    Segmented,
    SettingRow,
    SwatchRow,
    install_glass_scrollbar,
)
from .settings_draft import DEFAULT_APPEARANCE, AppearanceDraft
from .settings_meta import RUN_TAB_HINTS

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


class _PreviewConfig:
    """把外观草稿包装成 ``Tokens`` 需要的只读配置接口。"""

    def __init__(self, values: dict) -> None:
        self._values = dict(values)

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)


class AppearancePreviewCanvas(QWidget):
    """设置 → 外观顶部的实时预览画布（v0.65.1）。

    自绘一扇迷你窗口：标题栏（三点 + 主色胶囊）、文本骨架条、内存
    仪表（环形 / 潮汐）与开关。随明暗、主色、字体、字号、密度、动效
    档位即时重绘，让用户不用来回切换页面验证效果。
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("AppearancePreviewCanvas")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._density = "standard"
        self._gauge = "ring"
        self._motion = "full"
        self._preview_token: Optional[tk.Tokens] = None

    def update_preferences(self, density: str, gauge: str, motion: str) -> None:
        self._density = density
        self._gauge = gauge
        self._motion = motion
        self.update()

    def set_preview_token(self, token: Optional[tk.Tokens]) -> None:
        """beta0.0.23：传入按未应用草稿构造的令牌，点「应用」前即可预览配色。"""
        self._preview_token = token
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt 命名的重写
        token = self._preview_token or tk.current()
        w = float(self.width())
        h = float(self.height())
        if w <= 2 or h <= 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 迷你窗口外壳：圆角玻璃底 + 1px 发丝边。
        radius = float(token.radius("lg"))
        painter.setPen(QPen(QColor(token.border), 1))
        painter.setBrush(QColor(token.surface_alt))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)

        # 标题栏：左侧三点，右侧主色胶囊。
        dot = max(2.4, h * 0.034)
        dot_y = h * 0.145
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(tk.mix(token.surface_alt, token.text_faint, 0.55)))
        for index in range(3):
            painter.drawEllipse(QPointF(w * 0.045 + index * dot * 2.5, dot_y), dot, dot)
        accent_rect = QRectF(w * 0.78, h * 0.085, w * 0.16, h * 0.12)
        painter.setBrush(QColor(token.accent))
        painter.drawRoundedRect(accent_rect, accent_rect.height() / 2, accent_rect.height() / 2)
        # 标题栏下的细分隔线
        painter.setPen(QPen(QColor(token.border), 1))
        painter.drawLine(QPointF(w * 0.045, h * 0.24), QPointF(w * 0.955, h * 0.24))

        # 左侧文本骨架：行距随密度档位变化。
        spacing_factor = {"compact": 0.82, "comfortable": 1.22}.get(self._density, 1.0)
        line_h = max(3.0, h * 0.070)
        strong = QColor(tk.mix(token.surface_alt, token.text, 0.78))
        medium = QColor(tk.mix(token.surface_alt, token.text_dim, 0.55))
        faint = QColor(tk.mix(token.surface_alt, token.text_faint, 0.42))
        left_x = w * 0.055
        y = h * 0.36
        width_factors = (0.40, 0.31, 0.24)
        brushes = (strong, medium, faint)
        for index, (w_factor, brush) in enumerate(zip(width_factors, brushes, strict=True)):
            bar_h = line_h * (1.0 if index == 0 else 0.72)
            painter.setPen(Qt.NoPen)
            painter.setBrush(brush)
            painter.drawRoundedRect(QRectF(left_x, y, w * w_factor, bar_h), bar_h / 2, bar_h / 2)
            y += bar_h + line_h * 0.72 * spacing_factor

        # 右侧内存仪表：环形弧线或潮汐液面，固定 64% 示意值。
        ratio = 0.64
        gauge_cx = w * 0.805
        gauge_cy = h * 0.53
        gauge_r = min(w * 0.115, h * 0.27)
        ring_w = max(2.6, gauge_r * 0.18)
        if self._gauge == "tide":
            clip = QPainterPath()
            clip.addEllipse(QPointF(gauge_cx, gauge_cy), gauge_r, gauge_r)
            painter.save()
            painter.setClipPath(clip)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(tk.mix(token.surface_alt, token.spot, 0.16)))
            painter.drawEllipse(QPointF(gauge_cx, gauge_cy), gauge_r, gauge_r)
            surface_y = gauge_cy + gauge_r - 2.0 * gauge_r * ratio
            wave_h = max(1.8, gauge_r * 0.07)
            phase = 0.0 if self._motion == "off" else math.pi * 0.55
            wave = QPainterPath()
            steps = 28
            for step in range(steps + 1):
                t = step / steps
                x = gauge_cx - gauge_r + t * gauge_r * 2.0
                wy = surface_y + math.sin(t * math.pi * 2.4 + phase) * wave_h
                if step == 0:
                    wave.moveTo(x, wy)
                else:
                    wave.lineTo(x, wy)
            wave.lineTo(gauge_cx + gauge_r, gauge_cy + gauge_r)
            wave.lineTo(gauge_cx - gauge_r, gauge_cy + gauge_r)
            wave.closeSubpath()
            water = QColor(token.spot)
            water.setAlphaF(0.55)
            painter.setBrush(water)
            painter.drawPath(wave)
            wave2 = QPainterPath()
            for step in range(steps + 1):
                t = step / steps
                x = gauge_cx - gauge_r + t * gauge_r * 2.0
                wy = surface_y + math.sin(t * math.pi * 2.4 + phase + 1.1) * wave_h * 0.8
                if step == 0:
                    wave2.moveTo(x, wy)
                else:
                    wave2.lineTo(x, wy)
            wave2.lineTo(gauge_cx + gauge_r, gauge_cy + gauge_r)
            wave2.lineTo(gauge_cx - gauge_r, gauge_cy + gauge_r)
            wave2.closeSubpath()
            water2 = QColor(token.spot)
            water2.setAlphaF(0.28)
            painter.setBrush(water2)
            painter.drawPath(wave2)
            painter.restore()
            painter.setPen(QPen(QColor(token.border), 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(gauge_cx, gauge_cy), gauge_r, gauge_r)
        else:
            track_rect = QRectF(
                gauge_cx - gauge_r, gauge_cy - gauge_r, gauge_r * 2.0, gauge_r * 2.0
            )
            track_pen = QPen(QColor(token.border), ring_w)
            track_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(track_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawArc(track_rect, 90 * 16, -250 * 16)
            arc_pen = QPen(QColor(token.spot), ring_w)
            arc_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(arc_pen)
            painter.drawArc(track_rect, 90 * 16, int(-250 * 16 * ratio))
        painter.setPen(QColor(tk.mix(token.surface_alt, token.text, 0.86)))
        painter.setFont(token.font(10, 600))
        painter.drawText(
            QRectF(gauge_cx - gauge_r, gauge_cy - gauge_r, gauge_r * 2.0, gauge_r * 2.0),
            Qt.AlignCenter,
            "64%",
        )

        # 底部：三个小胶囊（选中态用主色）+ 右侧开关。
        chip_y = h * 0.80
        chip_h = max(3.2, h * 0.065)
        chip_x = left_x
        for index, factor in enumerate((0.11, 0.085, 0.095)):
            chip_w = w * factor
            painter.setPen(Qt.NoPen)
            painter.setBrush(
                QColor(token.accent)
                if index == 0
                else QColor(tk.mix(token.surface_alt, token.text_faint, 0.28))
            )
            painter.drawRoundedRect(QRectF(chip_x, chip_y, chip_w, chip_h), chip_h / 2, chip_h / 2)
            chip_x += chip_w + w * 0.022
        sw_w = max(16.0, w * 0.095)
        sw_h = max(7.0, h * 0.095)
        sw_x = w * 0.86 - sw_w
        sw_y = chip_y + (chip_h - sw_h) / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(token.accent))
        painter.drawRoundedRect(QRectF(sw_x, sw_y, sw_w, sw_h), sw_h / 2, sw_h / 2)
        knob = max(2.4, sw_h * 0.36)
        painter.setBrush(QColor(token.on_accent))
        painter.drawEllipse(QPointF(sw_x + sw_w - sw_h / 2, sw_y + sw_h / 2), knob, knob)
        painter.end()


class SettingsAppearanceMixin(_PageBase):
    """设置 → 外观。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    themeChanged: Signal
    languageApplied: Signal
    statusMessage: Signal
    seg_mode: Segmented
    seg_theme_style: Segmented
    swatches: SwatchRow
    edt_accent: QLineEdit
    cmb_font: Combo
    cmb_mono: Combo
    sld_scale: QSlider
    lbl_scale: QLabel
    seg_density: Segmented
    seg_motion: Segmented
    seg_high_contrast: Segmented
    lbl_a11y_state: QLabel
    seg_runtime: Any
    pages: Any
    lbl_section_hint: QLabel
    lbl_runtime_hint: QLabel

    def retranslate(self) -> None:
        """语言切换时刷新动态摘要（预览标题、分区提示、运行子页提示）。

        i18n_ui.translate_widget_tree 会优先调用本方法；这些标签的原文是
        运行期按配置拼出来的复合文案，必须先清掉旧的静态原文缓存，否则后续
        `_set_text` 会拿旧语言文案把新翻译覆盖回去。
        """
        for attr in (
            "lbl_preview_title",
            "lbl_preview_meta",
            "lbl_a11y_state",
            "lbl_appearance_dirty",
            "lbl_section_hint",
            "lbl_runtime_hint",
        ):
            label = getattr(self, attr, None)
            if label is not None:
                label.setProperty("_i18n_src_text", None)
        self._refresh_appearance_preview()
        self._update_appearance_apply_bar()
        section_hint = getattr(self, "_refresh_section_hint", None)
        if callable(section_hint):
            pages = getattr(self, "pages", None)
            if pages is not None:
                section_hint(max(0, min(pages.count() - 1, pages.currentIndex())))
        runtime_hint = getattr(self, "_refresh_runtime_hint", None)
        if callable(runtime_hint):
            runtime_hint()

    def _reflow_appearance_columns(self, force: bool = False) -> None:
        """外观页双列随窗口宽度/字号自动切换单列，避免窄窗下横向裁切。"""
        columns = getattr(self, "_appearance_columns", None)
        if columns is None:
            return
        token = tk.current()
        width = self.width()
        vertical = token.font_scale >= 1.3 or width < token.sp(1040)
        if not force and getattr(self, "_appearance_vertical", None) == vertical:
            return
        self._appearance_vertical = vertical
        columns.setDirection(QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight)
        if vertical:
            columns.setStretch(0, 0)
            columns.setStretch(1, 0)
        else:
            columns.setStretch(0, 5)
            columns.setStretch(1, 4)

    def _refresh_runtime_hint(self, index: Optional[int] = None) -> None:
        if not hasattr(self, "lbl_runtime_hint") or not hasattr(self, "seg_runtime"):
            return
        idx = self.seg_runtime.currentIndex() if index is None else index
        tabs: List[str] = getattr(self, "_runtime_tabs", [])
        if 0 <= idx < len(tabs):
            text = RUN_TAB_HINTS.get(tabs[idx], "")
            self.lbl_runtime_hint.setText(i18n.tr(text) if text else "")
        self.lbl_runtime_hint.setVisible(tk.current().font_scale < 1.3)

    def _mark_last_setting_rows(self) -> None:
        """给每张卡片内最后一条 SettingRow 打上 last 动态属性，QSS 去掉末行底线。"""
        for card in self.findChildren(GlassCard):
            rows = [w for w in card.findChildren(SettingRow) if w.parentWidget() is card]
            if rows:
                rows[-1].setProperty("last", True)

    def _card(
        self,
        title: str,
        desc: str = "",
        stretch: int = 0,
        target: Any = None,
        icon: Optional[str] = None,
    ) -> Card:
        raise NotImplementedError

    def _set_bool(self, key: str, value: bool, theme: bool = False) -> None:
        """由 SettingsPage 提供：写布尔值并按需触发换肤。"""
        raise NotImplementedError

    def _on_bool_changed(self, key: str, value: bool, custom: Any, widget: Any = None) -> None:
        raise NotImplementedError

    def _warn_save_failed(self, what: str = "设置") -> None:
        raise NotImplementedError

    def _on_choice_changed(
        self,
        key: str,
        value: str,
        widget: Any = None,
        options: Optional[List[str]] = None,
    ) -> None:
        raise NotImplementedError

    def _build_appearance(self) -> None:
        token = tk.current()
        # AP-171：外观改动先进入草稿，点「应用」时才一次性写盘并换肤。
        self._appearance_draft = AppearanceDraft(self.config)
        self._accent_committed = str(self.config.get("ui.accent", self.DEFAULT_ACCENT))

        # 体验模式（beta0.0.7）：简单 / 高级只影响显隐，不改底层配置。
        mode_card = self._card(
            "体验模式",
            i18n.tr("简单模式只保留性能守护常用动作；高级模式开放全部规则、阈值、备份与诊断"),
            icon="sliders",
        )
        simple = onboarding.current_mode(self.config) == onboarding.MODE_SIMPLE
        self.seg_experience_mode = Segmented(["简单", "高级"], 0 if simple else 1)
        self.seg_experience_mode.setAccessibleName(i18n.tr("体验模式"))
        self.seg_experience_mode.changed.connect(self._on_experience_mode_changed)
        mode_card.body.addWidget(
            SettingRow(
                "体验模式",
                i18n.tr("切换只改变显示内容，不会改动任何清理、守护或阈值设置"),
                self.seg_experience_mode,
            )
        )
        self.lbl_experience_mode_hint = QLabel("")
        self.lbl_experience_mode_hint.setTextFormat(Qt.PlainText)
        self.lbl_experience_mode_hint.setObjectName("Hint")
        self.lbl_experience_mode_hint.setWordWrap(True)
        mode_card.body.addWidget(self.lbl_experience_mode_hint)
        self.body.addWidget(mode_card)

        # 顶部实时外观预览：调整任何选项前就能看到整体效果（v0.65.1）。
        preview_card = GlassCard(
            padding=token.sp(18), spacing=token.sp(10), tone="hero", hover=False
        )
        preview_card.setAccessibleName("外观预览")
        preview_row = QHBoxLayout()
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(token.sp(18))
        preview_left = QVBoxLayout()
        preview_left.setSpacing(token.sp(3))
        self.lbl_preview_eyebrow = QLabel("外观预览")
        self.lbl_preview_eyebrow.setObjectName("PreviewEyebrow")
        preview_left.addWidget(self.lbl_preview_eyebrow)
        self.lbl_preview_title = QLabel("")
        self.lbl_preview_title.setTextFormat(Qt.PlainText)
        self.lbl_preview_title.setObjectName("PreviewTitle")
        preview_left.addWidget(self.lbl_preview_title)
        preview_left.addSpacing(token.sp(2))
        self.lbl_preview_meta = QLabel("")
        self.lbl_preview_meta.setTextFormat(Qt.PlainText)
        self.lbl_preview_meta.setObjectName("Muted")
        self.lbl_preview_meta.setWordWrap(True)
        preview_left.addWidget(self.lbl_preview_meta)
        self.lbl_preview_hint = QLabel("调整选项后先暂存，点击下方「应用」才会更新界面")
        self.lbl_preview_hint.setObjectName("Hint")
        self.lbl_preview_hint.setWordWrap(True)
        preview_left.addWidget(self.lbl_preview_hint)
        preview_left.addStretch(1)
        preview_row.addLayout(preview_left, 1)
        self._preview_canvas = AppearancePreviewCanvas()
        self._preview_canvas.setFixedSize(token.sp(300), token.sp(116))
        preview_row.addWidget(self._preview_canvas, 0, Qt.AlignRight | Qt.AlignVCenter)
        preview_card.body.addLayout(preview_row)
        self.body.addWidget(preview_card)

        # 统一应用栏：外观所有暂存改动都在这里一次应用 / 重置。
        apply_bar = QFrame()
        apply_bar.setObjectName("AppearanceApplyBar")
        apply_layout = QHBoxLayout(apply_bar)
        apply_layout.setContentsMargins(token.sp(14), token.sp(10), token.sp(14), token.sp(10))
        apply_layout.setSpacing(token.sp(10))
        self.lbl_appearance_dirty = QLabel("当前没有未应用的更改")
        self.lbl_appearance_dirty.setObjectName("Hint")
        self.lbl_appearance_dirty.setTextFormat(Qt.PlainText)
        self.lbl_appearance_dirty.setWordWrap(True)
        apply_layout.addWidget(self.lbl_appearance_dirty, 1)
        self.btn_appearance_reset = QPushButton("重置")
        self.btn_appearance_reset.setObjectName("Ghost")
        self.btn_appearance_reset.setCursor(Qt.PointingHandCursor)
        self.btn_appearance_reset.setToolTip("还原未应用的外观改动，不写入配置")
        self.btn_appearance_reset.clicked.connect(self._reset_appearance_draft)
        apply_layout.addWidget(self.btn_appearance_reset)
        self.btn_appearance_apply = QPushButton("应用")
        self.btn_appearance_apply.setObjectName("Primary")
        self.btn_appearance_apply.setCursor(Qt.PointingHandCursor)
        self.btn_appearance_apply.setMinimumWidth(token.sp(84))
        self.btn_appearance_apply.setToolTip("保存所有外观改动并统一更新界面")
        self.btn_appearance_apply.clicked.connect(self._apply_appearance_draft)
        apply_layout.addWidget(self.btn_appearance_apply)
        self.body.addWidget(apply_bar)

        # 下方四张设置卡做不等宽双列：左列主题 + 字体，右列界面 + 语言。
        # Phase U：窄窗或 130% 及以上字号自动改为单列纵向堆叠，避免两列撑出滚动区。
        columns = QBoxLayout(QBoxLayout.LeftToRight)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(token.sp(14))
        left_col = QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(token.sp(14))
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(token.sp(14))
        columns.addLayout(left_col, 5)
        columns.addLayout(right_col, 4)
        self._appearance_columns = columns
        self._appearance_vertical = False
        self.body.addLayout(columns)
        self._reflow_appearance_columns(force=True)

        # ---- 卡片一：主题与配色 ----
        theme_card = self._card(
            "主题与配色",
            "明暗模式与主题色，选择后点击「应用」统一更新整个界面",
            target=left_col,
            icon="sun",
        )
        mode = str(self.config.get("ui.theme_mode", "light"))
        mode_labels = ["深色", "浅色", "跟随系统"]
        self.seg_mode = Segmented(
            mode_labels,
            ["dark", "light", "system"].index(mode) if mode in ("dark", "light", "system") else 1,
        )
        self.seg_mode.changed.connect(self._on_mode_changed)
        theme_card.body.addWidget(
            SettingRow("明暗模式", "跟随系统会读取 Windows 应用主题设置", self.seg_mode)
        )
        style = str(self.config.get("ui.theme_style", "minimal") or "minimal").lower()
        self.seg_theme_style = Segmented(
            ["简约", "经典微光"],
            1 if style == "classic" else 0,
        )
        self.seg_theme_style.setAccessibleName(i18n.tr("界面风格"))
        self.seg_theme_style.changed.connect(self._on_theme_style_changed)
        theme_card.body.addWidget(
            SettingRow(
                "界面风格",
                "简约为扁平原生风，只保留高亮色；经典微光保留此前的浅渐变与柔光",
                self.seg_theme_style,
            )
        )

        # 精选配色画廊：每张卡片带迷你窗口预览 + 主题名 + 主色 hex，下方保留自定义颜色输入。
        palette_host = QWidget()
        palette_layout = QVBoxLayout(palette_host)
        palette_layout.setContentsMargins(0, 0, 0, 0)
        palette_layout.setSpacing(token.sp(10))
        self.palette_gallery = PaletteGallery(
            tk.THEME_PALETTES,
            str(self.config.get("ui.theme_palette", "ink") or "ink"),
        )
        self.palette_gallery.setAccessibleName(i18n.tr("配色主题"))
        self.palette_gallery.changed.connect(self._on_palette_changed)
        palette_layout.addWidget(self.palette_gallery)

        accent_row = QWidget()
        accent_layout = QHBoxLayout(accent_row)
        accent_layout.setContentsMargins(0, 0, 0, 0)
        accent_layout.setSpacing(token.sp(10))
        lbl_custom = QLabel("自定义颜色")
        lbl_custom.setObjectName("Hint")
        lbl_custom.setTextFormat(Qt.PlainText)
        accent_layout.addWidget(lbl_custom)
        self.edt_accent = QLineEdit(str(self.config.get("ui.accent", tk.DEFAULT_ACCENT)))
        self._accent_committed = str(self.config.get("ui.accent", tk.DEFAULT_ACCENT))
        self.edt_accent.setFixedWidth(token.sp(116))
        self.edt_accent.setMaxLength(7)
        self.edt_accent.setPlaceholderText("#RRGGBB")
        self.edt_accent.setAccessibleName(i18n.tr("自定义颜色"))
        self.edt_accent.editingFinished.connect(self._on_accent_hex)
        self.edt_accent.textChanged.connect(self._on_accent_text)
        accent_layout.addWidget(self.edt_accent)
        accent_layout.addStretch(1)
        palette_layout.addWidget(accent_row)
        theme_card.body.addWidget(
            SettingRow(
                "配色主题",
                "每套配色同时带出主色、高亮点与极轻表面染色；点击「应用」统一换肤，也可在下方输入自定义主色",
                palette_host,
                stacked=True,
            )
        )

        # 兼容旧代码 / 旧测试持有的 SwatchRow 属性：不再参与布局，仅作为主题色同步句柄。
        self.swatches = SwatchRow(
            tk.ACCENT_PRESETS, str(self.config.get("ui.accent", tk.DEFAULT_ACCENT))
        )
        self.swatches.changed.connect(self._on_accent_picked)
        self.swatches.setVisible(False)

        # ---- 卡片二：字体与排版 ----
        type_card = self._card(
            "字体与排版",
            "界面字体、等宽字体、字号与界面密度，影响全站文字与空间排布",
            target=left_col,
            icon="type",
        )

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_layout.setSpacing(token.sp(8))
        self.cmb_font = self._font_combo(str(self.config.get("ui.font_family", "") or ""))
        self.cmb_font.setFixedWidth(token.sp(240))
        self.cmb_font.activated.connect(
            lambda _index=0: self._apply_family("ui.font_family", self.cmb_font)
        )
        font_line = self.cmb_font.lineEdit()
        if font_line is not None:  # 可编辑下拉才有 lineEdit，类型上是 Optional
            font_line.returnPressed.connect(
                lambda: self._apply_family("ui.font_family", self.cmb_font)
            )
        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        font_layout.setSpacing(token.sp(8))
        font_layout.addWidget(self.cmb_font)
        font_layout.addStretch(1)
        type_card.body.addWidget(
            SettingRow(
                "界面字体",
                "列表为系统已安装字体，也可直接输入字体名；更改后点击下方「应用」生效",
                font_row,
            )
        )

        mono_row = QWidget()
        mono_layout = QHBoxLayout(mono_row)
        mono_layout.setContentsMargins(0, 0, 0, 0)
        mono_layout.setSpacing(token.sp(8))
        self.cmb_mono = self._font_combo(str(self.config.get("ui.mono_family", "") or ""))
        self.cmb_mono.setFixedWidth(token.sp(240))
        self.cmb_mono.activated.connect(
            lambda _index=0: self._apply_family("ui.mono_family", self.cmb_mono)
        )
        mono_line = self.cmb_mono.lineEdit()
        if mono_line is not None:
            mono_line.returnPressed.connect(
                lambda: self._apply_family("ui.mono_family", self.cmb_mono)
            )
        mono_layout.addWidget(self.cmb_mono)
        mono_layout.addStretch(1)
        type_card.body.addWidget(
            SettingRow(
                "等宽字体",
                "用于内存数值、进程号等需要对齐的数字；更改后点击下方「应用」生效",
                mono_row,
            )
        )

        scale_row = QWidget()
        scale_layout = QHBoxLayout(scale_row)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.setSpacing(token.sp(10))
        self.sld_scale = DawnTiltSlider(Qt.Horizontal)
        self.sld_scale.setRange(80, 160)
        self.sld_scale.setSingleStep(5)
        self.sld_scale.setPageStep(10)
        self.sld_scale.setFixedWidth(token.sp(280))
        self.sld_scale.setValue(int(self.config.get("ui.font_scale", 100) or 100))
        self.sld_scale.valueChanged.connect(self._on_scale_changed)
        # AP-171：拖动/滚轮只更新标签与草稿，真正写盘和换肤由「应用」统一触发。
        scale_layout.addWidget(self.sld_scale)
        self.lbl_scale = QLabel(f"{self.sld_scale.value()}%")
        self.lbl_scale.setTextFormat(Qt.PlainText)
        self.lbl_scale.setObjectName("Mono")
        self.lbl_scale.setFixedWidth(token.sp(46))
        self.lbl_scale.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        scale_layout.addWidget(self.lbl_scale)
        type_card.body.addWidget(SettingRow("字号缩放", "按百分比整体放大/缩小界面文字", scale_row))

        density = str(self.config.get("ui.density", "standard"))
        density_keys = ["compact", "standard", "comfortable"]
        self.seg_density = Segmented(
            ["紧凑", "标准", "舒适"],
            density_keys.index(density) if density in density_keys else 1,
        )
        self.seg_density.changed.connect(self._on_density_changed)
        type_card.body.addWidget(
            SettingRow("界面密度", "控制内边距与行高，适配不同屏幕", self.seg_density)
        )

        # ---- 卡片三：界面与动效 ----
        display_card = self._card(
            "界面与动效",
            "内存仪表与动效档位；后台运行时自动暂停动效",
            target=right_col,
            icon="layers",
        )

        # 内存仪表：环形（默认）或 DawnTideProgress 风格的潮汐液面
        gauge_mode = str(self.config.get("ui.memory_gauge", "ring"))
        self.seg_memory_gauge = Segmented(["环形", "潮汐"], 1 if gauge_mode == "tide" else 0)
        self.seg_memory_gauge.changed.connect(self._on_memory_gauge_changed)
        display_card.body.addWidget(
            SettingRow(
                "内存仪表",
                "控制台内存占比的展现方式：环形指针，或潮汐液面起伏的潮汐进度",
                self.seg_memory_gauge,
                stacked=True,
            )
        )

        # 动效三档（v0.62.1）：完整 / 低动效 / 关闭；老配置只有布尔键时按它换算
        motion_level = str(self.config.get("ui.motion_level", "full") or "full")
        if motion_level not in ("full", "low", "off"):
            motion_level = "full" if bool(self.config.get("ui.show_animations", True)) else "off"
        motion_keys = ["full", "low", "off"]
        self.seg_motion = Segmented(
            ["完整", "低动效", "关闭"],
            motion_keys.index(motion_level),
        )
        self.seg_motion.changed.connect(self._on_motion_changed)
        display_card.body.addWidget(
            SettingRow(
                "界面动效",
                "完整：卡片微光、数字滚动与仪表呼吸；低动效：只保留短过渡；关闭：全部静态。"
                "窗口隐藏到托盘、最小化或切到别的应用时，所有动效会自动暂停",
                self.seg_motion,
                stacked=True,
            )
        )

        # 高对比模式（AP92）：auto 跟随 Windows 高对比 / on 强制黑底黄字 / off 忽略
        hc_mode = str(self.config.get("ui.high_contrast", "auto") or "auto").lower()
        hc_keys = ["auto", "on", "off"]
        self.seg_high_contrast = Segmented(
            ["自动", "开启", "关闭"],
            hc_keys.index(hc_mode) if hc_mode in hc_keys else 0,
        )
        self.seg_high_contrast.changed.connect(self._on_high_contrast_changed)
        display_card.body.addWidget(
            SettingRow(
                "高对比模式",
                "自动跟随 Windows 高对比设置；开启时强制使用高对比配色并关闭动效",
                self.seg_high_contrast,
                stacked=True,
            )
        )
        self.lbl_a11y_state = QLabel("")
        self.lbl_a11y_state.setObjectName("Hint")
        self.lbl_a11y_state.setTextFormat(Qt.PlainText)
        self.lbl_a11y_state.setWordWrap(True)
        display_card.body.addWidget(self.lbl_a11y_state)

        # ---- 卡片四：语言与重置 ----
        lang_card = self._card(
            "语言与重置",
            "界面语言一键应用，也可恢复默认外观",
            target=right_col,
            icon="refresh",
        )

        # 界面语言（v0.64.0）：下拉先选择，右侧「应用」立即重译当前界面，无需重启
        self.cmb_language = Combo()
        for choice, label in i18n.language_options():
            self.cmb_language.addItem(label, choice)
        current_lang = i18n.normalize_preference(self.config.get("ui.language", "system"))
        lang_index = self.cmb_language.findData(current_lang)
        self.cmb_language.setCurrentIndex(lang_index if lang_index >= 0 else 0)
        self.cmb_language.setFixedWidth(token.sp(190))
        self.cmb_language.setAccessibleName("界面语言")
        self.cmb_language.activated.connect(self._on_language_changed)
        self.btn_lang_apply = QPushButton("应用")
        self.btn_lang_apply.setObjectName("Soft")
        self.btn_lang_apply.setCursor(Qt.PointingHandCursor)
        self.btn_lang_apply.setAccessibleName("应用界面语言")
        self.btn_lang_apply.setToolTip("立即应用所选界面语言，无需重启程序")
        self.btn_lang_apply.clicked.connect(self._apply_language)
        lang_row = QWidget()
        lang_layout = QHBoxLayout(lang_row)
        lang_layout.setContentsMargins(0, 0, 0, 0)
        lang_layout.setSpacing(token.sp(8))
        lang_layout.addWidget(self.cmb_language)
        lang_layout.addWidget(self.btn_lang_apply)
        lang_card.body.addWidget(
            SettingRow(
                "界面语言",
                "选择界面显示语言，点右侧「应用」立即切换，无需重启程序",
                lang_row,
                stacked=True,
            )
        )

        reset = QPushButton("恢复默认外观")
        reset.setCursor(Qt.PointingHandCursor)
        reset.setToolTip("把主题、界面风格、主色、字体、字号、密度与动效一次性还原为出厂值")
        reset.clicked.connect(self._reset_appearance)
        lang_card.body.addWidget(
            SettingRow(
                "恢复默认",
                "浅色 · 墨白 · 简约 · 系统字体 · 100% · 标准密度 · 完整动效；只影响外观，不动其它设置",
                reset,
            )
        )

        left_col.addStretch(1)
        right_col.addStretch(1)
        self._refresh_appearance_preview()
        self._update_appearance_apply_bar()

    def _app_value(self, key: str, default: Any = None) -> Any:
        """读取外观当前显示值：优先未应用草稿，否则读取已生效配置。"""
        draft = getattr(self, "_appearance_draft", None)
        if draft is not None:
            return draft.value(key, default)
        return self.config.get(key, default)

    def _stage_appearance(self, key: str, value: Any) -> bool:
        """把一个外观控件的新值放进草稿，不写盘、不重建界面。"""
        draft = getattr(self, "_appearance_draft", None)
        if draft is None:
            return False
        if not draft.set(key, value):
            if self.config.is_managed(key):
                self._warn_policy_blocked(key)
            return False
        self._refresh_appearance_preview()
        self._update_appearance_apply_bar()
        return True

    def _update_appearance_apply_bar(self) -> None:
        if not hasattr(self, "lbl_appearance_dirty"):
            return
        draft = getattr(self, "_appearance_draft", None)
        count = len(draft.dirty_keys()) if draft is not None else 0
        self.btn_appearance_apply.setEnabled(count > 0)
        self.btn_appearance_reset.setEnabled(count > 0)
        if count:
            text = i18n.tr("{count} 项更改尚未应用，点击「应用」生效", count=count)
        else:
            text = i18n.tr("当前没有未应用的更改")
        # 动态拼接文案：清掉 i18n_ui 的原文缓存，避免语言切换后拿旧语言覆盖
        self.lbl_appearance_dirty.setProperty("_i18n_src_text", None)
        self.lbl_appearance_dirty.setText(text)

    def _sync_appearance_controls_from_config(self) -> None:
        """把全部外观控件同步回已生效配置（屏蔽信号，不产生新的草稿）。"""
        if not hasattr(self, "seg_mode"):
            return
        mode = str(self.config.get("ui.theme_mode", "light"))
        mode_index = (
            ["dark", "light", "system"].index(mode) if mode in ("dark", "light", "system") else 1
        )
        self.seg_mode.blockSignals(True)
        self.seg_mode.setCurrentIndex(mode_index, animate=False)
        self.seg_mode.blockSignals(False)
        style = str(self.config.get("ui.theme_style", "minimal") or "minimal").lower()
        self.seg_theme_style.blockSignals(True)
        self.seg_theme_style.setCurrentIndex(1 if style == "classic" else 0, animate=False)
        self.seg_theme_style.blockSignals(False)

        accent = str(self.config.get("ui.accent", self.DEFAULT_ACCENT))
        self._accent_committed = accent
        self.swatches.set_current(accent)
        palette_id = str(self.config.get("ui.theme_palette", "ink") or "ink").strip().lower()
        if palette_id in ("auto", "custom") or (
            palette_id == "ink" and not self._palette_matches_accent(palette_id, accent)
        ):
            self._sync_palette_gallery("")
        else:
            self._sync_palette_gallery(palette_id)
        self.edt_accent.blockSignals(True)
        self.edt_accent.setText(accent)
        self.edt_accent.blockSignals(False)

        self._select_family(self.cmb_font, str(self.config.get("ui.font_family", "") or ""))
        self._select_family(self.cmb_mono, str(self.config.get("ui.mono_family", "") or ""))

        scale = int(self.config.get("ui.font_scale", 100) or 100)
        self.sld_scale.blockSignals(True)
        self.sld_scale.setValue(scale)
        self.sld_scale.blockSignals(False)
        self.lbl_scale.setText(f"{scale}%")

        gauge = 1 if str(self.config.get("ui.memory_gauge", "ring")) == "tide" else 0
        density = str(self.config.get("ui.density", "standard"))
        density_index = (
            ["compact", "standard", "comfortable"].index(density)
            if density in ("compact", "standard", "comfortable")
            else 1
        )
        motion = str(self.config.get("ui.motion_level", "full") or "full")
        if motion not in ("full", "low", "off"):
            motion = "full" if bool(self.config.get("ui.show_animations", True)) else "off"
        motion_index = ["full", "low", "off"].index(motion)
        hc = str(self.config.get("ui.high_contrast", "auto") or "auto").lower()
        hc_index = ["auto", "on", "off"].index(hc) if hc in ("auto", "on", "off") else 0
        for seg, index in (
            (self.seg_memory_gauge, gauge),
            (self.seg_density, density_index),
            (self.seg_motion, motion_index),
            (self.seg_high_contrast, hc_index),
        ):
            seg.blockSignals(True)
            seg.setCurrentIndex(index, animate=False)
            seg.blockSignals(False)

    def discard_appearance_draft(self, *, silent: bool = True) -> None:
        """丢弃未应用的外观草稿并恢复控件；标题栏直接换肤时也调用。"""
        draft = getattr(self, "_appearance_draft", None)
        if draft is None:
            return
        had_changes = draft.has_changes
        draft.reset()
        self._sync_appearance_controls_from_config()
        self._refresh_appearance_preview()
        self._update_appearance_apply_bar()
        if had_changes and not silent:
            self.statusMessage.emit(i18n.tr("已还原未应用的更改"))

    def _reset_appearance_draft(self, *_args: Any) -> None:
        self.discard_appearance_draft(silent=False)

    def _apply_appearance_draft(self, *_args: Any) -> bool:
        """一次性提交草稿：只写一次盘、只触发一次主题重放。"""
        draft = getattr(self, "_appearance_draft", None)
        if draft is None or not draft.has_changes:
            return True
        ok, _applied = draft.commit()
        if not ok:
            # 写盘失败：配置内存已回滚，丢弃草稿并让控件回到已生效值
            draft.reset()
            self._sync_appearance_controls_from_config()
            self._refresh_appearance_preview()
            self._update_appearance_apply_bar()
            self._warn_save_failed("外观设置")
            return False
        self._accent_committed = str(self.config.get("ui.accent", self.DEFAULT_ACCENT))
        self._sync_appearance_controls_from_config()
        self._refresh_appearance_preview()
        self._update_appearance_apply_bar()
        self.themeChanged.emit()
        self.statusMessage.emit(i18n.tr("外观更改已应用"))
        return True

    def _refresh_appearance_preview(self) -> None:
        """把当前显示值（草稿优先）同步到外观预览标题、摘要与迷你画布。"""
        if not hasattr(self, "_preview_canvas"):
            return
        token = tk.current()
        # 用未应用草稿构造预览令牌：颜色 / 明暗 / 风格在点「应用」前就体现在迷你画布上。
        draft_values = {
            key: self._app_value(key, DEFAULT_APPEARANCE.get(key)) for key in DEFAULT_APPEARANCE
        }
        try:
            preview_token = tk.Tokens(_PreviewConfig(draft_values))
        except Exception:  # noqa: BLE001 - 预览失败不能影响设置页
            preview_token = token
        mode = str(self._app_value("ui.theme_mode", "light"))
        mode_text = {
            "dark": i18n.tr("深色"),
            "light": i18n.tr("浅色"),
        }.get(mode, i18n.tr("跟随系统"))
        accent = str(self._app_value("ui.accent", self.DEFAULT_ACCENT))
        palette_id = str(self._app_value("ui.theme_palette", "ink") or "ink").strip().lower()
        palette = tk.palette_by_id(palette_id)
        if palette is not None and accent.upper() == str(palette.get("accent", "")).upper():
            accent_text = i18n.tr(str(palette.get("name", accent)))
        elif accent.lower() == self.DEFAULT_ACCENT.lower():
            accent_text = i18n.tr("墨白")
        else:
            accent_text = accent.upper()
        family = str(self._app_value("ui.font_family", "") or "")
        font_text = family or i18n.tr("系统字体")
        density = str(self._app_value("ui.density", "standard"))
        density_text = {
            "compact": i18n.tr("紧凑"),
            "comfortable": i18n.tr("舒适"),
        }.get(density, i18n.tr("标准"))
        motion = str(self._app_value("ui.motion_level", "full") or "full")
        motion_text = {
            "low": i18n.tr("低动效"),
            "off": i18n.tr("关闭"),
        }.get(motion, i18n.tr("完整"))
        gauge = "tide" if str(self._app_value("ui.memory_gauge", "ring")) == "tide" else "ring"
        gauge_text = i18n.tr("潮汐") if gauge == "tide" else i18n.tr("环形")
        style = str(self._app_value("ui.theme_style", "minimal") or "minimal").lower()
        style_text = i18n.tr("经典微光") if style == "classic" else i18n.tr("简约")
        scale = int(self._app_value("ui.font_scale", 100) or 100)
        scale_text = f"{scale}%"
        self.lbl_preview_title.setText(f"{mode_text} · {accent_text}")
        self.lbl_preview_meta.setText(
            f"{style_text} · {gauge_text} · {font_text} · {scale_text} · {density_text} · {motion_text}"
        )
        self._preview_canvas.setFixedSize(token.sp(300), token.sp(116))
        self._preview_canvas.update_preferences(density, gauge, motion)
        self._preview_canvas.set_preview_token(preview_token)
        if hasattr(self, "lbl_a11y_state"):
            if token.high_contrast:
                a11y_text = i18n.tr("高对比模式已生效：已切换为黑底黄字高对比配色并关闭动效")
            elif getattr(token, "motion_reduced_by_system", False):
                a11y_text = i18n.tr("系统已开启「减少动效」：动画已自动关闭")
            else:
                a11y_text = i18n.tr("已跟随系统辅助功能设置：未启用高对比或减少动效")
            self.lbl_a11y_state.setText(a11y_text)

    # 出厂外观：与 schema 默认值保持一致，改默认值时这里要同步
    DEFAULT_ACCENT = tk.DEFAULT_ACCENT

    def _reset_appearance(self) -> None:
        """一键回默认外观：先确认，再把默认值装入草稿并立即应用一次。

        与手动改外观共用 AppearanceDraft.commit()，写盘失败会整体回滚，
        不会留下「一半默认、一半旧值」的外观。
        """
        answer = QMessageBox.question(
            self,
            "恢复默认外观",
            "会把明暗模式、界面风格、主题色、界面字体、等宽字体、字号、密度与动效都还原为默认值。\n"
            "其它设置（清理、定时、规则）不受影响。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        draft = getattr(self, "_appearance_draft", None)
        if draft is None:
            return
        for key, value in DEFAULT_APPEARANCE.items():
            draft.set(key, value)
        if not draft.has_changes:
            self._sync_appearance_controls_from_config()
            self._refresh_appearance_preview()
            self._update_appearance_apply_bar()
            self.statusMessage.emit(i18n.tr("当前外观已是默认值"))
            return
        if not self._apply_appearance_draft():
            return
        self.statusMessage.emit(i18n.tr("已恢复默认外观：浅色 · 墨白 · 系统字体 · 100%"))

    def _on_language_changed(self, index: int) -> None:
        """下拉更改只记录待应用的语言；真正写入与重译由右侧「应用」按钮触发。"""
        label = self.cmb_language.itemText(index)
        self.statusMessage.emit(i18n.tr("已选择语言：{label}，点击「应用」立即切换", label=label))

    def _apply_language(self) -> None:
        """保存界面语言并立即对当前界面生效（由主窗口重译界面树，不需要重启）。"""
        index = self.cmb_language.currentIndex()
        choice = str(self.cmb_language.itemData(index) or "system")
        label = self.cmb_language.itemText(index)
        if not self.config.set("ui.language", choice):
            previous = i18n.normalize_preference(self.config.get("ui.language", "system"))
            old_index = self.cmb_language.findData(previous)
            self.cmb_language.blockSignals(True)
            self.cmb_language.setCurrentIndex(old_index if old_index >= 0 else 0)
            self.cmb_language.blockSignals(False)
            self._warn_save_failed("语言设置")
            return
        i18n.set_language(choice)
        self.languageApplied.emit(choice)
        self.statusMessage.emit(i18n.tr("界面语言已应用：{label}", label=label))

    def refresh_language_labels(self) -> None:
        """语言切换后把下拉里的「跟随系统」等显示名同步成新语言。"""
        if not hasattr(self, "cmb_language"):
            return
        labels = dict(i18n.language_options())
        current = self.cmb_language.currentData()
        self.cmb_language.blockSignals(True)
        for index in range(self.cmb_language.count()):
            choice = str(self.cmb_language.itemData(index) or "system")
            label = labels.get(choice, choice)
            self.cmb_language.setItemText(index, label)
            # 原文角色同步为可翻译的源文案，避免下一次重译把「跟随系统」改回 System
            frozen = int(Qt.ItemDataRole.UserRole) + 77
            self.cmb_language.setItemData(
                index, "跟随系统" if choice == "system" else label, frozen
            )
        self.cmb_language.setCurrentIndex(self.cmb_language.findData(current))
        self.cmb_language.blockSignals(False)
        # 语言切换后预览摘要、分区提示与运行子页摘要都要同步成新语言
        self._refresh_appearance_preview()
        provider = getattr(self, "_refresh_section_hint", None)
        if callable(provider):
            pages = getattr(self, "pages", None)
            if pages is not None:
                provider(pages.currentIndex())
        runtime_hint = getattr(self, "_refresh_runtime_hint", None)
        if callable(runtime_hint):
            runtime_hint()

    def _stage_choice_or_rollback(
        self, key: str, value: str, widget: Any, options: List[str]
    ) -> None:
        if self._stage_appearance(key, value):
            return
        # 策略接管/不可写：恢复控件到草稿或已生效值
        current = str(self._app_value(key, value))
        index = options.index(current) if current in options else 0
        widget.blockSignals(True)
        widget.setCurrentIndex(index, animate=False)
        widget.blockSignals(False)

    def _on_memory_gauge_changed(self, index: int) -> None:
        options = ["ring", "tide"]
        self._stage_choice_or_rollback(
            "ui.memory_gauge", options[index], self.seg_memory_gauge, options
        )

    def _on_mode_changed(self, index: int) -> None:
        options = ["dark", "light", "system"]
        self._stage_choice_or_rollback("ui.theme_mode", options[index], self.seg_mode, options)

    def _on_theme_style_changed(self, index: int) -> None:
        options = ["minimal", "classic"]
        self._stage_choice_or_rollback(
            "ui.theme_style", options[index], self.seg_theme_style, options
        )

    def _on_density_changed(self, index: int) -> None:
        options = ["compact", "standard", "comfortable"]
        self._stage_choice_or_rollback("ui.density", options[index], self.seg_density, options)

    def _on_motion_changed(self, index: int) -> None:
        options = ["full", "low", "off"]
        self._stage_choice_or_rollback("ui.motion_level", options[index], self.seg_motion, options)

    def _on_high_contrast_changed(self, index: int) -> None:
        options = ["auto", "on", "off"]
        self._stage_choice_or_rollback(
            "ui.high_contrast", options[index], self.seg_high_contrast, options
        )

    def _maybe_add_simple_tab_notice(self, body, name: str) -> None:
        """简单模式下在运行子页顶部提示高级设置已隐藏。"""
        if name != "告警":
            return
        notice = QLabel(
            i18n.tr(
                "简单模式不显示高级告警设置；需要调整阈值时可在「外观 → 体验模式」切到高级模式。"
            )
        )
        notice.setObjectName("Hint")
        notice.setTextFormat(Qt.PlainText)
        notice.setWordWrap(True)
        notice.setVisible(False)
        body.addWidget(notice)
        self._simple_tab_notices[name] = notice

    def apply_experience_mode(self) -> None:
        """按体验模式切换显隐；不改写任何清理、守护或阈值配置。"""
        simple = onboarding.current_mode(self.config) == onboarding.MODE_SIMPLE
        seg = getattr(self, "seg_experience_mode", None)
        if seg is not None:
            seg.blockSignals(True)
            seg.setCurrentIndex(0 if simple else 1, animate=False)
            seg.blockSignals(False)
        advanced_titles = (
            "企业策略",
            "监控与告警",
            "扫描性能",
            "场景避让",
            "定时清理",
            "备份",
            "自检",
            "诊断包",
        )
        for title in advanced_titles:
            for card in self._cards_by_title.get(title, []):
                card.setVisible(not simple)
        for notice in self._simple_tab_notices.values():
            notice.setVisible(simple)
        notice_rules = getattr(self, "simple_rules_notice", None)
        if notice_rules is not None:
            notice_rules.setVisible(simple)
        hint = getattr(self, "lbl_experience_mode_hint", None)
        if hint is not None:
            hint.setText(
                i18n.tr("当前为简单模式：只保留常用动作与性能守护，高级规则和诊断已隐藏。")
                if simple
                else i18n.tr("当前为高级模式：显示全部规则、阈值、备份与诊断工具。")
            )

    def _on_experience_mode_changed(self, index: int) -> None:
        """切换简单 / 高级模式：只改 ui.experience_mode 与显隐。"""
        mode = onboarding.MODE_SIMPLE if index == 0 else onboarding.MODE_ADVANCED
        previous = onboarding.current_mode(self.config)
        if not onboarding.set_mode(self.config, mode):
            self._warn_save_failed("体验模式")
            self.apply_experience_mode()
            return
        self.apply_experience_mode()
        self.behaviorChanged.emit()
        if previous != mode:
            self.statusMessage.emit(
                i18n.tr("已切换到简单模式：隐藏高级设置，常用动作保持不变")
                if mode == onboarding.MODE_SIMPLE
                else i18n.tr("已切换到高级模式：全部规则、阈值与诊断工具已显示")
            )

    # ---- 主题色 ----
    def _accent_committed_value(self) -> str:
        fallback = str(self._app_value("ui.accent", self.DEFAULT_ACCENT))
        return str(getattr(self, "_accent_committed", fallback))

    def _sync_palette_gallery(self, palette_id: str = "") -> None:
        """同步画廊选中态：传入配色 id；空 / auto / custom 时清空选中。"""
        gallery = getattr(self, "palette_gallery", None)
        if gallery is None:
            return
        key = str(palette_id or "").strip().lower()
        gallery.set_current(key if key not in ("", "auto", "custom") else "")

    @staticmethod
    def _palette_matches_accent(palette_id: str, accent: str) -> bool:
        palette = tk.palette_by_id(palette_id)
        if palette is None:
            return False
        return str(palette.get("accent") or "").lower() == str(accent or "").strip().lower()

    def _restore_accent_ui(self, value: str) -> None:
        """把主题色色块、画廊选中态与输入框同步到指定值（屏蔽输入信号）。"""
        self.swatches.set_current(value)
        self.edt_accent.blockSignals(True)
        self.edt_accent.setText(value)
        self.edt_accent.blockSignals(False)
        palette_id = str(self._app_value("ui.theme_palette", "auto") or "auto").strip().lower()
        if palette_id in ("", "auto", "custom") or (
            palette_id == "ink" and not self._palette_matches_accent(palette_id, value)
        ):
            self._sync_palette_gallery("")
        else:
            self._sync_palette_gallery(palette_id)

    def _on_palette_changed(self, palette_id: str) -> None:
        """选择配色主题：同时暂存主题 id 与其主色，立刻刷新预览。"""
        palette = tk.palette_by_id(palette_id)
        if palette is None:
            return
        current_palette = str(self._app_value("ui.theme_palette", "ink") or "ink")
        current_accent = str(self._app_value("ui.accent", self._accent_committed_value()))
        if (
            current_palette == palette_id
            and current_accent.upper() == str(palette["accent"]).upper()
        ):
            self._restore_accent_ui(current_accent)
            return
        if not self._stage_appearance("ui.theme_palette", palette_id):
            self._restore_accent_ui(current_accent)
            return
        if not self._stage_appearance("ui.accent", str(palette["accent"])):
            # 主色受企业策略接管时仍保留配色 id，但不覆盖已托管的主色。
            pass
        self._restore_accent_ui(str(self._app_value("ui.accent", palette["accent"])))
        self._sync_palette_gallery(palette_id)

    def _on_accent_picked(self, value: str) -> None:
        self._apply_accent(value)

    def _on_accent_text(self, text: str) -> None:
        """输入合法颜色时只更新草稿与色块，不写配置、不触发整树重放。"""
        raw = text.strip().lstrip("#")
        if len(raw) not in (3, 6) or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
            return
        current = str(self._app_value("ui.accent", self._accent_committed_value()))
        value = tk.normalize_hex(text, current)
        self.swatches.set_current(value)
        if value.upper() == current.upper():
            self._refresh_appearance_preview()
            self._update_appearance_apply_bar()
            return
        current_palette = str(self._app_value("ui.theme_palette", "auto") or "auto").strip().lower()
        # 墨白是中性主题，输入自定义十六进制时无需额外改主题 id；彩色主题必须切回 auto，
        # 否则会继续套用原主题的表面染色与高亮点。
        if current_palette not in ("auto", "ink"):
            self._stage_appearance("ui.theme_palette", "auto")
        self._stage_appearance("ui.accent", value)
        self._sync_palette_gallery("")

    def _on_accent_hex(self) -> None:
        text = self.edt_accent.text().strip()
        raw = text.lstrip("#")
        valid = len(raw) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in raw)
        current = str(self._app_value("ui.accent", self._accent_committed_value()))
        if not valid:
            if text:
                self.statusMessage.emit(i18n.tr("颜色格式应为 #RRGGBB（# 可省略），已保留原主题色"))
            self._restore_accent_ui(current)
            self._update_appearance_apply_bar()
            return
        value = tk.normalize_hex(text, current)
        if value.upper() == current.upper():
            self._restore_accent_ui(current)
            return
        self._apply_accent(value)

    def _apply_accent(self, value: str) -> bool:
        current = str(self._app_value("ui.accent", self._accent_committed_value()))
        normalized = tk.normalize_hex(value, current)
        current_palette = str(self._app_value("ui.theme_palette", "auto") or "auto").strip().lower()
        if current_palette not in ("auto", "ink") and not self._stage_appearance(
            "ui.theme_palette", "auto"
        ):
            self._restore_accent_ui(current)
            return False
        if not self._stage_appearance("ui.accent", normalized):
            self._restore_accent_ui(current)
            return False
        self._restore_accent_ui(normalized)
        self._sync_palette_gallery("")
        return True

    # ---- 字体 ----
    def _font_combo(self, current: str) -> Combo:
        """字体下拉：纯文本列表 + 首项「自动」。

        之前用 QFontComboBox，每一项都用自身字体渲染，400 多个字族时点开要卡
        1~3 秒，看起来像「点了没反应」；换成普通下拉 + 搜索，瞬间打开。
        """
        combo = Combo()
        # v0.65.0：字体列表弹窗换成 Liquid Glass 通透胶囊滚动条
        install_glass_scrollbar(combo.view(), Qt.Vertical)
        combo.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        combo.addItem("自动（跟随系统）", "")
        for family in tk.available_families():
            combo.addItem(family, family)
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.NoInsert)
        line = combo.lineEdit()
        if line is not None:
            line.setPlaceholderText("输入或选择字体名")
        completer = combo.completer()
        if completer is not None:
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
        self._select_family(combo, current)
        return combo

    def _select_family(self, combo: Combo, family: str) -> None:
        if not family:
            combo.setCurrentIndex(0)
            return
        index = combo.findData(family)
        if index < 0:
            index = combo.findText(family)
        if index >= 0:
            combo.setCurrentIndex(index)
        else:
            # 配置里的字族不在系统列表（改名/未安装）：如实显示，别假装是"自动"
            combo.setEditText(family)

    def _apply_family(self, key: str, combo: Combo) -> None:
        text = combo.currentText().strip()
        current = str(self._app_value(key, "") or "")
        # 首项「自动（跟随系统）」的 itemData 为空串；用数据判断而不是中文前缀，
        # 这样英文 / 日文界面下逻辑不依赖翻译后的文案。
        if not text or combo.currentData() == "":
            family = ""
        else:
            index = combo.findText(text)
            if index >= 0:
                family = str(combo.itemData(index) or text)
            else:
                known = {name.lower(): name for name in tk.available_families()}
                family = known.get(text.lower(), "")
                if not family:
                    self.statusMessage.emit(
                        i18n.tr("未安装字体「{name}」，界面仍使用系统字体", name=text)
                    )
                    self._select_family(combo, current)
                    return
        if family == current:
            self._select_family(combo, current)
            return
        if not self._stage_appearance(key, family):
            self._select_family(combo, current)
            return
        self._select_family(combo, family)
        self.statusMessage.emit(
            i18n.tr("已暂存字体：{family}，点击「应用」生效", family=family)
            if family
            else i18n.tr("已暂存恢复系统推荐字体，点击「应用」生效")
        )

    def _reset_family(self, key: str) -> None:
        current = str(self._app_value(key, "") or "")
        if not current:
            self._select_family(self.cmb_font if key == "ui.font_family" else self.cmb_mono, "")
            return
        if not self._stage_appearance(key, ""):
            self._sync_font_combos()
            return
        self._apply_appearance_draft()

    def _reset_font(self) -> None:
        self._reset_family("ui.font_family")

    def _reset_mono(self) -> None:
        self._reset_family("ui.mono_family")

    def _sync_font_combos(self) -> None:
        """主题重建后把两个下拉同步回已生效配置值（不触发应用）。"""
        for key, combo in (("ui.font_family", self.cmb_font), ("ui.mono_family", self.cmb_mono)):
            if combo.hasFocus():
                continue  # 正在输入时不要抢焦点、不要覆盖用户输入
            combo.blockSignals(True)
            self._select_family(combo, str(self.config.get(key, "") or ""))
            combo.blockSignals(False)

    # ---- 字号 ----
    def _on_scale_changed(self, value: int) -> None:
        self.lbl_scale.setText(f"{value}%")
        self._stage_appearance("ui.font_scale", int(value))

    def _commit_scale(self) -> None:
        """兼容旧入口：把当前滑块值放入草稿并立即应用；值没变就什么都不做。"""
        self._stage_appearance("ui.font_scale", int(self.sld_scale.value()))
        self._apply_appearance_draft()
