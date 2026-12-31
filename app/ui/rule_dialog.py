"""rule_dialog.py - 添加 / 编辑 Agent 规则的对话框。

从 settings.py 拆出来：这个对话框有独立的自校验与取值逻辑，
和设置页只通过 `values()` 交互，放在一起会让设置页越写越长。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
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
from ..core.app_profiles import category_options, normalize_category
from ..core.config.rules_store import ALERT_MB_MAX
from .components import Switch, divider
from .error_guidance import with_next_step
from .rule_condition_text import mcp_toggle_hint, mcp_toggle_label
from .safe_text import escape_qt_text


class RuleDialog(QDialog):
    """添加 / 编辑 Agent 规则。"""

    def __init__(self, rule: Optional[Dict[str, Any]] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(i18n.tr("受管应用规则"))
        self.setObjectName("AuiDialog")
        self.setMinimumWidth(600)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(14)

        title = QLabel(i18n.tr("自定义受管应用"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("ConsoleTitle")
        outer.addWidget(title)
        note = QLabel(
            i18n.tr(
                "适用于 AI 工具、IDE、工程计算、设计创作等大内存应用；"
                "进程名、父进程、发布者、安装路径、命令行关键字、通配符与 MCP 命中任意一项即归属，"
                "多项用英文逗号分隔。"
            )
        )
        note.setTextFormat(Qt.PlainText)
        note.setObjectName("CardDesc")
        note.setWordWrap(True)
        outer.addWidget(note)
        outer.addWidget(divider())

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.edt_name = QLineEdit(rule.get("name", "") if rule else "")
        self.edt_name.setPlaceholderText(i18n.tr("例如 PyCharm / MyAgent"))
        self._default_vendor = i18n.tr("自定义")
        self.edt_vendor = QLineEdit(rule.get("vendor", "") if rule else self._default_vendor)
        names = ", ".join(rule.get("process_names", [])) if rule else ""
        exe_keywords = ", ".join(rule.get("exe_keywords", [])) if rule else ""
        keywords = ", ".join(rule.get("cmdline_keywords", [])) if rule else ""
        excludes = ", ".join(rule.get("exclude_keywords", [])) if rule else ""
        parents = ", ".join(rule.get("parent_names", [])) if rule else ""
        protected = ", ".join(rule.get("protected_children", [])) if rule else ""
        publishers = ", ".join(rule.get("publishers", [])) if rule else ""
        patterns = ", ".join(rule.get("cmdline_patterns", [])) if rule else ""
        self.edt_names = QLineEdit(names)
        self.edt_names.setPlaceholderText("myagent.exe, helper.exe")
        self.edt_parents = QLineEdit(parents)
        self.edt_parents.setPlaceholderText("父进程名，如 cursor.exe")
        self.edt_parents.setToolTip("由该父进程启动的进程会归属本条规则；适合扩展宿主类子进程")
        self.edt_protected = QLineEdit(protected)
        self.edt_protected.setPlaceholderText(i18n.tr("受保护子进程，如 crashpad_handler.exe"))
        self.edt_protected.setToolTip(
            i18n.tr("这些子进程仍归属本条规则与监控，但始终标记为不可清理")
        )
        self.edt_publishers = QLineEdit(publishers)
        self.edt_publishers.setPlaceholderText("发布者 / 公司名，如 Microsoft")
        self.edt_publishers.setToolTip(
            "读取 exe 版本资源的 CompanyName 做包含匹配；留空则不查发布者，"
            "有发布者规则时扫描会按 exe 路径缓存读取结果"
        )
        self.edt_exe = QLineEdit(exe_keywords)
        self.edt_exe.setPlaceholderText("安装路径关键字，如 doubao")
        self.edt_exe.setToolTip(
            "命中可执行文件路径即归属；适合装在任意目录、进程名多变的 Chromium 类应用"
        )
        self.edt_keywords = QLineEdit(keywords)
        self.edt_keywords.setPlaceholderText("my-agent serve, myagent")
        self.edt_patterns = QLineEdit(patterns)
        self.edt_patterns.setPlaceholderText("*mcp-server*")
        self.edt_patterns.setToolTip(
            "对整条命令行做通配符匹配（* 匹配任意字符，? 匹配单个字符），不区分大小写"
        )
        self.edt_excludes = QLineEdit(excludes)
        self.edt_excludes.setPlaceholderText("命中则整条规则失效，如 some-other-tool")
        self.chk_enabled = Switch(rule.get("enabled", True) if rule else True)
        self.chk_children = Switch(rule.get("include_children", True) if rule else True)
        self.chk_children.setToolTip("把该应用派生的子进程（渲染器、辅助服务）并入同一条规则")
        self.chk_mcp = Switch(bool(rule.get("mcp", False)) if rule else False)
        self.chk_mcp.setToolTip(escape_qt_text(mcp_toggle_hint()))
        self.cmb_category = QComboBox()
        for key, label in category_options():
            self.cmb_category.addItem(i18n.tr(label), key)
        current_category = normalize_category(rule.get("category") if rule else "other")
        cat_index = self.cmb_category.findData(current_category)
        self.cmb_category.setCurrentIndex(cat_index if cat_index >= 0 else 0)
        self.cmb_category.setToolTip(i18n.tr("分类用于控制台筛选与默认清理策略"))
        self.spin_priority = QSpinBox()
        self.spin_priority.setRange(-100, 100)
        self.spin_priority.setValue(int(rule.get("priority", 0) or 0) if rule else 0)
        self.spin_priority.setToolTip(
            i18n.tr("数值越大越优先匹配；用于避免通用宿主规则吞掉专用规则")
        )
        self._auto_trim_allowed = bool(rule.get("auto_trim_allowed", True)) if rule else True
        self.chk_auto_trim = Switch(
            bool(rule.get("auto_trim", False)) if rule and self._auto_trim_allowed else False
        )
        self.chk_auto_trim.setToolTip(i18n.tr("内存持续超过本规则限值且 CPU 空闲时自动回收工作集"))
        if not self._auto_trim_allowed:
            self.chk_auto_trim.setEnabled(False)
            self.chk_auto_trim.setToolTip(
                i18n.tr("共享宿主或受保护应用默认只识别与观测，不允许自动清理")
            )
        self.chk_trim_foreground = Switch(
            bool(rule.get("trim_skip_foreground", True)) if rule else True
        )
        self.chk_trim_foreground.setToolTip(i18n.tr("前台运行时跳过自动清理，避免卡顿"))
        self.spin_trim_idle = QSpinBox()
        self.spin_trim_idle.setRange(0, 3600)
        self.spin_trim_idle.setSingleStep(10)
        self.spin_trim_idle.setSuffix(" s")
        self.spin_trim_idle.setValue(
            int(rule.get("trim_idle_sustain_sec", 60) or 60) if rule else 60
        )
        self.spin_trim_idle.setToolTip(i18n.tr("超过限值需持续这么久（CPU 空闲）才会自动清理"))
        self.spin_limit = QSpinBox()
        self.spin_limit.setRange(0, ALERT_MB_MAX)
        self.spin_limit.setSingleStep(100)
        self.spin_limit.setSuffix(" MB")
        self.spin_limit.setSpecialValueText("跟随默认")
        self.spin_limit.setValue(int(rule.get("alert_mb", 0) or 0) if rule else 0)
        self.spin_limit.setToolTip(
            "这条应用自己的内存限值：超过就弹提醒（不看 CPU 是否空闲）；"
            "0 = 跟随设置页「单个应用超限提醒」的默认值"
        )

        form.addRow("显示名称", self.edt_name)
        form.addRow("厂商 / 备注", self.edt_vendor)
        form.addRow("进程名", self.edt_names)
        form.addRow("父进程名", self.edt_parents)
        form.addRow(i18n.tr("受保护子进程"), self.edt_protected)
        form.addRow("发布者", self.edt_publishers)
        form.addRow("安装路径关键字", self.edt_exe)
        form.addRow("命令行关键字", self.edt_keywords)
        form.addRow("命令行通配符", self.edt_patterns)
        form.addRow("排除关键字", self.edt_excludes)
        form.addRow("启用", self.chk_enabled)
        form.addRow("合并子进程", self.chk_children)
        form.addRow(mcp_toggle_label(), self.chk_mcp)
        form.addRow("限值 MB", self.spin_limit)
        form.addRow(i18n.tr("分类"), self.cmb_category)
        form.addRow(i18n.tr("匹配优先级"), self.spin_priority)
        form.addRow(i18n.tr("超限自动清理"), self.chk_auto_trim)
        form.addRow(i18n.tr("前台跳过自动清理"), self.chk_trim_foreground)
        form.addRow(i18n.tr("自动清理等待"), self.spin_trim_idle)
        outer.addLayout(form)

        hint = QLabel(
            i18n.tr(
                "通用宿主（node、python）建议只填命令行关键字或提高匹配优先级，避免把无关进程误判为受管应用。"
            )
        )
        hint.setTextFormat(Qt.PlainText)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(i18n.tr("保存"))
        buttons.button(QDialogButtonBox.Ok).setObjectName("Primary")
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.tr("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _on_accept(self) -> None:
        if not self.edt_name.text().strip():
            QMessageBox.warning(
                self, "校验失败", with_next_step("请填写显示名称。", "rule_invalid")
            )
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
            "protected_children": parse_list(self.edt_protected.text()),
            "publishers": parse_list(self.edt_publishers.text()),
            "exe_keywords": parse_list(self.edt_exe.text()),
            "cmdline_keywords": parse_list(self.edt_keywords.text()),
            "cmdline_patterns": parse_list(self.edt_patterns.text()),
            "exclude_keywords": parse_list(self.edt_excludes.text()),
            "mcp": self.chk_mcp.isChecked(),
            "enabled": self.chk_enabled.isChecked(),
            "include_children": self.chk_children.isChecked(),
            "alert_mb": int(self.spin_limit.value()),
            "category": str(self.cmb_category.currentData() or "other"),
            "priority": int(self.spin_priority.value()),
            "auto_trim": self.chk_auto_trim.isChecked() and self._auto_trim_allowed,
            "auto_trim_allowed": self._auto_trim_allowed,
            "trim_skip_foreground": self.chk_trim_foreground.isChecked(),
            "trim_idle_sustain_sec": int(self.spin_trim_idle.value()),
        }
