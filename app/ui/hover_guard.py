"""hover_guard.py - 全局 hover 残留治理（beta0.0.11，AP-173）。

自定义控件与 QSS `:hover` 在弹窗抢占鼠标、切页隐藏、窗口失焦时可能收不到
Leave 事件，导致“鼠标已经移开但高亮还亮着”。这里集中处理三类收尾：

1. 自定义控件实现 `clear_hover()`，由本过滤器在失焦/隐藏/弹窗出现时调用；
2. 标准 QSS 控件若残留 `Qt.WA_UnderMouse`，清掉属性并重新 polish；
3. 子控件被 Hide 时立刻清一次。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QWidget

_FILTER: Optional["HoverGuard"] = None


def clear_qss_hover(widget: QWidget) -> None:
    """清除标准控件上残留的 :hover 状态。"""
    try:
        if not widget.testAttribute(Qt.WA_UnderMouse):
            return
        widget.setAttribute(Qt.WA_UnderMouse, False)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()
    except RuntimeError:
        return


def clear_widget_hover(widget: QWidget) -> None:
    try:
        clear = getattr(widget, "clear_hover", None)
        if callable(clear):
            clear()
    except RuntimeError:
        return
    clear_qss_hover(widget)


def _iter_widgets() -> list[QWidget]:
    app = QApplication.instance()
    if app is None:
        return []
    result: list[QWidget] = []
    for top in app.topLevelWidgets():
        try:
            result.append(top)
            result.extend(top.findChildren(QWidget))
        except RuntimeError:
            continue
    return result


class HoverGuard(QObject):
    def __init__(self, app: QCoreApplication) -> None:
        super().__init__(app)
        self._pending = False
        self._pending_all = False
        self._pending_roots: list[QWidget] = []
        self._clearing = False

    def _ensure_scheduled(self) -> None:
        if self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self, self._flush_pending)

    def _schedule_clear_all(self) -> None:
        self._pending_all = True
        self._pending_roots.clear()
        self._ensure_scheduled()

    def _schedule_clear_subtree(self, root: QWidget) -> None:
        # 已有整树清理或根控件重复排队时无需重复处理
        if self._pending_all:
            return
        if not any(item is root for item in self._pending_roots):
            self._pending_roots.append(root)
        self._ensure_scheduled()

    def _flush_pending(self) -> None:
        self._pending = False
        if self._clearing:
            return
        if self._pending_all:
            self._clear_all()
            return
        roots = self._pending_roots
        self._pending_roots = []
        if not roots:
            return
        self._clearing = True
        try:
            for root in roots:
                try:
                    clear_widget_hover(root)
                    for widget in root.findChildren(QWidget):
                        clear_widget_hover(widget)
                except RuntimeError:
                    continue
        finally:
            self._clearing = False

    def _clear_all(self) -> None:
        self._pending = False
        self._pending_all = False
        self._pending_roots.clear()
        if self._clearing:
            return
        self._clearing = True
        try:
            for widget in _iter_widgets():
                clear_widget_hover(widget)
        finally:
            self._clearing = False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if self._clearing:
            return False
        try:
            et = event.type()
        except (RuntimeError, SystemError):
            return False
        if et in (QEvent.Type.ApplicationDeactivate, QEvent.Type.WindowDeactivate):
            self._schedule_clear_all()
        elif et == QEvent.Type.Hide and isinstance(obj, QWidget):
            # 切页/切页签时只有被隐藏的子树可能残留 hover；只清理该子树，
            # 不再每次 Hide 都遍历全部顶层窗口的数百个控件（切页抖动主因）。
            self._schedule_clear_subtree(obj)
        elif et == QEvent.Type.Show and isinstance(obj, (QDialog, QMenu)):
            self._schedule_clear_all()
        return False


def ensure_installed(
    app: Optional[QApplication | QCoreApplication] = None,
) -> Optional[HoverGuard]:
    """幂等地安装应用级 hover 治理过滤器。"""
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
    guard = HoverGuard(application)
    application.installEventFilter(guard)
    _FILTER = guard
    return guard


def clear_all_now() -> None:
    """立即清理所有顶层窗口内控件的 hover 状态（测试与程序化收尾用）。"""
    for widget in _iter_widgets():
        clear_widget_hover(widget)


def suspend_installed(
    app: Optional[QApplication | QCoreApplication] = None,
) -> Optional[QObject]:
    """临时摘下已安装的 hover 过滤器（主题整表重建期间减少逐事件回调）。"""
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
