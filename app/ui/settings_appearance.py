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

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.config import Config
from . import tokens as tk
from .components import (
    Card,
    Combo,
    DawnTiltSlider,
    GlassCard,
    Segmented,
    SettingRow,
    SwatchRow,
    install_glass_scrollbar,
)
from .settings_meta import RUN_TAB_HINTS

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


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

    def update_preferences(self, density: str, gauge: str, motion: str) -> None:
        self._density = density
        self._gauge = gauge
        self._motion = motion
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt 命名的重写
        token = tk.current()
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
            painter.setBrush(QColor(tk.mix(token.surface_alt, token.accent, 0.16)))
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
            water = QColor(token.accent)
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
            water2 = QColor(token.accent)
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
            arc_pen = QPen(QColor(token.accent), ring_w)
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
                QColor(token.accent) if index == 0
                else QColor(tk.mix(token.surface_alt, token.text_faint, 0.28))
            )
            painter.drawRoundedRect(
                QRectF(chip_x, chip_y, chip_w, chip_h), chip_h / 2, chip_h / 2
            )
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
        painter.drawEllipse(
            QPointF(sw_x + sw_w - sw_h / 2, sw_y + sw_h / 2), knob, knob
        )
        painter.end()


class SettingsAppearanceMixin(_PageBase):
    """设置 → 外观。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    themeChanged: Signal
    languageApplied: Signal
    statusMessage: Signal
    seg_mode: Segmented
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
            "lbl_section_hint",
            "lbl_runtime_hint",
        ):
            label = getattr(self, attr, None)
            if label is not None:
                label.setProperty("_i18n_src_text", None)
        self._refresh_appearance_preview()
        section_hint = getattr(self, "_refresh_section_hint", None)
        if callable(section_hint):
            pages = getattr(self, "pages", None)
            if pages is not None:
                section_hint(max(0, min(pages.count() - 1, pages.currentIndex())))
        runtime_hint = getattr(self, "_refresh_runtime_hint", None)
        if callable(runtime_hint):
            runtime_hint()

    def _refresh_runtime_hint(self, index: Optional[int] = None) -> None:
        if not hasattr(self, "lbl_runtime_hint") or not hasattr(self, "seg_runtime"):
            return
        idx = self.seg_runtime.currentIndex() if index is None else index
        tabs: List[str] = getattr(self, "_runtime_tabs", [])
        if 0 <= idx < len(tabs):
            text = RUN_TAB_HINTS.get(tabs[idx], "")
            self.lbl_runtime_hint.setText(i18n.tr(text) if text else "")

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
        self.lbl_preview_hint = QLabel("调整选项时，预览与界面同步刷新")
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

        # 下方四张设置卡做不等宽双列：左列主题 + 字体，右列界面 + 语言。
        columns = QHBoxLayout()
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
        self.body.addLayout(columns)

        # ---- 卡片一：主题与配色 ----
        theme_card = self._card(
            "主题与配色",
            "明暗模式与主题色，选择后立即应用到整个界面",
            target=left_col,
            icon="sun",
        )
        mode = str(self.config.get("ui.theme_mode", "light"))
        mode_labels = ["深色", "浅色", "跟随系统"]
        self.seg_mode = Segmented(mode_labels, ["dark", "light", "system"].index(mode)
                                  if mode in ("dark", "light", "system") else 1)
        self.seg_mode.changed.connect(self._on_mode_changed)
        theme_card.body.addWidget(SettingRow(
            "明暗模式", "跟随系统会读取 Windows 应用主题设置", self.seg_mode
        ))

        accent_row = QWidget()
        accent_layout = QHBoxLayout(accent_row)
        accent_layout.setContentsMargins(0, 0, 0, 0)
        accent_layout.setSpacing(token.sp(12))
        self.swatches = SwatchRow(tk.ACCENT_PRESETS, str(self.config.get("ui.accent", tk.MONO_ACCENT)))
        self.swatches.changed.connect(self._on_accent_picked)
        accent_layout.addWidget(self.swatches)
        self.edt_accent = QLineEdit(str(self.config.get("ui.accent", tk.MONO_ACCENT)))
        # 最近一次成功落盘的主题色：输入框边打字边预览会临时改内存值，
        # 保存失败时必须能回到这里，而不是回到「预览后的内存值」。
        self._accent_committed = str(self.config.get("ui.accent", tk.MONO_ACCENT))
        self.edt_accent.setFixedWidth(token.sp(96))
        self.edt_accent.setMaxLength(7)
        self.edt_accent.setPlaceholderText("#RRGGBB")
        self.edt_accent.editingFinished.connect(self._on_accent_hex)
        self.edt_accent.textChanged.connect(self._on_accent_text)
        accent_layout.addWidget(self.edt_accent)
        theme_card.body.addWidget(SettingRow(
            "主题色", "默认墨白黑白灰；主色只落在主按钮、选中态、仪表与开关", accent_row
        ))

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
        self.cmb_font.setFixedWidth(token.sp(210))
        self.cmb_font.activated.connect(lambda _index=0: self._apply_family("ui.font_family", self.cmb_font))
        font_line = self.cmb_font.lineEdit()
        if font_line is not None:   # 可编辑下拉才有 lineEdit，类型上是 Optional
            font_line.returnPressed.connect(
                lambda: self._apply_family("ui.font_family", self.cmb_font)
            )
        font_layout.addWidget(self.cmb_font)
        btn_font_apply = QPushButton("应用")
        btn_font_apply.setObjectName("Soft")
        btn_font_apply.setCursor(Qt.PointingHandCursor)
        btn_font_apply.setToolTip("把下拉框里的字体应用到界面（选中列表项会立即生效）")
        btn_font_apply.clicked.connect(lambda: self._apply_family("ui.font_family", self.cmb_font))
        font_layout.addWidget(btn_font_apply)
        btn_font_reset = QPushButton("自动")
        btn_font_reset.setObjectName("Ghost")
        btn_font_reset.setCursor(Qt.PointingHandCursor)
        btn_font_reset.setToolTip("恢复为系统推荐的中文字体")
        btn_font_reset.clicked.connect(self._reset_font)
        font_layout.addWidget(btn_font_reset)
        type_card.body.addWidget(SettingRow(
            "界面字体", "列表为系统已安装字体，也可直接输入字体名后点「应用」", font_row
        ))

        mono_row = QWidget()
        mono_layout = QHBoxLayout(mono_row)
        mono_layout.setContentsMargins(0, 0, 0, 0)
        mono_layout.setSpacing(token.sp(8))
        self.cmb_mono = self._font_combo(str(self.config.get("ui.mono_family", "") or ""))
        self.cmb_mono.setFixedWidth(token.sp(210))
        self.cmb_mono.activated.connect(lambda _index=0: self._apply_family("ui.mono_family", self.cmb_mono))
        mono_line = self.cmb_mono.lineEdit()
        if mono_line is not None:
            mono_line.returnPressed.connect(
                lambda: self._apply_family("ui.mono_family", self.cmb_mono)
            )
        mono_layout.addWidget(self.cmb_mono)
        btn_mono_apply = QPushButton("应用")
        btn_mono_apply.setObjectName("Soft")
        btn_mono_apply.setCursor(Qt.PointingHandCursor)
        btn_mono_apply.clicked.connect(lambda: self._apply_family("ui.mono_family", self.cmb_mono))
        mono_layout.addWidget(btn_mono_apply)
        btn_mono_reset = QPushButton("自动")
        btn_mono_reset.setObjectName("Ghost")
        btn_mono_reset.setCursor(Qt.PointingHandCursor)
        btn_mono_reset.clicked.connect(self._reset_mono)
        mono_layout.addWidget(btn_mono_reset)
        type_card.body.addWidget(SettingRow("等宽字体", "用于内存数值、进程号等需要对齐的数字", mono_row))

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
        # 拖动期间只动标签，松手（或停手 180ms）才真正重建界面：
        # 滑块从 100 拖到 130 会发十几次 valueChanged，每次重建整表 600ms 以上。
        self._scale_commit = QTimer(self)
        self._scale_commit.setSingleShot(True)
        self._scale_commit.setInterval(180)
        self._scale_commit.timeout.connect(self._commit_scale)
        self.sld_scale.sliderReleased.connect(self._commit_scale)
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
        type_card.body.addWidget(SettingRow(
            "界面密度", "控制内边距与行高，适配不同屏幕", self.seg_density
        ))

        # ---- 卡片三：界面与动效 ----
        display_card = self._card(
            "界面与动效",
            "内存仪表与动效档位；后台运行时自动暂停动效",
            target=right_col,
            icon="layers",
        )

        # 内存仪表：环形（默认）或 DawnTideProgress 风格的潮汐液面
        gauge_mode = str(self.config.get("ui.memory_gauge", "ring"))
        self.seg_memory_gauge = Segmented(
            ["环形", "潮汐"], 1 if gauge_mode == "tide" else 0
        )
        self.seg_memory_gauge.changed.connect(self._on_memory_gauge_changed)
        display_card.body.addWidget(SettingRow(
            "内存仪表",
            "控制台内存占比的展现方式：环形指针，或潮汐液面起伏的潮汐进度",
            self.seg_memory_gauge,
            stacked=True,
        ))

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
        display_card.body.addWidget(SettingRow(
            "界面动效",
            "完整：卡片微光、数字滚动与仪表呼吸；低动效：只保留短过渡；关闭：全部静态。"
            "窗口隐藏到托盘、最小化或切到别的应用时，所有动效会自动暂停",
            self.seg_motion,
            stacked=True,
        ))

        # 高对比模式（AP92）：auto 跟随 Windows 高对比 / on 强制黑底黄字 / off 忽略
        hc_mode = str(self.config.get("ui.high_contrast", "auto") or "auto").lower()
        hc_keys = ["auto", "on", "off"]
        self.seg_high_contrast = Segmented(
            ["自动", "开启", "关闭"],
            hc_keys.index(hc_mode) if hc_mode in hc_keys else 0,
        )
        self.seg_high_contrast.changed.connect(self._on_high_contrast_changed)
        display_card.body.addWidget(SettingRow(
            "高对比模式",
            "自动跟随 Windows 高对比设置；开启时强制使用高对比配色并关闭动效",
            self.seg_high_contrast,
            stacked=True,
        ))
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
        lang_card.body.addWidget(SettingRow(
            "界面语言",
            "选择界面显示语言，点右侧「应用」立即切换，无需重启程序",
            lang_row,
            stacked=True,
        ))

        reset = QPushButton("恢复默认外观")
        reset.setCursor(Qt.PointingHandCursor)
        reset.setToolTip("把主题、主色、字体、字号、密度与动效一次性还原为出厂值")
        reset.clicked.connect(self._reset_appearance)
        lang_card.body.addWidget(SettingRow(
            "恢复默认",
            "浅色 · 墨白 · 系统字体 · 100% · 标准密度 · 完整动效；只影响外观，不动其它设置",
            reset,
        ))

        left_col.addStretch(1)
        right_col.addStretch(1)
        self._refresh_appearance_preview()

    def _refresh_appearance_preview(self) -> None:
        """把当前配置同步到外观预览的标题、摘要与迷你窗口画布。"""
        if not hasattr(self, "_preview_canvas"):
            return
        token = tk.current()
        mode = str(self.config.get("ui.theme_mode", "light"))
        mode_text = {
            "dark": i18n.tr("深色"),
            "light": i18n.tr("浅色"),
        }.get(mode, i18n.tr("跟随系统"))
        accent = str(self.config.get("ui.accent", self.DEFAULT_ACCENT))
        accent_text = (
            i18n.tr("墨白")
            if accent.lower() == self.DEFAULT_ACCENT.lower()
            else accent.upper()
        )
        family = str(self.config.get("ui.font_family", "") or "")
        font_text = family or i18n.tr("系统字体")
        density = str(self.config.get("ui.density", "standard"))
        density_text = {
            "compact": i18n.tr("紧凑"),
            "comfortable": i18n.tr("舒适"),
        }.get(density, i18n.tr("标准"))
        motion = str(self.config.get("ui.motion_level", "full") or "full")
        motion_text = {
            "low": i18n.tr("低动效"),
            "off": i18n.tr("关闭"),
        }.get(motion, i18n.tr("完整"))
        gauge = "tide" if str(self.config.get("ui.memory_gauge", "ring")) == "tide" else "ring"
        gauge_text = i18n.tr("潮汐") if gauge == "tide" else i18n.tr("环形")
        scale_text = self.lbl_scale.text() if hasattr(self, "lbl_scale") else "100%"
        self.lbl_preview_title.setText(f"{mode_text} · {accent_text}")
        self.lbl_preview_meta.setText(
            f"{gauge_text} · {font_text} · {scale_text} · {density_text} · {motion_text}"
        )
        self._preview_canvas.setFixedSize(token.sp(300), token.sp(116))
        self._preview_canvas.update_preferences(density, gauge, motion)
        self._preview_canvas.update()
        if hasattr(self, "lbl_a11y_state"):
            if token.high_contrast:
                a11y_text = i18n.tr("高对比模式已生效：已切换为黑底黄字高对比配色并关闭动效")
            elif getattr(token, "motion_reduced_by_system", False):
                a11y_text = i18n.tr("系统已开启「减少动效」：动画已自动关闭")
            else:
                a11y_text = i18n.tr("已跟随系统辅助功能设置：未启用高对比或减少动效")
            self.lbl_a11y_state.setText(a11y_text)

    # 出厂外观：与 schema 默认值保持一致，改默认值时这里要同步
    DEFAULT_ACCENT = tk.MONO_ACCENT

    def _reset_appearance(self) -> None:
        """一键回默认外观。

        先问一次：这一下会把用户手调的主色与字体一起丢掉，而它们没有「撤销」。
        确认后逐项写配置再同步控件——控件用 blockSignals 复位，避免每个控件
        各自再 emit 一次，导致重建 QSS 六遍。
        """
        answer = QMessageBox.question(
            self,
            "恢复默认外观",
            "会把明暗模式、主题色、界面字体、等宽字体、字号、密度与动效都还原为默认值。\n"
            "其它设置（清理、定时、规则）不受影响。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        # 七个键先在内存里改完再一次性落盘：中途失败就整体恢复旧值，
        # 避免留下「一半默认、一半旧值」的外观。
        defaults = {
            "ui.theme_mode": "light",
            "ui.accent": self.DEFAULT_ACCENT,
            "ui.font_family": "",
            "ui.mono_family": "",
            "ui.font_scale": 100,
            "ui.density": "standard",
            "ui.motion_level": "full",
            "ui.show_animations": True,
            "ui.high_contrast": "auto",
            "ui.memory_gauge": "ring",
        }
        old = {key: self.config.get(key, value) for key, value in defaults.items()}
        apply_ok = True
        for key, value in defaults.items():
            if not self.config.set(key, value, autosave=False):
                apply_ok = False
                break
        if not apply_ok or not self.config.save():
            # show_animations 与 motion_level 双向联动：必须先恢复旧布尔值，
            # 最后恢复 motion_level，否则 low 会被 show_animations=True 覆盖成 full。
            rollback_order = [
                key for key in defaults if key != "ui.motion_level"
            ] + ["ui.motion_level"]
            for key in rollback_order:
                self.config.set(key, old[key], autosave=False)
            self._warn_save_failed("外观设置")
            return
        self._accent_committed = self.DEFAULT_ACCENT

        self.seg_mode.blockSignals(True)
        self.seg_mode.setCurrentIndex(1, animate=False)
        self.seg_mode.blockSignals(False)
        self.swatches.set_current(self.DEFAULT_ACCENT)
        self.edt_accent.blockSignals(True)
        self.edt_accent.setText(self.DEFAULT_ACCENT)
        self.edt_accent.blockSignals(False)
        self._select_family(self.cmb_font, "")
        self._select_family(self.cmb_mono, "")
        self.sld_scale.blockSignals(True)
        self.sld_scale.setValue(100)
        self.sld_scale.blockSignals(False)
        self.seg_memory_gauge.blockSignals(True)
        self.seg_memory_gauge.setCurrentIndex(0, animate=False)
        self.seg_memory_gauge.blockSignals(False)
        self.lbl_scale.setText("100%")
        self.seg_density.blockSignals(True)
        self.seg_density.setCurrentIndex(1, animate=False)
        self.seg_density.blockSignals(False)
        self.seg_motion.blockSignals(True)
        self.seg_motion.setCurrentIndex(0, animate=False)
        self.seg_motion.blockSignals(False)
        self.seg_high_contrast.blockSignals(True)
        self.seg_high_contrast.setCurrentIndex(0, animate=False)
        self.seg_high_contrast.blockSignals(False)

        self.statusMessage.emit(i18n.tr("已恢复默认外观：浅色 · 墨白 · 系统字体 · 100%"))
        self._refresh_appearance_preview()
        self.themeChanged.emit()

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
            self.cmb_language.setItemData(index, "跟随系统" if choice == "system" else label, frozen)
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

    def _on_memory_gauge_changed(self, index: int) -> None:
        self._on_choice_changed("ui.memory_gauge", "tide" if index == 1 else "ring",
                                self.seg_memory_gauge, ["ring", "tide"])

    def _on_mode_changed(self, index: int) -> None:
        options = ["dark", "light", "system"]
        self._on_choice_changed("ui.theme_mode", options[index], self.seg_mode, options)

    def _on_density_changed(self, index: int) -> None:
        options = ["compact", "standard", "comfortable"]
        self._on_choice_changed("ui.density", options[index], self.seg_density, options)

    def _on_motion_changed(self, index: int) -> None:
        options = ["full", "low", "off"]
        self._on_choice_changed("ui.motion_level", options[index], self.seg_motion, options)

    def _on_high_contrast_changed(self, index: int) -> None:
        options = ["auto", "on", "off"]
        self._on_choice_changed(
            "ui.high_contrast", options[index], self.seg_high_contrast, options
        )

    # ---- 主题色 ----
    def _accent_committed_value(self) -> str:
        fallback = str(self.config.get("ui.accent", self.DEFAULT_ACCENT))
        return str(getattr(self, "_accent_committed", fallback))

    def _restore_accent_ui(self, value: str) -> None:
        """把主题色色块与输入框同步到指定值（屏蔽输入信号）。"""
        self.swatches.set_current(value)
        self.edt_accent.blockSignals(True)
        self.edt_accent.setText(value)
        self.edt_accent.blockSignals(False)

    def _on_accent_picked(self, value: str) -> None:
        self.edt_accent.setText(value)
        self._apply_accent(value)

    def _on_accent_text(self, text: str) -> None:
        """边输入边预览：只有合法颜色才即时生效，写盘留给 editingFinished。"""
        raw = text.strip().lstrip("#")
        if len(raw) not in (3, 6) or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
            return
        value = tk.normalize_hex(text, self._accent_committed_value())
        if value.upper() == str(self.config.get("ui.accent", "")).upper():
            return
        self.config.set("ui.accent", value, autosave=False)
        self.swatches.set_current(value)
        self._refresh_appearance_preview()
        self.themeChanged.emit()

    def _on_accent_hex(self) -> None:
        text = self.edt_accent.text().strip()
        raw = text.lstrip("#")
        valid = len(raw) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in raw)
        committed = self._accent_committed_value()
        value = tk.normalize_hex(text, committed)
        if not valid and text:
            self.statusMessage.emit(i18n.tr("颜色格式应为 #RRGGBB（# 可省略），已保留原主题色"))
            self.config.set("ui.accent", committed, autosave=False)
            self._restore_accent_ui(committed)
            self.themeChanged.emit()
            return
        if value.upper() == committed.upper():
            # 预览时用了 autosave=False，这里补一次落盘；输入框可能经过小写 / 简写预览，
            # 落盘前先把内存值归位到已提交值，失败时界面也要回来。
            self.config.set("ui.accent", committed, autosave=False)
            self._restore_accent_ui(committed)
            if not self.config.save():
                self._warn_save_failed("主题色")
            return
        self._apply_accent(value)

    def _apply_accent(self, value: str) -> bool:
        committed = self._accent_committed_value()
        # 先抹掉边打字边预览留下的临时内存值，失败时 Config.set 才能回滚到已提交值。
        self.config.set("ui.accent", committed, autosave=False)
        if not self.config.set("ui.accent", value):
            self._restore_accent_ui(committed)
            self.themeChanged.emit()
            self._warn_save_failed("主题色")
            return False
        self._accent_committed = value
        self._restore_accent_ui(value)
        self._refresh_appearance_preview()
        self.themeChanged.emit()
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
                    self.statusMessage.emit(i18n.tr("未安装字体「{name}」，界面仍使用系统字体", name=text))
                    self._select_family(combo, str(self.config.get(key, "") or ""))
                    return
        if family == str(self.config.get(key, "") or ""):
            return      # 重复点「应用」不打扰用户
        if not self.config.set(key, family):
            self._select_family(combo, str(self.config.get(key, "") or ""))
            self._warn_save_failed("字体设置")
            return
        self.themeChanged.emit()
        self.statusMessage.emit(
            i18n.tr("已应用字体：{family}", family=family)
            if family else i18n.tr("已恢复为系统推荐字体")
        )

    def _reset_family(self, key: str) -> None:
        if not self.config.set(key, ""):
            self._sync_font_combos()
            self._warn_save_failed("字体设置")
            return
        self.themeChanged.emit()
        self._sync_font_combos()

    def _reset_font(self) -> None:
        self._reset_family("ui.font_family")

    def _reset_mono(self) -> None:
        self._reset_family("ui.mono_family")

    def _sync_font_combos(self) -> None:
        """主题重建后把两个下拉同步回配置值（不触发应用）。"""
        for key, combo in (("ui.font_family", self.cmb_font), ("ui.mono_family", self.cmb_mono)):
            if combo.hasFocus():
                continue    # 正在输入时不要抢焦点、不要覆盖用户输入
            combo.blockSignals(True)
            self._select_family(combo, str(self.config.get(key, "") or ""))
            combo.blockSignals(False)

    # ---- 字号 ----
    def _on_scale_changed(self, value: int) -> None:
        self.lbl_scale.setText(f"{value}%")
        self._refresh_appearance_preview()
        self._scale_commit.start()

    def _commit_scale(self) -> None:
        """真正把字号写进去并重建界面；值没变就什么都不做。"""
        self._scale_commit.stop()
        value = int(self.sld_scale.value())
        if value == int(self.config.get("ui.font_scale", 100) or 100):
            return
        if not self.config.set("ui.font_scale", value):
            actual = int(self.config.get("ui.font_scale", 100) or 100)
            self.sld_scale.blockSignals(True)
            self.sld_scale.setValue(actual)
            self.sld_scale.blockSignals(False)
            self.lbl_scale.setText(f"{actual}%")
            self._refresh_appearance_preview()
            self._warn_save_failed("字号设置")
            return
        self.themeChanged.emit()
