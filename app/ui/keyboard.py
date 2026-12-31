"""keyboard.py - 键盘焦点顺序与页面焦点目标辅助。

AP86 起把「纯键盘走完主流程」拆成三个可测试的动作：
  1. 侧栏方向键 / Home / End 在页面间移动并切换；
  2. 切页后把焦点落到该页最关键的输入或列表；
  3. 显式声明一组 Tab 顺序（侧栏按钮按视觉顺序）。
"""

from __future__ import annotations

from typing import Optional, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget


def is_tab_focusable(widget: Optional[QWidget]) -> bool:
    if widget is None or not widget.isEnabled():
        return False
    if widget.isHidden():
        return False
    policy = widget.focusPolicy()
    return bool(
        policy & (Qt.FocusPolicy.TabFocus | Qt.FocusPolicy.StrongFocus | Qt.FocusPolicy.WheelFocus)
    )


def first_focusable(root: Optional[QWidget]) -> Optional[QWidget]:
    """按控件树顺序找第一个能用 Tab 聚焦的可见控件。"""
    if root is None:
        return None
    for widget in root.findChildren(QWidget):
        if is_tab_focusable(widget) and widget.isVisibleTo(root):
            return widget
    return None


def focus_widget(widget: Optional[QWidget]) -> bool:
    """用键盘原因设置焦点；返回是否成功设置了焦点。"""
    if widget is None or not widget.isEnabled():
        return False
    widget.setFocus(Qt.FocusReason.TabFocusReason)
    return True


def set_tab_chain(widgets: Sequence[Optional[QWidget]]) -> int:
    """把给定控件按顺序串进 Tab 链，返回建立的有序对数量。"""
    chain = [widget for widget in widgets if widget is not None]
    count = 0
    for prev, nxt in zip(chain, chain[1:], strict=False):
        QWidget.setTabOrder(prev, nxt)
        count += 1
    return count


def next_index(current: int, total: int, step: int) -> Optional[int]:
    """循环计算下一个焦点/页面下标；total <= 0 返回 None。"""
    if total <= 0:
        return None
    return (int(current) + step) % total


def cycle_order(order: Sequence[int], current: int, step: int) -> int:
    """在页面顺序列表中找当前页并循环前后移动，用于 Ctrl+Tab / Ctrl+Shift+Tab。"""
    if not order:
        return current
    try:
        pos = list(order).index(current)
    except ValueError:
        pos = 0
    return order[(pos + step) % len(order)]
