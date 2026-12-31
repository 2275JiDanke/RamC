"""rule_pack_dialog.py - 规则包导入前预览（v0.58.0 / C3）。

只读展示校验与验签结果，用户点「导入 N 条规则」才写配置；未签名包也会
明确提示不会自动更新。签名有效但公钥未受信任时提供显式信任勾选框。
"""

from __future__ import annotations

from html import escape as _html_escape
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.rule_pack import PackPreview, trust_key
from ..core.rule_template_io import rule_signature
from . import tokens as tk
from .safe_text import escape_qt_text


def _match_summary(rule: Dict[str, Any]) -> str:
    parts: List[str] = []
    if rule.get("process_names"):
        parts.append("进程: " + ", ".join(rule["process_names"][:3]))
    if rule.get("cmdline_keywords"):
        parts.append("命令行: " + ", ".join(rule["cmdline_keywords"][:3]))
    if rule.get("exe_keywords"):
        parts.append("路径: " + ", ".join(rule["exe_keywords"][:2]))
    if rule.get("parent_names"):
        parts.append("父进程: " + ", ".join(rule["parent_names"][:2]))
    if rule.get("publishers"):
        parts.append("发布者: " + ", ".join(rule["publishers"][:2]))
    if rule.get("mcp"):
        parts.append("MCP")
    return " · ".join(parts) or "（仅条件字段）"


