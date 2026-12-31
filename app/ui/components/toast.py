"""toast.py - 窗口内通知堆叠（AuiNotificationStack 风格）。

多张通知卡自上而下叠放：只有最前一张可读，后面的在下方露出几像素边；
关闭最前一张后，下一张自动顶上。动效全部走 motion 三档并受后台暂停门控。
"""

from __future__ import annotations

from typing import List, Tuple

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ...core import i18n
from ...resources import vector
from .. import motion
from .. import tokens as tk
from .base import t

_LEVEL_META = {
    "ok": ("check", "提示"),
    "warn": ("alert", "注意"),
    "danger": ("alert", "错误"),
    "info": ("info", "信息"),
}


class Toast(QFrame):
    """窗口内轻提示：不打断操作，默认 2.6 秒后自动收起；最多同时叠 3 条。"""

    MAX_STACK = 3

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._items: List[Tuple[str, str, int]] = []
        self._base_h = 0
        self._content_w = 0

        token = t()
        row = QHBoxLayout(self)
        row.setContentsMargins(token.sp(16), token.sp(12), token.sp(18), token.sp(12))
        row.setSpacing(token.sp(10))
        row.setAlignment(Qt.AlignTop)
        self._row = row

        self._icon = QLabel()
        self._icon.setFixedSize(token.sp(16), token.sp(16))
        row.addWidget(self._icon, 0, Qt.AlignTop)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(token.sp(2))
        self._eyebrow = QLabel()
        self._eyebrow.setTextFormat(Qt.PlainText)
        self._eyebrow.setObjectName("ToastEyebrow")
        self._eyebrow.setStyleSheet("font-size: 11px;")
        column.addWidget(self._eyebrow)
        self._text = QLabel()
        self._text.setTextFormat(Qt.PlainText)
        self._text.setObjectName("FieldLabel")
        self._text.setWordWrap(True)
        # 悬浮提醒字号固定，不随设置里的字体缩放变化，避免放大后吞字
        self._text.setStyleSheet("font-size: 13px;")
        column.addWidget(self._text)
        row.addLayout(column, 1)

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(160)
        self._fade.valueChanged.connect(self._effect.setOpacity)

        self._stack_anim = QVariantAnimation(self)
        self._stack_anim.setDuration(220)
        self._stack_anim.valueChanged.connect(self._on_stack_anim)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        # 淡出结束的隐藏定时器必须是可取消的成员：旧实现用 singleShot，
        # 200ms 内再次 show_message 会被旧定时器立刻隐藏
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._finish_dismiss)
        motion.hub.activityChanged.connect(self._on_motion_changed)
        self.hide()

    # ------------------------------------------------------------------ 动效门控
    def _on_motion_changed(self, active: bool) -> None:
        if not active:
            self._fade.stop()
            self._stack_anim.stop()
            self._hide_timer.stop()
            self._timer.stop()
            self._items.clear()
            self._effect.setOpacity(0.0)
            self.hide()

    # ------------------------------------------------------------------ 对外接口
    def show_message(self, text: str, level: str = "ok", duration: int = 2600) -> None:
        level = level if level in _LEVEL_META else "info"
        was_visible = self.isVisible() and bool(self._items)
        old_h = self.height()
        if was_visible:
            self._items.insert(0, (text, level, duration))
            del self._items[self.MAX_STACK :]
        else:
            self._items = [(text, level, duration)]
            self._effect.setOpacity(0.0)

        # 新通知盖在旧通知上面：取消上一次尚未完成的收起
        self._fade.stop()
        self._hide_timer.stop()
        self._set_front(text, level)
        from_layers = max(0, (old_h - self._base_h) // max(1, t().sp(5))) if was_visible else 0
        self._relayout(animated=was_visible, old_h=old_h, old_depth=from_layers)
        self.show()
        self.raise_()
        if was_visible:
            self._effect.setOpacity(1.0)
        else:
            dur = motion.duration(180)
            if dur <= 0:
                self._effect.setOpacity(1.0)
            else:
                self._fade.stop()
                self._fade.setDuration(dur)
                self._fade.setStartValue(self._effect.opacity())
                self._fade.setEndValue(1.0)
                self._fade.start()
        self._timer.start(duration)

    # ------------------------------------------------------------------ 内部刷新
    def _set_front(self, text: str, level: str) -> None:
        token = t()
        icon_name, eyebrow = _LEVEL_META[level]
        color = {
            "ok": token.text,
            "warn": token.warning,
            "danger": token.danger,
            "info": token.text_dim,
        }[level]
        self._icon.setPixmap(vector.icon_pixmap(icon_name, color, token.sp(16)))
        self._eyebrow.setText(i18n.tr(eyebrow))
        self._text.setText(text)
        self._eyebrow.ensurePolished()
        self._text.ensurePolished()

        # 宽度按内容估算，限制在 240–420 之间；超长自动换行
        metrics = self._text.fontMetrics()
        text_w = max(metrics.horizontalAdvance(line) for line in text.splitlines()) if text else 0
        desired = (
            token.sp(16) + token.sp(16) + token.sp(10) + min(text_w, token.sp(350)) + token.sp(18)
        )
        self._content_w = max(token.sp(220), min(token.sp(420), desired))
        self.setFixedWidth(self._content_w)
        self._row.activate()
        inner_w = max(
            80,
            self._content_w - token.sp(16) - token.sp(18) - token.sp(16) - token.sp(10),
        )
        self._text.setFixedWidth(inner_w)
        wrapped_h = self._text.heightForWidth(inner_w)
        if wrapped_h < 0:
            wrapped_h = self._text.sizeHint().height()
        eyebrow_h = self._eyebrow.sizeHint().height()
        col_spacing = token.sp(2)
        content_h = eyebrow_h + col_spacing + max(wrapped_h, metrics.height())
        self._base_h = max(
            token.sp(52),
            int(content_h + token.sp(12) + token.sp(12)),
        )

    def _depth(self) -> int:
        return max(0, min(2, len(self._items) - 1))

    def _target_h(self) -> int:
        return self._base_h + self._depth() * t().sp(5)

    def _relayout(self, animated: bool = False, old_h: int = 0, old_depth: int = 0) -> None:
        target = self._target_h()
        self._stack_anim.stop()
        if animated and old_h and abs(old_h - target) > 1 and motion.duration(220) > 0:
            self.setFixedHeight(old_h)
            self._stack_anim.setDuration(motion.duration(220))
            self._stack_anim.setStartValue(float(old_h))
            self._stack_anim.setEndValue(float(target))
            self._stack_anim.start()
        else:
            self.setFixedHeight(target)
        self._reposition()
        self.update()

    def _on_stack_anim(self, value) -> None:
        self.setFixedHeight(max(self._base_h, int(float(value))))
        self._reposition()
        self.update()

    def _finish_dismiss(self) -> None:
        if not self._items:
            self.hide()
            return
        self._items.pop(0)
        if not self._items:
            self._effect.setOpacity(0.0)
            self.hide()
            return
        text, level, duration = self._items[0]
        old_h = self.height()
        self._set_front(text, level)
        self._effect.setOpacity(1.0)
        self._relayout(animated=True, old_h=old_h)
        self._timer.start(duration)

    def _fade_out(self) -> None:
        self._fade.stop()
        self._hide_timer.stop()
        self._timer.stop()
        dur = motion.duration(160)
        if dur <= 0:
            self._finish_dismiss()
            return
        self._fade.setDuration(dur)
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.start()
        self._hide_timer.start(dur + 40)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        token = t()
        self.move(
            int((parent.width() - self.width()) / 2),
            int(parent.height() - self.height() - token.sp(20)),
        )

    def apply_theme(self) -> None:
        token = t()
        self._row.setContentsMargins(token.sp(16), token.sp(12), token.sp(18), token.sp(12))
        self._row.setSpacing(token.sp(10))
        self._icon.setFixedSize(token.sp(16), token.sp(16))
        if self._items:
            text, level, _ = self._items[0]
            self._set_front(text, level)
        self._relayout(animated=False)

    # ------------------------------------------------------------------ 自绘堆叠卡
    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        base_h = float(self._base_h or self.height())
        radius = float(min(token.radius("md"), max(10.0, base_h / 2)))
        peek = float(token.sp(5))

        # 1) 后面的卡片：越靠后越窄、越淡，只在下方露一截
        depth = self._depth()
        for layer in range(depth, 0, -1):
            inset = layer * token.sp(7)
            rect = QRectF(0.5 + inset, 0.5, w - 1 - inset * 2, base_h - 1 + layer * peek)
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            fill = QColor(tk.mix(token.surface, token.surface_alt, 0.28 + 0.22 * (depth - layer)))
            painter.fillPath(path, fill)
            painter.setPen(QPen(QColor(tk.mix(token.border, token.text, 0.04)), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        # 2) 最前面的卡片：经典微光带投影和浅渐变，简约风为纯色表面 + 细边
        front = QRectF(0.5, 0.5, w - 1, base_h - 1)
        front_path = QPainterPath()
        front_path.addRoundedRect(front, radius, radius)
        if token.flat:
            painter.fillPath(front_path, QColor(token.surface))
            painter.setPen(QPen(QColor(tk.mix(token.border, token.text, 0.10)), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(front_path)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 18 if not token.is_dark else 46))
            painter.drawRoundedRect(front.adjusted(1.5, 2.0, -1.5, 2.0), radius, radius)

            grad = QLinearGradient(front.topLeft(), front.bottomLeft())
            grad.setColorAt(0.0, QColor(token.surface))
            grad.setColorAt(1.0, QColor(tk.mix(token.surface, token.surface_alt, 0.28)))
            painter.fillPath(front_path, grad)
            painter.setPen(QPen(QColor(tk.mix(token.border, token.text, 0.10)), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(front_path)
