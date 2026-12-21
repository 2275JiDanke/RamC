"""rule_dialog.py - 添加 / 编辑 Agent 规则的对话框。

从 settings.py 拆出来：这个对话框有独立的自校验与取值逻辑，
和设置页只通过 `values()` 交互，放在一起会让设置页越写越长。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from ..core import i18n
from ..core.config.rules_store import ALERT_MB_MAX
from .components import Switch, divider
from .error_guidance import with_next_step


class RuleDialog(QDialog):
    """添加 / 编辑 Agent 规则。"""

    def __init__(self, rule: Optional[Dict[str, Any]] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Agent 规则")
        self.setObjectName("AuiDialog")
        self.setMinimumWidth(440)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(14)

        title = QLabel("自定义 Agent")
        title.setObjectName("ConsoleTitle")
        outer.addWidget(title)
        note = QLabel(
            "进程名、父进程、发布者、安装路径、命令行关键字、通配符与 MCP 只要命中任意一项即归属；"
            "多项用英文逗号分隔。"
        )
        note.setObjectName("CardDesc")
        note.setWordWrap(True)
        outer.addWidget(note)
        outer.addWidget(divider())

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.edt_name = QLineEdit(rule.get("name", "") if rule else "")
        self.edt_name.setPlaceholderText("例如 MyAgent")
        self._default_vendor = i18n.tr("自定义")
        self.edt_vendor = QLineEdit(
            rule.get("vendor", "") if rule else self._default_vendor
        )
        names = ", ".join(rule.get("process_names", [])) if rule else ""
        exe_keywords = ", ".join(rule.get("exe_keywords", [])) if rule else ""
        keywords = ", ".join(rule.get("cmdline_keywords", [])) if rule else ""
        excludes = ", ".join(rule.get("exclude_keywords", [])) if rule else ""
        parents = ", ".join(rule.get("parent_names", [])) if rule else ""
        publishers = ", ".join(rule.get("publishers", [])) if rule else ""
        patterns = ", ".join(rule.get("cmdline_patterns", [])) if rule else ""
        self.edt_names = QLineEdit(names)
        self.edt_names.setPlaceholderText("myagent.exe, helper.exe")
        self.edt_parents = QLineEdit(parents)
        self.edt_parents.setPlaceholderText("父进程名，如 cursor.exe")
        self.edt_parents.setToolTip("由该父进程启动的进程会归属本条规则；适合扩展宿主类子进程")
        self.edt_publishers = QLineEdit(publishers)
        self.edt_publishers.setPlaceholderText("发布者 / 公司名，如 Microsoft")
        self.edt_publishers.setToolTip(
            "读取 exe 版本资源的 CompanyName 做包含匹配；留空则不查发布者，"
            "有发布者规则时扫描会按 exe 路径缓存读取结果"
        )
        self.edt_exe = QLineEdit(exe_keywords)
        self.edt_exe.setPlaceholderText("安装路径关键字，如 doubao")
        self.edt_exe.setToolTip("命中可执行文件路径即归属；适合装在任意目录、进程名多变的 Chromium 类应用")
        self.edt_keywords = QLineEdit(keywords)
        self.edt_keywords.setPlaceholderText("my-agent serve, myagent")
        self.edt_patterns = QLineEdit(patterns)
        self.edt_patterns.setPlaceholderText("*mcp-server*, *@modelcontextprotocol/*")
        self.edt_patterns.setToolTip("对整条命令行做通配符匹配（* 匹配任意字符，? 匹配单个字符），不区分大小写")
        self.edt_excludes = QLineEdit(excludes)
        self.edt_excludes.setPlaceholderText("命中则整条规则失效，如 some-other-tool")
        self.chk_enabled = Switch(rule.get("enabled", True) if rule else True)
        self.chk_children = Switch(rule.get("include_children", True) if rule else True)
        self.chk_children.setToolTip("把该 Agent 派生的子进程（渲染器、辅助服务）并入同一条规则")
        self.chk_mcp = Switch(bool(rule.get("mcp", False)) if rule else False)
        self.chk_mcp.setToolTip("命令行带 @modelcontextprotocol/、mcp-server、mcp_server、fastmcp 等标记时归属")
        self.spin_limit = QSpinBox()
        self.spin_limit.setRange(0, ALERT_MB_MAX)
        self.spin_limit.setSingleStep(100)
        self.spin_limit.setSuffix(" MB")
        self.spin_limit.setSpecialValueText("跟随默认")
        self.spin_limit.setValue(int(rule.get("alert_mb", 0) or 0) if rule else 0)
        self.spin_limit.setToolTip(
            "这条 Agent 自己的内存限值：超过就弹提醒（不看 CPU 是否空闲）；"
            "0 = 跟随设置页「单 Agent 限值提醒」的默认值"
        )

        form.addRow("显示名称", self.edt_name)
        form.addRow("厂商 / 备注", self.edt_vendor)
        form.addRow("进程名", self.edt_names)
        form.addRow("父进程名", self.edt_parents)
        form.addRow("发布者", self.edt_publishers)
        form.addRow("安装路径关键字", self.edt_exe)
        form.addRow("命令行关键字", self.edt_keywords)
        form.addRow("命令行通配符", self.edt_patterns)
        form.addRow("排除关键字", self.edt_excludes)
        form.addRow("启用", self.chk_enabled)
        form.addRow("合并子进程", self.chk_children)
        form.addRow("识别 MCP 服务器", self.chk_mcp)
        form.addRow("限值 MB", self.spin_limit)
        outer.addLayout(form)

        hint = QLabel("通用宿主（node、python）建议只填命令行关键字，避免把所有同类进程误判为 Agent。")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存")
        buttons.button(QDialogButtonBox.Ok).setObjectName("Primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self.edt_name.text().strip():
            QMessageBox.warning(self, "校验失败", with_next_step("请填写显示名称。", "rule_invalid"))
            return
        if not (
            self.edt_names.text().strip()
            or self.edt_parents.text().strip()
            or self.edt_publishers.text().strip()
            or self.edt_exe.text().strip()
            or self.edt_keywords.text().strip()
            or self.edt_patterns.text().strip()
            or self.chk_mcp.isChecked()
        ):
            QMessageBox.warning(
                self,
                "校验失败",
                with_next_step(
                    "进程名、父进程名、发布者、安装路径、命令行关键字、通配符至少填写一项，或打开 MCP 识别。",
                    "rule_invalid",
                ),
            )
            return
        self.accept()

    def values(self) -> Dict[str, Any]:
        def parse_list(text: str) -> List[str]:
            return [part.strip().lower() for part in text.split(",") if part.strip()]

        vendor_text = self.edt_vendor.text().strip()
        if not vendor_text or vendor_text == i18n.tr("自定义"):
            vendor_text = "自定义"
        return {
            "name": self.edt_name.text().strip(),
            "vendor": vendor_text,
            "process_names": parse_list(self.edt_names.text()),
            "parent_names": parse_list(self.edt_parents.text()),
            "publishers": parse_list(self.edt_publishers.text()),
            "exe_keywords": parse_list(self.edt_exe.text()),
            "cmdline_keywords": parse_list(self.edt_keywords.text()),
            "cmdline_patterns": parse_list(self.edt_patterns.text()),
            "exclude_keywords": parse_list(self.edt_excludes.text()),
            "mcp": self.chk_mcp.isChecked(),
            "enabled": self.chk_enabled.isChecked(),
            "include_children": self.chk_children.isChecked(),
            "alert_mb": int(self.spin_limit.value()),
        }
