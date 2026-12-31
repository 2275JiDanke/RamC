"""notifications_dialog.py - 应用内通知中心窗口（v0.55.0，批次 AP36；v0.65.2 UI 升级）。

控制台铃铛（DawnBadge）打开：按时间倒序展示最近的告警、静默/避让、自动回收与
定时清理记录，支持「全部标为已读」「清空」，以及每条通知的 DawnRewindUndo
回溯删除（点垃圾桶后往回拖，松手时剩余过半恢复，否则删除完成）。打开窗口即把
当前未读标为已读，主窗口随后刷新铃铛角标；数据全部来自本地 notifications.json。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.notifications import (
    LEVEL_OK,
    LEVEL_WARN,
    Notification,
    NotificationStore,
    describe_time,
)
from ..resources import vector
from . import tokens as tk
from .components import (
    ConsoleHeader,
    DawnBadge,
    EmptyState,
    GlassCard,
    RewindUndoBar,
    icon_button,
)

_KIND_LABEL = {
    "alert": "告警",
    "clean": "清理",
    "scene": "场景",
    "system": "系统",
    "schedule": "定时",
}
_KIND_ICON = {
    "alert": "alert",
    "clean": "sparkles",
    "scene": "monitor",
    "system": "info",
    "schedule": "clock",
}


class _KindGlyph(QWidget):
    """通知类别图标：30px 圆角底座 + 单色矢量图标，告警用警告色。"""

    def __init__(self, icon_name: str, tone: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = tk.current()
        self._icon = icon_name
        self._tone = tone
        self.setFixedSize(token.sp(32), token.sp(32))

    def paintEvent(self, event) -> None:  # noqa: N802
        token = tk.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = {
            "warn": token.warning,
            "ok": token.accent,
            "dim": token.text_dim,
        }.get(self._tone, token.text_dim)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = token.radius("sm") + 3
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        bg = QColor(token.surface_alt)
        bg.setAlpha(230)
        painter.fillPath(path, bg)
        painter.setPen(QColor(tk.mix(token.border, token.text, 0.04)))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        size = token.sp(15)
        pix = vector.icon_pixmap(self._icon, color, size)
        painter.drawPixmap(int((self.width() - size) / 2), int((self.height() - size) / 2), pix)


class NotificationCard(GlassCard):
    """单条通知卡片：类别图标 + 标题/正文 + 垃圾桶触发的 DawnRewindUndo 倒带条。"""

    deleteConfirmed = Signal(str)
    restored = Signal(str)

    def __init__(self, item: Notification, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, padding=12, spacing=6, hover=True)
        token = tk.current()
        self.item = item
        self.setProperty("notifId", item.id)
        self.setProperty("rewinding", False)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(10))
        self.body.addLayout(row)
        tone = {
            LEVEL_WARN: "warn",
            LEVEL_OK: "ok",
        }.get(item.level, "dim")
        self.glyph = _KindGlyph(_KIND_ICON.get(item.kind, "info"), tone)
        row.addWidget(self.glyph, 0, Qt.AlignTop)
        self._row = row

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(token.sp(5))
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(token.sp(8))

        title = QLabel(i18n.translate_text(item.title))
        title.setObjectName("NotifTitle")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        top.addWidget(title, 1)
        if not item.read:
            new_badge = QLabel(i18n.tr("新"))
            new_badge.setTextFormat(Qt.PlainText)
            new_badge.setObjectName("NotifNew")
            new_badge.setAlignment(Qt.AlignCenter)
            badge_h = max(
                int(token.sp(18)), QFontMetrics(token.font(11, 600)).height() + int(token.sp(6))
            )
            new_badge.setFixedHeight(badge_h)
            new_badge.setMinimumWidth(badge_h)
            new_badge.setToolTip(i18n.tr("打开通知中心后自动标为已读"))
            top.addWidget(new_badge, 0, Qt.AlignVCenter)
        time_label = QLabel(describe_time(item.ts))
        time_label.setTextFormat(Qt.PlainText)
        time_label.setObjectName("Hint")
        top.addWidget(time_label, 0, Qt.AlignVCenter)
        self.btn_delete = icon_button(
            "trash",
            i18n.tr("删除这条通知（点击后按住倒带条往回拖，过半松手可恢复）"),
            icon_size=token.sp(14),
            box=token.sp(28),
            object_name="NotifDelete",
        )
        self.btn_delete.clicked.connect(self.begin_rewind)
        top.addWidget(self.btn_delete, 0, Qt.AlignVCenter)
        column.addLayout(top)

        self.lbl_body: Optional[QLabel] = None
        if item.body:
            body = QLabel(i18n.translate_text(item.body))
            body.setObjectName("FieldDesc")
            body.setWordWrap(True)
            body.setTextFormat(Qt.PlainText)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.lbl_body = body
            column.addWidget(body)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(token.sp(8))
        kind = QLabel(i18n.tr(_KIND_LABEL.get(item.kind, item.kind or "通知")))
        kind.setObjectName("ChipDim")
        kind.setTextFormat(Qt.PlainText)
        meta.addWidget(kind)
        meta.addStretch(1)
        column.addLayout(meta)
        self._column = column

        self.rewind = RewindUndoBar(self)
        self.rewind.hide()
        self.rewind.restored.connect(self._on_rewind_restored)
        self.rewind.deleted.connect(lambda: self.deleteConfirmed.emit(item.id))
        column.addWidget(self.rewind)

        row.addLayout(column, 1)

    # ---- 倒带删除 ----
    def begin_rewind(self) -> None:
        self.btn_delete.hide()
        self.setProperty("rewinding", True)
        self._refresh_style()
        self.rewind.begin()
        self.rewind.show()
        self.rewind.setFocus()

    def _on_rewind_restored(self) -> None:
        self.rewind.cancel()
        self.rewind.hide()
        self.btn_delete.show()
        self.setProperty("rewinding", False)
        self._refresh_style()
        self.restored.emit(self.item.id)

    def _refresh_style(self) -> None:
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()

    def set_idle_timeout(self) -> None:
        """测试与截图辅助：直接让当前倒带进度过期（完成删除）。"""
        self.rewind.set_progress(0.0)
        self.rewind.release()


class NotificationCenterDialog(QDialog):
    """通知中心：回看 + 已读 / 清空 + 单条回溯删除。"""

    def __init__(self, store: NotificationStore, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self.new_count = 0
        self.cards: list[NotificationCard] = []
        self.setWindowTitle("通知中心")
        self.setObjectName("AuiDialog")
        self.setMinimumSize(680, 520)
        self.resize(760, 620)

        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(14)

        # 标题横幅：铃铛图标 + DawnBadge 未读角标 + 动作胶囊
        self.header = ConsoleHeader(
            "通知中心",
            "",
            icon_name="bell",
            status_text=None,
        )
        self.lbl_summary = self.header.subtitle
        self.header_badge = DawnBadge(self.header.icon_tile)
        self.header_badge.set_count(0, animate=False)
        self.btn_read = QPushButton("全部标为已读")
        self.btn_read.setObjectName("ConsoleGhost")
        self.btn_read.setCursor(Qt.PointingHandCursor)
        self.btn_read.clicked.connect(self._mark_all_read)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("Danger")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("ConsolePrimary")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        self.header.add_action(self.btn_read)
        self.header.add_action(self.btn_clear)
        self.header.add_action(self.btn_close)
        outer.addWidget(self.header)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.host.setObjectName("PageBody")
        self.list_layout = QVBoxLayout(self.host)
        pad = token.sp(2)
        self.list_layout.setContentsMargins(0, pad, token.sp(6), token.sp(6))
        self.list_layout.setSpacing(token.sp(8))
        self.scroll_area.setWidget(self.host)
        outer.addWidget(self.scroll_area, 1)

        self._build_list(mark_read=True)

    # ---------- 列表 ----------
    def _clear_layout(self) -> None:
        self.cards = []
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _update_header_badge(self) -> None:
        count = self.new_count
        self.header_badge.set_count(count, animate=False)
        if count > 0:
            self.header_badge.show()
            token = tk.current()
            self.header_badge.move(
                max(0, self.header.icon_tile.width() - self.header_badge.width() + token.sp(4)),
                -token.sp(4),
            )
            self.header_badge.raise_()

    def _build_list(self, mark_read: bool = False) -> None:
        items = self.store.items
        self.new_count = sum(1 for item in items if not item.read)
        self._clear_layout()

        if not items:
            self.lbl_summary.setText(i18n.tr("暂无通知 · 仅保存在本机"))
            self.btn_read.setEnabled(False)
            self.btn_clear.setEnabled(False)
            self._update_header_badge()
            self.list_layout.addWidget(
                EmptyState(
                    "bell",
                    "还没有通知",
                    "出现告警、场景避让、自动回收或定时清理后，会按时间记录在这里。",
                )
            )
            self.list_layout.addStretch(1)
            return

        for item in items:
            card = self._build_item(item)
            self.cards.append(card)
            self.list_layout.addWidget(card)
        self.list_layout.addStretch(1)
        self._refresh_summary()

        if mark_read and self.new_count:
            self.store.mark_all_read()

    def _refresh_summary(self) -> None:
        """按当前卡片数量刷新摘要 / 按钮状态 / 未读角标（不重建列表）。"""
        if not self.cards:
            self.lbl_summary.setText(i18n.tr("暂无通知 · 仅保存在本机"))
            self.btn_read.setEnabled(False)
            self.btn_clear.setEnabled(False)
            self._update_header_badge()
            return
        text = i18n.tr("共 {n} 条 · 仅保存在本机", n=len(self.cards))
        if self.new_count:
            if self.new_count == 1:
                text += i18n.tr(" · 1 条新通知")
            else:
                text += i18n.tr(" · {n} 条新通知", n=self.new_count)
        self.lbl_summary.setText(text)
        self.btn_read.setEnabled(self.new_count > 0)
        self.btn_clear.setEnabled(True)
        self._update_header_badge()

    def _build_item(self, item: Notification) -> NotificationCard:
        card = NotificationCard(item)
        card.deleteConfirmed.connect(self._delete_item)
        card.restored.connect(self._on_item_restored)
        return card

    # ---------- 操作 ----------
    def _find_card(self, notification_id: str) -> Optional[NotificationCard]:
        for card in self.cards:
            if card.item.id == notification_id:
                return card
        return None

    def _delete_item(self, notification_id: str) -> None:
        """DawnRewindUndo 拖到底或超时：只摘掉这一张卡片，保留滚动位置。"""
        if not self.store.remove(notification_id):
            return
        card = self._find_card(notification_id)
        if card is None:
            return
        bar = self.scroll_area.verticalScrollBar()
        old_value = bar.value()
        self.cards.remove(card)
        self.list_layout.removeWidget(card)
        card.hide()
        card.setParent(None)
        card.deleteLater()
        self.new_count = sum(1 for item in self.store.items if not item.read)
        if not self.cards:
            self._build_list(mark_read=False)
            return
        self._refresh_summary()
        # 布局重排完成后再恢复滚动位置；列表变短时 clamp 到底部而不是跳到另一头。
        # 用方法回调取当前滚动条（而不是捕获旧 QScrollBar）：期间列表被清空重建或
        # 对话框销毁时不会访问已释放的 C++ 对象。
        QTimer.singleShot(0, self, lambda value=old_value: self._restore_scroll_after_delete(value))

    def _restore_scroll_after_delete(self, old_value: int) -> None:
        try:
            bar = self.scroll_area.verticalScrollBar()
            if bar is not None:
                bar.setValue(min(old_value, bar.maximum()))
        except RuntimeError:
            return

    def _on_item_restored(self, _notification_id: str) -> None:
        # 恢复后不重建列表，卡片自身已还原；只刷新汇总摘要
        self.new_count = sum(1 for item in self.store.items if not item.read)
        self._refresh_summary()

    def _mark_all_read(self) -> None:
        self.store.mark_all_read()
        self._build_list(mark_read=False)

    def _clear(self) -> None:
        self.store.clear()
        self._build_list(mark_read=False)
