"""
settings_dialogs.py - 设置页里的独立对话框

从 settings.py 拆出的第二块。这里的对话框只认 Config 与父窗口，不读写
SettingsPage 的内部状态，所以能整段搬走而不牵动页面逻辑。

settings.py 仍然按原名导出 CleanupSkipDialog，测试里的
`from app.ui.settings import CleanupSkipDialog` 不需要改。
"""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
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
from ..core.config import Config
from .error_guidance import with_next_step
from .safe_text import button_text, escape_qt_text


class CleanupSkipDialog(QDialog):
    """逐条管理「一键优化跳过名单」：搜索、移出选中、全部恢复。"""

    changed = Signal()

    def __init__(self, config: Config, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("管理一键优化跳过名单")
        self.setObjectName("AuiDialog")
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("一键优化跳过名单")
        title.setObjectName("ConsoleTitle")
        layout.addWidget(title)
        hint = QLabel("这里只影响「一键优化」；手动勾选后点「清理选中」始终有效。")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("搜索名称、厂商、进程名或规则 id")
        self.edt_search.setClearButtonEnabled(True)
        self.edt_search.textChanged.connect(self._apply_filter)
        layout.addWidget(self.edt_search)

        self.list_items = QListWidget()
        self.list_items.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list_items.itemDoubleClicked.connect(lambda _item: self._remove_selected())
        layout.addWidget(self.list_items, 1)

        self.lbl_status = QLabel()
        self.lbl_status.setObjectName("Hint")
        layout.addWidget(self.lbl_status)

        row = QHBoxLayout()
        self.btn_remove = QPushButton("移出选中")
        self.btn_remove.setObjectName("Soft")
        self.btn_remove.clicked.connect(self._remove_selected)
        row.addWidget(self.btn_remove)
        self.btn_clear = QPushButton("全部恢复")
        self.btn_clear.setObjectName("Soft")
        self.btn_clear.clicked.connect(self._clear_all)
        row.addWidget(self.btn_clear)
        self.btn_expire = QPushButton(i18n.tr("恢复已到期"))
        self.btn_expire.setObjectName("Soft")
        self.btn_expire.setToolTip(i18n.tr("按时间恢复：把已经到期的限时跳过移出名单并落盘"))
        self.btn_expire.clicked.connect(self._restore_expired)
        row.addWidget(self.btn_expire)
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

        self._last_expired: list[str] = []
        self._reload()

    def _reload(self) -> None:
        self.list_items.clear()
        expired = self.config.expire_cleanup_skips()
        self._last_expired = list(expired)
        ids = self.config.cleanup_skip_ids()
        has_timed = False
        for rule_id in ids:
            rule = self.config.get_rule(rule_id) or {}
            name = str(rule.get("name") or rule_id)
            vendor = str(rule.get("vendor") or "")
            process_names = rule.get("process_names", [])
            process = (
                ", ".join(str(name) for name in process_names)
                if isinstance(process_names, list)
                else ""
            )
            detail = " · ".join(part for part in (vendor, process) if part)
            label = f"{name}  ({rule_id})"
            if detail:
                label += f"  —  {detail}"
            until = self.config.cleanup_skip_until(rule_id)
            expiry_tip = i18n.tr("永久有效")
            if until is not None:
                has_timed = True
                expire = time.strftime("%Y-%m-%d %H:%M", time.localtime(until))
                label += "  —  " + i18n.tr("限时，{when} 自动恢复", when=expire)
                expiry_tip = i18n.tr("到期自动恢复：{when}", when=expire)
            else:
                label += "  —  " + i18n.tr("永久有效")
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, rule_id)
            item.setData(Qt.UserRole + 1, f"{name} {vendor} {process} {rule_id}".lower())
            item.setToolTip(
                escape_qt_text(
                    f"规则 id：{rule_id}\n厂商：{vendor or '—'}\n进程名：{process or '—'}\n{expiry_tip}"
                )
            )
            self.list_items.addItem(item)
        self._apply_filter()
        if expired:
            restored = i18n.tr("已按时间自动恢复 {n} 个到期的跳过项", n=len(expired))
            if ids:
                self.lbl_status.setText(self.lbl_status.text() + " · " + restored)
            else:
                self.lbl_status.setText(restored)
        self.btn_remove.setEnabled(bool(ids))
        self.btn_clear.setEnabled(bool(ids))
        self.btn_expire.setEnabled(has_timed)

    def _apply_filter(self) -> None:
        query = self.edt_search.text().strip().lower()
        visible = 0
        for row in range(self.list_items.count()):
            item = self.list_items.item(row)
            haystack = str(item.data(Qt.UserRole + 1) or "")
            hidden = bool(query) and query not in haystack
            item.setHidden(hidden)
            if not hidden:
                visible += 1
        total = self.list_items.count()
        if total:
            text = i18n.tr("共 {total} 个", total=total)
            if query:
                text += i18n.tr(
                    "，按「{query}」显示 {n} 个", query=self.edt_search.text().strip(), n=visible
                )
            self.lbl_status.setText(text)
        else:
            self.lbl_status.setText(i18n.tr("当前没有跳过任何应用；可在记录页的清理建议里加入。"))

    def _remove_selected(self) -> None:
        selected = self.list_items.selectedItems()
        if not selected:
            QMessageBox.information(self, i18n.tr("提示"), i18n.tr("请先选择要移出名单的应用。"))
            return
        removed = 0
        failures: list[str] = []
        for item in selected:
            rule_id = str(item.data(Qt.UserRole) or "")
            if self.config.set_cleanup_skip(rule_id, False):
                removed += 1
            else:
                failures.append(rule_id)
        self._reload()
        if removed:
            self.changed.emit()
            self.lbl_status.setText(
                i18n.tr(
                    "已移出 {removed} 个；其余 {rest} 个仍跳过一键优化。",
                    removed=removed,
                    rest=self.list_items.count(),
                )
            )
        if failures:
            QMessageBox.warning(
                self,
                i18n.tr("部分未移出"),
                escape_qt_text(
                    with_next_step(
                        i18n.tr("以下规则移出失败（可能已被删除或写盘失败）：\n")
                        + "\n".join(failures),
                        "save_failed",
                    )
                ),
            )

    def _restore_expired(self) -> None:
        """按时间恢复：只移出已经到期的限时跳过，不影响永久 / 未到期项。"""
        if not self._last_expired:
            self._reload()
        expired = list(self._last_expired)
        if not expired:
            self.lbl_status.setText(i18n.tr("没有已到期的限时跳过项"))
            return
        self._reload()
        self.changed.emit()
        self.lbl_status.setText(i18n.tr("已按时间恢复 {n} 个到期的跳过项", n=len(expired)))

    def _clear_all(self) -> None:
        ids = self.config.cleanup_skip_ids()
        if not ids:
            return
        if (
            QMessageBox.question(
                self,
                "全部恢复",
                escape_qt_text(i18n.tr("确定恢复全部 {n} 个应用的一键优化清理？", n=len(ids))),
            )
            != QMessageBox.Yes
        ):
            return
        if self.config.clear_cleanup_skips():
            self._reload()
            self.changed.emit()
            self.lbl_status.setText(i18n.tr("已恢复全部应用的一键优化清理。"))
        else:
            QMessageBox.warning(
                self,
                i18n.tr("失败"),
                with_next_step(i18n.tr("清空跳过名单失败，请稍后重试。"), "save_failed"),
            )


