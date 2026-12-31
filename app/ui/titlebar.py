"""
titlebar.py - 自定义标题栏

为什么自绘：Windows 原生标题栏无法跟随主题（深色标题栏需要额外 DWM 调用，
且与卡片化的内容区割裂）。自绘标题栏能让「窗口边框 → 侧边栏 → 内容」形成
一个连续的视觉整体，这也是 FlClash 一类现代桌面客户端的通行做法。

交互沿用系统习惯：拖动空白处移动窗口、双击最大化/还原、按钮区不响应拖动。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ..core import i18n
from ..core.constants import APP_NAME, APP_VERSION
from ..resources import vector
from . import tokens as tk
from .components import DayNightToggle
from .safe_text import escape_qt_text


class TitleBar(QFrame):
    minimizeRequested = Signal()
    maximizeRequested = Signal()
    closeRequested = Signal()
    themeToggleRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = tk.current()
        self.setObjectName("TitleBar")
        self.setFixedHeight(token.sp(46))

        row = QHBoxLayout(self)
        row.setContentsMargins(token.sp(14), 0, 0, 0)
        row.setSpacing(token.sp(10))

        self._logo = QLabel()
        self._logo.setFixedSize(token.sp(22), token.sp(22))
        self._logo.setScaledContents(True)
        row.addWidget(self._logo)

        self._name = QLabel(APP_NAME)
        self._name.setTextFormat(Qt.PlainText)
        self._name.setObjectName("BrandName")
        row.addWidget(self._name)

        self._version = QLabel(f"v{APP_VERSION}")
        self._version.setTextFormat(Qt.PlainText)
        self._version.setObjectName("BrandVersion")
        row.addWidget(self._version)
        row.addStretch(1)

        # v0.65.0：DawnDayNight 风格日夜切换（太阳滑成月牙）；属性名保持
        # _theme_button 兼容旧测试与外部脚本
        self._theme_button = DayNightToggle(token.is_dark)
        self._theme_button.setParent(self)
        self._theme_button.clicked.connect(self.themeToggleRequested)
        row.addWidget(self._theme_button)
        row.addSpacing(token.sp(4))

        self._min = self._window_button("minus", "最小化")
        self._min.clicked.connect(self.minimizeRequested)
        self._max = self._window_button("square", "最大化")
        self._max.clicked.connect(self.maximizeRequested)
        self._close = self._window_button("x", "关闭", close=True)
        self._close.clicked.connect(self.closeRequested)
        row.addWidget(self._min)
        row.addWidget(self._max)
        row.addWidget(self._close)

        self.refresh_icons()

    # ---------- 构建 ----------
    def _window_button(self, icon_name: str, tooltip: str, close: bool = False) -> QPushButton:
        token = tk.current()
        button = QPushButton()
        button.setObjectName("WinClose" if close else "WinBtn")
        button.setProperty("iconName", icon_name)
        button.setFixedSize(token.sp(46), token.sp(46))
        button.setToolTip(escape_qt_text(tooltip))
        button.setAccessibleName(tooltip)
        button.setAccessibleDescription(tooltip)
        button.setCursor(Qt.ArrowCursor)
        button.setIconSize(QSize(token.sp(14), token.sp(14)))
        return button

    # ---------- 主题 ----------
    def apply_theme(self) -> None:
        """主题重放入口（ThemeRegistry 统一调用）。"""
        self.refresh_icons()

    def refresh_icons(self) -> None:
        token = tk.current()
        self.setFixedHeight(token.sp(46))
        self._logo.setFixedSize(token.sp(22), token.sp(22))
        self._logo.setPixmap(
            vector.brand_pixmap(token.sp(22), token.surface, token.accent, token.border)
        )
        for button in (self._min, self._max, self._close):
            button.setFixedSize(token.sp(46), token.sp(46))
        self._theme_button.set_dark(token.is_dark)
        self._theme_button.apply_theme()
        self._min.setIcon(vector.icon("minus", token.text_dim, token.sp(14)))
        self._close.setIcon(vector.icon("x", token.text_dim, token.sp(14)))
        self.set_maximized(self.window().isMaximized() if self.window() else False)

    def set_maximized(self, maximized: bool) -> None:
        token = tk.current()
        name = "restore" if maximized else "square"
        self._max.setIcon(vector.icon(name, token.text_dim, token.sp(13)))
        # 标题栏在语言切换后可能被 set_maximized 重写，这里走 tr() 保持当前语言
        label = i18n.tr("向下还原" if maximized else "最大化")
        self._max.setToolTip(escape_qt_text(label))
        self._max.setAccessibleName(label)
        self._max.setAccessibleDescription(label)

    # ---------- 拖动 / 双击 ----------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and not self.window().isMaximized():
                handle.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.maximizeRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
