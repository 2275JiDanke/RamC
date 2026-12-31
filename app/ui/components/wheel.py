"""wheel.py - AuiModelWheel 取向的垂直圆柱滚轮选择器。

中间一行高亮为当前项，上下行沿圆柱面缩小、前移并淡出：
  - 鼠标滚轮 / 上下方向键切换；
  - 按住上下拖动，松手后吸附到最近一项；
  - 点击中间项触发 activated(key)，点击其他可见项先滚到中心。
动画遵守全局动效档位，后台 / 关闭动效时直接落终态。
"""

from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ...core import i18n
from ...resources import vector
from .. import motion
from .. import tokens as tk
from .base import t


class ModelWheel(QWidget):
    """垂直滚轮菜单：键值对列表 + 当前项变化 / 选中信号。"""

    currentChanged = Signal(int)
    activated = Signal(str)

    def __init__(
        self,
        items: Sequence[Tuple[str, str]],
        parent: Optional[QWidget] = None,
        icons: Optional[Sequence[str]] = None,
    ) -> None:
        super().__init__(parent)
        self._keys = [str(key) for key, _label in items]
        self._label_sources = [str(label) for _key, label in items]
        self._labels = [i18n.tr(label) for label in self._label_sources]
        self._icons = list(icons or [])
        self._current = 0
        self._visual = 0.0
        self._drag_start = 0.0
        self._drag_dy = 0.0
        self._dragging = False
        self._moved = False
        self._focus_visible = False
        token = t()
        self.setMinimumSize(token.sp(230), token.sp(220))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAccessibleName("操作轮盘")
        self._update_a11y()

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(190)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        motion.hub.activityChanged.connect(self._on_activity_changed)

    def sizeHint(self) -> QSize:  # noqa: N802
        token = t()
        return QSize(token.sp(260), token.sp(230))

    def retranslate(self) -> None:
        self._labels = [i18n.tr(label) for label in self._label_sources]
        self._update_a11y()
        self.update()

    def count(self) -> int:
        return len(self._keys)

    def currentIndex(self) -> int:
        return self._current

    def currentKey(self) -> str:
        if not self._keys:
            return ""
        return self._keys[self._current]

    def setCurrentIndex(self, index: int, animate: bool = True) -> None:  # noqa: N802
        if not self._keys:
            return
        index = max(0, min(len(self._keys) - 1, int(index)))
        if index == self._current:
            return
        self._current = index
        self._update_a11y()
        dur = motion.duration(190) if animate else 0
        if dur > 0:
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setStartValue(self._visual)
            self._anim.setEndValue(float(index))
            self._anim.start()
        else:
            self._anim.stop()
            self._visual = float(index)
            self.update()
        self.currentChanged.emit(index)

    def activate_current(self) -> None:
        if self._keys:
            self.activated.emit(self._keys[self._current])

    def _update_a11y(self) -> None:
        if not self._labels:
            return
        label = self._labels[self._current]
        self.setAccessibleDescription(f"{label} ({self._current + 1}/{len(self._labels)})")

    def _on_anim(self, value) -> None:
        self._visual = float(value)
        self.update()

    def _on_activity_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._visual = float(self._current)
            self.update()

    # ---------- 几何 ----------
    def _metrics(self) -> tuple[float, float, float]:
        token = t()
        h = float(self.height())
        row_h = float(token.sp(42))
        radius = max(1.0, h * 0.37 / 0.945)
        step = radius * math.sin(0.58)
        return row_h, radius, max(1.0, step)

    def _y_for(self, delta: float, radius: float, cy: float) -> float:
        angle = max(-1.35, min(1.35, delta * 0.58))
        return cy + math.sin(angle) * radius

    def _nearest_index_at(self, y: float) -> int:
        if not self._keys:
            return 0
        row_h, radius, _step = self._metrics()
        cy = self.height() / 2
        best = self._current
        best_dist = 1e9
        for i in range(len(self._keys)):
            iy = self._y_for(i - self._visual, radius, cy)
            dist = abs(iy - y)
            if dist < best_dist:
                best_dist = dist
                best = i
        return best

    # ---------- 交互 ----------
    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            return
        step = -1 if delta > 0 else 1
        self.setCurrentIndex(self._current + step)
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key_Up, Qt.Key_Left):
            self.setCurrentIndex(self._current - 1)
            event.accept()
            return
        if key in (Qt.Key_Down, Qt.Key_Right):
            self.setCurrentIndex(self._current + 1)
            event.accept()
            return
        if key == Qt.Key_Home:
            self.setCurrentIndex(0)
            event.accept()
            return
        if key == Qt.Key_End:
            self.setCurrentIndex(len(self._keys) - 1)
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.activate_current()
            event.accept()
            return
        super().keyPressEvent(event)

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

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._keys:
            self.setFocus()
            self._anim.stop()
            self._dragging = True
            self._moved = False
            self._drag_start = event.position().y()
            self._drag_dy = 0.0
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging and self._keys:
            dy = event.position().y() - self._drag_start
            if abs(dy) > 4:
                self._moved = True
            self._drag_dy = dy
            _row_h, _radius, step = self._metrics()
            self._visual = max(
                0.0,
                min(float(len(self._keys) - 1), float(self._current) - dy / step),
            )
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._dragging:
            was_moved = self._moved
            click_y = event.position().y()
            self._dragging = False
            self._moved = False
            if was_moved:
                target = int(round(self._visual))
                target = max(0, min(len(self._keys) - 1, target))
                if target != self._current:
                    self._current = target
                    self._update_a11y()
                    self.currentChanged.emit(target)
                dur = motion.duration(170)
                if dur > 0:
                    self._anim.stop()
                    self._anim.setDuration(dur)
                    self._anim.setStartValue(self._visual)
                    self._anim.setEndValue(float(target))
                    self._anim.start()
                else:
                    self._visual = float(target)
                    self.update()
            else:
                clicked = self._nearest_index_at(click_y)
                if clicked == self._current:
                    self.activate_current()
                else:
                    self.setCurrentIndex(clicked)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        if not self._labels:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        row_h, radius, _step = self._metrics()
        w, h = float(self.width()), float(self.height())
        cy = h / 2

        # 中心高亮胶囊
        highlight = QRectF(w * 0.07, cy - row_h / 2, w * 0.86, row_h)
        painter.setPen(QPen(QColor(token.border), 1.0))
        painter.setBrush(QColor(tk.mix(token.surface_alt, token.text, 0.075)))
        painter.drawRoundedRect(highlight, row_h / 2, row_h / 2)

        icon_size = token.sp(15)
        gap = token.sp(8)
        ordered = sorted(
            range(len(self._labels)),
            key=lambda i: -abs(i - self._visual),
        )
        for index in ordered:
            delta = index - self._visual
            if abs(delta) > 2.75:
                continue
            angle = max(-1.35, min(1.35, delta * 0.58))
            y = self._y_for(delta, radius, cy)
            cos_v = math.cos(angle)
            scale = max(0.72, cos_v)
            alpha = max(0.16, min(1.0, cos_v))
            selected = abs(delta) < 0.32

            font = token.font(12, 600 if selected else 500)
            metrics = QFontMetrics(font)
            label = self._labels[index]
            text_w = metrics.horizontalAdvance(label)
            icon_name = self._icons[index] if index < len(self._icons) else ""
            total_w = text_w + ((icon_size + gap) if icon_name else 0)
            color = QColor(token.text if selected else token.text_dim)
            color.setAlphaF(alpha if selected else alpha * 0.82)

            painter.save()
            painter.translate(w / 2, y)
            painter.scale(scale, max(0.78, scale))
            painter.setFont(font)
            painter.setPen(color)
            left = -total_w / 2
            if icon_name:
                pix = vector.icon_pixmap(icon_name, color.name(), icon_size, 1.8)
                painter.setOpacity(color.alphaF())
                painter.drawPixmap(
                    int(round(left)),
                    int(round(-icon_size / 2)),
                    pix,
                )
                painter.setOpacity(1.0)
                painter.setPen(color)
                painter.drawText(
                    QRectF(left + icon_size + gap, -row_h / 2, text_w + 4, row_h),
                    int(Qt.AlignLeft | Qt.AlignVCenter),
                    label,
                )
            else:
                painter.drawText(
                    QRectF(left, -row_h / 2, text_w + 4, row_h),
                    int(Qt.AlignLeft | Qt.AlignVCenter),
                    label,
                )
            painter.restore()

        # 上下渐隐，模拟圆柱滚出视野
        fade_h = min(34.0, h * 0.18)
        surface = QColor(token.surface)
        top_grad = QLinearGradient(0, 0, 0, fade_h)
        top_grad.setColorAt(0.0, QColor(surface.red(), surface.green(), surface.blue(), 235))
        top_grad.setColorAt(1.0, QColor(surface.red(), surface.green(), surface.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(top_grad)
        painter.drawRect(QRectF(0, 0, w, fade_h))
        bottom_grad = QLinearGradient(0, h - fade_h, 0, h)
        bottom_grad.setColorAt(0.0, QColor(surface.red(), surface.green(), surface.blue(), 0))
        bottom_grad.setColorAt(1.0, QColor(surface.red(), surface.green(), surface.blue(), 235))
        painter.setBrush(bottom_grad)
        painter.drawRect(QRectF(0, h - fade_h, w, fade_h))

        if self.hasFocus() and self._focus_visible:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.4))
            painter.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), token.sp(12), token.sp(12))
