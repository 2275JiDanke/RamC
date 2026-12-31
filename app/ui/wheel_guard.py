"""wheel_guard.py - 禁止滚轮误改设置值（beta0.0.11，AP-171）。

Qt 的 QComboBox / QSpinBox / QSlider 等值控件在鼠标滚轮经过时会直接改值，
用户滚动设置页时经常把开关旁边的数字/下拉误改。这里安装一个应用级事件
过滤器：滚轮落在值控件上时不改值，改为滚动它所在的滚动区域。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QSlider,
    QWidget,
)

_FILTER: Optional["WheelGuard"] = None


def _is_guarded_value_widget(obj: object) -> bool:
    if not isinstance(obj, QWidget):
        return False
    # QScrollBar 与 QSlider 是兄弟类，不会在这里被误伤；滚动条本身仍可拖/滚。
    return isinstance(obj, (QComboBox, QAbstractSpinBox, QSlider))


def _enclosing_scroll_area(widget: QWidget) -> Optional[QAbstractScrollArea]:
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


def _forward_wheel_to_scroll(widget: QWidget, event: QWheelEvent) -> bool:
    """把滚轮事件折算到最近滚动区域的滚动条；没有滚动区域也吞掉以禁止改值。"""
    area = _enclosing_scroll_area(widget)
    if area is not None:
        pixel = event.pixelDelta()
        angle = event.angleDelta()
        vbar = area.verticalScrollBar()
        hbar = area.horizontalScrollBar()
        dy = pixel.y() if not pixel.isNull() else 0
        dx = pixel.x() if not pixel.isNull() else 0
        if dy or dx:
            if dy and vbar is not None and vbar.maximum() > vbar.minimum():
                vbar.setValue(vbar.value() - int(dy))
            elif dx and hbar is not None and hbar.maximum() > hbar.minimum():
                hbar.setValue(hbar.value() - int(dx))
        else:
            ay = angle.y()
            ax = angle.x()
            if ay and vbar is not None and vbar.maximum() > vbar.minimum():
                step = max(24, int(vbar.singleStep()) * 3)
                vbar.setValue(vbar.value() - int(round(ay / 120.0 * step)))
            elif ax and hbar is not None and hbar.maximum() > hbar.minimum():
                step = max(24, int(hbar.singleStep()) * 3)
                hbar.setValue(hbar.value() - int(round(ax / 120.0 * step)))
    event.accept()
    return True


class WheelGuard(QObject):
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.Wheel:
            return False
        if not _is_guarded_value_widget(obj):
            return False
        wheel = event
        if not isinstance(wheel, QWheelEvent):
            return False
        return _forward_wheel_to_scroll(obj, wheel)  # type: ignore[arg-type]


def ensure_installed(
    app: Optional[QApplication | QCoreApplication] = None,
) -> Optional[WheelGuard]:
    """幂等地给 QApplication 安装滚轮保护；测试可重复调用。"""
    global _FILTER
    application = app or QApplication.instance()
    if application is None:
        return None
    if _FILTER is not None:
        try:
            if _FILTER.parent() is application:
                return _FILTER
        except RuntimeError:
            _FILTER = None
    guard = WheelGuard(application)
    application.installEventFilter(guard)
    _FILTER = guard
    return guard


def suspend_installed(
    app: Optional[QApplication | QCoreApplication] = None,
) -> Optional[QObject]:
    """临时摘下已安装的滚轮过滤器（主题整表重建期间减少逐事件回调）。"""
    application = app or QApplication.instance()
    guard = _FILTER
    if application is None or guard is None:
        return None
    try:
        if guard.parent() is application:
            application.removeEventFilter(guard)
            return guard
    except RuntimeError:
        return None
    return None


def resume_installed(
    guard: Optional[QObject], app: Optional[QApplication | QCoreApplication] = None
) -> None:
    """恢复 `suspend_installed()` 摘下的过滤器；重复调用安全。"""
    application = app or QApplication.instance()
    if application is None or guard is None:
        return
    try:
        application.installEventFilter(guard)
    except RuntimeError:
        return
