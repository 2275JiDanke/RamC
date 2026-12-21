"""theme_registry.py - 主题重放：切换主题时谁该刷新，由控件自己声明。

以前是 `MainWindow._apply_theme()` 里手工列一串：
    self.dashboard.apply_theme()
    self.settings_page.apply_theme()
    ...
    for button in self.nav_buttons: button.apply_theme()

新增一个自绘控件时很容易漏掉这一行，表现就是「别的都变了，就它不变」。
现在改成：谁需要跟随主题，就实现无参 `apply_theme()`（内部读 `tk.current()`），
主窗口调用 `registry.replay(self)` 遍历对象树统一触发——漏不掉，也不用改主窗口。

非 QWidget 的订阅者（托盘控制器、告警管理器）不是窗口的子对象，
用 `register()` 显式挂进来，重放时调用它们的 `retheme()`。
"""

from __future__ import annotations

import weakref
from typing import List, Optional

from PySide6.QtWidgets import QWidget

from ..log import get_logger

logger = get_logger("ui.theme")


class ThemeRegistry:
    def __init__(self) -> None:
        self._extras: List[weakref.ref] = []
        self._replaying = False

    # ------------------------------------------------------------------
    def register(self, target: object) -> None:
        """登记非控件订阅者（需要有 `retheme()`）。

        注意：内部只存弱引用，调用方必须自己持有对象——传一个临时对象进来，
        出了这行就被回收，重放时自然收不到通知。
        """
        self._extras = [ref for ref in self._extras if ref() is not None]
        if any(ref() is target for ref in self._extras):
            return
        try:
            self._extras.append(weakref.ref(target))
        except TypeError:      # 不支持弱引用（极少见）：直接忽略，避免拖住对象
            logger.debug("对象不支持弱引用，跳过主题登记: %r", type(target))

    def replay(self, root: Optional[QWidget] = None) -> int:
        """按对象树重放主题，返回触发的控件数量。

        `_replaying` 防止 apply_theme 内部再次调用 replay（例如页面里重建子控件）。
        """
        if root is None or self._replaying:
            return 0
        self._replaying = True
        count = 0
        try:
            for widget in [root, *root.findChildren(QWidget)]:
                handler = getattr(widget, "apply_theme", None)
                if not callable(handler):
                    continue
                try:
                    handler()
                    count += 1
                except Exception as exc:  # noqa: BLE001 - 单个控件失败不能拖垮整次换肤
                    logger.exception("控件换肤失败 %s: %s", type(widget).__name__, exc)

            for ref in list(self._extras):
                target = ref()
                if target is None:
                    continue
                handler = getattr(target, "retheme", None)
                if not callable(handler):
                    continue
                try:
                    handler()
                    count += 1
                except Exception as exc:  # noqa: BLE001
                    logger.exception("订阅者换肤失败 %s: %s", type(target).__name__, exc)
        finally:
            self._replaying = False
        return count
