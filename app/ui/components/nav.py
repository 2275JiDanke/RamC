"""nav.py - 侧栏导航：DawnGooeyTabs 取向的粘滞胶囊指示器 + 导航按钮。

选中胶囊用两段不同节奏的缓动：前沿先向目标弹过去（OutCubic），尾部晚
约 1/4 拍再跟上（Smoothstep），中途胶囊被拉长，到位后恢复成圆角块。
低动效档位缩短时长、关闭 / 后台时直接停到终点并重绘，不占 CPU。
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...resources import vector
from .. import motion
from .. import tokens as tk
from .base import t


class NavButton(QPushButton):
    """侧栏导航按钮：可点击，也支持方向键 / Home / End 在页面间移动。"""

    navigateRequested = Signal(int)

    def __init__(self, icon_name: str, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        token = t()
        self._icon_name = icon_name
        self._nav_index = 0
        self._nav_count = 0
        self.setObjectName("NavItem")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setIconSize(QSize(token.sp(19), token.sp(19)))
        self._sync_height()
        self._sync_icon()
        self.toggled.connect(lambda _checked=False: self._sync_icon())

    def set_nav_position(self, index: int, count: int) -> None:
        """记录自己在视觉顺序里的位置，供方向键计算目标。"""
        self._nav_index = max(0, int(index))
        self._nav_count = max(0, int(count))

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        key = event.key()
        if self._nav_count > 0 and key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            if key == Qt.Key_Home:
                target = 0
            elif key == Qt.Key_End:
                target = self._nav_count - 1
            elif key == Qt.Key_Up:
                target = (self._nav_index - 1) % self._nav_count
            else:
                target = (self._nav_index + 1) % self._nav_count
            self.navigateRequested.emit(target)
            event.accept()
            return
        super().keyPressEvent(event)

    def _sync_height(self) -> None:
        token = t()
        fm = QFontMetrics(token.font(13, 500))
        height = max(int(token.sp(44)), fm.height() + int(token.sp(22)))
        self.setFixedHeight(height)

    def _sync_icon(self) -> None:
        token = t()
        # 选中态被墨色/主色胶囊托住，图标改用胶囊上的对比色
        color = token.on_accent if self.isChecked() else token.text_dim
        self.setIcon(vector.icon(self._icon_name, color, token.sp(19)))
        self.setIconSize(QSize(token.sp(19), token.sp(19)))

    def apply_theme(self) -> None:
        self._sync_height()
        self._sync_icon()


class GooeyNavDock(QFrame):
    """包住导航按钮的圆角轨道；自绘粘滞胶囊作为选中指示器。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        self.setObjectName("NavRail")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._buttons: List[NavButton] = []
        self._current = -1
        self._hover_index = -1
        self._from = QRectF()
        self._to = QRectF()
        self._t = 1.0
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(token.sp(6), token.sp(6), token.sp(6), token.sp(6))
        self._column.setSpacing(token.sp(4))

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(320)
        self._anim.setEasingCurve(QEasingCurve.Linear)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_finished)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def apply_theme(self) -> None:
        token = t()
        for button in self._buttons:
            button.apply_theme()
        self._column.setContentsMargins(token.sp(6), token.sp(6), token.sp(6), token.sp(6))
        self._column.setSpacing(token.sp(4))
        self._column.activate()
        if self._anim.state() != QVariantAnimation.State.Running:
            target = self._rect_for(self._current)
            self._from = QRectF(target)
            self._to = QRectF(target)
            self._t = 1.0
        self.update()

    def add_button(self, button: NavButton) -> None:
        self._buttons.append(button)
        self._column.addWidget(button)
        button.setMouseTracking(True)
        button.installEventFilter(self)
        button.toggled.connect(lambda checked, b=button: self._on_button_toggled(b, checked))

    def _animating(self) -> bool:
        return (
            self._anim.state() == QVariantAnimation.State.Running
            or self._t < 1.0
            or abs(self._t - 1.0) > 1e-4
        )

    def _set_hover_index(self, index: int) -> None:
        if self._animating() or index == self._current or not (0 <= index < len(self._buttons)):
            index = -1
        if index != self._hover_index:
            self._hover_index = index
            self.update()

    def clear_hover(self) -> None:
        """失焦 / 弹窗抢占 / 隐藏时清除悬浮轻底（hover_guard 调用）。"""
        if self._hover_index != -1:
            self._hover_index = -1
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.clear_hover()
        super().leaveEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        try:
            index = self._buttons.index(obj)
        except ValueError:
            return super().eventFilter(obj, event)
        et = event.type()
        if et in (QEvent.Type.Enter, QEvent.Type.MouseMove):
            self._set_hover_index(index)
        elif et in (QEvent.Type.Leave, QEvent.Type.Hide) and self._hover_index == index:
            self._set_hover_index(-1)
        return super().eventFilter(obj, event)

    def _on_anim_finished(self) -> None:
        self._t = 1.0
        # 动画结束：只有鼠标此刻确实停在非当前项上才恢复悬浮轻底。
        if self._animating() or not self.isVisible():
            self.update()
            return
        self._hover_index = -1
        local = self.mapFromGlobal(QCursor.pos())
        if self.rect().contains(local):
            for index, button in enumerate(self._buttons):
                if button.geometry().contains(local) and index != self._current:
                    self._hover_index = index
                    break
        self.update()

    def _on_button_toggled(self, button: NavButton, checked: bool) -> None:
        if not checked:
            return
        try:
            index = self._buttons.index(button)
        except ValueError:
            return
        self.select(index)

    def _rect_for(self, index: int) -> QRectF:
        if index < 0 or index >= len(self._buttons):
            return QRectF()
        return QRectF(self._buttons[index].geometry())

    def _on_anim(self, value) -> None:
        self._t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._t = 1.0
            self._from = self._to
            self._on_anim_finished()
        elif not active and self._hover_index != -1:
            self._hover_index = -1
            self.update()

    def select(self, index: int, animate: bool = True) -> None:
        if index < 0 or index >= len(self._buttons):
            return
        prev = self._current
        if index == prev:
            return
        # 选中目标变化时先把所有悬浮轻底清掉；动画期间不允许 hover 压在胶囊上。
        self._hover_index = -1
        self._current = index
        target = self._rect_for(index)
        if prev < 0 or not target.isValid():
            self._from = target
            self._to = target
            self._t = 1.0
            self.update()
            return
        start = self._rect_for(prev)
        if self._t < 1.0 and not self._from.isNull():
            # 连点时从当前动画位置接上，避免胶囊瞬移
            self._from = self._current_indicator_rect()
        else:
            self._from = start
        self._to = target
        self._t = 0.0 if animate else 1.0
        dur = motion.duration(320) if animate else 0
        if dur > 0 and not start.isNull():
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._anim.stop()
            self._t = 1.0
            self._from = target
            self._to = target
            self.update()

    def _current_indicator_rect(self) -> QRectF:
        """当前帧的选中胶囊矩形。

        Phase U：旧实现让前沿和后沿分开跑，跨多行切换时胶囊会瞬间拉成
        一整条盖住中间所有导航项（文字与图标被墨色吞掉）。改为带轻微
        呼吸感的平滑位移：位置用 OutCubic，高度只做 8% 的轻微延展，
        不会遮挡其他导航项，也不改变“从上一项滑到下一项”的方向感。
        """
        if self._t >= 1.0 or self._from.isNull() or self._to.isNull():
            return QRectF(self._to if not self._to.isNull() else self._rect_for(self._current))
        progress = max(0.0, min(1.0, self._t))
        eased = 1.0 - (1.0 - progress) ** 3
        top = self._from.top() + (self._to.top() - self._from.top()) * eased
        height = self._from.height() + (self._to.height() - self._from.height()) * eased
        height *= 1.0 + 0.08 * max(0.0, 1.0 - abs(2.0 * progress - 1.0))
        width = self._from.width() + (self._to.width() - self._from.width()) * eased
        left = self._from.left() + (self._to.left() - self._from.left()) * eased
        # 以目标行中心为基准保持垂直位置平滑，避免底部溢出轨道
        center_y = top + height / 2.0
        height = min(height, max(self._from.height(), self._to.height()) * 1.08)
        return QRectF(left, center_y - height / 2.0, width, height)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 布局尚未跑完时先不覆盖目标；下一帧 paint 会读取按钮真实几何
        if self._anim.state() != QVariantAnimation.State.Running:
            self._from = self._rect_for(self._current)
            self._to = QRectF(self._from)
            self._t = 1.0
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._column.activate()
        if self._anim.state() != QVariantAnimation.State.Running:
            self._to = self._rect_for(self._current)
            self._from = QRectF(self._to)
            self._t = 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._buttons or self._current < 0:
            return
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        radius = max(2.0, float(token.sp(12)))

        # 悬浮轻底：仅在选中胶囊稳定后且悬浮项不是当前项时绘制；
        # 它画在选中胶囊之前，因此永远不会压住高亮（NavButton 自身为透明底）。
        hover = self._hover_index
        if not self._animating() and 0 <= hover < len(self._buttons) and hover != self._current:
            hrect = self._rect_for(hover)
            if not hrect.isNull():
                painter.setPen(Qt.NoPen)
                painter.setBrush(
                    QColor(
                        tk.mix(
                            token.surface_alt if token.flat else token.surface,
                            token.text,
                            0.06 if not token.is_dark else 0.09,
                        )
                    )
                )
                painter.drawRoundedRect(hrect.adjusted(1.0, 1.0, -1.0, -1.0), radius, radius)

        rect = self._current_indicator_rect()
        if rect.isNull() or rect.height() <= 1:
            return
        if token.flat:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(token.accent))
            painter.drawRoundedRect(rect, radius, radius)
            # beta0.0.22：黑白选中胶囊里的紫色小竖条（取色自用户参考图），
            # 给黑白主基调留一个醒目但不喧宾夺主的高亮点。
            bar_w = max(2.0, float(token.sp(3)))
            bar_h = max(6.0, rect.height() * 0.36)
            bar = QRectF(
                rect.left() + token.sp(4),
                rect.center().y() - bar_h / 2,
                bar_w,
                bar_h,
            )
            painter.setBrush(QColor(token.spot))
            painter.drawRoundedRect(bar, bar_w / 2, bar_w / 2)
            return
        # 极淡下缘投影，让胶囊浮在轨道上
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 28 if not token.is_dark else 46))
        painter.drawRoundedRect(rect.adjusted(0, 1.4, 0, 1.4), radius, radius)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0.0, QColor(token.accent))
        gradient.setColorAt(1.0, QColor(token.accent_hover))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor(tk.mix(token.accent, token.surface, 0.12)), 1.0))
        painter.drawRoundedRect(rect, radius, radius)
