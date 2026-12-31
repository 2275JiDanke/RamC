"""daylight.py - DawnDayNight 取向的深浅色切换按钮。

一个胶囊滑轨：浅色模式下深色太阳停在左侧；点击后太阳滑向右侧，
滑过中点时被轨道色咬成月牙，同时左上角浮现三颗小星，切换到深色。
动画沿用全局动效档位；后台 / 低动效 / 关闭时直接落终态。
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from .. import motion
from .. import tokens as tk
from .base import t


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 0.0 if x < edge1 else 1.0
    value = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return value * value * (3.0 - 2.0 * value)


class DayNightToggle(QAbstractButton):
    """标题栏主题切换按钮；外观与可用性契约与 QAbstractButton 一致。"""

    def __init__(self, dark: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        self._dark = bool(dark)
        self._pos = 1.0 if dark else 0.0
        self._hover = False
        self._focus_visible = False
        self._w = token.sp(54)
        self._h = token.sp(28)
        self.setCheckable(True)
        self.setChecked(self._dark)
        self.setFixedSize(self._w, self._h)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip("切换深色 / 浅色主题")
        self.setAccessibleName("切换深色 / 浅色主题")
        self.setAccessibleDescription("在浅色与深色之间切换，界面立即生效")

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        motion.hub.activityChanged.connect(self._on_activity_changed)

    def sizeHint(self) -> QSize:  # noqa: N802
        token = t()
        return QSize(token.sp(54), token.sp(28))

    def apply_theme(self) -> None:
        token = t()
        self._w = token.sp(54)
        self._h = token.sp(28)
        self.setFixedSize(self._w, self._h)
        self.update()

    def set_dark(self, dark: bool, animate: bool = True) -> None:
        dark = bool(dark)
        changed = dark != self._dark
        self._dark = dark
        self.blockSignals(True)
        self.setChecked(dark)
        self.blockSignals(False)
        target = 1.0 if dark else 0.0
        if not changed and abs(self._pos - target) < 1e-4:
            self.update()
            return
        dur = motion.duration(280) if animate else 0
        if dur > 0:
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._anim.stop()
            self._pos = target
            self.update()

    def _on_anim(self, value) -> None:
        self._pos = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_activity_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._pos = 1.0 if self._dark else 0.0
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def clear_hover(self) -> None:
        if self._hover:
            self._hover = False
            self.update()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = event.reason() in (
            Qt.TabFocusReason,
            Qt.BacktabFocusReason,
            Qt.ShortcutFocusReason,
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
        p = max(0.0, min(1.0, self._pos))
        track = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = track.height() / 2

        if token.is_dark:
            track_color = QColor(tk.mix(token.surface_alt, token.text, 0.10))
            border_color = QColor(
                tk.mix(token.border_strong, token.text, 0.10 if self._hover else 0.0)
            )
        else:
            track_color = QColor(tk.mix(token.surface_alt, token.text, 0.15))
            border_color = QColor(
                tk.mix(token.border_strong, token.text, 0.18 if self._hover else 0.0)
            )

        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, radius, radius)

        # 顶部一丝内高光，让轨道像玻璃而非实心色块
        highlight = QRectF(
            track.left() + 2, track.top() + 1, track.width() - 4, track.height() * 0.45
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 24 if token.is_dark else 70))
        painter.drawRoundedRect(highlight, radius, radius)

        margin = float(token.sp(4))
        knob_r = (h - margin * 2) / 2
        travel = max(0.0, w - margin * 2 - knob_r * 2)
        cx = margin + knob_r + travel * p
        cy = h / 2

        # 星空只在接近深色端时出现
        star_alpha = _smoothstep(0.35, 0.95, p)
        if star_alpha > 0.01:
            star_color = QColor(token.text)
            star_color.setAlphaF(min(1.0, star_alpha) * 0.85)
            painter.setPen(Qt.NoPen)
            painter.setBrush(star_color)
            for sx, sy, sr in (
                (w * 0.20, h * 0.32, 1.25),
                (w * 0.34, h * 0.68, 0.95),
                (w * 0.72, h * 0.26, 1.05),
            ):
                painter.drawEllipse(QRectF(sx - sr, sy - sr, sr * 2, sr * 2))

        # 浅色端在太阳周围画四道短光芒，向右滑时淡出
        ray_alpha = max(0.0, 1.0 - p * 2.2)
        if ray_alpha > 0.02:
            ray = QColor(token.accent)
            ray.setAlphaF(0.55 * ray_alpha)
            painter.setPen(QPen(ray, 1.2))
            inner = knob_r + 1.8
            outer = knob_r + 3.6
            for angle in (45, 135, 225, 315):
                rad = math.radians(angle)
                painter.drawLine(
                    int(round(cx + math.cos(rad) * inner)),
                    int(round(cy + math.sin(rad) * inner)),
                    int(round(cx + math.cos(rad) * outer)),
                    int(round(cy + math.sin(rad) * outer)),
                )

        # 圆盘：浅色是实心太阳，深色被轨道色咬成月牙
        knob = QColor(token.accent)
        painter.setPen(Qt.NoPen)
        painter.setBrush(knob)
        painter.drawEllipse(QRectF(cx - knob_r, cy - knob_r, knob_r * 2, knob_r * 2))
        if p > 0.04:
            cut_progress = _smoothstep(0.04, 0.96, p)
            cut_r = knob_r * 0.98 * cut_progress
            cut_cx = cx + knob_r * 0.55 * cut_progress
            cut_cy = cy - knob_r * 0.38 * cut_progress
            painter.setBrush(track_color)
            painter.drawEllipse(QRectF(cut_cx - cut_r, cut_cy - cut_r, cut_r * 2, cut_r * 2))

        if self.hasFocus() and self._focus_visible:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.5))
            painter.drawRoundedRect(track.adjusted(0.7, 0.7, -0.7, -0.7), radius, radius)
