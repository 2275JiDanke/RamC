"""rule_tester.py - 「试算匹配」对话框：拿一条假想进程问规则会不会命中。"""

from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from ..core import i18n
from ..core.file_version import read_company_name
from ..core.rule_check import check_process
from . import tokens as tk
from .components import divider


class RuleTesterDialog(QDialog):
    """输入进程名 / 命令行，实时显示会归到哪个 Agent、为什么。"""

    def __init__(self, rules: List[Dict[str, Any]], parent=None) -> None:
        super().__init__(parent)
        self.rules = rules
        self.setWindowTitle("试算规则命中")
        self.setObjectName("AuiDialog")
        self.setMinimumWidth(520)

        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(12)

        title = QLabel("这条规则能命中吗")
        title.setObjectName("ConsoleTitle")
        outer.addWidget(title)
        note = QLabel(
            "输入一个进程名或命令行，按当前规则顺序试算归属；只读，不会改动规则或清理任何进程。"
        )
        note.setObjectName("CardDesc")
        note.setWordWrap(True)
        outer.addWidget(note)
        outer.addWidget(divider())

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)

        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("Doubao.exe")
        self.edt_name.setToolTip("按进程名精确匹配，必须带 .exe 后缀")
        self.edt_cmd = QLineEdit()
        self.edt_cmd.setPlaceholderText(r"C:\...\Doubao.exe --type=renderer")
        self.edt_cmd.setToolTip("关键字按词边界匹配；这里可以粘贴任务管理器里的完整命令行")
        self.edt_exe = QLineEdit()
        self.edt_exe.setPlaceholderText("可选，如 C:\\Program Files\\Doubao\\app")
        self.edt_exe.setToolTip("安装路径关键字只匹配这一段，不是整个命令行")
        self.edt_parent = QLineEdit()
        self.edt_parent.setPlaceholderText("可选，父进程名，如 cursor.exe")
        self.edt_parent.setToolTip("用于验证「父进程名」通道：输入启动它的进程名")
        self.edt_publisher = QLineEdit()
        self.edt_publisher.setPlaceholderText("可选，发布者，如 Microsoft Corporation")
        self.edt_publisher.setToolTip(
            "用于验证「发布者」通道；填了可执行路径后失焦会自动尝试读取 CompanyName"
        )

        form.addRow("进程名", self.edt_name)
        form.addRow("命令行", self.edt_cmd)
        form.addRow("可执行路径", self.edt_exe)
        form.addRow("父进程名", self.edt_parent)
        form.addRow("发布者", self.edt_publisher)
        outer.addLayout(form)

        self.lbl_result = QLabel()
        self.lbl_result.setWordWrap(True)
        self.lbl_result.setTextFormat(Qt.PlainText)
        self.lbl_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_result.setMinimumHeight(token.sp(66))
        outer.addWidget(self.lbl_result)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        for editor in (
            self.edt_name,
            self.edt_cmd,
            self.edt_exe,
            self.edt_parent,
            self.edt_publisher,
        ):
            editor.textChanged.connect(self._render)
        self.edt_exe.editingFinished.connect(self._fill_publisher)
        self._render()

    def _fill_publisher(self) -> None:
        if self.edt_publisher.text().strip():
            return
        publisher = read_company_name(self.edt_exe.text().strip())
        if publisher:
            self.edt_publisher.setText(publisher)

    def _render(self) -> None:
        token = tk.current()
        name = self.edt_name.text()
        cmdline = self.edt_cmd.text()
        exe = self.edt_exe.text()
        parent = self.edt_parent.text()
        publisher = self.edt_publisher.text()
        if not any((name.strip(), cmdline.strip(), exe.strip(), parent.strip(), publisher.strip())):
            self.lbl_result.setStyleSheet(f"color: {token.text_dim};")
            self.lbl_result.setText(
                i18n.tr("输入进程名、命令行、路径、父进程名或发布者后，这里会实时给出命中结果。")
            )
            return

        result = check_process(self.rules, name, cmdline, exe, parent, publisher)
        if result.hit:
            lines = [
                i18n.tr("会归到「{rule}」", rule=result.rule_name),
                i18n.tr("依据：{reason}", reason=i18n.translate_text(str(result.reason))),
            ]
            if result.keep_hint:
                lines.append(
                    i18n.tr(
                        "但该进程默认标记为「保留」：{hint}，不会进入一键优化。",
                        hint=i18n.translate_text(str(result.keep_hint)),
                    )
                )
                self.lbl_result.setStyleSheet(f"color: {token.warning};")
            else:
                lines.append(i18n.tr("清理时它会被计入可回收工作集。"))
                self.lbl_result.setStyleSheet(f"color: {token.accent};")
            self.lbl_result.setText("\n".join(lines))
            return

        if result.disabled_rule_name:
            self.lbl_result.setStyleSheet(f"color: {token.warning};")
            self.lbl_result.setText(
                i18n.tr(
                    "不会归到任何 Agent：只命中了已禁用规则「{rule}」\n依据：{reason}\n在规则表勾选「启用」后再试一次。",
                    rule=result.disabled_rule_name,
                    reason=i18n.translate_text(str(result.disabled_reason)),
                )
            )
            return

        self.lbl_result.setStyleSheet(f"color: {token.text_dim};")
        self.lbl_result.setText(
            i18n.tr(
                "不会命中任何 Agent。\n检查进程名是否带 .exe；命令行关键字是否被更长的单词包住（如 trae 不会命中 traefik）；通配符是否整条命令行匹配；父进程名 / 发布者是否填写；或该 Agent 已被规则里的排除关键字挡掉。"
            )
        )
