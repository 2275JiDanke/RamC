"""rule_wizard.py - 建规则向导（v0.55.0，批次 AP36）。

三步走：
  1. 选起点：空白规则，或从内置模板（含 vLLM / llama.cpp / Forge / Continue 等）预填；
  2. 填匹配条件：进程名、父进程、发布者、安装路径、命令行关键字、通配符、MCP；
  3. 验证与冲突预检：用一条假想进程试算是否命中这条新规则，同时列出与现有规则
     可能重叠的地方；确认后保存。

仍然是普通 RuleDialog 同构的 dict 产物，保存链路复用 SettingsRulesMixin._save_new_rule，
所以不会引入第二套配置写入逻辑。
"""

from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.config.rules_store import ALERT_MB_MAX
from ..core.matcher import match_reason
from ..core.rule_check import check_process
from ..core.rule_conflict import find_conflicts, format_conflicts
from ..core.rule_templates import TEMPLATES
from . import tokens as tk
from .components import Switch, divider
from .rule_condition_text import mcp_toggle_hint, mcp_toggle_label
from .safe_text import escape_qt_text


def _parse_list(text: str) -> List[str]:
    return [part.strip().lower() for part in text.replace("，", ",").split(",") if part.strip()]


class RuleWizardDialog(QDialog):
    """三步建规则向导：选起点 → 填条件 → 试算与冲突预检。"""

    def __init__(
        self,
        rules: List[Dict[str, Any]],
        initial_process: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.rules = list(rules)
        self._initial_process = initial_process.strip()
        # 已经应用到表单的模板 id：回退第 1 步再前进时，用户没改选择就绝不能
        # 再次套模板覆盖第 2 步里手工修改过的条件。
        self._applied_template_id: str = ""
        self.setWindowTitle("建规则向导")
        self.setObjectName("AuiDialog")
        self.setMinimumSize(640, 520)
        self.resize(680, 580)

        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(12)

        self.lbl_step = QLabel("")
        self.lbl_step.setTextFormat(Qt.PlainText)
        self.lbl_step.setObjectName("ConsoleTitle")
        outer.addWidget(self.lbl_step)
        self.lbl_step_desc = QLabel("")
        self.lbl_step_desc.setTextFormat(Qt.PlainText)
        self.lbl_step_desc.setObjectName("CardDesc")
        self.lbl_step_desc.setWordWrap(True)
        outer.addWidget(self.lbl_step_desc)
        outer.addWidget(divider())

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_start_page())
        self.stack.addWidget(self._build_form_page())
        self.stack.addWidget(self._build_verify_page())
        outer.addWidget(self.stack, 1)

        self.lbl_error = QLabel("")
        self.lbl_error.setTextFormat(Qt.PlainText)
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(f"color: {token.warning};")
        self.lbl_error.hide()
        outer.addWidget(self.lbl_error)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(token.sp(8))
        self.btn_back = QPushButton("上一步")
        self.btn_back.setObjectName("Ghost")
        self.btn_back.setCursor(Qt.PointingHandCursor)
        self.btn_back.clicked.connect(self._go_back)
        self.btn_next = QPushButton("下一步")
        self.btn_next.setObjectName("Primary")
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.clicked.connect(self._go_next)
        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_back)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(self.btn_next)
        outer.addLayout(btn_row)

        if self._initial_process:
            self.edt_names.setText(self._initial_process.lower())
            self.edt_name.setText(self._initial_process.rsplit(".", 1)[0] or "自定义应用")
        self._sync_step()

    # ---------- 页面 1：起点 ----------
    def _build_start_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        tip = QLabel(
            "从一个内置模板开始，或选「空白规则」自己填。模板只是预填匹配条件，"
            "下一步和保存前都能改，不会直接写入配置。"
        )
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.list_start = QListWidget()
        self.list_start.setAlternatingRowColors(False)
        blank = QListWidgetItem("空白规则 —— 不使用模板，手动填写全部匹配条件")
        blank.setData(Qt.UserRole, "")
        self.list_start.addItem(blank)
        for template in TEMPLATES:
            item = QListWidgetItem(f"{i18n.tr(template.name)} —— {i18n.tr(template.summary)}")
            item.setData(Qt.UserRole, template.id)
            item.setToolTip(escape_qt_text(i18n.tr(template.match_hint)))
            self.list_start.addItem(item)
        self.list_start.setCurrentRow(0)
        self.list_start.itemDoubleClicked.connect(lambda _item: self._go_next())
        layout.addWidget(self.list_start, 1)
        return page

    # ---------- 页面 2：条件 ----------
    def _build_form_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        self.edt_name = QLineEdit()
        self.edt_name.setPlaceholderText("例如 MyAgent")
        self.edt_vendor = QLineEdit()
        self.edt_vendor.setPlaceholderText("自定义")
        self.edt_names = QLineEdit()
        self.edt_names.setPlaceholderText("myagent.exe, helper.exe")
        self.edt_parents = QLineEdit()
        self.edt_parents.setPlaceholderText("父进程名，如 cursor.exe")
        self.edt_publishers = QLineEdit()
        self.edt_publishers.setPlaceholderText("发布者 / 公司名，如 Microsoft")
        self.edt_exe = QLineEdit()
        self.edt_exe.setPlaceholderText("安装路径关键字，如 doubao")
        self.edt_keywords = QLineEdit()
        self.edt_keywords.setPlaceholderText("my-agent serve, myagent")
        self.edt_patterns = QLineEdit()
        self.edt_patterns.setPlaceholderText("*mcp-server*, *@modelcontextprotocol/*")
        self.edt_excludes = QLineEdit()
        self.edt_excludes.setPlaceholderText("命中则整条规则失效，如 some-other-tool")

        form.addRow("显示名称", self.edt_name)
        form.addRow("厂商 / 备注", self.edt_vendor)
        form.addRow("进程名", self.edt_names)
        form.addRow("父进程名", self.edt_parents)
        form.addRow("发布者", self.edt_publishers)
        form.addRow("安装路径关键字", self.edt_exe)
        form.addRow("命令行关键字", self.edt_keywords)
        form.addRow("命令行通配符", self.edt_patterns)
        form.addRow("排除关键字", self.edt_excludes)
        layout.addLayout(form)

        switches = QHBoxLayout()
        switches.setSpacing(18)
        self.chk_mcp = Switch(False)
        self.chk_children = Switch(True)
        mcp_box = QVBoxLayout()
        mcp_box.setSpacing(2)
        mcp_label = QLabel(mcp_toggle_label())
        mcp_label.setTextFormat(Qt.PlainText)
        mcp_box.addWidget(mcp_label)
        mcp_hint = QLabel(mcp_toggle_hint())
        mcp_hint.setTextFormat(Qt.PlainText)
        mcp_hint.setObjectName("Hint")
        mcp_box.addWidget(mcp_hint)
        child_box = QVBoxLayout()
        child_box.setSpacing(2)
        child_box.addWidget(QLabel("合并子进程"))
        child_hint = QLabel("该应用派生的渲染器 / 辅助服务并入同一条规则")
        child_hint.setObjectName("Hint")
        child_box.addWidget(child_hint)
        switches.addWidget(self.chk_mcp)
        switches.addLayout(mcp_box, 1)
        switches.addWidget(self.chk_children)
        switches.addLayout(child_box, 1)
        layout.addLayout(switches)

        limit_row = QHBoxLayout()
        limit_row.addWidget(QLabel("单个应用限值"))
        self.spin_limit = QSpinBox()
        self.spin_limit.setRange(0, ALERT_MB_MAX)
        self.spin_limit.setSingleStep(100)
        self.spin_limit.setSuffix(" MB")
        self.spin_limit.setSpecialValueText("跟随默认")
        self.spin_limit.setValue(0)
        self.spin_limit.setToolTip("超过这个占用（MB）就弹提醒；0 = 跟随设置页默认值")
        limit_row.addWidget(self.spin_limit)
        limit_row.addStretch(1)
        layout.addLayout(limit_row)

        note = QLabel("各项条件之间是「或」关系；通用宿主（node / python）请只用命令行类条件。")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        return page

    # ---------- 页面 3：验证 ----------
    def _build_verify_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)

        tip = QLabel("输入一条假想进程，实时看新规则会不会命中；下方同时预检与现有规则的重叠。")
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        self.edt_test_name = QLineEdit()
        self.edt_test_name.setPlaceholderText("Doubao.exe")
        self.edt_test_cmd = QLineEdit()
        self.edt_test_cmd.setPlaceholderText("可选，完整命令行或其中一段")
        self.edt_test_exe = QLineEdit()
        self.edt_test_exe.setPlaceholderText("可选，如 C:\\Program Files\\Doubao\\app")
        self.edt_test_parent = QLineEdit()
        self.edt_test_parent.setPlaceholderText("可选，父进程名")
        self.edt_test_publisher = QLineEdit()
        self.edt_test_publisher.setPlaceholderText("可选，发布者")
        form.addRow("进程名", self.edt_test_name)
        form.addRow("命令行", self.edt_test_cmd)
        form.addRow("可执行路径", self.edt_test_exe)
        form.addRow("父进程名", self.edt_test_parent)
        form.addRow("发布者", self.edt_test_publisher)
        layout.addLayout(form)

        self.lbl_preview = QLabel()
        self.lbl_preview.setWordWrap(True)
        self.lbl_preview.setTextFormat(Qt.PlainText)
        self.lbl_preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_preview.setMinimumHeight(56)
        layout.addWidget(self.lbl_preview)

        conflict_title = QLabel("冲突预检")
        conflict_title.setObjectName("CardTitle")
        layout.addWidget(conflict_title)
        self.lbl_conflicts = QLabel()
        self.lbl_conflicts.setWordWrap(True)
        self.lbl_conflicts.setTextFormat(Qt.PlainText)
        self.lbl_conflicts.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.lbl_conflicts)
        layout.addStretch(1)

        for editor in (
            self.edt_test_name,
            self.edt_test_cmd,
            self.edt_test_exe,
            self.edt_test_parent,
            self.edt_test_publisher,
        ):
            editor.textChanged.connect(self._refresh_verify)
        return page

    # ---------- 数据 ----------
    def _apply_template(self, template_id: str) -> None:
        if not template_id:
            return
        template = next((item for item in TEMPLATES if item.id == template_id), None)
        if template is None:
            return
        rule = template.to_rule()
        self.edt_name.setText(str(rule.get("name", "")))
        self.edt_vendor.setText(str(rule.get("vendor", "")))
        self.edt_names.setText(", ".join(rule.get("process_names", [])))
        self.edt_parents.setText(", ".join(rule.get("parent_names", [])))
        self.edt_publishers.setText(", ".join(rule.get("publishers", [])))
        self.edt_exe.setText(", ".join(rule.get("exe_keywords", [])))
        self.edt_keywords.setText(", ".join(rule.get("cmdline_keywords", [])))
        self.edt_patterns.setText(", ".join(rule.get("cmdline_patterns", [])))
        self.edt_excludes.setText(", ".join(rule.get("exclude_keywords", [])))
        self.chk_mcp.setChecked(bool(rule.get("mcp", False)), animate=False)
        self.chk_children.setChecked(bool(rule.get("include_children", True)), animate=False)

    def values(self) -> Dict[str, Any]:
        return {
            "name": self.edt_name.text().strip() or "自定义应用",
            "vendor": self.edt_vendor.text().strip() or "自定义",
            "process_names": _parse_list(self.edt_names.text()),
            "parent_names": _parse_list(self.edt_parents.text()),
            "publishers": _parse_list(self.edt_publishers.text()),
            "exe_keywords": _parse_list(self.edt_exe.text()),
            "cmdline_keywords": _parse_list(self.edt_keywords.text()),
            "cmdline_patterns": _parse_list(self.edt_patterns.text()),
            "exclude_keywords": _parse_list(self.edt_excludes.text()),
            "mcp": self.chk_mcp.isChecked(),
            "enabled": True,
            "include_children": self.chk_children.isChecked(),
            "alert_mb": int(self.spin_limit.value()),
        }

    def _has_condition(self) -> bool:
        values = self.values()
        return bool(
            values["process_names"]
            or values["parent_names"]
            or values["publishers"]
            or values["exe_keywords"]
            or values["cmdline_keywords"]
            or values["cmdline_patterns"]
            or values["mcp"]
        )

    # ---------- 导航 ----------
    def _go_back(self) -> None:
        index = self.stack.currentIndex()
        if index > 0:
            self.stack.setCurrentIndex(index - 1)
            self.lbl_error.hide()
            self._sync_step()

    def _go_next(self) -> None:
        index = self.stack.currentIndex()
        if index == 0:
            item = self.list_start.currentItem()
            template_id = str(item.data(Qt.UserRole)) if item is not None else ""
            if template_id != self._applied_template_id:
                self._apply_template(template_id)
                self._applied_template_id = template_id
            self.stack.setCurrentIndex(1)
            self.lbl_error.hide()
            self._sync_step()
            return
        if index == 1:
            if not self.edt_name.text().strip():
                self._show_error("请填写显示名称。")
                return
            if not self._has_condition():
                self._show_error(
                    "至少填写一个匹配条件：进程名、父进程名、发布者、安装路径、"
                    "命令行关键字、通配符，或打开 MCP 识别。"
                )
                return
            self.stack.setCurrentIndex(2)
            self.lbl_error.hide()
            self._sync_step()
            self._refresh_verify()
            return
        self.accept()

    def _show_error(self, message: str) -> None:
        self.lbl_error.setText(i18n.tr(message))
        self.lbl_error.show()

    def _sync_step(self) -> None:
        index = self.stack.currentIndex()
        titles = (
            "第 1 / 3 步 · 选择起点",
            "第 2 / 3 步 · 填写匹配条件",
            "第 3 / 3 步 · 试算与冲突预检",
        )
        descs = (
            "可以先用内置模板把常见工具的条件填好，也可以从空白规则开始。",
            "多项用英文逗号分隔；所有条件之间是「或」，排除关键字命中则整条规则失效。",
            "试算只读，不会启动或结束任何进程；保存前还会再确认一次冲突。",
        )
        self.lbl_step.setText(i18n.tr(titles[index]))
        self.lbl_step_desc.setText(i18n.tr(descs[index]))
        self.btn_back.setEnabled(index > 0)
        self.btn_next.setText(i18n.tr("保存规则") if index == 2 else i18n.tr("下一步"))

    # ---------- 验证 ----------
    def _refresh_verify(self) -> None:
        if self.stack.currentIndex() != 2:
            return
        token = tk.current()
        values = self.values()
        name = self.edt_test_name.text()
        cmd = self.edt_test_cmd.text()
        exe = self.edt_test_exe.text()
        parent = self.edt_test_parent.text()
        publisher = self.edt_test_publisher.text()
        if not any(part.strip() for part in (name, cmd, exe, parent, publisher)):
            self.lbl_preview.setStyleSheet(f"color: {token.text_dim};")
            self.lbl_preview.setText(i18n.tr("输入一条假想进程后，这里会显示新规则的命中结果。"))
        else:
            direct = match_reason(
                values,
                name.strip().lower(),
                cmd.strip().lower(),
                exe.strip().lower(),
                parent.strip().lower(),
                publisher.strip().lower(),
            )
            if direct:
                self.lbl_preview.setStyleSheet(f"color: {token.accent};")
                self.lbl_preview.setText(
                    i18n.tr("新规则「{name}」会命中：{reason}", name=values["name"], reason=direct)
                )
            else:
                existing = check_process(self.rules, name, cmd, exe, parent, publisher)
                if existing.hit:
                    self.lbl_preview.setStyleSheet(f"color: {token.warning};")
                    self.lbl_preview.setText(
                        i18n.tr(
                            "新规则不会命中；该进程目前由现有规则「{rule}」命中（{reason}）。新规则排在最后，可能需要上移。",
                            rule=existing.rule_name,
                            reason=existing.reason,
                        )
                    )
                else:
                    self.lbl_preview.setStyleSheet(f"color: {token.text_dim};")
                    self.lbl_preview.setText(
                        i18n.tr("新规则不会命中这条示例，也不会归到任何现有规则。")
                    )

        conflicts = find_conflicts(values, self.rules)
        if conflicts:
            self.lbl_conflicts.setStyleSheet(f"color: {token.warning};")
            self.lbl_conflicts.setText(i18n.translate_text(format_conflicts(conflicts, limit=4)))
        else:
            self.lbl_conflicts.setStyleSheet(f"color: {token.accent};")
            self.lbl_conflicts.setText(i18n.tr("没有发现与现有规则明显重叠的地方。"))
