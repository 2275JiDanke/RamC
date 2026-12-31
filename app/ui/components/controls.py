"""controls.py - 输入类控件：开关、分段控件、下拉框、搜索框、色板。"""

from __future__ import annotations

import math
from typing import Optional, Sequence, cast

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFontComboBox,
    QLineEdit,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QWidget,
)

from ...core import i18n
from ...resources import vector
from .. import motion
from .. import tokens as tk
from .base import t


class Switch(QWidget):
    """自绘开关：带 160ms 位移动画，比 QSS 拼出来的假开关更接近系统原生观感。"""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        self._checked = bool(checked)
        self._pos = 1.0 if checked else 0.0
        self._from = self._pos
        self._to = self._pos
        self._w = token.sp(44)
        self._h = token.sp(24)
        self.setFixedSize(self._w, self._h)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("")

        # Aui 节奏：轨道 200ms，滑块位移 + 轻微拉伸延长触感
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._pos = 1.0 if self._checked else 0.0
            self.update()

    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = True) -> None:
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        target = 1.0 if checked else 0.0
        self._from = self._pos
        self._to = target
        dur = motion.duration(200) if animate else 0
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

    def toggle(self) -> None:
        self.setChecked(not self._checked)
        self.toggled.emit(self._checked)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isEnabled():
            self.toggle()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.toggle()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        """DawnFlipKnob 风格翻面开关：滑块像硬币一样边移动边翻面。

        关：空心圆环（内部透出轨道底色）；开：实心圆面。翻转过程用
        |cos(π·p)| 压缩横向宽度，在中点侧面换面，视觉上就是一次翻面。
        """
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        p = max(0.0, min(1.0, self._pos))
        rect = QRectF(0, 0, self.width(), self.height())
        radius = rect.height() / 2
        # 轨道：关闭浅灰中性，开启墨色/主色；深色自动反相
        off_track = tk.mix(token.surface_alt, token.text, 0.06 if not token.is_dark else 0.10)
        track = QColor(tk.mix(off_track, token.accent, p))
        border = QColor(tk.mix(track.name(), token.text, 0.16 if not token.is_dark else 0.22))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(track)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)

        knob_d = rect.height() - token.sp(7)
        travel = rect.width() - knob_d - token.sp(7)
        center_x = token.sp(3.5) + knob_d / 2 + travel * p
        knob_y = (self.height() - knob_d) / 2

        # 翻面：静止时完全展开，移动中点压成一条竖边
        flip = abs(math.cos(math.pi * p))
        knob_w = max(knob_d * 0.12, knob_d * flip)
        knob_x = center_x - knob_w / 2
        knob_rect = QRectF(knob_x, knob_y, knob_w, knob_d)

        solid = p >= 0.5
        if solid:
            face = QColor(token.on_accent)
            painter.setPen(QPen(QColor(tk.mix(face.name(), token.text, 0.18)), 1.0))
            painter.setBrush(face)
        else:
            ring = QColor(tk.mix(token.text_dim, token.text, 0.35))
            painter.setPen(QPen(ring, max(1.8, float(token.sp(2)))))
            painter.setBrush(track)
        painter.drawEllipse(knob_rect)

        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.6))
            painter.drawRoundedRect(rect.adjusted(0.8, 0.8, -0.8, -0.8), radius, radius)


