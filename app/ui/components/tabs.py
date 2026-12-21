"""tabs.py - LeiBox GlassTabMenu 取向的磨砂胶囊标签栏。

与 Segmented 保持同一套公开契约（changed 信号、count/currentIndex/
setCurrentIndex、键盘左右 / Home / End、retranslate），因此设置页可以把
`seg_section` 直接换成它而不影响任何调用方与测试。
"""

from __future__ import annotations

from typing import Optional, Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ...resources import vector
from .. import tokens as tk
from .base import t
from .controls import Segmented


class GlassTabMenu(Segmented):
    """浅色磨砂胶囊轨道 + 浮起的圆角选中胶囊，可带左侧图标。"""

    def __init__(self, options: Sequence[str], current: int = 0,
                 parent: Optional[QWidget] = None,
                 icons: Optional[Sequence[str]] = None) -> None:
        self._icons = list(icons or [])
        self._focus_visible = False
        super().__init__(options, current, parent)
        self._pad = tk.current().sp(4)
        self._update_geometry()

    def _update_geometry(self, token=None) -> None:
        token = token or t()
        font = token.font(12, 500)
        metrics = QFontMetrics(font)
        icon_space = token.sp(21) if self._icons else 0
        widest = (
            max(metrics.horizontalAdvance(option) for option in self._options)
            if self._options
            else 40
        )
        self._h = token.sp(36)
        self._pad = token.sp(4)
        self._seg_w = int(widest + icon_space + token.sp(28))
        self._width = self._seg_w * len(self._options) + self._pad * 2
        self.setFixedHeight(self._h)
        self.setFixedWidth(self._width)
        self.update()

    def _index_at(self, x: float) -> int:
        return max(
            0,
            min(len(self._options) - 1, int((x - self._pad) // max(1, self._seg_w))),
        )

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason,
        )
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = False
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w, h = float(self.width()), float(self.height())
        track = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = track.height() / 2

        # 磨砂玻璃轨道：上浅下深的中性渐变 + 发丝边
        gradient = QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, QColor(tk.mix(token.surface_alt, token.surface, 0.45)))
        gradient.setColorAt(1.0, QColor(tk.mix(token.surface_alt, token.text, 0.04)))
        painter.setPen(QPen(QColor(token.border), 1.0))
        painter.setBrush(gradient)
        painter.drawRoundedRect(track, radius, radius)

        inner_highlight = QRectF(2, 1, w - 4, h * 0.42)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 28 if token.is_dark else 80))
        painter.drawRoundedRect(inner_highlight, radius, radius)

        # 悬停段：极淡水洗
        if 0 <= self._hover < len(self._options) and self._hover != self._current:
            hr = QRectF(
                self._pad + self._hover * self._seg_w + token.sp(3),
                token.sp(4),
                self._seg_w - token.sp(6),
                h - token.sp(8),
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(tk.mix(token.surface_alt, token.text, 0.05)))
            painter.drawRoundedRect(hr, hr.height() / 2, hr.height() / 2)

        pill_w = self._seg_w - token.sp(6)
        pill_x = self._pad + token.sp(3) + self._pos * self._seg_w
        pill = QRectF(pill_x, token.sp(4), pill_w, h - token.sp(8))
        pill_radius = pill.height() / 2

        # 浮起的白色圆胶囊：下缘投影 + 柔和渐变 + 1px 亮边
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 18 if not token.is_dark else 48))
        painter.drawRoundedRect(pill.adjusted(0, 1.4, 0, 1.4), pill_radius, pill_radius)
        pill_gradient = QLinearGradient(0, pill.top(), 0, pill.bottom())
        if token.is_dark:
            pill_gradient.setColorAt(0.0, QColor(token.surface_hover))
            pill_gradient.setColorAt(1.0, QColor(tk.mix(token.surface_hover, token.surface, 0.35)))
        else:
            pill_gradient.setColorAt(0.0, QColor("#FFFFFF"))
            pill_gradient.setColorAt(1.0, QColor(tk.mix(token.surface, token.surface_alt, 0.30)))
        painter.setPen(QPen(QColor(token.border_strong if not token.is_dark else token.border), 1.0))
        painter.setBrush(pill_gradient)
        painter.drawRoundedRect(pill, pill_radius, pill_radius)

        icon_size = token.sp(14)
        gap = token.sp(6)
        for index, option in enumerate(self._options):
            selected = index == self._current
            font = token.font(12, 600 if selected else 500)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            text_w = metrics.horizontalAdvance(option)
            icon_name = self._icons[index] if index < len(self._icons) else ""
            total_w = text_w + ((icon_size + gap) if icon_name else 0)
            seg_left = self._pad + index * self._seg_w
            start_x = seg_left + (self._seg_w - total_w) / 2
            color = token.text if selected else token.text_dim
            if icon_name:
                pix = vector.icon_pixmap(icon_name, color, icon_size, 1.8)
                painter.drawPixmap(
                    int(round(start_x)),
                    int(round((h - icon_size) / 2)),
                    pix,
                )
                text_left = start_x + icon_size + gap
            else:
                text_left = start_x
            painter.setPen(QColor(color))
            painter.drawText(
                QRectF(text_left, 0, text_w + 2, h),
                int(Qt.AlignLeft | Qt.AlignVCenter),
                option,
            )

        if self.hasFocus() and self._focus_visible:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.6))
            painter.drawRoundedRect(track.adjusted(1, 1, -1, -1), radius, radius)