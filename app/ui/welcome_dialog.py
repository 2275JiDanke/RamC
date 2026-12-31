"""welcome_dialog.py - 首启向导 2.0（beta0.0.14，AP-178）。

第一次打开 RamC 时按五步完成设置：
  1. 界面语言（可跟随系统，选择后立即预览向导自身语言）；
  2. 外观个性化（明暗主题、主题色、界面密度、字号缩放）；
  3. 常驻与启动（开机自启、隐藏主窗口、托盘、关闭驻留、启动延迟）；
  4. 使用场景与安全预设（五场景 + 暂不选择，自动选择可按本机发现推荐）；
  5. 首个动作（守护当前应用 / 安全整理一次 / 先看看界面）。

每一步均可「跳过这一步」或「自动选择」；所有选择暂存在 OnboardingDraft，最后一步
完成时由 onboarding_flow.apply_onboarding_draft 一次写入，失败完整回滚。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n, onboarding, onboarding_flow
from ..core.constants import APP_NAME, APP_VERSION
from . import tokens as tk
from .components import Combo, Segmented, SwatchRow


@dataclass(frozen=True)
class OnboardingStep:
    """向导步骤定义：id 决定草稿字段与收集逻辑，title 用于进度文案。"""

    id: str
    title: str


STEPS: Tuple[OnboardingStep, ...] = (
    OnboardingStep("language", "界面语言"),
    OnboardingStep("appearance", "外观个性化"),
    OnboardingStep("startup", "常驻与启动"),
    OnboardingStep("scene", "使用场景与安全预设"),
    OnboardingStep("action", "首个动作"),
)

_THEME_KEYS: Tuple[str, ...] = ("system", "light", "dark")
_DENSITY_KEYS: Tuple[str, ...] = ("compact", "standard", "comfortable")
_DELAY_PRESETS: Tuple[int, ...] = (0, 30, 60, 180, 300, 600)


class _WrapTextButton(QPushButton):
    """可自动换行的 Soft 按钮：保留 QPushButton 的选中/焦点/无障碍语义。

    Qt 原生 QPushButton 不参与多行排版，长译文会在左右两侧被硬裁切；
    这里由样式绘制按钮外壳，再用 QPainter 按 TextWordWrap 居中绘制文字。
    """

    _H_PAD = 16
    _V_PAD = 8

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__("", parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(54)
        super().setText(text)
        self._sync_wrap_height()

    def _wrapped_text_height(self) -> int:
        width = max(40, self.width() - self._H_PAD * 2)
        rect = self.fontMetrics().boundingRect(
            QRect(0, 0, width, 1000), int(Qt.TextWordWrap), self.text()
        )
        return int(rect.height())

    def _sync_wrap_height(self) -> None:
        self.setMinimumHeight(max(54, self._wrapped_text_height() + self._V_PAD * 2 + 2))
        self.updateGeometry()
        self.update()

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 命名
        super().setText(text)
        if hasattr(self, "_H_PAD"):
            self._sync_wrap_height()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        base = super().sizeHint()
        return QSize(max(base.width(), 320), max(54, self.minimumHeight()))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        self._sync_wrap_height()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._sync_wrap_height()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButton, option, painter, self)
        painter.setPen(self.palette().color(QPalette.ColorRole.ButtonText))
        painter.setFont(self.font())
        text_rect = self.rect().adjusted(self._H_PAD, self._V_PAD, -self._H_PAD, -self._V_PAD)
        painter.drawText(
            text_rect,
            int(Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap),
            self.text(),
        )


class WelcomeDialog(QDialog):
    """首启五步向导；保留 btn_close_once / btn_never / stack / actionRequested 兼容。"""

    actionRequested = Signal(str)  # protect / cleanup / done

    def __init__(
        self,
        config: Any,
        parent: QWidget | None = None,
        *,
        scene_recommender: Optional[Callable[[Any], str]] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.draft = onboarding_flow.OnboardingDraft()
        self.steps = STEPS
        self.dismissed_forever = False
        self.selected_scene = ""
        self.chosen_action = ""
        self.language_changed = False
        self.appearance_changed = False
        self._scene_recommender = scene_recommender or onboarding_flow.recommend_scene_for_config
        self._original_preference = i18n.current_preference()
        self._original_config_language = i18n.normalize_preference(
            self.config.get("ui.language", "system")
        )
        self._original_appearance = {
            key: self.config.get(key) for key in onboarding_flow.SUPPORTED_APPEARANCE_KEYS
        }
        self._static_labels: List[Tuple[QLabel, str]] = []
        self._static_buttons: List[Tuple[QPushButton, str]] = []
        self._error_message = ""
        self._auto_scene = False
        self._syncing = False

        self.setObjectName("WelcomeDialog")
        self.setWindowTitle(f"{APP_NAME} · v{APP_VERSION}")
        self.setModal(True)
        self.setMinimumWidth(620)
        self.setMaximumWidth(700)
        self.resize(660, 560)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(10)

        self.lbl_title = QLabel(i18n.tr("欢迎使用 {name}", name=APP_NAME))
        self.lbl_title.setObjectName("CardTitle")
        self.lbl_title.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_title)

        self.lbl_version = QLabel(
            i18n.tr("当前版本 v{version} · 开源协议 Apache-2.0", version=APP_VERSION)
        )
        self.lbl_version.setObjectName("Hint")
        self.lbl_version.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_version)

        self.lbl_intro = self._static_label(
            "花几分钟完成个性化设置：每一步都可以跳过，也可以让 RamC 自动选择；完成后一次性应用。",
            "FieldDesc",
        )
        layout.addWidget(self.lbl_intro)

        self.lbl_step = QLabel("")
        self.lbl_step.setObjectName("Hint")
        self.lbl_step.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_step)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_language_page())
        self.stack.addWidget(self._build_appearance_page())
        self.stack.addWidget(self._build_startup_page())
        self.stack.addWidget(self._build_scene_page())
        self.stack.addWidget(self._build_action_page())
        self.stack.currentChanged.connect(self._on_step_changed)
        layout.addWidget(self.stack, 1)

        self.lbl_error = QLabel("")
        self.lbl_error.setObjectName("Hint")
        self.lbl_error.setTextFormat(Qt.PlainText)
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setVisible(False)
        layout.addWidget(self.lbl_error)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.btn_back = self._static_button("上一步", "Ghost")
        self.btn_back.clicked.connect(self._go_back)
        nav.addWidget(self.btn_back)
        self.btn_skip = self._static_button("跳过这一步", "Ghost")
        self.btn_skip.clicked.connect(self._skip_current_step)
        nav.addWidget(self.btn_skip)
        self.btn_auto = self._static_button("自动选择", "Soft")
        self.btn_auto.clicked.connect(self._auto_current_step)
        nav.addWidget(self.btn_auto)
        nav.addStretch(1)
        self.btn_next = QPushButton(i18n.tr("下一步"))
        self.btn_next.setObjectName("Primary")
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.clicked.connect(self._go_next)
        nav.addWidget(self.btn_next)
        layout.addLayout(nav)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.btn_close_once = self._static_button("仅关闭这次弹窗", "Soft")
        self.btn_close_once.clicked.connect(self.reject)
        self.btn_never = self._static_button("以后不再弹出", "Ghost")
        self.btn_never.clicked.connect(self._dismiss_forever)
        footer.addWidget(self.btn_close_once)
        footer.addWidget(self.btn_never)
        footer.addStretch(1)
        layout.addLayout(footer)

        self._refresh_step_label()
        self._on_step_changed(0)
        self.retranslate()
        self._apply_support()

    # ------------------------------------------------------------------
    # 通用控件
    # ------------------------------------------------------------------
    def _static_label(self, text: str, object_name: str = "FieldDesc") -> QLabel:
        label = QLabel(i18n.tr(text))
        label.setObjectName(object_name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        self._static_labels.append((label, text))
        return label

    def _static_button(self, text: str, object_name: str) -> QPushButton:
        button = QPushButton(i18n.tr(text))
        button.setObjectName(object_name)
        button.setCursor(Qt.PointingHandCursor)
        button.setAccessibleName(i18n.tr(text))
        self._static_buttons.append((button, text))
        return button

    def _dynamic_label(self, object_name: str = "Hint") -> QLabel:
        label = QLabel("")
        label.setObjectName(object_name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        return label

    # ------------------------------------------------------------------
    # 步骤 1：界面语言
    # ------------------------------------------------------------------
    def _build_language_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(10)
        layout.addWidget(self._static_label("选择界面语言", "CardTitle"))
        layout.addWidget(
            self._static_label(
                "选择后会立即预览当前向导的语言，完成时才会保存；以后可在设置里修改。",
                "FieldDesc",
            )
        )
        self.cmb_language = Combo()
        self.cmb_language.setFixedWidth(260)
        self._populate_language_combo()
        self.cmb_language.activated.connect(self._on_language_selected)
        layout.addWidget(self.cmb_language)
        self.lbl_language_hint = self._dynamic_label("Hint")
        layout.addWidget(self.lbl_language_hint)
        layout.addStretch(1)
        return page

    def _populate_language_combo(self) -> None:
        current = str(
            self.draft.language
            or i18n.normalize_preference(self.config.get("ui.language", "system"))
        )
        self.cmb_language.blockSignals(True)
        self.cmb_language.clear()
        for choice, label in i18n.language_options():
            self.cmb_language.addItem(label, choice)
        index = self.cmb_language.findData(current)
        self.cmb_language.setCurrentIndex(index if index >= 0 else 0)
        self.cmb_language.blockSignals(False)

    def _update_language_hint(self) -> None:
        self.lbl_language_hint.setText(
            i18n.tr(
                "当前预览语言：{language}",
                language=i18n.NATIVE_LANGUAGE_LABELS.get(
                    i18n.current_locale(), i18n.current_locale()
                ),
            )
        )

    def _on_language_selected(self, index: int) -> None:
        choice = str(self.cmb_language.itemData(index) or "system")
        self._preview_language(choice)

    def _preview_language(self, choice: str) -> None:
        preference = i18n.normalize_preference(choice)
        self.draft.language = preference
        i18n.set_language(preference)
        self.retranslate()

    # ------------------------------------------------------------------
    # 步骤 2：外观个性化
    # ------------------------------------------------------------------
    def _build_appearance_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(10)
        layout.addWidget(self._static_label("外观个性化", "CardTitle"))
        layout.addWidget(
            self._static_label(
                "这里的选择只会在完成向导时一次性应用；也可以跳过，稍后在设置里修改。",
                "FieldDesc",
            )
        )
        layout.addWidget(self._static_label("明暗模式", "FieldLabel"))
        layout.addWidget(self._static_label("跟随系统会读取 Windows 应用主题设置", "Hint"))
        theme_value = str(self.config.get("ui.theme_mode", "light") or "light")
        self.seg_theme = Segmented(
            ["跟随系统", "浅色", "深色"],
            _THEME_KEYS.index(theme_value) if theme_value in _THEME_KEYS else 1,
        )
        self.seg_theme.setAccessibleName(i18n.tr("明暗模式"))
        self.seg_theme.changed.connect(self._on_appearance_control_changed)
        layout.addWidget(self.seg_theme)

        layout.addWidget(self._static_label("主题色", "FieldLabel"))
        accent = str(self.config.get("ui.accent", tk.DEFAULT_ACCENT) or tk.DEFAULT_ACCENT)
        self.swatches = SwatchRow(tk.ACCENT_PRESETS, accent)
        self.swatches.changed.connect(self._on_accent_changed)
        accent_row = QHBoxLayout()
        accent_row.setContentsMargins(0, 0, 0, 0)
        accent_row.addWidget(self.swatches)
        accent_row.addStretch(1)
        layout.addLayout(accent_row)

        layout.addWidget(self._static_label("界面密度", "FieldLabel"))
        density_value = str(self.config.get("ui.density", "standard") or "standard")
        self.seg_density = Segmented(
            ["紧凑", "标准", "舒适"],
            _DENSITY_KEYS.index(density_value) if density_value in _DENSITY_KEYS else 1,
        )
        self.seg_density.setAccessibleName(i18n.tr("界面密度"))
        self.seg_density.changed.connect(self._on_appearance_control_changed)
        layout.addWidget(self.seg_density)

        layout.addWidget(self._static_label("字号缩放", "FieldLabel"))
        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(0, 0, 0, 0)
        scale_row.setSpacing(10)
        self.sld_scale = QSlider(Qt.Horizontal)
        self.sld_scale.setRange(80, 160)
        self.sld_scale.setSingleStep(5)
        self.sld_scale.setPageStep(10)
        self.sld_scale.setFixedWidth(280)
        self.sld_scale.setValue(int(self.config.get("ui.font_scale", 100) or 100))
        self.sld_scale.setAccessibleName(i18n.tr("字号缩放"))
        self.sld_scale.valueChanged.connect(self._on_scale_changed)
        scale_row.addWidget(self.sld_scale)
        self.lbl_scale_value = QLabel(f"{self.sld_scale.value()}%")
        self.lbl_scale_value.setObjectName("Mono")
        self.lbl_scale_value.setTextFormat(Qt.PlainText)
        self.lbl_scale_value.setFixedWidth(46)
        self.lbl_scale_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        scale_row.addWidget(self.lbl_scale_value)
        scale_row.addStretch(1)
        layout.addLayout(scale_row)
        layout.addStretch(1)
        return page

    def _palette_for_accent(self, accent: str) -> str:
        """首启只展示色块：按主色反查对应配色主题 id，自定义颜色记 auto。"""
        target = str(accent or "").strip().lower()
        for item in tk.THEME_PALETTES:
            if str(item.get("accent") or "").lower() == target:
                return str(item["id"])
        return "auto"

    def _appearance_values_from_controls(self) -> Dict[str, Any]:
        accent = str(self._current_accent())
        return {
            "ui.theme_mode": _THEME_KEYS[self.seg_theme.currentIndex()],
            "ui.accent": accent,
            "ui.theme_palette": self._palette_for_accent(accent),
            "ui.density": _DENSITY_KEYS[self.seg_density.currentIndex()],
            "ui.font_scale": int(self.sld_scale.value()),
        }

    def _current_accent(self) -> str:
        if self.draft.appearance and "ui.accent" in self.draft.appearance:
            return str(self.draft.appearance["ui.accent"])
        return str(self.config.get("ui.accent", tk.DEFAULT_ACCENT) or tk.DEFAULT_ACCENT)

    def _on_appearance_control_changed(self, *_args: Any) -> None:
        if self._syncing:
            return
        self.draft.appearance = self._appearance_values_from_controls()

    def _on_accent_changed(self, value: str) -> None:
        if self._syncing:
            return
        values = self._appearance_values_from_controls()
        values["ui.accent"] = value
        values["ui.theme_palette"] = self._palette_for_accent(value)
        self.draft.appearance = values

    def _on_scale_changed(self, value: int) -> None:
        self.lbl_scale_value.setText(f"{int(value)}%")
        if self._syncing:
            return
        self.draft.appearance = self._appearance_values_from_controls()

    def _sync_appearance_controls(self, values: Dict[str, Any]) -> None:
        self._syncing = True
        try:
            theme = str(values.get("ui.theme_mode", "system"))
            self.seg_theme.blockSignals(True)
            self.seg_theme.setCurrentIndex(
                _THEME_KEYS.index(theme) if theme in _THEME_KEYS else 0, animate=False
            )
            self.seg_theme.blockSignals(False)
            accent = str(values.get("ui.accent", tk.DEFAULT_ACCENT) or tk.DEFAULT_ACCENT)
            self.swatches.set_current(accent)
            density = str(values.get("ui.density", "standard"))
            self.seg_density.blockSignals(True)
            self.seg_density.setCurrentIndex(
                _DENSITY_KEYS.index(density) if density in _DENSITY_KEYS else 1, animate=False
            )
            self.seg_density.blockSignals(False)
            scale = int(values.get("ui.font_scale", 100) or 100)
            self.sld_scale.blockSignals(True)
            self.sld_scale.setValue(scale)
            self.sld_scale.blockSignals(False)
            self.lbl_scale_value.setText(f"{scale}%")
        finally:
            self._syncing = False

    def _reset_appearance_controls_from_config(self) -> None:
        values = {key: self.config.get(key) for key in onboarding_flow.SUPPORTED_APPEARANCE_KEYS}
        self._sync_appearance_controls(values)

    # ------------------------------------------------------------------
    # 步骤 3：常驻与启动
    # ------------------------------------------------------------------
    def _build_startup_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        layout.addWidget(self._static_label("常驻与启动", "CardTitle"))
        layout.addWidget(
            self._static_label(
                "自动选择会套用推荐常驻配置，并在下方列出将写入的值；跳过则保持现有设置。",
                "FieldDesc",
            )
        )
        self.cb_startup = QCheckBox(i18n.tr("开机自动启动"))
        self.cb_start_min = QCheckBox(i18n.tr("开机自启时隐藏主窗口"))
        self.cb_tray_icon = QCheckBox(i18n.tr("显示系统托盘图标"))
        self.cb_close_tray = QCheckBox(i18n.tr("关闭窗口时驻留到系统托盘"))
        self._startup_checkboxes: Tuple[QCheckBox, ...] = (
            self.cb_startup,
            self.cb_start_min,
            self.cb_tray_icon,
            self.cb_close_tray,
        )
        for checkbox, key in zip(
            self._startup_checkboxes,
            (
                "general.run_at_startup",
                "general.start_minimized",
                "general.show_tray_icon",
                "general.minimize_to_tray_on_close",
            ),
            strict=False,
        ):
            checkbox.setChecked(bool(self.config.get(key, False)))
            checkbox.setCursor(Qt.PointingHandCursor)
            checkbox.toggled.connect(self._on_startup_control_changed)
            layout.addWidget(checkbox)

        layout.addWidget(self._static_label("开机后延迟开始监控", "FieldLabel"))
        layout.addWidget(
            self._static_label(
                "只对开机自启生效：托盘图标照常出现，扫描与告警等系统忙完再开始。",
                "Hint",
            )
        )
        self.cmb_boot_delay = Combo()
        self.cmb_boot_delay.setFixedWidth(170)
        self.cmb_boot_delay.setAccessibleName(i18n.tr("开机后延迟开始监控"))
        self._populate_delay_combo()
        self.cmb_boot_delay.activated.connect(self._on_startup_control_changed)
        layout.addWidget(self.cmb_boot_delay)
        self.lbl_startup_preview = self._dynamic_label("Hint")
        layout.addWidget(self.lbl_startup_preview)
        layout.addStretch(1)
        return page

    def _delay_label(self, seconds: int) -> str:
        presets = {
            0: "不延迟",
            30: "30 秒",
            60: "1 分钟",
            180: "3 分钟",
            300: "5 分钟",
            600: "10 分钟",
        }
        if seconds in presets:
            return i18n.tr(presets[seconds])
        return i18n.tr("自定义（当前 {current_delay} 秒）", current_delay=seconds)

    def _populate_delay_combo(self) -> None:
        current = (
            int(self.cmb_boot_delay.currentData() or 0)
            if self.cmb_boot_delay.count()
            else int(self.config.get("monitor.start_delay_seconds", 0) or 0)
        )
        if not self.draft.startup:
            current = int(self.config.get("monitor.start_delay_seconds", 0) or 0)
        self.cmb_boot_delay.blockSignals(True)
        self.cmb_boot_delay.clear()
        for seconds in _DELAY_PRESETS:
            self.cmb_boot_delay.addItem(self._delay_label(seconds), seconds)
        if self.cmb_boot_delay.findData(current) < 0:
            self.cmb_boot_delay.addItem(self._delay_label(current), current)
        self.cmb_boot_delay.setCurrentIndex(self.cmb_boot_delay.findData(current))
        self.cmb_boot_delay.blockSignals(False)

    def _startup_values_from_controls(self) -> Dict[str, Any]:
        return {
            "general.run_at_startup": bool(self.cb_startup.isChecked()),
            "general.start_minimized": bool(self.cb_start_min.isChecked()),
            "general.show_tray_icon": bool(self.cb_tray_icon.isChecked()),
            "general.minimize_to_tray_on_close": bool(self.cb_close_tray.isChecked()),
            "monitor.start_delay_seconds": int(self.cmb_boot_delay.currentData() or 0),
        }

    def _on_startup_control_changed(self, *_args: Any) -> None:
        if self._syncing:
            return
        self.draft.startup = self._startup_values_from_controls()
        self._update_startup_preview()

    def _sync_startup_controls(self, values: Dict[str, Any]) -> None:
        self._syncing = True
        try:
            mapping = (
                (self.cb_startup, "general.run_at_startup"),
                (self.cb_start_min, "general.start_minimized"),
                (self.cb_tray_icon, "general.show_tray_icon"),
                (self.cb_close_tray, "general.minimize_to_tray_on_close"),
            )
            for checkbox, key in mapping:
                checkbox.setChecked(bool(values.get(key, self.config.get(key, False))))
            delay = int(values.get("monitor.start_delay_seconds", 0) or 0)
            self.cmb_boot_delay.blockSignals(True)
            self.cmb_boot_delay.clear()
            for seconds in _DELAY_PRESETS:
                self.cmb_boot_delay.addItem(self._delay_label(seconds), seconds)
            if self.cmb_boot_delay.findData(delay) < 0:
                self.cmb_boot_delay.addItem(self._delay_label(delay), delay)
            self.cmb_boot_delay.setCurrentIndex(self.cmb_boot_delay.findData(delay))
            self.cmb_boot_delay.blockSignals(False)
        finally:
            self._syncing = False

    def _update_startup_preview(self) -> None:
        values = self.draft.startup or self._startup_values_from_config()
        on_text = i18n.tr("开启")
        off_text = i18n.tr("关闭")
        self.lbl_startup_preview.setText(
            i18n.tr(
                "将写入：开机自启 {autostart}、开机隐藏窗口 {minimized}、显示托盘 {tray}、"
                "关闭驻留 {close_tray}、开机延迟 {delay}",
                autostart=on_text if values.get("general.run_at_startup") else off_text,
                minimized=on_text if values.get("general.start_minimized") else off_text,
                tray=on_text if values.get("general.show_tray_icon") else off_text,
                close_tray=on_text if values.get("general.minimize_to_tray_on_close") else off_text,
                delay=self._delay_label(int(values.get("monitor.start_delay_seconds", 0) or 0)),
            )
        )

    def _startup_values_from_config(self) -> Dict[str, Any]:
        return {
            "general.run_at_startup": bool(self.config.get("general.run_at_startup", False)),
            "general.start_minimized": bool(self.config.get("general.start_minimized", False)),
            "general.show_tray_icon": bool(self.config.get("general.show_tray_icon", True)),
            "general.minimize_to_tray_on_close": bool(
                self.config.get("general.minimize_to_tray_on_close", True)
            ),
            "monitor.start_delay_seconds": int(
                self.config.get("monitor.start_delay_seconds", 0) or 0
            ),
        }

    # ------------------------------------------------------------------
    # 步骤 4：使用场景与安全预设
    # ------------------------------------------------------------------
    def _build_scene_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(7)
        layout.addWidget(self._static_label("使用场景与安全预设", "CardTitle"))
        layout.addWidget(
            self._static_label(
                "选择后会套用对应安全预设；也可以暂不选择，稍后在设置里修改。",
                "FieldDesc",
            )
        )
        self.scene_buttons: Dict[str, QPushButton] = {}
        for spec in onboarding.SCENES:
            button = _WrapTextButton(f"{i18n.tr(spec.label)} · {i18n.tr(spec.summary)}")
            button.setObjectName("Soft")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setAccessibleName(i18n.tr(spec.label))
            button.clicked.connect(lambda _checked=False, key=spec.key: self._choose_scene(key))
            self.scene_buttons[spec.key] = button
            layout.addWidget(button)
        self.btn_scene_none = self._static_button("暂不选择", "Ghost")
        self.btn_scene_none.clicked.connect(lambda: self._choose_scene(""))
        layout.addWidget(self.btn_scene_none)
        self.lbl_scene_summary = self._dynamic_label("FieldDesc")
        self.lbl_scene_summary.setMinimumHeight(36)
        layout.addWidget(self.lbl_scene_summary)
        self.lbl_scene_targets = self._dynamic_label("Hint")
        layout.addWidget(self.lbl_scene_targets)
        layout.addStretch(1)
        return page

    def _choose_scene(self, key: str) -> None:
        spec = onboarding.scene_spec(key) if key else None
        self.selected_scene = spec.key if spec is not None else ""
        self.draft.scene = self.selected_scene or None
        self._auto_scene = False
        for scene_key, button in self.scene_buttons.items():
            button.setChecked(scene_key == self.selected_scene)
        self._update_scene_summary()

    def _update_scene_summary(self) -> None:
        spec = onboarding.scene_spec(self.selected_scene) if self.selected_scene else None
        if spec is None:
            if self._auto_scene:
                self.lbl_scene_summary.setText(i18n.tr("未找到合适的推荐场景，请手动选择。"))
            else:
                self.lbl_scene_summary.setText(
                    i18n.tr("尚未选择场景；点击上方选项，或点击「自动选择」根据本机应用推荐。")
                )
            self.lbl_scene_targets.setText("")
            return
        label = i18n.tr(spec.label)
        summary = i18n.tr(spec.summary)
        if self._auto_scene:
            self.lbl_scene_summary.setText(
                i18n.tr("自动选择：{name}（{summary}）", name=label, summary=summary)
            )
        else:
            self.lbl_scene_summary.setText(
                i18n.tr("已选择：{name}（{summary}）", name=label, summary=summary)
            )
        names = []
        for rule in self.config.rules:
            if str(rule.get("id", "")) in spec.rule_ids:
                names.append(str(rule.get("name") or rule.get("id")))
        if names:
            self.lbl_scene_targets.setText(
                i18n.tr("会优先保护：{names}", names=i18n.join_list(names))
            )
        else:
            self.lbl_scene_targets.setText(i18n.tr("会优先保护当前前台应用，并保留已有守护目标。"))

    # ------------------------------------------------------------------
    # 步骤 5：首个动作
    # ------------------------------------------------------------------
    def _build_action_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        layout.addWidget(
            self._static_label("最后一步：让 RamC 立刻帮你做一件有用的事。", "FieldDesc")
        )
        self.btn_protect = self._static_button("保护当前应用并开启自动守护", "Primary")
        self.btn_protect.clicked.connect(lambda: self._finish_with_action("protect"))
        layout.addWidget(self.btn_protect)
        self.btn_cleanup = self._static_button("先安全整理一次（只回收闲置内存）", "Soft")
        self.btn_cleanup.clicked.connect(lambda: self._finish_with_action("cleanup"))
        layout.addWidget(self.btn_cleanup)
        self.btn_done = self._static_button("先看看界面，我自己来", "Ghost")
        self.btn_done.clicked.connect(lambda: self._finish_with_action("done"))
        layout.addWidget(self.btn_done)
        self.lbl_action_hint = self._dynamic_label("Hint")
        layout.addWidget(self.lbl_action_hint)
        layout.addStretch(1)
        return page

    def _update_action_hint(self) -> None:
        if self.draft.action == "protect":
            self.lbl_action_hint.setText(
                i18n.tr(
                    "自动选择：先保护当前前台应用并开启自动守护；如果没有可保护的应用，会改为先安全整理一次。"
                )
            )
        else:
            self.lbl_action_hint.setText(
                i18n.tr("点击一个动作立即完成向导；也可以点「跳过这一步」只完成设置。")
            )

    # ------------------------------------------------------------------
    # 流程控制
    # ------------------------------------------------------------------
    def _step_id(self) -> str:
        index = self.stack.currentIndex()
        return STEPS[index].id if 0 <= index < len(STEPS) else "language"

    def _on_step_changed(self, index: int) -> None:
        self._refresh_step_label()
        self.btn_back.setVisible(index > 0)
        self.btn_next.setText(i18n.tr("完成" if index == len(STEPS) - 1 else "下一步"))
        self.btn_next.setAccessibleName(i18n.tr("完成" if index == len(STEPS) - 1 else "下一步"))
        if index == 3:
            self._update_scene_summary()
        elif index == 4:
            self._update_action_hint()
        self._clear_error()

    def _refresh_step_label(self) -> None:
        index = max(0, min(len(STEPS) - 1, self.stack.currentIndex()))
        step = STEPS[index]
        self.lbl_step.setText(
            i18n.tr(
                "第 {index} 步 / 共 {total} 步 · {title}",
                index=index + 1,
                total=len(STEPS),
                title=i18n.tr(step.title),
            )
        )

    def _clear_error(self) -> None:
        self._error_message = ""
        self.lbl_error.setVisible(False)
        self.lbl_error.setText("")

    def _show_error(self, message: str) -> None:
        self._error_message = message
        self.lbl_error.setText(i18n.tr(message))
        self.lbl_error.setVisible(True)

    def _collect_current_step(self) -> None:
        step_id = self._step_id()
        if step_id == "language":
            choice = str(self.cmb_language.currentData() or "system")
            self.draft.language = i18n.normalize_preference(choice)
        elif step_id == "appearance":
            self.draft.appearance = self._appearance_values_from_controls()
        elif step_id == "startup":
            self.draft.startup = self._startup_values_from_controls()
        elif step_id == "scene":
            self.draft.scene = self.selected_scene or None
        elif step_id == "action" and not self.draft.action:
            self.draft.action = "done"

    def _go_back(self) -> None:
        index = self.stack.currentIndex()
        if index > 0:
            self._clear_error()
            self.stack.setCurrentIndex(index - 1)

    def _go_next(self) -> None:
        index = self.stack.currentIndex()
        if index == len(STEPS) - 1:
            self._finish()
            return
        self._collect_current_step()
        self._clear_error()
        self.stack.setCurrentIndex(index + 1)

    def _skip_current_step(self) -> None:
        step_id = self._step_id()
        self.draft.clear(step_id)
        if step_id == "language":
            self._preview_language(self._original_config_language)
            self.draft.language = None
        elif step_id == "appearance":
            self._reset_appearance_controls_from_config()
        elif step_id == "startup":
            self._sync_startup_controls(self._startup_values_from_config())
            self._update_startup_preview()
        elif step_id == "scene":
            self.selected_scene = ""
            self._auto_scene = False
            for button in self.scene_buttons.values():
                button.setChecked(False)
            self._update_scene_summary()
        elif step_id == "action":
            self.draft.action = None
            self._update_action_hint()
        self._clear_error()
        index = self.stack.currentIndex()
        if index == len(STEPS) - 1:
            self._finish()
        else:
            self.stack.setCurrentIndex(index + 1)

    def _auto_current_step(self) -> None:
        step_id = self._step_id()
        if step_id == "language":
            choice = onboarding_flow.recommended_language()
            index = self.cmb_language.findData(choice)
            if index < 0:
                index = 0
            self.cmb_language.setCurrentIndex(index)
            self._preview_language(choice)
        elif step_id == "appearance":
            values = onboarding_flow.recommended_appearance()
            self.draft.appearance = dict(values)
            self._sync_appearance_controls(values)
        elif step_id == "startup":
            values = onboarding_flow.recommended_startup()
            self.draft.startup = dict(values)
            self._sync_startup_controls(values)
            self._update_startup_preview()
        elif step_id == "scene":
            try:
                scene_key = str(self._scene_recommender(self.config) or "")
            except Exception:  # noqa: BLE001 - 推荐失败回退学习办公
                scene_key = "study"
            if onboarding.scene_spec(scene_key) is None:
                scene_key = "study"
            self._choose_scene(scene_key)
            self._auto_scene = True
            for scene_key_value, button in self.scene_buttons.items():
                button.setChecked(scene_key_value == self.selected_scene)
            self._update_scene_summary()
        elif step_id == "action":
            self.draft.action = "protect"
            self._update_action_hint()
        self._clear_error()

    def _finish_with_action(self, action: str) -> None:
        self.draft.action = action
        self._finish()

    def _finish(self) -> None:
        self._collect_current_step()
        result = onboarding_flow.apply_onboarding_draft(self.config, self.draft)
        if not result.ok:
            self._show_error(result.message or "保存配置失败，设置未生效，请稍后重试。")
            return
        self.chosen_action = result.action
        self.selected_scene = str(self.draft.scene or self.selected_scene or "")
        final_language = i18n.normalize_preference(self.config.get("ui.language", "system"))
        i18n.set_language(final_language)
        self.language_changed = final_language != self._original_config_language
        self.appearance_changed = any(
            self.config.get(key) != self._original_appearance.get(key)
            for key in onboarding_flow.SUPPORTED_APPEARANCE_KEYS
        )
        self.actionRequested.emit(result.action)
        self.accept()

    def _restore_language_preview(self) -> None:
        if i18n.current_preference() != self._original_preference:
            i18n.set_language(self._original_preference)

    def reject(self) -> None:  # noqa: D401 - Qt 命名
        self._restore_language_preview()
        super().reject()

    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt 命名
        self._restore_language_preview()
        super().closeEvent(event)

    def _dismiss_forever(self) -> None:
        self.dismissed_forever = True
        self._restore_language_preview()
        self.config.set("meta.welcome_notice_dismissed", True)
        with contextlib.suppress(Exception):  # 保存失败时仍关闭弹窗，下次再提示
            self.config.save()
        self.accept()

    # ------------------------------------------------------------------
    # 语言/主题即时刷新与无障碍
    # ------------------------------------------------------------------
    def retranslate(self) -> None:
        self.lbl_title.setText(i18n.tr("欢迎使用 {name}", name=APP_NAME))
        self.lbl_version.setText(
            i18n.tr("当前版本 v{version} · 开源协议 Apache-2.0", version=APP_VERSION)
        )
        for label, source in self._static_labels:
            label.setText(i18n.tr(source))
        for button, source in self._static_buttons:
            text = i18n.tr(source)
            button.setText(text)
            button.setAccessibleName(text)
        self.cmb_language.blockSignals(True)
        current_lang = str(self.cmb_language.currentData() or self.draft.language or "system")
        self.cmb_language.clear()
        for choice, choice_label in i18n.language_options():
            self.cmb_language.addItem(choice_label, choice)
        lang_index = self.cmb_language.findData(current_lang)
        self.cmb_language.setCurrentIndex(lang_index if lang_index >= 0 else 0)
        self.cmb_language.blockSignals(False)
        self._update_language_hint()
        self.seg_theme.retranslate()
        self.seg_density.retranslate()
        self.seg_theme.setAccessibleName(i18n.tr("明暗模式"))
        self.seg_density.setAccessibleName(i18n.tr("界面密度"))
        self.swatches.update()
        self.sld_scale.setAccessibleName(i18n.tr("字号缩放"))
        self.cb_startup.setText(i18n.tr("开机自动启动"))
        self.cb_start_min.setText(i18n.tr("开机自启时隐藏主窗口"))
        self.cb_tray_icon.setText(i18n.tr("显示系统托盘图标"))
        self.cb_close_tray.setText(i18n.tr("关闭窗口时驻留到系统托盘"))
        self.cmb_boot_delay.setAccessibleName(i18n.tr("开机后延迟开始监控"))
        self._sync_startup_combo_labels()
        self._update_startup_preview()
        for spec in onboarding.SCENES:
            scene_button = self.scene_buttons.get(spec.key)
            if scene_button is not None:
                scene_button.setText(f"{i18n.tr(spec.label)} · {i18n.tr(spec.summary)}")
                scene_button.setAccessibleName(i18n.tr(spec.label))
        self._update_scene_summary()
        self._update_action_hint()
        self._refresh_step_label()
        last = self.stack.currentIndex() == len(STEPS) - 1
        next_text = i18n.tr("完成" if last else "下一步")
        self.btn_next.setText(next_text)
        self.btn_next.setAccessibleName(next_text)
        if self._error_message:
            self.lbl_error.setText(i18n.tr(self._error_message))

    def _sync_startup_combo_labels(self) -> None:
        combo = self.cmb_boot_delay
        combo.blockSignals(True)
        try:
            for index in range(combo.count()):
                try:
                    seconds = int(combo.itemData(index))
                except (TypeError, ValueError):
                    continue
                combo.setItemText(index, self._delay_label(seconds))
        finally:
            combo.blockSignals(False)

    def _apply_support(self) -> None:
        try:
            from .accessibility import apply_ui_support

            apply_ui_support(self)
        except Exception:  # noqa: BLE001 - 无障碍是增强能力，不能阻断首启弹窗
            pass


def should_show_welcome(config: Any) -> bool:
    """旧用户（已引导或已选择不再弹出）不重新弹完整向导；全新配置返回 True。"""
    try:
        if bool(config.get("meta.welcome_notice_dismissed", False)):
            return False
        if bool(config.get("meta.onboarded", False)):
            return False
        return int(config.get("meta.onboarding_version", 0) or 0) < 2
    except Exception:
        return True
