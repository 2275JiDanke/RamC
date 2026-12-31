"""rule_template_dialog.py - 规则模板选择器。

只负责选模板，不直接写配置：选中后由设置页用 RuleDialog 预填，
让用户先看匹配依据、改掉不符合本机情况的部分，再保存。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core import i18n
from ..core.rule_templates import TEMPLATES, RuleTemplate
from .safe_text import escape_qt_text


class RuleTemplateDialog(QDialog):
    """从内置模板里挑一个，返回对应的 RuleTemplate。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("规则模板库")
        self.setObjectName("AuiDialog")
        self.setMinimumSize(820, 480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(12)

        title = QLabel("从模板开始")
        title.setObjectName("ConsoleTitle")
        outer.addWidget(title)
        note = QLabel(
            "模板只预填常见进程名/命令行特征，选中后仍会打开编辑框；"
            "已内置的 Claude、Cursor、豆包等不重复列出。保存前建议先点「试算匹配」确认。"
        )
        note.setObjectName("CardDesc")
        note.setWordWrap(True)
        outer.addWidget(note)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("搜索模板名称、厂商或匹配关键字")
        self.edt_search.setClearButtonEnabled(True)
        self.edt_search.setFixedHeight(32)
        self.edt_search.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.edt_search, 1)
        self.lbl_count = QLabel()
        self.lbl_count.setObjectName("Hint")
        self.lbl_count.setTextFormat(Qt.PlainText)
        search_row.addWidget(self.lbl_count)
        outer.addLayout(search_row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["名称", "厂商", "匹配依据", "说明"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemDoubleClicked.connect(lambda *_: self._accept())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        outer.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.lbl_pick = QLabel("选择一个模板")
        self.lbl_pick.setObjectName("Hint")
        self.lbl_pick.setTextFormat(Qt.PlainText)
        buttons.addWidget(self.lbl_pick)
        buttons.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        self.btn_use = QPushButton("使用模板")
        self.btn_use.setObjectName("Primary")
        self.btn_use.setCursor(Qt.PointingHandCursor)
        self.btn_use.setDefault(True)
        self.btn_use.setEnabled(False)
        self.btn_use.clicked.connect(self._accept)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_use)
        outer.addLayout(buttons)

        self._fill()
        if self.table.rowCount():
            self.table.selectRow(0)

    # ------------------------------------------------------------------
    def _fill(self) -> None:
        self.table.setRowCount(len(TEMPLATES))
        for row, template in enumerate(TEMPLATES):
            name = QTableWidgetItem(i18n.tr(template.name))
            name.setData(Qt.UserRole, template.id)
            name.setToolTip(escape_qt_text(i18n.tr(template.name)))
            vendor = QTableWidgetItem(template.vendor)
            match_tip = i18n.tr(template.match_hint)
            match = QTableWidgetItem(match_tip)
            match.setToolTip(escape_qt_text(match_tip))
            summary_tip = i18n.tr(template.summary)
            summary = QTableWidgetItem(summary_tip)
            summary.setToolTip(escape_qt_text(summary_tip))
            for column, item in enumerate((name, vendor, match, summary)):
                self.table.setItem(row, column, item)
        self.table.resizeRowsToContents()
        self._apply_filter()

    def _apply_filter(self) -> None:
        needle = self.edt_search.text().strip().lower()
        visible = 0
        current_visible = False
        current = self.table.currentRow()
        for row in range(self.table.rowCount()):
            cells = [self.table.item(row, col) for col in range(self.table.columnCount())]
            haystack = " ".join(cell.text() for cell in cells if cell is not None).lower()
            match = needle in haystack if needle else True
            self.table.setRowHidden(row, not match)
            if match:
                visible += 1
                if row == current:
                    current_visible = True
        self.lbl_count.setText(
            i18n.tr("{shown} / {total} 个模板", shown=visible, total=self.table.rowCount())
        )
        if visible and (current < 0 or not current_visible):
            for row in range(self.table.rowCount()):
                if not self.table.isRowHidden(row):
                    self.table.selectRow(row)
                    break
        self._update_buttons()

    def _update_buttons(self) -> None:
        template = self.selected_template()
        self.btn_use.setEnabled(template is not None)
        self.lbl_pick.setText(
            i18n.tr("已选择：{name}", name=i18n.tr(template.name))
            if template
            else i18n.tr("选择一个模板")
        )

    def selected_template(self) -> Optional[RuleTemplate]:
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        template_id = str(item.data(Qt.UserRole) or "")
        return next((item for item in TEMPLATES if item.id == template_id), None)

    def _accept(self) -> None:
        if self.selected_template() is None:
            return
        self.accept()