class RulePackPreviewDialog(QDialog):
    """规则包预览与显式确认对话框。"""

    def __init__(self, preview: PackPreview, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.preview = preview
        self._trust_requested = False
        self.setWindowTitle("预览规则包")
        self.setObjectName("AuiDialog")
        self.setModal(True)
        self.setMinimumSize(760, 520)
        self.resize(820, 600)

        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(24), token.sp(22), token.sp(24), token.sp(20))
        outer.setSpacing(token.sp(12))

        title = QLabel(f"{preview.name}  ·  v{preview.version}")
        title.setObjectName("ConsoleTitle")
        title.setTextFormat(Qt.PlainText)
        outer.addWidget(title)

        meta_bits = [
            f"发布者：{preview.publisher or '未填写'}",
            f"格式版本：v{preview.format_version}",
        ]
        if preview.pack_id:
            meta_bits.append(f"包 id：{preview.pack_id}")
        meta = QLabel("    ".join(meta_bits))
        meta.setObjectName("CardDesc")
        meta.setWordWrap(True)
        meta.setTextFormat(Qt.PlainText)
        outer.addWidget(meta)

        if preview.description:
            desc = QLabel(preview.description)
            desc.setObjectName("CardDesc")
            desc.setWordWrap(True)
            desc.setTextFormat(Qt.PlainText)
            outer.addWidget(desc)

        policy_bits = []
        if preview.organization_enforced:
            policy_bits.append("组织级信任已启用（强制验签）")
        if preview.requirements:
            req_parts = []
            if preview.requirements.get("min_app_version"):
                req_parts.append(f"最低版本 {preview.requirements['min_app_version']}")
            if preview.requirements.get("max_app_version"):
                req_parts.append(f"最高版本 {preview.requirements['max_app_version']}")
            if preview.requirements.get("platforms"):
                req_parts.append("平台 " + "/".join(preview.requirements["platforms"]))
            if req_parts:
                policy_bits.append("兼容要求：" + "；".join(req_parts))
        if preview.deprecated:
            policy_bits.append(
                "规则包状态：" + ("已过期" if preview.expired else "已弃用（未过期）")
            )
        if policy_bits:
            self.lbl_policy = QLabel("    ".join(policy_bits))
            self.lbl_policy.setObjectName("Hint")
            self.lbl_policy.setWordWrap(True)
            self.lbl_policy.setTextFormat(Qt.PlainText)
            outer.addWidget(self.lbl_policy)

        checksum = QLabel(f"SHA-256 校验通过：{preview.checksum[:24]}…")
        checksum.setObjectName("Hint")
        checksum.setToolTip(escape_qt_text(preview.checksum))
        checksum.setTextFormat(Qt.PlainText)
        checksum.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(checksum)

        sig_text = preview.signature_detail
        sig = QLabel(sig_text)
        sig.setWordWrap(True)
        sig.setTextFormat(Qt.PlainText)
        sig.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if preview.signature_status == "valid_trusted":
            sig.setStyleSheet(f"color: {token.success};")
        elif preview.signature_status in ("valid_untrusted", "unsigned"):
            sig.setStyleSheet(f"color: {token.warning};")
        else:
            sig.setStyleSheet(f"color: {token.danger};")
        outer.addWidget(sig)

        self.chk_trust = QCheckBox(
            f"信任此发布者公钥（{preview.signer_key_id}），之后此公钥签名的包显示为已受信任"
        )
        self.chk_trust.setToolTip(
            "只记录公钥指纹与公钥参数到本机 rule_pack_trust.json，不联网、不改变已导入规则"
        )
        self.chk_trust.setVisible(preview.signature_status == "valid_untrusted")
        outer.addWidget(self.chk_trust)

        self.lbl_warnings = QLabel("\n".join(f"· {item}" for item in preview.warnings))
        self.lbl_warnings.setObjectName("Hint")
        self.lbl_warnings.setWordWrap(True)
        self.lbl_warnings.setTextFormat(Qt.PlainText)
        self.lbl_warnings.setVisible(bool(preview.warnings))
        outer.addWidget(self.lbl_warnings)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["状态", "规则名称", "厂商", "匹配依据"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, token.sp(64))
        self._fill_table()
        outer.addWidget(self.table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(token.sp(8))
        self.lbl_summary = QLabel(
            f"共 {len(preview.rules)} 条规则 · 将新增 {len(preview.fresh)} 条 · 跳过 {preview.skipped} 条"
        )
        self.lbl_summary.setObjectName("Hint")
        self.lbl_summary.setTextFormat(Qt.PlainText)
        footer.addWidget(self.lbl_summary)
        footer.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        self.btn_import = QPushButton(f"确认导入 {len(preview.fresh)} 条规则")
        self.btn_import.setObjectName("Primary")
        self.btn_import.setCursor(Qt.PointingHandCursor)
        self.btn_import.setEnabled(preview.can_import)
        self.btn_import.setToolTip("导入会生成新的规则 id，不覆盖内置规则；规则包不会自动热更新")
        self.btn_import.clicked.connect(self._accept)
        footer.addWidget(self.btn_import)
        outer.addLayout(footer)

    def _fill_table(self) -> None:
        # 按规则包里的原始出现顺序标记：同一指纹第一次出现且不在已存在规则里
        # 才算「新增」，后续重复项也必须在表格里显示为「跳过」，否则摘要的
        # 跳过数量与表格行数对不上。
        fresh_signatures = {rule_signature(rule) for rule in self.preview.fresh}
        claimed: set[tuple[Any, ...]] = set()
        display: List[tuple[Dict[str, Any], bool]] = []
        for rule in self.preview.rules:
            signature = rule_signature(rule)
            fresh = signature in fresh_signatures and signature not in claimed
            if fresh:
                claimed.add(signature)
            display.append((rule, fresh))
        # 手工构造 PackPreview 时 fresh 可能包含未放进 rules 的条目，别漏显示
        for rule in self.preview.fresh:
            signature = rule_signature(rule)
            if signature not in claimed:
                claimed.add(signature)
                display.append((rule, True))
        self.table.setRowCount(len(display))
        for row, (rule, fresh) in enumerate(display):
            status = QTableWidgetItem("新增" if fresh else "跳过")
            name = QTableWidgetItem(str(rule.get("name") or "导入的规则"))
            vendor = QTableWidgetItem(str(rule.get("vendor") or ""))
            hint_text = _match_summary(rule)
            hint = QTableWidgetItem(hint_text)
            hint.setToolTip(_html_escape(hint_text))
            for column, item in enumerate((status, name, vendor, hint)):
                self.table.setItem(row, column, item)
        self.table.resizeRowsToContents()

    @property
    def wants_trust(self) -> bool:
        return bool(self._trust_requested)

    def _accept(self) -> None:
        if not self.preview.can_import:
            return
        if (
            not self.chk_trust.isHidden()
            and self.chk_trust.isChecked()
            and self.preview.signer_public_key
        ):
            _key_id, error = trust_key(
                self.preview.signer_public_key,
                label=self.preview.publisher or self.preview.name,
            )
            if error:
                self.lbl_warnings.setText(f"保存信任公钥失败：{error}")
                self.lbl_warnings.setVisible(True)
                return
            self._trust_requested = True
        self.accept()


__all__ = ["RulePackPreviewDialog"]
