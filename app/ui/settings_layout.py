"""settings_layout.py - 设置页响应式布局与滚动视口对齐。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QFrame, QScrollArea, QSizePolicy, QVBoxLayout

from . import tokens as tk
from .components import ConsoleBackdrop, install_glass_scrollbar, layout_of

if TYPE_CHECKING:
    from .settings import SettingsPage


class SettingsLayoutMixin:
    """宽窄窗口 / 大字号下的设置页重排，以及滚动内容宽度同步。"""

    def _make_scroll_panel(self, capped: bool = True) -> tuple[QScrollArea, QVBoxLayout]:
        """创建一个独立的滚动区 + 内容布局（不自动加入 pages）。"""
        token = tk.current()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        install_glass_scrollbar(scroll, Qt.Vertical)
        content = ConsoleBackdrop()
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        if capped:
            content.setMaximumWidth(token.sp(1120))
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(4), token.sp(8), token.sp(8), token.sp(14))
        body.setSpacing(token.sp(14))
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        return scroll, body

    def _make_section(self, capped: bool = True) -> QVBoxLayout:
        """一个分区 = 一套独立的滚动区，切页时各自保留滚动位置。"""
        page = cast("SettingsPage", self)
        scroll, body = page._make_scroll_panel(capped)
        page.pages.addWidget(scroll)
        return body

    def _sync_scroll_hosts(self) -> None:
        """把隐藏期间未跟随视口调整的滚动内容宿主宽度对齐，避免右侧被裁剪。"""
        page = cast("SettingsPage", self)
        for scroll in page.findChildren(QScrollArea):
            host = scroll.widget()
            if host is None:
                continue
            vp = scroll.viewport().width()
            if vp > 0 and host.width() != vp:
                host.resize(vp, host.height())

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt 命名
        page = cast("SettingsPage", self)
        super().showEvent(event)  # type: ignore[misc]
        page._reflow_settings_toolbar(force=True)
        if hasattr(page, "_reflow_appearance_columns"):
            page._reflow_appearance_columns()
        QTimer.singleShot(0, page, page._sync_scroll_hosts)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt 命名
        page = cast("SettingsPage", self)
        super().resizeEvent(event)  # type: ignore[misc]
        page._reflow_settings_toolbar()
        if hasattr(page, "_reflow_appearance_columns"):
            page._reflow_appearance_columns()
        QTimer.singleShot(0, page, page._sync_scroll_hosts)

    def _reflow_settings_toolbar(self, force: bool = False) -> None:
        """顶部导航行响应式重排：空间不足时搜索框落到胶囊下一行。"""
        page = cast("SettingsPage", self)
        if not hasattr(page, "_toolbar_row") or not hasattr(page, "search_edit"):
            return
        token = tk.current()
        margins = layout_of(page).contentsMargins()
        horizontal_margins = margins.left() + margins.right()
        available = max(token.sp(200), page.width() - horizontal_margins)
        tabs_width = max(
            page.seg_section.sizeHint().width(),
            page.seg_section.minimumSizeHint().width(),
        )
        search_min = max(token.sp(240), page.search_edit.minimumWidth())
        vertical = available < tabs_width + search_min + token.sp(24)
        previous = getattr(page, "_toolbar_stacked", None)
        if not force and previous == vertical:
            return
        page._toolbar_stacked = vertical
        page._toolbar_row.setDirection(
            QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight
        )
        # 横向时拉伸项把搜索框推到最右；纵向时拉伸项会变成中间大段空白，置 0
        page._toolbar_row.setStretch(1, 0 if vertical else 1)
        page.search_edit.setMaximumWidth(16777215 if vertical else token.sp(300))
        page.search_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if hasattr(page, "search_panel") and page.search_panel.isVisible():
            page._position_search_panel()
