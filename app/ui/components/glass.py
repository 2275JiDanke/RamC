"""glass.py - 控制台使用的玻璃质感组件。

视觉语言采用低饱和渐变 + 细亮边的玻璃卡片：
  - 深色底上叠一层低饱和主色渐变 + 细亮边，卡片不再是一整块纯色；
  - 强调色只给关键数字、状态点与主按钮，避免整屏发亮；
  - 所有常驻/循环动画都经过 `motion.hub` 门控：窗口退到后台（隐藏 / 最小化 /
    切到别的应用）或用户选「低动效 / 关闭动效」时立刻停下，只保留静态绘制。

这里的组件都只服务于控制台，其它页面继续用原有 `Card` / `StatBlock`，等后续
逐页重做时再按同样语言迁移。
"""

from __future__ import annotations

import re
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core import i18n
from ...resources import vector
from .. import motion
from .. import tokens as tk
from .base import Card, layout_of, t


class TickerLabel(QLabel):
    """数字滚动标签：`.text()` 永远返回最终文本，动画只影响绘制中的中间值。

    这样测试与无障碍读取拿到的是准确结果，界面上看到的是从旧值滑到新值的数字。
    """

    _NUM = re.compile(r"-?\d+(?:\.\d+)?")

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._target = str(text)
        self._shown = self._target
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_value)
        self._anim.finished.connect(self._on_finished)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def text(self) -> str:  # noqa: D102 - 覆盖 QLabel，对外始终是目标值
        return self._target

    def setText(self, text: str, animate: bool = True) -> None:  # noqa: N802
        target = str(text)
        if target == self._target:
            return
        start = self._parse(self._shown)
        end = self._parse(target)
        self._target = target
        dur = motion.duration(420) if animate else 0
        if start is None or end is None or dur <= 0:
            self._stop()
            self._shown = target
            super().setText(target)
            return
        self._fmt = (self._prefix(target), self._suffix(target), self._decimals(target))
        self._anim.stop()
        self._anim.setDuration(dur)
        self._anim.setStartValue(start)
        self._anim.setEndValue(end)
        self._anim.start()

    def _stop(self) -> None:
        if self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()

    def _on_finished(self) -> None:
        self._shown = self._target
        super().setText(self._target)

    def _on_value(self, value) -> None:
        prefix, suffix, decimals = self._fmt
        try:
            number = float(value)
        except (TypeError, ValueError):
            return
        shown = f"{number:.{decimals}f}"
        self._shown = prefix + shown + suffix
        super().setText(self._shown)

    def _on_motion_changed(self, _active: bool) -> None:
        if self._anim.state() == QVariantAnimation.State.Running and not motion.allowed():
            self._anim.stop()
            self._on_finished()

    @classmethod
    def _parse(cls, text: str) -> Optional[float]:
        if not cls._NUM.search(text):
            return None
        numbers = cls._NUM.findall(text)
        if len(numbers) != 1:
            return None
        try:
            return float(numbers[0])
        except ValueError:
            return None

    @classmethod
    def _prefix(cls, text: str) -> str:
        match = cls._NUM.search(text)
        return text[: match.start()] if match else ""

    @classmethod
    def _suffix(cls, text: str) -> str:
        match = cls._NUM.search(text)
        return text[match.end() :] if match else ""

    @classmethod
    def _decimals(cls, text: str) -> int:
        match = cls._NUM.search(text)
        if not match:
            return 0
        token = match.group(0)
        return len(token.split(".", 1)[1]) if "." in token else 0


