"""
settings_widgets.py - 设置页里的可复用表格控件

从 settings.py 拆出的第一块：只放「不依赖页面其余部分」的控件。这里只有
RuleTable 一个类，它自成一体（只用 Qt 基类、自己的信号和行搬运逻辑），
所以搬迁时不需要改任何调用方。

settings.py 仍然按原名导出 RuleTable，主窗口与测试的 import 路径不变。
"""

from __future__ import annotations

from typing import List

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QDropEvent, QFontMetrics, QKeyEvent, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from . import tokens as tk


class RuleTable(QTableWidget):
    """内部拖动放下后自己搬行：不依赖 QTableWidget 的默认 drop 实现。"""

    rowsReordered = Signal()
    undoRequested = Signal()

    def startDrag(self, supportedActions) -> None:  # noqa: N802 - Qt 命名
        """自己发起拖拽并以 CopyAction 执行。

        默认 QAbstractItemView.startDrag 在 drag->exec() 返回 MoveAction 时会调用
        clearOrRemove() 删除选中行，而本类在 dropEvent 里已经自己搬好了行，
        两者叠加会把刚搬好的行删掉。这里只允许 CopyAction，dropEvent 也只回报
        CopyAction，从根上绕开那条删除分支。
        """
        indexes = self.selectedIndexes()
        if not indexes:
            return
        mime = self.model().mimeData(indexes)
        if mime is None:
            return
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction, Qt.CopyAction)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 - Qt 命名
        mime = event.mimeData()
        if not mime.hasFormat("application/x-qabstractitemmodeldatalist"):
            event.ignore()
            return
        rows = sorted({index.row() for index in self.selectedIndexes()})
        if not rows:
            event.ignore()
            return
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid():
            rect = self.visualRect(index)
            target = index.row() + (1 if pos.y() > rect.center().y() else 0)
        else:
            target = self.rowCount()
        if rows[0] <= target <= rows[-1] + 1:
            # 原地放下：不搬行，也不再接受为 MoveAction
            event.ignore()
            return
        self._move_rows(rows, target)
        # 行搬运已自己完成；把结果报成 CopyAction 而不是 MoveAction，
        # 这样 QAbstractItemView::startDrag 的 `drag->exec() == MoveAction`
        # 分支不会触发 clearOrRemove() 把刚搬好的行删掉。
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.rowsReordered.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt 命名
        """Ctrl+↑/↓ 移动当前行，给不方便拖动的用户一条等价路径。"""
        if (
            event.modifiers() & Qt.ControlModifier
            and event.key() in (Qt.Key_Up, Qt.Key_Down)
        ):
            row = self.currentRow()
            if row < 0:
                event.ignore()
                return
            if event.key() == Qt.Key_Up:
                if row == 0:
                    event.accept()
                    return
                target = row - 1
            else:
                if row >= self.rowCount() - 1:
                    event.accept()
                    return
                target = row + 2
            self._move_rows([row], target)
            self.rowsReordered.emit()
            item = self.item(self.currentRow(), 0)
            if item is not None:
                self.scrollToItem(item)
            event.accept()
            return
        if event.matches(QKeySequence.Undo):
            self.undoRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def _move_rows(self, rows: List[int], target: int) -> None:
        """把选中的整行搬到 target 前；QTableWidgetItem 用拷贝构造保留勾选与 UserRole。"""
        columns = self.columnCount()
        clones: List[List[QTableWidgetItem]] = []
        for row in rows:
            row_items: List[QTableWidgetItem] = []
            for col in range(columns):
                item = self.item(row, col)
                row_items.append(item.clone() if item is not None else QTableWidgetItem(""))
            clones.append(row_items)
        for row in reversed(rows):
            self.removeRow(row)
        insert_at = target - sum(1 for row in rows if row < target)
        for offset, row_items in enumerate(clones):
            self.insertRow(insert_at + offset)
            for col, item in enumerate(row_items):
                self.setItem(insert_at + offset, col, item)
        self.clearSelection()
        for offset in range(len(rows)):
            self.selectRow(insert_at + offset)


class RulePillDelegate(QStyledItemDelegate):
    """规则表「限值 / 来源」胶囊单元格：保留 item.text() 数据，只改绘制。"""

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        text = str(index.data(Qt.DisplayRole) or "")
        opt.text = ""
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        token = tk.current()
        strong = bool(index.data(Qt.UserRole + 1))
        selected = bool(opt.state & QStyle.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = token.font(11, 500)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        pill_w = float(metrics.horizontalAdvance(text) + token.sp(16))
        pill_h = float(max(token.sp(22), metrics.height() + token.sp(6)))
        rect = QRectF(opt.rect)
        pill = QRectF(
            rect.center().x() - pill_w / 2,
            rect.center().y() - pill_h / 2,
            pill_w,
            pill_h,
        )
        if strong:
            bg = QColor(token.accent_soft)
            if selected:
                bg = QColor(tk.mix(token.accent_soft, token.accent, 0.10))
            fg = QColor(token.text)
        else:
            bg = QColor(token.surface_alt)
            if selected:
                bg = QColor(tk.mix(token.surface_alt, token.accent_soft, 0.55))
            fg = QColor(token.text_dim)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(pill, pill_h / 2, pill_h / 2)
        painter.setPen(fg)
        painter.drawText(pill, Qt.AlignCenter, text)
        painter.restore()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        token = tk.current()
        font = token.font(11, 500)
        fm = QFontMetrics(font)
        text = str(index.data(Qt.DisplayRole) or "")
        width = max(
            fm.horizontalAdvance(text) + int(token.sp(28)),
            int(token.sp(64)),
        )
        height = max(int(token.sp(38)), fm.height() + int(token.sp(14)))
        return QSize(width, height)