class DawnBadge(QWidget):
    """DawnBadge 风格通知角标：计数弹入长大，清零时啪地收回消失。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        self._count = 0
        self._scale = 0.0
        self._target_scale = 0.0
        self._hiding = False
        self._h = token.sp(18)
        self._anim_mode = "show"
        self._anim_start = 0.0
        self._anim_t = 0.0
        self.setFixedHeight(self._h)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Linear)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_finished)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def _on_anim(self, value) -> None:
        t = max(0.0, min(1.0, float(value)))
        self._anim_t = t
        if self._anim_mode == "hide":
            self._scale = self._anim_start * (1.0 - t)
        else:
            # OutCubic 逼近 + 轻微过冲：先长大到 1.24 再回弹到 1
            eased = 1.0 - (1.0 - t) ** 3
            overshoot = 0.24 * math.sin(math.pi * t) * (1.0 - t * 0.35)
            self._scale = self._anim_start + (1.0 - self._anim_start) * eased + overshoot
        self.update()

    def _on_anim_finished(self) -> None:
        if self._hiding:
            self.hide()
            self._scale = 0.0
            self._hiding = False

    def _on_motion_changed(self, active: bool) -> None:
        if active:
            return
        if self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
        self._scale = self._target_scale
        if self._target_scale <= 0.01:
            self.hide()
        self.update()

    def count(self) -> int:
        return self._count

    def text(self) -> str:
        return "99+" if self._count > 99 else str(self._count)

    def set_count(self, count: int, animate: bool = True) -> None:
        count = max(0, int(count))
        if count == self._count and (self.isVisible() or count == 0):
            if count > 0:
                self.update()
            return
        self._count = count
        if count <= 0:
            self._target_scale = 0.0
            self._hiding = True
            dur = motion.duration(140) if animate else 0
            if dur > 0 and self.isVisible():
                self._anim.stop()
                self._anim_mode = "hide"
                self._anim_start = self._scale if self._scale > 0 else 1.0
                self._anim.setDuration(dur)
                self._anim.setStartValue(0.0)
                self._anim.setEndValue(1.0)
                self._anim.start()
            else:
                self._anim.stop()
                self._scale = 0.0
                self.hide()
                self._hiding = False
            return
        token = t()
        metrics = QFontMetrics(token.font(10, 700))
        label = self.text()
        width = max(self._h, metrics.horizontalAdvance(label) + token.sp(9))
        self.setFixedWidth(width)
        self._hiding = False
        self._target_scale = 1.0
        if self._scale > 0.05:
            self._scale = max(self._scale, 0.05)
        else:
            self._scale = 0.0
        self.show()
        self.raise_()
        dur = motion.duration(240) if animate else 0
        if dur > 0:
            self._anim.stop()
            self._anim_mode = "show"
            self._anim_start = self._scale
            self._anim.setDuration(dur)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._anim.stop()
            self._scale = 1.0
            self.update()

    def apply_theme(self) -> None:
        if self._count > 0:
            self.set_count(self._count, animate=False)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._scale <= 0.02 or self._count <= 0:
            return
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2, h / 2
        dw, dh = w * self._scale, h * self._scale
        rect = QRectF(cx - dw / 2, cy - dh / 2, dw, dh)
        # 极淡投影，白底/深底上都能从铃铛图标里浮出来
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 38 if not token.is_dark else 70))
        painter.drawRoundedRect(
            rect.adjusted(0, 1.2 * self._scale, 0, 1.2 * self._scale), dh / 2, dh / 2
        )
        painter.setPen(QPen(QColor(token.surface), max(1.0, token.sp(1.2))))
        painter.setBrush(QColor(token.accent))
        painter.drawRoundedRect(rect, dh / 2, dh / 2)
        painter.setPen(QColor(token.on_accent))
        painter.setFont(token.font(10, 700))
        painter.drawText(rect, Qt.AlignCenter, self.text())


class DawnTiltSlider(QSlider):
    """DawnTiltSlider 风格滑块：胶囊轨道 + 白色圆拇指 + 上方数值气泡。

    保留 QSlider 的 range/value/valueChanged/sliderReleased 接口，方便直接替换
    设置页字号滑块；鼠标按位置映射数值，支持键盘与禁用态。
    """

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Horizontal,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(orientation, parent)
        self._dragging = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.valueChanged.connect(lambda _value: self.update())
        self.rangeChanged.connect(lambda _lo, _hi: self.update())
        self._sync_height()

    def _sync_height(self) -> None:
        token = t()
        fm = QFontMetrics(token.font(10, 600))
        self.setFixedHeight(max(token.sp(46), fm.height() + token.sp(32)))

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(t().sp(260), self.height() or t().sp(46))

    def apply_theme(self) -> None:
        self._sync_height()
        self.update()

    def _geom(self) -> tuple[float, float, float, float, float]:
        token = t()
        w = float(self.width())
        h = float(self.height())
        r = max(8.0, float(token.sp(9)))
        track_h = max(5.0, float(token.sp(6)))
        cy = h - r - 4.0
        left = r + 2.0
        right = max(left + 1.0, w - r - 2.0)
        return left, right, cy, r, track_h

    def _x_for_value(self, value: int) -> float:
        left, right, _cy, _r, _th = self._geom()
        span = self.maximum() - self.minimum()
        ratio = 0.0 if span <= 0 else max(0.0, min(1.0, (value - self.minimum()) / span))
        return left + (right - left) * ratio

    def _set_from_x(self, x: float) -> None:
        left, right, _cy, _r, _th = self._geom()
        ratio = max(0.0, min(1.0, (x - left) / max(1.0, right - left)))
        value = int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))
        step = max(1, self.singleStep())
        if step > 1:
            value = self.minimum() + int(round((value - self.minimum()) / step)) * step
            value = max(self.minimum(), min(self.maximum(), value))
        if value != self.value():
            self.setValue(value)
        else:
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            self.setSliderDown(True)
            self._set_from_x(event.position().x())
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if self._dragging:
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.setSliderDown(False)
            self._set_from_x(event.position().x())
            self.sliderReleased.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        # 设置页里滚动经过滑块不应改值；忽略后事件会冒泡给外层滚动区域。
        # 应用级 wheel_guard 也会兜底拦截，这里保证本控件可独立安全使用。
        event.ignore()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 命名
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        left, right, cy, radius, track_h = self._geom()
        track = QRectF(left, cy - track_h / 2, right - left, track_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(
            QColor(tk.mix(token.surface_alt, token.text, 0.26 if token.is_dark else 0.14))
        )
        painter.drawRoundedRect(track, track_h / 2, track_h / 2)

        value = int(self.value())
        thumb_x = self._x_for_value(value)
        fill = QRectF(left, cy - track_h / 2, max(0.0, thumb_x - left), track_h)
        if fill.width() > 0:
            painter.setBrush(QColor(token.accent))
            painter.drawRoundedRect(fill, track_h / 2, track_h / 2)

        # 拇指：柔和投影 + 高亮圆面 + 发丝边（颜色从令牌派生，不写死白）
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 30))
        painter.drawEllipse(QRectF(thumb_x - radius, cy - radius + 1.5, radius * 2, radius * 2))
        thumb_color = "#FFFFFF" if token.is_dark else token.surface
        painter.setBrush(QColor(thumb_color))
        painter.setPen(QPen(QColor(tk.mix(token.border_strong, token.text, 0.12)), 1.0))
        painter.drawEllipse(QRectF(thumb_x - radius, cy - radius, radius * 2, radius * 2))
        painter.setPen(Qt.NoPen)

        # 数值气泡：始终在拇指上方，靠近两端时自动夹在控件内
        text = f"{value}%"
        fm = QFontMetrics(token.font(10, 600))
        bubble_w = float(fm.horizontalAdvance(text) + token.sp(16))
        bubble_h = float(max(token.sp(18), fm.height() + token.sp(4)))
        bubble_x = max(2.0, min(self.width() - bubble_w - 2.0, thumb_x - bubble_w / 2))
        bubble = QRectF(bubble_x, 1.0, bubble_w, bubble_h)
        painter.setBrush(QColor(token.text))
        painter.drawRoundedRect(bubble, bubble_h / 2, bubble_h / 2)
        painter.setPen(QColor(token.surface))
        painter.setFont(token.font(10, 600))
        painter.drawText(bubble, Qt.AlignCenter, text)
        painter.end()


class Segmented(QWidget):
    """等宽分段选择器，选中块用滑块动画过渡。"""

    changed = Signal(int)

    def __init__(
        self,
        options: Sequence[str],
        current: int = 0,
        parent: Optional[QWidget] = None,
        wrap_columns: int = 0,
    ) -> None:
        super().__init__(parent)
        token = t()
        # 枚举选项在构造时翻译，同时保留源文案供运行时切换语言重放
        self._source_options = [str(option) for option in options]
        self._options = [i18n.tr(option) for option in self._source_options]
        self._current = max(0, min(len(self._options) - 1, int(current)))
        self._pos = float(self._current)
        self._width = 0
        self._h = 0
        self._seg_w = 0
        self._wrap_columns = max(0, int(wrap_columns))
        self._rows: list[list[int]] = []
        self._row_bounds: list[list[float]] = []
        self._row_gap = token.sp(6)
        self._seg_widths: list[float] = []
        self._seg_bounds: list[float] = []
        self._update_geometry(token)
        self._update_a11y()
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self._hover = -1

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        motion.hub.activityChanged.connect(self._on_motion_changed)

    def _on_motion_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._pos = float(self._current)
            self.update()

    def _update_geometry(self, token=None) -> None:
        """按当前字号 / 密度重算固定尺寸；主题重放与字号缩放时调用。"""
        token = token or t()
        font = token.font(12, 500)
        metrics = QFontMetrics(font)
        self._h = max(token.sp(34), metrics.height() + token.sp(14))
        # Phase U：每段按自身文案宽度分配（长选项不再拖宽整个控件），
        # 英文/160% 字号下「稳定通道（stable）/测试通道（stable + beta）」仍能收进卡片。
        pad = token.sp(26)
        min_seg = token.sp(48)
        self._seg_widths = [
            float(max(min_seg, metrics.horizontalAdvance(option) + pad)) for option in self._options
        ] or [float(min_seg)]
        self._seg_bounds = [0.0]
        for width in self._seg_widths:
            self._seg_bounds.append(self._seg_bounds[-1] + width)
        self._seg_w = int(max(self._seg_widths))
        self._rows = []
        self._row_bounds = []
        self._row_gap = token.sp(6)
        if self._wrap_columns > 0:
            count = len(self._options)
            for start in range(0, count, self._wrap_columns):
                row = list(range(start, min(count, start + self._wrap_columns)))
                self._rows.append(row)
                bounds = [0.0]
                for index in row:
                    bounds.append(bounds[-1] + self._seg_widths[index])
                self._row_bounds.append(bounds)
            row_widths = [bounds[-1] + token.sp(6) for bounds in self._row_bounds]
            self._width = int(max(row_widths) if row_widths else token.sp(48))
            self._height = int(
                len(self._rows) * self._h + max(0, len(self._rows) - 1) * self._row_gap
            )
        else:
            self._width = int(sum(self._seg_widths) + token.sp(6))
            self._height = self._h
        self.setFixedHeight(self._height)
        self.setFixedWidth(self._width)
        self.update()

    def apply_theme(self) -> None:
        self._update_geometry()

    def retranslate(self) -> None:
        """按当前语言重算选项文案与宽度（运行时切换语言 / 截图脚本使用）。"""
        self._options = [i18n.tr(option) for option in self._source_options]
        self._update_geometry()
        self._update_a11y()

    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def count(self) -> int:
        return len(self._options)

    def currentIndex(self) -> int:
        return self._current

    def setCurrentIndex(self, index: int, animate: bool = True) -> None:  # noqa: N802
        index = max(0, min(len(self._options) - 1, int(index)))
        if index == self._current:
            return
        self._current = index
        self._update_a11y()
        dur = motion.duration(200) if animate and self._wrap_columns <= 0 else 0
        if dur > 0:
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(float(index))
            self._anim.start()
        else:
            self._anim.stop()
            self._pos = float(index)
            self.update()

    def _update_a11y(self) -> None:
        """读屏器读到「当前选项，x / n」；名称由外层 SettingRow 或兜底逻辑补齐。"""
        if not self._options:
            return
        option = self._options[self._current]
        self.setAccessibleDescription(f"{option} ({self._current + 1}/{len(self._options)})")

    def _index_at(self, x: float, y: float = 0.0) -> int:
        if self._wrap_columns > 0 and self._rows:
            stride = self._h + self._row_gap
            row_index = max(0, min(len(self._rows) - 1, int(y // max(1, stride))))
            row = self._rows[row_index]
            bounds = self._row_bounds[row_index]
            for local in range(len(row)):
                if x < bounds[local + 1]:
                    return row[local]
            return row[-1]
        bounds = self._seg_bounds
        if len(bounds) < 2:
            return 0
        for index in range(len(self._options)):
            if x < bounds[index + 1]:
                return index
        return len(self._options) - 1

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            index = self._index_at(event.position().x(), event.position().y())
            self._hover = -1
            if index != self._current:
                self.setCurrentIndex(index)
                self.changed.emit(index)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            if key == Qt.Key_Home:
                index = 0
            elif key == Qt.Key_End:
                index = len(self._options) - 1
            else:
                step = -1 if key == Qt.Key_Left else 1
                index = max(0, min(len(self._options) - 1, self._current + step))
            if index != self._current:
                self.setCurrentIndex(index)
                self.changed.emit(index)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = self._index_at(event.position().x(), event.position().y())
        if index != self._hover:
            self._hover = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(event)

    def clear_hover(self) -> None:
        """hover_guard 在失焦/隐藏/弹窗打开时调用，避免中亮残留。"""
        if self._hover != -1:
            self._hover = -1
            self.update()

    def _paint_wrapped(self, token, painter: QPainter, radius: int) -> None:
        """多行分段：每行一条独立轨道，选项按自身宽度排布。"""
        seg_h = self._h
        gap = self._row_gap
        pill_color = token.surface if not token.is_dark else token.surface_hover
        pill_pen = QColor(token.border_strong if not token.is_dark else token.border)
        for row_index, row in enumerate(self._rows):
            y = row_index * (seg_h + gap)
            bounds = self._row_bounds[row_index]
            row_w = min(float(self.width()), bounds[-1] + token.sp(6))
            track = QRectF(0, y, row_w, seg_h)
            painter.setPen(QPen(QColor(token.border), 1))
            painter.setBrush(QColor(token.surface_alt))
            painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            for local, index in enumerate(row):
                rect = QRectF(bounds[local], y, self._seg_widths[index], seg_h)
                if self._hover == index and self._hover != self._current:
                    hr = QRectF(
                        rect.x() + token.sp(3),
                        y + token.sp(3),
                        rect.width() - token.sp(6),
                        seg_h - token.sp(6),
                    )
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(
                        QColor(
                            token.spot_soft
                            if token.flat
                            else tk.mix(token.surface_alt, token.text, 0.045)
                        )
                    )
                    painter.drawRoundedRect(hr, radius - 2, radius - 2)
                if self._current == index:
                    pill = QRectF(
                        rect.x() + token.sp(3),
                        y + token.sp(3),
                        rect.width() - token.sp(6),
                        seg_h - token.sp(6),
                    )
                    if token.flat:
                        painter.setPen(QPen(QColor(token.accent), 1))
                        painter.setBrush(QColor(token.accent))
                    else:
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(QColor(0, 0, 0, 16 if not token.is_dark else 40))
                        painter.drawRoundedRect(
                            pill.adjusted(0, 1.2, 0, 1.2), radius - 2, radius - 2
                        )
                        painter.setPen(QPen(pill_pen, 1))
                        painter.setBrush(QColor(pill_color))
                    painter.drawRoundedRect(pill, radius - 2, radius - 2)
                selected = index == self._current
                painter.setFont(token.font(12, 600 if selected else 500))
                if selected:
                    color = token.on_accent if token.flat else token.text
                else:
                    color = token.text_dim
                painter.setPen(QColor(color))
                painter.drawText(rect, Qt.AlignCenter, self._options[index])
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.6))
            painter.drawRoundedRect(
                QRectF(0.8, 0.8, self.width() - 1.6, self.height() - 1.6),
                radius,
                radius,
            )

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        radius = token.radius("sm")
        if self._wrap_columns > 0 and self._rows:
            self._paint_wrapped(token, painter, radius)
            return

        track = QRectF(0, 0, self.width(), self.height())
        # Aui segmented：浅灰中性轨道 + 白色圆角滑块（带发丝边和极淡投影）
        painter.setPen(QPen(QColor(token.border), 1))
        painter.setBrush(QColor(token.surface_alt))
        painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        # 悬停段：极淡的中性水洗，只在滑块动画结束后显示；动画途中避免中亮压住选中块
        animating = (
            self._anim.state() == QVariantAnimation.State.Running
            or abs(self._pos - float(self._current)) > 0.01
        )
        if not animating and 0 <= self._hover < len(self._options) and self._hover != self._current:
            hr = QRectF(
                self._seg_bounds[self._hover] + token.sp(3),
                token.sp(3),
                self._seg_widths[self._hover] - token.sp(6),
                self.height() - token.sp(6),
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(
                QColor(
                    token.spot_soft if token.flat else tk.mix(token.surface_alt, token.text, 0.045)
                )
            )
            painter.drawRoundedRect(hr, radius - 2, radius - 2)

        count = max(1, len(self._options))
        pos = max(0.0, min(float(count - 1), float(self._pos)))
        left_idx = min(count - 1, int(pos))
        right_idx = min(count - 1, left_idx + 1)
        frac = pos - left_idx
        left_x = self._seg_bounds[left_idx]
        right_x = self._seg_bounds[right_idx]
        left_w = self._seg_widths[left_idx]
        right_w = self._seg_widths[right_idx]
        pill_w = max(0.0, left_w + (right_w - left_w) * frac - token.sp(6))
        pill_x = token.sp(3) + left_x + (right_x - left_x) * frac
        pill = QRectF(pill_x, token.sp(3), pill_w, self.height() - token.sp(6))
        pill_radius = radius - 2
        if token.flat:
            # 简约风：选中段用主色实心块，替代白块 + 灰边，高亮更直接
            painter.setPen(QPen(QColor(token.accent), 1))
            painter.setBrush(QColor(token.accent))
            painter.drawRoundedRect(pill, pill_radius, pill_radius)
        else:
            # 极淡的下缘投影，让白块像浮在轨道上
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 16 if not token.is_dark else 40))
            painter.drawRoundedRect(pill.adjusted(0, 1.2, 0, 1.2), pill_radius, pill_radius)

            pill_color = token.surface if not token.is_dark else token.surface_hover
            painter.setPen(
                QPen(QColor(token.border_strong if not token.is_dark else token.border), 1)
            )
            painter.setBrush(QColor(pill_color))
            painter.drawRoundedRect(pill, pill_radius, pill_radius)

        for index, option in enumerate(self._options):
            selected = index == self._current
            painter.setFont(token.font(12, 600 if selected else 500))
            if selected:
                color = token.on_accent if token.flat else token.text
            else:
                color = token.text_dim
            painter.setPen(QColor(color))
            painter.drawText(
                QRectF(
                    self._seg_bounds[index],
                    0,
                    self._seg_widths[index],
                    self.height(),
                ),
                Qt.AlignCenter,
                option,
            )
        if self.hasFocus():
            # 键盘焦点可见：主色描边，非鼠标用户也能看清落在哪一项
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 1.6))
            painter.drawRoundedRect(track.adjusted(1, 1, -1, -1), radius, radius)


class _ComboPaint:
    """给 QComboBox 系补充自绘箭头（QSS 无法内联矢量图，因此用绘制覆盖）。

    这是 mixin，本身不是 QWidget：运行时 self 一定是 Combo/QFontComboBox，
    但类型检查只看到 _ComboPaint，所以下面 cast 一次把宿主类型补上。
    """

    def paintEvent(self, event) -> None:  # noqa: N802
        host = cast(QComboBox, self)
        painter = QStylePainter(host)
        option = QStyleOptionComboBox()
        option.initFrom(host)
        option.currentText = host.currentText()
        option.currentIcon = QIcon()
        option.iconSize = QSize(0, 0)
        option.editable = host.isEditable()
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)

        token = t()
        size = token.sp(14)
        pixmap = vector.icon_pixmap("chevron-down", token.text_dim, size, 2.0)
        # 箭头热区由 QSS 的 ::drop-down 宽度给出（QStyleSheetStyle 会按它算 SC_ComboBoxArrow）。
        # 自绘的 chevron 居中对齐这块热区——热区是用户点得到的地方，箭头就该画在那里；
        # 拿不到有效矩形时退回旧位置（贴右侧）。
        arrow = host.style().subControlRect(
            QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxArrow, host
        )
        if arrow.width() > 0:
            x = arrow.x() + (arrow.width() - size) / 2
            y = arrow.y() + (arrow.height() - size) / 2
        else:
            x = host.width() - size - token.sp(10)
            y = (host.height() - size) / 2
        painter.drawPixmap(int(x), int(y), pixmap)


class Combo(_ComboPaint, QComboBox):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.view().setMinimumWidth(160)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        # 滚轮经过下拉框时滚动页面而不是切换选项；打开下拉列表后列表内滚动不受影响。
        event.ignore()


class FontCombo(_ComboPaint, QFontComboBox):
    """已弃用：QFontComboBox 逐项用自身字体渲染，字族多时弹窗极慢。

    设置页已改用 `Combo` + `tk.available_families()`，保留此类仅供旧脚本导入。
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(t().sp(190))
        self.view().setMinimumWidth(t().sp(240))


