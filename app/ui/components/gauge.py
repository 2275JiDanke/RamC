"""gauge.py - 仪表与统计块（自绘，paintEvent 读令牌）。"""

from __future__ import annotations

import math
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
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core import i18n
from .. import motion
from .. import tokens as tk
from .base import t
from .glass import TickerLabel


class MemoryGauge(QWidget):
    """内存占比仪表：环形指针（默认）或 DawnTideProgress 风格潮汐液面。

    动效全部走 `motion`：完整档位有缓慢柔光 / 液面起伏，低动效或关闭档位
    纯静态；窗口退到后台时插值动画与常驻定时器立刻停下，不占 CPU。
    """

    def __init__(
        self,
        caption: str = "占用",
        diameter: Optional[int] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        token = t()
        self._value = 0.0
        self._shown = 0.0
        self._color = token.spot if token.flat else token.accent
        # caption 以中文源文案保存，切换语言时通过 retranslate 重放
        self._caption_source = caption
        self._caption = i18n.tr(caption)
        self._style = "ring"
        self._phase = 0.0
        side = diameter or token.sp(132)
        self.setFixedSize(side, side)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._ambient = QTimer(self)
        self._ambient.setInterval(120)
        self._ambient.timeout.connect(self._tick)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def _on_anim(self, value) -> None:
        self._shown = float(value)
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.07) % 1.0
        self.update()

    def _sync_ambient(self) -> None:
        wants = self.isVisible() and motion.allowed(ambient=True)
        if wants and not self._ambient.isActive():
            self._ambient.start()
        elif not wants:
            self._ambient.stop()
            self._phase = 0.0

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._shown = self._value
        self._sync_ambient()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_ambient()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._ambient.stop()

    def apply_theme(self) -> None:
        self._sync_ambient()
        self.update()

    def retranslate(self) -> None:
        """语言切换后重译说明文字（数字不翻译）。"""
        self._caption = i18n.tr(self._caption_source)
        self.update()

    def set_caption(self, caption: str) -> None:
        self._caption_source = caption
        self._caption = i18n.tr(caption)
        self.update()

    def set_style(self, style: str) -> None:
        """ring = 环形指针；tide = DawnTideProgress 潮汐液面。"""
        normalized = "tide" if str(style) == "tide" else "ring"
        if normalized == self._style:
            return
        self._style = normalized
        self._sync_ambient()
        self.update()

    def gauge_style(self) -> str:
        return self._style

    def set_value(self, value: float, color: Optional[str] = None, animate: bool = True) -> None:
        value = max(0.0, min(100.0, float(value)))
        self._value = value
        if color:
            self._color = color
        dur = motion.duration(520) if animate else 0
        if dur > 0 and abs(value - self._shown) > 0.4:
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setStartValue(self._shown)
            self._anim.setEndValue(value)
            self._anim.start()
        else:
            self._anim.stop()
            self._shown = value
            self.update()
        self._sync_ambient()

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self._style == "tide":
            self._paint_tide(painter, token)
            return
        self._paint_ring(painter, token)

    def _paint_tide(self, painter: QPainter, token: tk.Tokens) -> None:
        """DawnTideProgress 风格：大圆容器 + 双层起伏液面 + 高水位反色数字。"""
        side = min(self.width(), self.height()) - token.sp(6)
        rect = QRectF(
            (self.width() - side) / 2,
            (self.height() - side) / 2,
            side,
            side,
        )
        clip = QPainterPath()
        clip.addEllipse(rect)

        # 容器底色（Aui clean 中性灰井底）
        base = QColor(tk.mix(token.surface, token.text, 0.075 if not token.is_dark else 0.16))
        painter.setPen(QPen(QColor(tk.mix(token.surface, token.text, 0.16)), 1.0))
        painter.setBrush(base)
        painter.drawEllipse(rect)

        fraction = max(0.0, min(1.0, self._shown / 100.0))
        liquid_color = QColor(token.spot if token.flat else token.text)
        back_color = QColor(
            tk.mix(token.spot, token.surface, 0.42)
            if token.flat
            else tk.mix(token.text, token.surface, 0.42)
        )
        front_path = QPainterPath()

        if fraction > 0.0:
            painter.save()
            painter.setClipPath(clip)
            bottom = rect.bottom() + 2
            # 水位沿直径从底部抬升：液面位于 100% 时的顶部与 0% 时的底部之间
            surface_y = bottom - fraction * (side + token.sp(8))
            amp = token.sp(4.0) if motion.allowed(ambient=True) else token.sp(3.0)
            phase = self._phase * 2.0 * math.pi
            steps = 36

            def wave_path(phase_offset: float, amp_scale: float, base_shift: float) -> QPainterPath:
                path = QPainterPath()
                path.moveTo(rect.left() - 2, bottom)
                for index in range(steps + 1):
                    x = rect.left() - 2 + (side + 4) * index / steps
                    angle = (x - rect.left()) / max(1.0, side) * math.pi * 2.0
                    y = (
                        surface_y
                        + base_shift
                        + math.sin(angle * 1.5 + phase + phase_offset) * amp * amp_scale
                        + math.sin(angle * 2.7 - phase * 1.3) * amp * 0.35 * amp_scale
                    )
                    path.lineTo(x, y)
                path.lineTo(rect.right() + 2, bottom)
                path.closeSubpath()
                return path

            back_path = wave_path(math.pi * 0.9, 1.0, amp * 0.55)
            painter.setPen(Qt.NoPen)
            painter.setBrush(back_color)
            painter.drawPath(back_path)

            front_path = wave_path(0.0, 0.8, 0.0)
            painter.setBrush(liquid_color)
            painter.drawPath(front_path)
            painter.restore()

        # 外圈细描边（顶部柔和高光）
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(tk.mix(token.text, token.surface, 0.82)), 1.0))
        painter.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        # 数字与说明：默认按深色文字画；被液体覆盖的部分用反色重画一遍，
        # 水位从字中间经过时也始终清晰可读。
        self._draw_tide_text(painter, rect, token, QColor(token.text), clip, None)
        if fraction > 0.0:
            painter.save()
            painter.setClipPath(clip)
            painter.setClipPath(front_path, Qt.ClipOperation.IntersectClip)
            self._draw_tide_text(painter, rect, token, QColor(token.on_accent), None, None)
            painter.restore()

    def _draw_tide_text(
        self,
        painter: QPainter,
        rect: QRectF,
        token: tk.Tokens,
        color: QColor,
        _clip: Optional[QPainterPath],
        _mask: Optional[QPainterPath],
    ) -> None:
        painter.setPen(color)
        painter.setFont(token.font(30, 700, mono=True))
        painter.drawText(
            rect.adjusted(0, -token.sp(9), 0, -token.sp(9)),
            Qt.AlignCenter,
            f"{int(round(self._shown))}%",
        )
        painter.setFont(token.font(10, 600))
        painter.drawText(
            rect.adjusted(0, token.sp(30), 0, token.sp(30)), Qt.AlignCenter, self._caption
        )

    def _paint_ring(self, painter: QPainter, token: tk.Tokens) -> None:
        """Aui clean 环形仪表：中性细轨 + 墨色进度弧 + 端点圆钮，去掉霓虹刻度。"""
        side = min(self.width(), self.height()) - token.sp(8)
        rect = QRectF(
            (self.width() - side) / 2,
            (self.height() - side) / 2,
            side,
            side,
        )
        thickness = max(7.0, float(token.sp(9)))
        arc_rect = rect.adjusted(
            thickness / 2 + 2, thickness / 2 + 2, -thickness / 2 - 2, -thickness / 2 - 2
        )
        center = arc_rect.center()
        radius = arc_rect.width() / 2

        # 1) 底环：简约风用极淡主色轨道，经典微光保留中性轨道
        track_color = QColor(
            token.spot_soft
            if token.flat
            else tk.mix(token.surface, token.text, 0.085 if not token.is_dark else 0.12)
        )
        painter.setPen(QPen(track_color, thickness, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(arc_rect, 90 * 16, -360 * 16)

        span = int(self._shown / 100.0 * 360 * 16)
        if span > 0:
            color = QColor(self._color)
            # 2) 极克制的呼吸柔光：只在完整动效且前台时轻微变化，后台/低动效为静态
            if motion.allowed(ambient=True):
                glow = QColor(color)
                glow.setAlpha(int(16 + 8 * math.sin(self._phase * 2 * math.pi)))
                painter.setPen(QPen(glow, thickness + 7, Qt.SolidLine, Qt.RoundCap))
                painter.drawArc(arc_rect, 90 * 16, -span)

            # 3) 主弧
            painter.setPen(QPen(color, thickness, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, 90 * 16, -span)

            # 4) 端点圆钮：小黑点里嵌一个浅色芯，像实体仪表上的指针帽
            theta = math.radians(-90.0 + 360.0 * self._shown / 100.0)
            knob_center = QPointF(
                center.x() + math.cos(theta) * radius, center.y() + math.sin(theta) * radius
            )
            knob_r = thickness * 0.62
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(knob_center, knob_r, knob_r)
            core = QColor(tk.mix(self._color, token.surface, 0.58))
            painter.setBrush(core)
            painter.drawEllipse(knob_center, knob_r * 0.36, knob_r * 0.36)

        # 5) 内圈：简约风用极淡主色井底托住中心数字，经典保留中性灰井底
        inner_r = radius - thickness - token.sp(8)
        if inner_r > 12:
            inner_rect = QRectF(
                center.x() - inner_r, center.y() - inner_r, inner_r * 2, inner_r * 2
            )
            if token.flat:
                painter.setPen(QPen(QColor(tk.mix(token.surface, token.spot, 0.28)), 1.0))
                painter.setBrush(QColor(tk.mix(token.surface, token.spot, 0.075)))
            else:
                painter.setPen(QPen(QColor(tk.mix(token.surface, token.border, 0.65)), 1.0))
                painter.setBrush(QColor(tk.mix(token.surface, token.surface_alt, 0.55)))
            painter.drawEllipse(inner_rect)

        # 6) 中心数字 + 说明
        painter.setPen(QColor(token.spot_text if token.flat else token.text))
        painter.setFont(token.font(30, 700, mono=True))
        painter.drawText(
            rect.adjusted(0, -token.sp(9), 0, -token.sp(9)),
            Qt.AlignCenter,
            f"{int(round(self._shown))}%",
        )

        painter.setPen(QColor(token.text_dim))
        painter.setFont(token.font(10, 600))
        painter.drawText(
            rect.adjusted(0, token.sp(30), 0, token.sp(30)), Qt.AlignCenter, self._caption
        )


class StatBlock(QWidget):
    def __init__(
        self,
        label: str,
        value: str = "—",
        unit: str = "",
        parent: Optional[QWidget] = None,
        tile: bool = False,
    ) -> None:
        super().__init__(parent)
        token = t()
        self._tile = tile
        if tile:
            self.setObjectName("GlassWell")
            self.setAttribute(Qt.WA_StyledBackground, True)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(
            token.sp(12) if tile else 0,
            token.sp(10) if tile else 0,
            token.sp(12) if tile else 0,
            token.sp(10) if tile else 0,
        )
        self._column.setSpacing(token.sp(2))

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(4))
        self.value = TickerLabel(value)
        self.value.setObjectName("ValueMono")
        row.addWidget(self.value)
        self.unit = QLabel(unit)
        self.unit.setTextFormat(Qt.PlainText)
        self.unit.setObjectName("Hint")
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self._column.addLayout(row)

        self.label = QLabel(label)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setObjectName("StatLabel")
        self.label.setWordWrap(True)
        self._column.addWidget(self.label)
        self._level = "text"
        self._style_color: Optional[str] = None
        self.refresh_theme()

    def apply_theme(self) -> None:
        token = t()
        if self._tile:
            self._column.setContentsMargins(token.sp(12), token.sp(10), token.sp(12), token.sp(10))
        self._column.setSpacing(token.sp(2))
        self.refresh_theme()

    def set_value(
        self, value: str, unit: Optional[str] = None, level: str = "text", animate: bool = True
    ) -> None:
        self.value.setText(value, animate=animate)
        if unit is not None and self.unit.text() != unit:
            self.unit.setText(unit)
        self._level = level
        self.refresh_theme()

    def refresh_theme(self) -> None:
        """内联样式不会随 QSS 变化，主题切换后需重新着色。"""
        token = t()
        color = {
            "text": token.text,
            "accent": token.accent,
            "warn": token.warning,
            "danger": token.danger,
            "dim": token.text_dim,
        }.get(self._level, token.text)
        if self._style_color == color:
            return
        self._style_color = color
        self.value.setStyleSheet(f"color: {color};")

    def set_label(self, text: str) -> None:
        self.label.setText(text)
