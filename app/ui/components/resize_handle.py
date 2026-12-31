"""resize_handle.py - AuiResizable 风格的发丝分隔线手柄。

视觉：1px 发丝竖线 + 悬停/拖动时浮出的 4×24 圆角握柄（白底细描边）。
交互：左右拖动改宽度；双击复位；获得焦点后 ←/→ 可小步调整（无障碍）。
动效：握柄淡入淡出走 motion 三档，窗口后台时立即落终态。
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import motion
from .. import tokens as tk
from .base import t


class SidebarResizeHandle(QWidget):
    """侧栏右侧的垂直分隔手柄。"""

    dragStarted = Signal()
    dragged = Signal(int)
    dragFinished = Signal()
    resetRequested = Signal()
    stepRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        token = t()
        self._hover = 0.0
        self._dragging = False
        self._press_x = 0.0
        self._w = token.sp(9)
        self.setFixedWidth(self._w)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setCursor(Qt.SizeHorCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("调整侧边栏宽度")
        self.setAccessibleDescription(
            "左右拖动调整侧边栏宽度，双击复位；获得焦点后可用左右方向键微调"
        )
        self.setToolTip("左右拖动调整侧边栏宽度，双击复位")

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    # ------------------------------------------------------------------ 主题 / 动效
    def apply_theme(self) -> None:
        self._w = t().sp(9)
        self.setFixedWidth(self._w)
        self.update()

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            target = 1.0 if (self._hover > 0.01 or self._dragging) else 0.0
            self._hover = target
            self.update()

    def _on_anim(self, value) -> None:
        self._hover = float(value)
        self.update()

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        dur = motion.duration(150)
        if dur <= 0:
            self._hover = target
            self.update()
            return
        self._anim.setDuration(dur)
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(target)
        self._anim.start()

    # ------------------------------------------------------------------ 事件
    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        if self.isEnabled():
            self._animate_to(1.0)

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        if not self._dragging:
            self._animate_to(0.0)

    def clear_hover(self) -> None:
        if not self._dragging:
            self._animate_to(0.0)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            self._press_x = event.globalPosition().x()
            self.dragStarted.emit()
            self._animate_to(1.0)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging and event.buttons() & Qt.LeftButton:
            dx = int(round(event.globalPosition().x() - self._press_x))
            self.dragged.emit(dx)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.dragFinished.emit()
            under = self.rect().contains(event.position().toPoint())
            self._animate_to(1.0 if under else 0.0)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isEnabled():
            self.resetRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        token = t()
        if event.key() == Qt.Key_Left:
            self.stepRequested.emit(-token.sp(12))
            event.accept()
            return
        if event.key() == Qt.Key_Right:
            self.stepRequested.emit(token.sp(12))
            event.accept()
            return
        if event.key() in (Qt.Key_Home, Qt.Key_Return, Qt.Key_Enter):
            self.resetRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.update()

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx = w / 2.0
        active = max(self._hover, 1.0 if self.hasFocus() else 0.0)

        # 1px 发丝竖线：平时极淡，悬停/拖动/聚焦时向主色靠拢
        line_color = QColor(tk.mix(token.border, token.accent, 0.18 + 0.62 * active))
        painter.setPen(QPen(line_color, 1.0))
        painter.drawLine(QPointF(cx, 0.0), QPointF(cx, h))

        # 握柄：白底细描边胶囊，只在悬停/拖动/聚焦时淡出
        if active > 0.02:
            grip_w = max(4.0, float(token.sp(4)))
            grip_h = min(float(token.sp(26)), max(14.0, h * 0.16))
            rect = QRectF(cx - grip_w / 2.0, h / 2.0 - grip_h / 2.0, grip_w, grip_h)
            alpha = int(255 * min(1.0, active))
            fill = QColor(token.surface)
            fill.setAlpha(alpha)
            border = QColor(tk.mix(token.border_strong, token.accent, 0.35 * active))
            border.setAlpha(alpha)
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, grip_w / 2.0, grip_w / 2.0)

            # 握柄中间两道 1px 刻痕，暗示可拖动
            if active > 0.55:
                mark = QColor(token.text_faint)
                mark.setAlpha(int(alpha * (active - 0.4) / 0.6))
                painter.setPen(QPen(mark, 1.0))
                for offset in (-1.6, 1.6):
                    painter.drawLine(
                        QPointF(cx + offset, rect.center().y() - grip_h * 0.22),
                        QPointF(cx + offset, rect.center().y() + grip_h * 0.22),
                    )

        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.2))
            painter.drawRoundedRect(QRectF(0.8, 0.8, w - 1.6, h - 1.6), 4.0, 4.0)