class GlassCard(Card):
    """玻璃质感卡片：渐变底、细亮边、悬停时边框提亮；不挂 QGraphicsEffect。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        padding: Optional[int] = None,
        spacing: int = 14,
        tone: str = "plain",
        hover: bool = True,
    ) -> None:
        self._tone = tone
        self._hover_enabled = hover
        self._hover = 0.0
        super().__init__(parent, padding=padding, spacing=spacing)
        self.setObjectName("GlassCard")
        self.setAttribute(Qt.WA_Hover, True)
        self._pulse = 0.0
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._hover:
            self._hover = 0.0
            self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        # 悬停反馈立即落位：整张卡片逐帧重绘在滚动/快速移动鼠标时反而显得拖沓。
        if self._hover_enabled and self.isEnabled() and not self._hover:
            self._hover = 1.0
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_enabled and self._hover:
            self._hover = 0.0
            self.update()
        super().leaveEvent(event)

    def clear_hover(self) -> None:
        """窗口失焦/弹窗抢占/隐藏时强制落掉悬停描边（hover_guard 调用）。"""
        if self._hover:
            self._hover = 0.0
            self.update()

    def apply_theme(self) -> None:
        super().apply_theme()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        """简约风纯色表面 + 发丝边；经典微光保留浅渐变与柔光。"""
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(token.radius("md"))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        if token.flat:
            # 简约风：主视觉卡片带极淡主色底与主色描边，普通卡片保持干净纯白/深色面。
            if self._tone == "hero":
                fill = tk.mix(token.surface, token.spot, 0.03 if not token.is_dark else 0.07)
                base_border = tk.mix(token.border, token.spot, 0.30)
            else:
                fill = token.surface
                base_border = token.border
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(fill))
            painter.drawPath(path)
            border = QColor(tk.mix(base_border, token.spot, 0.42 * self._hover))
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
            return

        # 浅色：纯白 → 极浅暖灰的微妙纵向渐变；深色：炭黑 → 稍亮的炭灰
        top = QColor(token.surface)
        bottom = QColor(tk.mix(token.surface, token.surface_alt, 0.55))
        if self._tone == "hero":
            # 顶部大面积留白加上极淡的墨色氛围，不引入彩色
            top = QColor(tk.mix(token.surface, token.text, 0.018 if not token.is_dark else 0.04))
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, bottom)
        painter.fillPath(path, grad)

        # 底部轻微投影（两层极淡描边模拟，不挂 QGraphicsEffect）
        shadow = QColor(0, 0, 0, 14 if not token.is_dark else 26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(shadow)
        painter.drawRoundedRect(rect.adjusted(1.5, 2.0, -1.5, -0.0), radius, radius)
        painter.fillPath(path, grad)

        painter.save()
        painter.setClipPath(path)
        if self._tone == "hero":
            # 右上角一点白色高光，模拟自然光落在纸面
            glow = QRadialGradient(
                QPointF(rect.right() - rect.width() * 0.18, rect.top() + rect.height() * 0.02),
                max(rect.width() * 0.32, 160.0),
            )
            highlight = QColor(255, 255, 255, 110 if not token.is_dark else 14)
            glow.setColorAt(0.0, highlight)
            glow.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, glow)
        painter.restore()

        # 发丝边框：默认 1px 极淡灰，悬停时向正文墨色靠拢一点
        border = QColor(tk.mix(token.border, token.text, 0.18 * self._hover))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # 顶部内高光（深色下更明显，浅色下极淡）
        if token.is_dark:
            painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            top_path = QPainterPath()
            top_path.moveTo(rect.left() + radius, rect.top() + 1.2)
            top_path.lineTo(rect.right() - radius, rect.top() + 1.2)
            painter.drawPath(top_path)


class LivePill(QWidget):
    """带呼吸状态点的胶囊：实时监控 / 已暂停 / 内存告警。"""

    TONES = {
        "live": ("spot", 0.16),
        "paused": ("text_faint", 0.0),
        "warn": ("warning", 0.14),
        "danger": ("danger", 0.14),
    }

    def __init__(
        self, text: str = "", tone: str = "live", parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._source_text = text
        self._text = i18n.translate_text(text) if text else ""
        self._tone = tone
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(110)
        self._timer.timeout.connect(self._tick)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        motion.hub.activityChanged.connect(self._on_motion_changed)
        self._relayout()

    def set_state(self, text: str, tone: str = "live") -> None:
        self._source_text = text
        translated = i18n.translate_text(text) if text else ""
        changed = translated != self._text or tone != self._tone
        self._text = translated
        self._tone = tone if tone in self.TONES else "live"
        if changed:
            self._relayout()
            self.update()

    def retranslate(self) -> None:
        translated = i18n.translate_text(self._source_text) if self._source_text else ""
        if translated != self._text:
            self._text = translated
            self._relayout()
            self.update()

    def _relayout(self) -> None:
        token = t()
        font = token.font(11, 600)
        fm = QFontMetrics(font)
        width = fm.horizontalAdvance(self._text) + token.sp(40)
        self.setFixedSize(
            max(token.sp(88), width),
            max(token.sp(28), fm.height() + token.sp(10)),
        )

    def apply_theme(self) -> None:
        self._relayout()
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.12) % 1.0
        self.update()

    def _should_animate(self) -> bool:
        return self._tone == "live" and self.isVisible() and motion.allowed(ambient=True)

    def sync(self) -> None:
        if self._should_animate():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.sync()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _on_motion_changed(self, _active: bool) -> None:
        self.sync()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.height() / 2
        color_key, soft_ratio = self.TONES[self._tone]
        color_hex = {
            "spot": token.spot,
            "accent": token.accent,
            "text_faint": token.text_faint,
            "warning": token.warning,
            "danger": token.danger,
        }[color_key]
        if soft_ratio > 0:
            bg = QColor(tk.mix(token.surface, color_hex, soft_ratio))
            border_color = QColor(tk.mix(token.border, color_hex, 0.22))
        else:
            bg = QColor(token.surface_alt)
            border_color = QColor(token.border)
        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, radius, radius)

        dot_color = QColor(color_hex)
        cx = token.sp(15)
        cy = rect.center().y()
        base_r = max(2.6, token.sp(3.2))
        if self._tone == "live" and motion.allowed(ambient=True):
            # 外圈扩散：相位 0→1 时半径放大、透明度衰减（比旧版更克制）
            halo = QColor(dot_color)
            halo.setAlpha(int(58 * (1.0 - self._phase)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(
                QPointF(cx, cy), base_r + 4.0 * self._phase, base_r + 4.0 * self._phase
            )
        painter.setPen(Qt.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(QPointF(cx, cy), base_r, base_r)

        text_color = {
            "live": token.spot_text,
            "paused": token.text_dim,
            "warn": token.warning,
            "danger": token.danger,
        }[self._tone]
        painter.setPen(QColor(text_color))
        painter.setFont(token.font(11, 600))
        text_rect = rect.adjusted(token.sp(25), 0, -token.sp(10), 0)
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, self._text)


class IconTile(QWidget):
    """控制台标题左上的方形图标底座：主色渐变 + 内高光。"""

    def __init__(self, icon_name: str = "bolt", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._icon = icon_name
        self._pixmap: Optional[QPixmap] = None
        token = t()
        self.setFixedSize(token.sp(46), token.sp(46))
        self._build_pixmap()

    def _build_pixmap(self) -> None:
        token = t()
        self._pixmap = vector.icon_pixmap(
            self._icon, token.on_accent, max(18, token.sp(22)), stroke=2.0
        )

    def apply_theme(self) -> None:
        token = t()
        self.setFixedSize(token.sp(46), token.sp(46))
        self._build_pixmap()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0, 0, -1, -1)
        radius = token.radius("sm") + 4
        if token.flat:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(token.accent))
            painter.drawRoundedRect(rect, radius, radius)
            if self._pixmap is not None:
                size = token.sp(22)
                painter.drawPixmap(
                    int((self.width() - size) / 2), int((self.height() - size) / 2), self._pixmap
                )
            return
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor(token.accent_hover))
        grad.setColorAt(1.0, QColor(token.accent))
        painter.setPen(QPen(QColor(tk.mix(token.accent, token.surface, 0.20)), 1.0))
        painter.setBrush(grad)
        painter.drawRoundedRect(rect, radius, radius)
        # 顶部一条极淡高光，像按下去的墨色印章
        painter.setPen(QPen(QColor(255, 255, 255, 46 if token.is_dark else 28), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(
            QPointF(rect.left() + radius, rect.top() + 1.5),
            QPointF(rect.right() - radius, rect.top() + 1.5),
        )
        if self._pixmap is not None:
            size = token.sp(22)
            x = (self.width() - size) / 2
            y = (self.height() - size) / 2
            painter.drawPixmap(int(x), int(y), self._pixmap)


class ConsoleHeader(QWidget):
    """页面顶部横幅：图标 + 标题/副标题 + 状态胶囊 + 右侧动作胶囊。

    控制台用闪电图标与实时状态；记录 / 启动项等子页面复用同一布局语言，
    通过 `icon_name` 与 `status_text` 切换图标和状态文案。
    """

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: Optional[QWidget] = None,
        icon_name: str = "bolt",
        status_text: Optional[str] = "实时监控中",
        status_tone: str = "live",
    ) -> None:
        super().__init__(parent)
        token = t()
        # Phase U：标题区改为上下两段，避免 160% 字号或长文案时右侧动作簇
        # 把标题/副标题挤成一条竖缝。动作簇没有按钮时整体隐藏，不再留白条。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(token.sp(10))
        self._outer_layout = outer

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(14))

        self.icon_tile = IconTile(icon_name)
        row.addWidget(self.icon_tile, 0, Qt.AlignTop)

        column = QVBoxLayout()
        column.setSpacing(token.sp(4))
        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(10))
        self.title = QLabel(title)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setObjectName("ConsoleTitle")
        self.title.setWordWrap(True)
        title_row.addWidget(self.title, 0, Qt.AlignVCenter)
        self.status_pill = LivePill(status_text or "", status_tone)
        if not status_text:
            self.status_pill.setVisible(False)
        title_row.addWidget(self.status_pill, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        column.addLayout(title_row)

        self.subtitle = QLabel(subtitle)
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setObjectName("ConsoleSub")
        self.subtitle.setWordWrap(True)
        self.subtitle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        column.addWidget(self.subtitle)
        row.addLayout(column, 1)
        outer.addLayout(row)

        self._action_row = QHBoxLayout()
        self._action_row.setContentsMargins(0, 0, 0, 0)
        self._action_row.setSpacing(0)
        self._action_row.addStretch(1)
        self.action_cluster = QFrame()
        self.action_cluster.setObjectName("GlassToolbar")
        cluster = QHBoxLayout(self.action_cluster)
        self._cluster_layout = cluster
        cluster.setContentsMargins(token.sp(8), token.sp(4), token.sp(8), token.sp(4))
        cluster.setSpacing(token.sp(6))
        self.action_cluster.setMinimumHeight(token.sp(42))
        self.action_cluster.setVisible(False)
        self._action_row.addWidget(self.action_cluster, 0, Qt.AlignRight | Qt.AlignVCenter)
        outer.addLayout(self._action_row)
        self._actions_started = False

    def add_action(self, widget: QWidget) -> QWidget:
        self._cluster_layout.addWidget(widget)
        self.action_cluster.setVisible(True)
        return widget

    def set_subtitle(self, text: str) -> None:
        self.subtitle.setText(text)

    def apply_theme(self) -> None:
        token = t()
        layout_of(self).setSpacing(token.sp(10))
        self._outer_layout.setSpacing(token.sp(10))
        self._cluster_layout.setContentsMargins(token.sp(8), token.sp(4), token.sp(8), token.sp(4))
        self._cluster_layout.setSpacing(token.sp(6))
        self.action_cluster.setMinimumHeight(token.sp(42))
        self.icon_tile.apply_theme()


class ConsoleBackdrop(QWidget):
    """控制台滚动区的内容底板：极淡主色光晕 + 点阵网格，静态绘制。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageBody")
        self._cache_pixmap: Optional[QPixmap] = None
        self._cache_key: tuple = ()

    def apply_theme(self) -> None:
        self._cache_key = ()
        self._cache_pixmap = None
        self.update()

    def _paint_backdrop(self, painter: QPainter, token: tk.Tokens) -> None:
        """极淡中性光 + 稀疏点阵：像高级白纸面上的自然光，无彩色、无紫色。"""
        w, h = float(self.width()), float(self.height())
        if w <= 1 or h <= 1:
            return

        if token.is_dark:
            glow_alpha = 18
            glow_color = QColor(255, 255, 255)
            dot_alpha = 24
        else:
            glow_alpha = 170
            glow_color = QColor(255, 255, 255)
            dot_alpha = 14

        # 顶部偏右一片很淡的自然光（浅色为白，深色为极淡白雾）
        glow = QRadialGradient(QPointF(w * 0.78, 0.0), max(w * 0.55, 360.0))
        glow.setColorAt(
            0.0, QColor(glow_color.red(), glow_color.green(), glow_color.blue(), glow_alpha)
        )
        glow.setColorAt(1.0, QColor(glow_color.red(), glow_color.green(), glow_color.blue(), 0))
        painter.fillRect(self.rect(), glow)

        # 顶部稀疏点阵，越往下越淡
        dot = QColor(token.text)
        painter.setPen(Qt.NoPen)
        step = max(24, token.sp(28))
        rows = min(7, max(3, token.sp(220) // step))
        for row in range(rows):
            alpha_row = int(dot_alpha * (1.0 - row / max(1, rows)))
            dot.setAlpha(max(0, alpha_row))
            painter.setBrush(dot)
            y = token.sp(16) + row * step
            for x in range(step, int(w) - step, step):
                painter.drawEllipse(QPointF(x, y), 1.0, 1.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        """简约风直接铺纯色，不缓存整页位图（省下数 MB 到十余 MB 显存/内存）。"""
        token = t()
        if token.flat:
            if self._cache_pixmap is not None:
                self._cache_pixmap = None
                self._cache_key = ()
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(token.bg))
            return
        w, h = self.width(), self.height()
        if w <= 1 or h <= 1:
            return
        key = (
            w,
            h,
            round(self.devicePixelRatioF(), 2),
            token.mode,
            token.is_dark,
            token.surface,
            token.text,
            token.sp(28),
        )
        if self._cache_pixmap is None or key != self._cache_key:
            dpr = max(1.0, self.devicePixelRatioF())
            pixmap = QPixmap(max(1, int(round(w * dpr))), max(1, int(round(h * dpr))))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.transparent)
            cache_painter = QPainter(pixmap)
            cache_painter.setRenderHint(QPainter.Antialiasing, True)
            self._paint_backdrop(cache_painter, token)
            cache_painter.end()
            self._cache_pixmap = pixmap
            self._cache_key = key
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._cache_pixmap)
