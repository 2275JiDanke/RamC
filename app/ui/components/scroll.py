"""scroll.py - Liquid Glass 风格滚动条。

Qt 默认滚动条是实心方块；这里改成通透轨道 + 悬浮胶囊拇指：
  - 指针停在滚动条上，拇指从 5px 变宽到 10px，同时亮到 100%；
  - 指针离开 1.1 秒后慢慢淡到 55%；
  - 完整动效档位下才有悬浮成长与淡出；低动效 / 关闭 / 后台直接落终态，
    不启动定时器、不占 CPU。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QScrollBar, QWidget

from .. import motion
from .. import tokens as tk
from .base import t


class GlassScrollBar(QScrollBar):
    """通透胶囊拇指滚动条，行为与 QScrollBar 完全一致。"""

    def __init__(
        self, orientation: Qt.Orientation = Qt.Vertical, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(orientation, parent)
        self.setObjectName("GlassScrollBar")
        self.setAttribute(Qt.WA_Hover, True)
        self.setMouseTracking(True)
        self._hover = 0.0
        self._alpha = 1.0
        self._hovered = False

        self._width_anim = QVariantAnimation(self)
        self._width_anim.setDuration(150)
        self._width_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._width_anim.valueChanged.connect(self._on_width_anim)

        self._alpha_anim = QVariantAnimation(self)
        self._alpha_anim.setDuration(220)
        self._alpha_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._alpha_anim.valueChanged.connect(self._on_alpha_anim)

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(1100)
        self._idle_timer.timeout.connect(self._fade_idle)

        motion.hub.activityChanged.connect(self._on_activity_changed)

    # ---------- 动画 ----------
    def _on_width_anim(self, value) -> None:
        self._hover = float(value)
        self.update()

    def _on_alpha_anim(self, value) -> None:
        self._alpha = float(value)
        self.update()

    def _on_activity_changed(self, active: bool) -> None:
        if not active:
            self._idle_timer.stop()
            self._width_anim.stop()
            self._alpha_anim.stop()
            self._hovered = False
            self._hover = 0.0
            self._alpha = 0.55
            self.update()

    def _animate(self, anim: QVariantAnimation, attr: str, target: float, ms: int) -> None:
        current = float(getattr(self, attr))
        dur = motion.duration(ms)
        if dur <= 0 or abs(current - target) < 1e-4:
            anim.stop()
            setattr(self, attr, target)
            self.update()
            return
        anim.stop()
        anim.setDuration(dur)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.start()

    def _fade_idle(self) -> None:
        if self._hovered:
            return
        if not motion.allowed(ambient=False):
            self._alpha = 0.55
            self.update()
            return
        self._animate(self._alpha_anim, "_alpha", 0.55, 220)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self._idle_timer.stop()
        self._animate(self._alpha_anim, "_alpha", 1.0, 120)
        self._animate(self._width_anim, "_hover", 1.0, 150)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._animate(self._width_anim, "_hover", 0.0, 150)
        if motion.allowed(ambient=False):
            self._idle_timer.start()
        else:
            self._alpha = 0.55
            self.update()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._idle_timer.stop()
        self.clear_hover()
        super().hideEvent(event)

    def clear_hover(self) -> None:
        self._idle_timer.stop()
        self._hovered = False
        self._animate(self._width_anim, "_hover", 0.0, 150)
        if not motion.allowed(ambient=False):
            self._alpha = 0.55
        else:
            self._idle_timer.start()
        self.update()

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        vertical = self.orientation() == Qt.Vertical
        length = float(self.height() if vertical else self.width())
        thickness = float(self.width() if vertical else self.height())
        span = float(self.maximum() - self.minimum()) + float(self.pageStep())
        if self.maximum() <= self.minimum() or self.pageStep() <= 0 or span <= 0:
            return
        groove_len = max(1.0, length - 6.0)
        min_len = float(token.sp(28))
        handle_len = min(groove_len, max(min_len, groove_len * self.pageStep() / span))
        rng = float(self.maximum() - self.minimum())
        ratio = 0.0 if rng <= 0 else (self.value() - self.minimum()) / rng
        ratio = max(0.0, min(1.0, ratio))
        pos = 3.0 + (groove_len - handle_len) * ratio

        base_w = max(4.0, thickness - 7.0)
        hover_w = max(base_w, thickness - 2.0)
        thumb_w = base_w + (hover_w - base_w) * max(0.0, min(1.0, self._hover))

        if vertical:
            rect = QRectF(thickness / 2 - thumb_w / 2, pos, thumb_w, handle_len)
        else:
            rect = QRectF(pos, thickness / 2 - thumb_w / 2, handle_len, thumb_w)

        if token.is_dark:
            color = QColor(tk.mix(token.surface, token.text, 0.30 + 0.24 * self._hover))
            edge = QColor(tk.mix(token.surface, token.text, 0.46 + 0.24 * self._hover))
        else:
            color = QColor(tk.mix(token.surface_alt, token.text, 0.26 + 0.24 * self._hover))
            edge = QColor(tk.mix(token.surface_alt, token.text, 0.38 + 0.24 * self._hover))
        color.setAlphaF(max(0.0, min(1.0, self._alpha)))
        edge.setAlphaF(max(0.0, min(1.0, self._alpha * 0.55)))

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(edge, 0.8))
        painter.setBrush(color)
        radius = min(rect.width(), rect.height()) / 2
        painter.drawRoundedRect(rect, radius, radius)


def install_glass_scrollbar(
    area: QAbstractScrollArea,
    orientation: Qt.Orientation = Qt.Vertical,
) -> GlassScrollBar:
    """把滚动区的滚动条替换成 GlassScrollBar；返回新实例便于测试。"""
    bar = GlassScrollBar(orientation, area)
    if orientation == Qt.Vertical:
        area.setVerticalScrollBar(bar)
    else:
        area.setHorizontalScrollBar(bar)
    return bar