def search_box(placeholder: str = "搜索") -> QLineEdit:
    token = t()
    edit = QLineEdit()
    edit.setPlaceholderText(i18n.tr(placeholder))
    edit.setClearButtonEnabled(True)
    edit.addAction(vector.icon("search", token.text_faint, token.sp(15)), QLineEdit.LeadingPosition)
    edit.setMinimumWidth(token.sp(150))
    return edit


class SwatchRow(QWidget):
    changed = Signal(str)

    def __init__(
        self, presets: Sequence[dict], current: str, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        token = t()
        self._presets = list(presets)
        self._current = str(current).upper()
        self._d = token.sp(24)
        self._gap = token.sp(10)
        self.setFixedSize(
            len(self._presets) * (self._d + self._gap) - self._gap, self._d + token.sp(8)
        )
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._update_a11y()

    def _update_a11y(self) -> None:
        if not self._presets:
            return
        index = max(0, self._current_index())
        preset = self._presets[index]
        name = i18n.tr(str(preset.get("name") or preset.get("hex", "")))
        self.setAccessibleName(f"{name} {preset.get('hex', '')}".strip())
        self.setAccessibleDescription(f"{index + 1}/{len(self._presets)}")

    def _current_index(self) -> int:
        for index, preset in enumerate(self._presets):
            if str(preset["hex"]).upper() == self._current:
                return index
        return 0

    def _select_index(self, index: int) -> None:
        index = max(0, min(len(self._presets) - 1, int(index)))
        if index < 0 or index == self._current_index():
            return
        value = str(self._presets[index]["hex"])
        self.set_current(value)
        self.changed.emit(value)

    def set_current(self, value: str) -> None:
        self._current = str(value).upper()
        self._update_a11y()
        self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (
            Qt.Key_Left,
            Qt.Key_Right,
            Qt.Key_Home,
            Qt.Key_End,
            Qt.Key_Space,
            Qt.Key_Return,
            Qt.Key_Enter,
        ):
            index = self._current_index()
            if key == Qt.Key_Home:
                target = 0
            elif key == Qt.Key_End:
                target = len(self._presets) - 1
            elif key in (Qt.Key_Left, Qt.Key_Right):
                target = index + (-1 if key == Qt.Key_Left else 1)
            else:
                target = index  # 空格 / 回车：确认当前色块（已选中时不重复发信号）
            self._select_index(target)
            event.accept()
            return
        super().keyPressEvent(event)

    def _index_at(self, x: float) -> Optional[int]:
        for index in range(len(self._presets)):
            left = index * (self._d + self._gap)
            if left - self._gap / 2 <= x <= left + self._d + self._gap / 2:
                return index
        return None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            index = self._index_at(event.position().x())
            if index is not None:
                value = self._presets[index]["hex"]
                self.set_current(value)
                self.changed.emit(value)
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        for index, preset in enumerate(self._presets):
            left = index * (self._d + self._gap)
            top = token.sp(4)
            rect = QRectF(left, top, self._d, self._d)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(preset["hex"]))
            painter.drawEllipse(rect)
            if preset["hex"].upper() == self._current:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(token.text), 1.6))
                painter.drawEllipse(rect.adjusted(-3, -3, 3, 3))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(token.accent), 2.0))
            painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)