class ProtectListDialog(QDialog):
    """保护名单（v0.50.0）：硬保护只读，用户追加项可加可删。

    为什么不能删硬保护：把 lsass、DWM 或反作弊从名单里移出去并不会「更彻底」，
    只会让下一次清理把登录会话、桌面合成或游戏反作弊打崩。所以这里只展示数量，
    不提供编辑入口。
    """

    changed = Signal()

    def __init__(self, config: Config, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("管理保护名单")
        self.resize(560, 460)

        from ..core.memory import HARD_PROTECTED_NAMES

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("保护名单")
        title.setObjectName("ConsoleTitle")
        layout.addWidget(title)

        hint = QLabel(
            f"这些进程在任何清理路径下都会被跳过。另有 {len(HARD_PROTECTED_NAMES)} 个"
            "系统关键进程（登录会话、桌面合成、安全软件、反作弊、数据库与编译工具）"
            "由程序硬保护，不可移除——清理它们省下的几十 MB 远小于掉帧、重扫或误判的代价。"
        )
        hint.setTextFormat(Qt.PlainText)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("进程名，例如 ollama.exe（不区分大小写）")
        self.edt_name.setClearButtonEnabled(True)
        self.edt_name.returnPressed.connect(self._add_name)
        add_row.addWidget(self.edt_name, 1)
        self.btn_add = QPushButton("添加")
        self.btn_add.setObjectName("Soft")
        self.btn_add.clicked.connect(self._add_name)
        add_row.addWidget(self.btn_add)
        layout.addLayout(add_row)

        self.list_items = QListWidget()
        self.list_items.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list_items.itemDoubleClicked.connect(lambda _item: self._remove_selected())
        layout.addWidget(self.list_items, 1)

        self.lbl_status = QLabel()
        self.lbl_status.setTextFormat(Qt.PlainText)
        self.lbl_status.setObjectName("Hint")
        layout.addWidget(self.lbl_status)

        row = QHBoxLayout()
        self.btn_remove = QPushButton("移出选中")
        self.btn_remove.setObjectName("Soft")
        self.btn_remove.clicked.connect(self._remove_selected)
        row.addWidget(self.btn_remove)
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

        self._reload()

    def _reload(self) -> None:
        self.list_items.clear()
        names = self.config.protected_process_names()
        for name in names:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            self.list_items.addItem(item)
        self.lbl_status.setText(
            i18n.tr("自定义保护 {n} 个；为空时只按内置保护名单跳过。", n=len(names))
        )

    def _add_name(self) -> None:
        name = self.edt_name.text().strip().lower()
        if not name:
            return
        from ..core.memory import HARD_PROTECTED_NAMES

        names = self.config.protected_process_names()
        if name in HARD_PROTECTED_NAMES:
            self.lbl_status.setText(
                i18n.tr("「{name}」已在硬保护名单里，无需重复添加。", name=name)
            )
            self.edt_name.clear()
            return
        if name in names:
            self.lbl_status.setText(i18n.tr("「{name}」已在名单里。", name=name))
            self.edt_name.clear()
            return
        if self.config.set_protected_process_names(names + [name]):
            self.edt_name.clear()
            self._reload()
            self.changed.emit()
        else:
            QMessageBox.warning(
                self,
                i18n.tr("保存失败"),
                with_next_step(i18n.tr("保护名单写盘失败，请稍后重试。"), "save_failed"),
            )

    def _remove_selected(self) -> None:
        selected = self.list_items.selectedItems()
        if not selected:
            QMessageBox.information(self, i18n.tr("提示"), i18n.tr("请先选择要移出的进程名。"))
            return
        drop = {str(item.data(Qt.UserRole) or "") for item in selected}
        keep = [name for name in self.config.protected_process_names() if name not in drop]
        if self.config.set_protected_process_names(keep):
            self._reload()
            self.changed.emit()
        else:
            QMessageBox.warning(
                self,
                i18n.tr("保存失败"),
                with_next_step(i18n.tr("保护名单写盘失败，请稍后重试。"), "save_failed"),
            )


class DiagnosticPreviewDialog(QDialog):
    """beta0.0.9（AP158）：诊断包导出前预览，允许取消不需要的成员。"""

    def __init__(self, items, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(i18n.tr("导出前预览诊断包"))
        self.setObjectName("AuiDialog")
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel(i18n.tr("即将包含的内容"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("ConsoleTitle")
        layout.addWidget(title)
        hint = QLabel(
            i18n.tr(
                "路径、用户名、主机名与密钥参数会默认脱敏。取消勾选的条目不会写入 zip；"
                "敏感内容仍可能出现在命令行特殊格式中，外发前请自行检查。"
            )
        )
        hint.setTextFormat(Qt.PlainText)
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        layout.addWidget(hint)

        self._checks: list[tuple[str, QCheckBox]] = []
        for item in items:
            flag = i18n.tr(" · 含路径 / 用户名（已脱敏）") if item.contains_paths else ""
            box = QCheckBox(
                f"{button_text(item.title)} ({button_text(item.name)}){button_text(flag)}"
            )
            box.setChecked(bool(item.default_include))
            box.setToolTip(escape_qt_text(item.description))
            box.toggled.connect(self._update_ok)
            self._checks.append((item.name, box))
            layout.addWidget(box)
            desc = QLabel(escape_qt_text(item.description))
            desc.setTextFormat(Qt.PlainText)
            desc.setWordWrap(True)
            desc.setObjectName("FieldDesc")
            layout.addWidget(desc)

        buttons = QHBoxLayout()
        self.btn_all = QPushButton(i18n.tr("全选"))
        self.btn_all.clicked.connect(lambda: self._set_all(True))
        self.btn_none = QPushButton(i18n.tr("全不选"))
        self.btn_none.clicked.connect(lambda: self._set_all(False))
        self.btn_cancel = QPushButton(i18n.tr("取消"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton(i18n.tr("导出所选内容"))
        self.btn_ok.setObjectName("Primary")
        self.btn_ok.clicked.connect(self._accept)
        buttons.addWidget(self.btn_all)
        buttons.addWidget(self.btn_none)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        layout.addLayout(buttons)
        self._update_ok()

    def _set_all(self, checked: bool) -> None:
        for _name, box in self._checks:
            box.setChecked(checked)
        self._update_ok()

    def _update_ok(self, *_args) -> None:
        if hasattr(self, "btn_ok"):
            self.btn_ok.setEnabled(any(box.isChecked() for _name, box in self._checks))

    def _accept(self) -> None:
        if not self.selected_names():
            return
        self.accept()

    def selected_names(self) -> list[str]:
        return [name for name, box in self._checks if box.isChecked()]
