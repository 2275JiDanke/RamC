"""scan_compare_dialog.py - 两份扫描 CSV 的对比窗口。

为什么不做成「自动记住上一轮」：
  自动对比只能回答「比上一轮多了多少」，而用户真正关心的是「开 IDE 前后」这种
  跨任意时间点的对照。显式选两份文件更直白，也不会偷偷占用磁盘。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.format import fmt_mb
from ..core.scan_diff import AgentDiff, default_hint, diff_scans, summarize
from . import tokens as tk


class ScanCompareDialog(QDialog):
    """选两份 CSV，按 Agent 显示增减。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("对比两次扫描")
        self.setObjectName("AuiDialog")
        self.setMinimumSize(720, 520)
        self._diffs: List[AgentDiff] = []
        # idle：还没点过对比；ok：对比成功；error：输入/读取失败，保留错误提示
        self._compare_state = "idle"
        self._compare_error = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(12)

        title = QLabel("哪次变胖了")
        title.setStyleSheet(
            f"color:{tk.current().text}; font-size:{tk.current().sp(19)}px; font-weight:600;"
        )
        outer.addWidget(title)
        note = QLabel(
            "选两份由「导出扫描结果」生成的 CSV（先基准、后对照）。"
            "按 Agent 汇总工作集与私有提交，不会逐进程对比 PID。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        outer.addWidget(note)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.edt_before = self._file_row(grid, 0, "基准（之前）")
        self.edt_after = self._file_row(grid, 1, "对照（之后）")
        outer.addLayout(grid)

        tool_row = QHBoxLayout()
        tool_row.setSpacing(10)
        self.btn_compare = QPushButton("开始对比")
        self.btn_compare.setObjectName("Primary")
        self.btn_compare.setCursor(Qt.PointingHandCursor)
        self.btn_compare.clicked.connect(self._compare)
        self.cmb_min = QComboBox()
        for label, value in (("全部变化", 0), ("≥ 50 MB", 50), ("≥ 200 MB", 200), ("≥ 1 GB", 1024)):
            self.cmb_min.addItem(label, value)
        self.cmb_min.currentIndexChanged.connect(self._fill)
        tool_row.addWidget(self.btn_compare)
        tool_row.addWidget(QLabel("显示阈值"))
        tool_row.addWidget(self.cmb_min)
        tool_row.addStretch(1)
        self.lbl_summary = QLabel("还没有对比结果")
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setObjectName("Hint")
        tool_row.addWidget(self.lbl_summary)
        outer.addLayout(tool_row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Agent", "之前", "之后", "变化", "进程数"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(False)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for index in range(1, 5):
            header.setSectionResizeMode(index, QHeaderView.ResizeToContents)
        outer.addWidget(self.tree, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _file_row(self, grid: QGridLayout, row: int, label: str) -> QLineEdit:
        text = QLabel(label)
        text.setTextFormat(Qt.PlainText)
        text.setObjectName("FieldLabel")
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setPlaceholderText("选择 CSV…")
        button = QPushButton("浏览…")
        button.setObjectName("Ghost")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, target=edit: self._pick(target))
        grid.addWidget(text, row, 0)
        grid.addWidget(edit, row, 1)
        grid.addWidget(button, row, 2)
        return edit

    def _pick(self, target: QLineEdit) -> None:
        start = target.text() or str(default_hint() or "")
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "选择扫描 CSV", start, "CSV 表格 (*.csv);;所有文件 (*)"
        )
        if chosen:
            target.setText(chosen)

    def set_files(self, before: str, after: str) -> None:
        """给测试与脚本用：直接指定两份文件。"""
        self.edt_before.setText(before)
        self.edt_after.setText(after)

    def _compare(self) -> None:
        before = self.edt_before.text().strip()
        after = self.edt_after.text().strip()
        if not before or not after:
            self._compare_state = "error"
            self._compare_error = i18n.tr("先选好两份 CSV")
            self.lbl_summary.setText(self._compare_error)
            self.tree.clear()
            self._diffs = []
            return
        diffs, error = diff_scans(Path(before), Path(after))
        if error:
            self._compare_state = "error"
            self._compare_error = i18n.translate_text(str(error))
            self.lbl_summary.setText(self._compare_error)
            self.tree.clear()
            self._diffs = []
            return
        self._compare_state = "ok"
        self._compare_error = ""
        self._diffs = diffs
        self._fill()

    def _fill(self) -> None:
        self.tree.clear()
        if self._compare_state == "error":
            self.lbl_summary.setText(
                i18n.translate_text(self._compare_error) or i18n.tr("先选好两份 CSV")
            )
            return
        if self._compare_state != "ok":
            self.lbl_summary.setText(i18n.tr("还没有对比结果"))
            return
        if not self._diffs or all(abs(diff.delta_mb) < 0.1 for diff in self._diffs):
            self.lbl_summary.setText(i18n.tr("两份扫描结果完全一致：没有可显示的差异。"))
            return
        minimum = float(self.cmb_min.currentData() or 0)
        # 「全部变化」也不列 0.0 MB 的行：19 个没变的 Agent 会把真正的变化埋掉
        threshold = max(minimum, 0.1)
        shown = 0
        for diff in self._diffs:
            if abs(diff.delta_mb) < threshold:
                continue
            shown += 1
            item = QTreeWidgetItem(
                [
                    f"{diff.name}（{diff.agent_id}）",
                    fmt_mb(diff.before_mb),
                    fmt_mb(diff.after_mb),
                    self._delta_text(diff),
                    f"{diff.before_processes} → {diff.after_processes}",
                ]
            )
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            item.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
            item.setTextAlignment(4, Qt.AlignRight | Qt.AlignVCenter)
            if diff.delta_mb > 0:
                item.setForeground(3, QColor(tk.current().danger))
            elif diff.delta_mb < 0:
                item.setForeground(3, QColor(tk.current().success))
            if diff.is_new or diff.is_gone:
                item.setText(
                    0,
                    item.text(0)
                    + ("　" + i18n.tr("· 新增") if diff.is_new else "　" + i18n.tr("· 已退出")),
                )
            self.tree.addTopLevelItem(item)
        summary = summarize(self._diffs, threshold)
        if summary["agents"] == 0:
            self.lbl_summary.setText(
                i18n.tr(
                    "没有变化达到 ≥ {threshold} MB 的条目（共 {n} 个 Agent 参与对比）。",
                    threshold=f"{threshold:g}",
                    n=len(self._diffs),
                )
            )
            return
        text = i18n.tr(
            "合计 {before} → {after}（{delta} MB）；涨 {grew} · 降 {shrunk} · 新增 {new} · 退出 {gone}",
            before=fmt_mb(summary["before_mb"]),
            after=fmt_mb(summary["after_mb"]),
            delta=f"{summary['delta_mb']:+.1f}",
            grew=summary["grew"],
            shrunk=summary["shrunk"],
            new=summary["new"],
            gone=summary["gone"],
        )
        if threshold > 0.1:
            text += i18n.tr(
                "　显示 {n} 条（阈值 ≥ {threshold} MB）", n=shown, threshold=f"{threshold:g}"
            )
        else:
            text += i18n.tr("　显示 {n} 条", n=shown)
        self.lbl_summary.setText(text)

    @staticmethod
    def _delta_text(diff: AgentDiff) -> str:
        if diff.is_new:
            return i18n.tr("新增 {value}", value=fmt_mb(diff.after_mb))
        if diff.is_gone:
            return i18n.tr("退出 -{value}", value=fmt_mb(diff.before_mb))
        sign = "+" if diff.delta_mb > 0 else ""
        return f"{sign}{diff.delta_mb:.1f} MB"
