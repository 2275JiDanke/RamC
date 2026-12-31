"""ignore_dialog.py - 未识别进程忽略名单的逐条管理。

控制台的「忽略」现在默认只忽略当前路径；这个对话框负责查看、添加和移除
三种范围（进程名 / 路径 / 命令行关键字），避免忽略名单只能整份清空。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.ignore_rules import (
    KIND_CMDLINE,
    KIND_LABELS,
    KIND_NAME,
    KIND_PATH,
    MAX_IGNORE_ENTRIES,
    make_entry,
    normalize_entries,
    split_entry,
)
from ..core.ignore_template_io import (
    TemplateAudit,
    audit_entries,
    drop_stale_entries,
    export_entries,
    load_entries,
    merge_entries,
)
from ..core.ignore_template_io import default_path as default_template_path
from .error_guidance import with_next_step
from .safe_text import escape_qt_text


class IgnoreListDialog(QDialog):
    """忽略名单管理器；每次增删立即发出完整列表。"""

    entriesChanged = Signal(list)

    def __init__(self, entries: List[str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("未识别进程忽略名单")
        self.setObjectName("AuiDialog")
        self.setMinimumSize(660, 460)
        self._entries = normalize_entries(entries)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(12)

        title = QLabel("忽略规则")
        title.setObjectName("ConsoleTitle")
        outer.addWidget(title)
        note = QLabel(
            "进程名会隐藏所有同名进程；路径只隐藏该可执行文件；"
            "命令行关键字只隐藏包含该关键字的进程。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        outer.addWidget(note)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.cmb_kind = QComboBox()
        for kind in (KIND_NAME, KIND_PATH, KIND_CMDLINE):
            self.cmb_kind.addItem(KIND_LABELS[kind], kind)
        self.cmb_kind.setMinimumWidth(104)
        self.cmb_kind.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.edt_value = QLineEdit()
        self.edt_value.setPlaceholderText("例如 python.exe、D:\\venv\\python.exe 或 my-agent serve")
        self.edt_value.returnPressed.connect(self._add)
        self.btn_add = QPushButton("添加")
        self.btn_add.setObjectName("Primary")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.clicked.connect(self._add)
        add_row.addWidget(self.cmb_kind)
        add_row.addWidget(self.edt_value, 1)
        add_row.addWidget(self.btn_add)
        outer.addLayout(add_row)

        self.lst_entries = QListWidget()
        self.lst_entries.setAlternatingRowColors(False)
        outer.addWidget(self.lst_entries, 1)

        action_row = QHBoxLayout()
        self.btn_remove = QPushButton("移除选中")
        self.btn_remove.setObjectName("Ghost")
        self.btn_remove.clicked.connect(self._remove)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("Danger")
        self.btn_clear.clicked.connect(self._clear)
        self.lbl_count = QLabel()
        self.lbl_count.setTextFormat(Qt.PlainText)
        self.lbl_count.setObjectName("Hint")
        action_row.addWidget(self.btn_remove)
        action_row.addWidget(self.btn_clear)
        action_row.addStretch(1)
        action_row.addWidget(self.lbl_count)
        outer.addLayout(action_row)

        share_row = QHBoxLayout()
        share_row.setSpacing(8)
        self.btn_export = QPushButton("导出…")
        self.btn_export.setObjectName("Ghost")
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setToolTip("把当前名单存成 JSON，可发给同事或留在 U 盘")
        self.btn_export.clicked.connect(self._export)
        self.btn_import = QPushButton("导入…")
        self.btn_import.setObjectName("Ghost")
        self.btn_import.setCursor(Qt.PointingHandCursor)
        self.btn_import.setToolTip("并入他人的名单：重复条目自动跳过，不覆盖现有")
        self.btn_import.clicked.connect(self._import)
        note_share = QLabel("分享时注意：路径级条目只对导出这台机器有效")
        note_share.setObjectName("Hint")
        share_row.addWidget(self.btn_export)
        share_row.addWidget(self.btn_import)
        share_row.addWidget(note_share, 1)
        outer.addLayout(share_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._refresh()

    def entries(self) -> List[str]:
        return list(self._entries)

    def _refresh(self) -> None:
        self.lst_entries.clear()
        for entry in self._entries:
            kind, value = split_entry(entry)
            label = i18n.tr(KIND_LABELS.get(kind, KIND_LABELS[KIND_NAME]))
            item = QListWidgetItem(f"{label} · {value}")
            item.setData(Qt.UserRole, entry)
            item.setToolTip(escape_qt_text(entry))
            self.lst_entries.addItem(item)
        count = len(self._entries)
        self.lbl_count.setText(i18n.tr("{count} / {max} 条", count=count, max=MAX_IGNORE_ENTRIES))
        self.btn_remove.setEnabled(bool(count))
        self.btn_clear.setEnabled(bool(count))
        self.btn_add.setEnabled(count < MAX_IGNORE_ENTRIES)
        self.btn_export.setEnabled(bool(count))

    def _add(self) -> None:
        kind = str(self.cmb_kind.currentData() or KIND_NAME)
        entry = make_entry(kind, self.edt_value.text())
        if entry is None:
            QMessageBox.information(
                self, i18n.tr("无法添加"), i18n.tr("请填写要忽略的进程名、路径或关键字。")
            )
            return
        if entry in self._entries:
            self.edt_value.clear()
            return
        if len(self._entries) >= MAX_IGNORE_ENTRIES:
            QMessageBox.information(
                self,
                "名单已满",
                escape_qt_text(f"最多保存 {MAX_IGNORE_ENTRIES} 条忽略规则，请先移除旧的。"),
            )
            return
        self._entries.append(entry)
        self.edt_value.clear()
        self._refresh()
        self.entriesChanged.emit(self.entries())

    def _remove(self) -> None:
        row = self.lst_entries.currentRow()
        if row < 0 or row >= len(self._entries):
            return
        self._entries.pop(row)
        self._refresh()
        self.entriesChanged.emit(self.entries())

    def _clear(self) -> None:
        if not self._entries:
            return
        if (
            QMessageBox.question(self, "清空忽略名单", "将恢复全部未识别进程，确定继续？")
            != QMessageBox.Yes
        ):
            return
        self._entries.clear()
        self._refresh()
        self.entriesChanged.emit(self.entries())

    # ---------- 导入 / 导出 ----------
    def _export(self) -> None:
        if not self._entries:
            QMessageBox.information(
                self, "无法导出", with_next_step("当前没有忽略规则。", "empty_export")
            )
            return
        suggested = str(default_template_path())
        target, _filter = QFileDialog.getSaveFileName(
            self, "导出忽略名单", suggested, "忽略名单模板 (*.json);;所有文件 (*)"
        )
        if not target:
            return
        saved, error = export_entries(self._entries, Path(target), title="RamC 忽略名单")
        if saved is None:
            QMessageBox.warning(
                self,
                "导出失败",
                escape_qt_text(with_next_step(error or "未知错误", "export_failed")),
            )
            return
        QMessageBox.information(
            self,
            "已导出",
            escape_qt_text(
                f"{len(self._entries)} 条忽略规则已写入：\n{saved}\n\n"
                "路径级条目只对这台机器有效，跨机器分享建议只留进程名或命令行。"
            ),
        )

    def _import(self) -> None:
        target, _filter = QFileDialog.getOpenFileName(
            self,
            "导入忽略名单",
            str(default_template_path().parent),
            "忽略名单模板 (*.json);;所有文件 (*)",
        )
        if not target:
            return
        imported, error = load_entries(Path(target))
        if error:
            QMessageBox.warning(
                self, "无法导入", escape_qt_text(with_next_step(error, "import_failed"))
            )
            return
        audit = audit_entries(imported)
        if audit.stale_count:
            decision = self._confirm_stale(audit)
            if decision == "cancel":
                return
            if decision == "skip":
                imported = drop_stale_entries(imported, audit)
                if not imported:
                    QMessageBox.information(
                        self,
                        "没有可导入的条目",
                        escape_qt_text(
                            f"文件里的 {audit.total} 条忽略规则全部是本机找不到的路径，已全部跳过。\n"
                            "这类条目多半来自另一台机器，重新添加本机的路径即可。"
                        ),
                    )
                    return
        merged, added, skipped, overflow = merge_entries(self._entries, imported)
        if not added:
            QMessageBox.information(
                self,
                "没有新增",
                escape_qt_text(
                    f"文件里的 {len(imported)} 条都已存在，或被 {MAX_IGNORE_ENTRIES} 条上限挡住。"
                ),
            )
            return
        self._entries = merged
        self._refresh()
        self.entriesChanged.emit(self.entries())
        detail = f"新增 {added} 条，跳过重复 {skipped} 条。"
        if audit.stale_count:
            detail += f"\n其中 {audit.stale_count} 条本机失效的路径已按你的选择处理。"
        if overflow:
            detail += f"\n另有 {overflow} 条因达到上限被丢弃。"
        QMessageBox.information(self, "导入完成", escape_qt_text(detail))

    def _confirm_stale(self, audit: TemplateAudit) -> str:
        """有失效路径时问一次：跳过 / 全部导入 / 取消。"""
        box = QMessageBox(self)
        box.setWindowTitle(i18n.tr("部分条目在本机无效"))
        box.setIcon(QMessageBox.Question)
        box.setTextFormat(Qt.PlainText)
        box.setText(
            i18n.tr(
                "文件里有 {n} 条路径级条目，本机找不到对应文件。\n这类条目导入后不会生效（常见于从另一台机器分享的名单）。",
                n=audit.stale_count,
            )
        )
        box.setInformativeText(
            escape_qt_text("\n".join(audit.missing[:5]) + ("\n…" if audit.stale_count > 5 else ""))
        )
        skip_button = box.addButton(i18n.tr("跳过失效条目"), QMessageBox.AcceptRole)
        all_button = box.addButton(i18n.tr("全部导入"), QMessageBox.ActionRole)
        box.addButton(i18n.tr("取消"), QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is skip_button:
            return "skip"
        if clicked is all_button:
            return "all"
        return "cancel"
