"""rewind.py - DawnRewindUndo 回溯撤销组件的 Qt 自绘移植。

交互：点垃圾桶后删除倒计时开始（进度从右往左缩）；这时按下进度条往回拖，
松手时剩余进度过半就恢复，否则删除完成。组件只负责交互与绘制，真正删除由
调用方在 `deleted` 信号里执行。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core import i18n
from ...resources import vector
from .. import motion
from .. import tokens as tk

_DURATION_MS = 2600
_TICK_MS = 32


class RewindUndoBar(QWidget):
    """横向倒带条：左侧垃圾桶 + 中间进度轨 + 右侧状态标签。"""

    restored = Signal()
    deleted = Signal()
    progressChanged = Signal(float)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = tk.current()
        self._progress = 1.0
        self._dragging = False
        self._finished = False
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self.setMinimumHeight(token.sp(42))
        self.setMaximumHeight(token.sp(42))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(i18n.tr("按住往回拖：松手时进度过半恢复，否则删除这条通知"))

    # ---- 状态 ----
    @property
    def progress(self) -> float:
        return self._progress

    @property
    def finished(self) -> bool:
        return self._finished

    def begin(self) -> None:
        """开始倒计时删除：进度从 1 往 0 走。"""
        self._finished = False
        self._dragging = False
        self._progress = 1.0
        self.progressChanged.emit(self._progress)
        # 关闭动效时仍保留功能计时，但用更低刷新频率减少重绘
        self._timer.setInterval(_TICK_MS if motion.duration(_DURATION_MS) > 0 else 100)
        self._timer.start()
        self.update()

    def cancel(self) -> None:
        self._timer.stop()
        self._dragging = False
        self._progress = 1.0
        self.update()

    def set_progress(self, value: float) -> None:
        value = max(0.0, min(1.0, float(value)))
        if abs(value - self._progress) < 1e-4:
            return
        self._progress = value
        self.progressChanged.emit(value)
        self.update()

    def release(self) -> None:
        """松手判定：过半（> 0.5）恢复，否则删除完成。"""
        if self._finished:
            return
        self._timer.stop()
        self._dragging = False
        self._finished = True
        if self._progress > 0.5:
            self.restored.emit()
        else:
            self.deleted.emit()

    def _tick(self) -> None:
        step = _TICK_MS / float(_DURATION_MS)
        remaining = self._progress - step
        if remaining <= 0.0:
            self._progress = 0.0
            self._timer.stop()
            self.progressChanged.emit(0.0)
            self.update()
            self.release()
            return
        self._progress = remaining
        self.progressChanged.emit(remaining)
        self.update()

    # ---- 几何 ----
    def _track_rect(self) -> QRectF:
        token = tk.current()
        left = token.sp(42)
        right = self.width() - token.sp(78)
        if right <= left + 12:
            right = max(left + 12, self.width() - token.sp(10))
        return QRectF(left, 0, right - left, self.height())

    def _knob_x(self) -> float:
        track = self._track_rect()
        return track.left() + track.width() * self._progress

    def _set_from_x(self, x: float) -> None:
        track = self._track_rect()
        if track.width() <= 0:
            return
        self.set_progress((float(x) - track.left()) / track.width())

    # ---- 事件 ----
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self._timer.stop()
        self._dragging = True
        self._set_from_x(event.position().x())
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._dragging:
            self._set_from_x(event.position().x())
            self.release()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key_Left:
            self._timer.stop()
            self.set_progress(self._progress - 0.08)
            event.accept()
            return
        if event.key() == Qt.Key_Right:
            self._timer.stop()
            self.set_progress(self._progress + 0.08)
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.release()
            event.accept()
            return
        super().keyPressEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:  # noqa: N802
        token = tk.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(token.radius("sm")) + 6
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        bg = QColor(tk.mix(token.surface_alt, token.text, 0.03))
        painter.fillPath(path, bg)
        painter.setPen(QPen(QColor(tk.mix(token.border, token.text, 0.10)), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # 左侧垃圾桶图标
        size = token.sp(15)
        cy = rect.center().y()
        pix = vector.icon_pixmap("trash", token.text_dim, size)
        painter.drawPixmap(int(token.sp(15)), int(cy - size / 2), pix)

        track = self._track_rect()
        mid_y = track.center().y()
        # 底轨
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(token.border_strong))
        painter.drawRoundedRect(
            QRectF(track.left(), mid_y - 2.0, track.width(), 4.0), 2.0, 2.0
        )
        # 剩余可恢复部分：从左侧到滑块
        fill_w = max(0.0, self._knob_x() - track.left())
        if fill_w > 0.5:
            fill = QColor(token.accent)
            fill.setAlpha(92 if self._progress > 0.5 else 54)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(track.left(), mid_y - 2.0, fill_w, 4.0), 2.0, 2.0)

        # 滑块圆钮
        knob_x = self._knob_x()
        knob_r = token.sp(10)
        painter.setPen(QPen(QColor(token.accent), 2.0))
        painter.setBrush(QColor(token.surface))
        painter.drawEllipse(QPointF(knob_x, mid_y), knob_r, knob_r)
        # 圆钮里的倒带箭头
        arrow_pen = QPen(QColor(token.accent), 1.5)
        arrow_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(arrow_pen)
        arc = QRectF(knob_x - 4.2, mid_y - 4.2, 8.4, 8.4)
        painter.drawArc(arc, 40 * 16, 250 * 16)
        painter.setBrush(QColor(token.accent))
        painter.setPen(Qt.NoPen)
        tri = QPainterPath()
        tri.moveTo(knob_x - 4.6, mid_y - 3.9)
        tri.lineTo(knob_x - 1.2, mid_y - 5.2)
        tri.lineTo(knob_x - 1.8, mid_y - 1.6)
        tri.closeSubpath()
        painter.fillPath(tri, QColor(token.accent))

        # 右侧说明
        if self._progress > 0.5:
            label = "松手恢复" if self._dragging or self._timer.isActive() else "倒带撤销"
        else:
            label = "松手删除" if self._dragging else "即将删除"
        painter.setPen(QColor(token.text_dim))
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.0))
        painter.setFont(font)
        label_rect = QRectF(track.right() + token.sp(8), 0, token.sp(70), self.height())
        painter.drawText(label_rect, Qt.AlignVCenter | Qt.AlignRight, i18n.tr(label))