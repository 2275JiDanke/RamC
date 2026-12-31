"""settings_trust.py - 设置页「关于与信任」卡片（AP139，beta0.0.6）。

只读展示当前运行环境、Authenticode 签名真实检测结果、更新源与信任公钥、
当前生效策略来源、用户数据目录、隐私边界与诊断包内容说明。信息全部来自
本机 ``trust_center.collect``，不联网、不上传、不写盘。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from .. import mcp_server
from ..core import i18n, mcp_audit, trust_center
from .components import make_flow_host


class SettingsTrustMixin:
    """设置页「关于与信任」卡片（与 settings.py 通过 mixin 组合）。"""

    def _build_trust_center(self) -> None:
        card = self._card(
            i18n.tr("关于与信任"),
            i18n.tr(
                "查看版本、构建类型、签名检测、更新来源、生效策略与隐私边界；"
                "所有信息仅来自本机，不联网也不上传"
            ),
            icon="shield",
        )
        self._trust_snapshot: Any = None
        self.trust_card = card
        self.btn_trust_refresh = QPushButton(i18n.tr("重新检测"))
        self.btn_trust_refresh.setAccessibleName(i18n.tr("重新检测签名与信任信息"))
        self.btn_trust_refresh.clicked.connect(self._refresh_trust_center)
        card.body.addWidget(self.btn_trust_refresh)

        self.lbl_trust_version = self._trust_label(card, "trustVersion")
        self.lbl_trust_signature = self._trust_label(card, "trustSignature")
        self.lbl_trust_update = self._trust_label(card, "trustUpdate")
        self.lbl_trust_policy = self._trust_label(card, "trustPolicy")
        self.lbl_trust_data = self._trust_label(card, "trustData")
        self.lbl_trust_privacy = self._trust_label(card, "trustPrivacy")
        self.lbl_trust_diagnostics = self._trust_label(card, "trustDiagnostics")
        # 首次构建保持空白，切换到「维护」页签或语言切换后再按当前语言采集，
        # 避免启动时在旧语言下写入动态文本并残留到英文界面。
        self._build_mcp_card()

    def _build_mcp_card(self) -> None:
        """「Agent 集成（MCP）」卡片：本地 stdio MCP Server 总开关、写权限、配置复制与审计。"""
        card = self._card(
            i18n.tr("Agent 集成（MCP）"),
            i18n.tr(
                "让本地 Agent 客户端通过 stdio 调用 RamC 的状态查询与安全清理能力；"
                "入口默认关闭，开启后默认只读，写工具需单独授权并记录本地审计"
            ),
            icon="shield",
        )
        self.mcp_card = card
        self.sw_mcp_enabled = self._switch_row(
            card,
            i18n.tr("启用本地 MCP 服务"),
            "integrations.mcp_enabled",
            i18n.tr(
                "开启后允许 RamC --mcp 或 python -m app.mcp_server 通过标准输入输出提供本地 MCP 工具；"
                "不监听端口、不联网"
            ),
            on_change=self._on_mcp_toggle_changed,
        )
        self.sw_mcp_control = self._switch_row(
            card,
            i18n.tr("允许控制类工具（写操作）"),
            "integrations.mcp_allow_control",
            i18n.tr(
                "单独授权工作集整理与设置守护目标；仍受清理跳过名单、保护名单、"
                "前台与场景避让约束，所有调用写入本地审计"
            ),
            on_change=self._on_mcp_toggle_changed,
        )

        self.lbl_mcp_command = QLabel("")
        self.lbl_mcp_command.setObjectName("Hint")
        self.lbl_mcp_command.setTextFormat(Qt.PlainText)
        self.lbl_mcp_command.setWordWrap(True)
        self.lbl_mcp_command.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_mcp_command.setAccessibleName(i18n.tr("启动命令：{cmd}", cmd="MCP"))
        card.body.addWidget(self.lbl_mcp_command)

        self.lbl_mcp_mode = QLabel("")
        self.lbl_mcp_mode.setObjectName("Hint")
        self.lbl_mcp_mode.setTextFormat(Qt.PlainText)
        self.lbl_mcp_mode.setWordWrap(True)
        self.lbl_mcp_mode.setAccessibleName(i18n.tr("Agent 集成（MCP）"))
        card.body.addWidget(self.lbl_mcp_mode)

        self.btn_mcp_copy_claude = QPushButton(i18n.tr("复制 Claude Desktop 配置"))
        self.btn_mcp_copy_cursor = QPushButton(i18n.tr("复制 Cursor 配置"))
        self.btn_mcp_copy_vscode = QPushButton(i18n.tr("复制 VS Code 配置"))
        for button, target in (
            (self.btn_mcp_copy_claude, "claude"),
            (self.btn_mcp_copy_cursor, "cursor"),
            (self.btn_mcp_copy_vscode, "vscode"),
        ):
            button.setAccessibleName(button.text())
            button.clicked.connect(lambda _checked=False, t=target: self._copy_mcp_config(t))
        # Phase U：三个「复制配置」按钮自动折行，160% 字号下不再把整张卡片撑到 848px。
        copy_host = make_flow_host(
            [self.btn_mcp_copy_claude, self.btn_mcp_copy_cursor, self.btn_mcp_copy_vscode],
            h_spacing=8,
            v_spacing=8,
        )
        card.body.addWidget(copy_host)

        self.lbl_mcp_audit = QLabel("")
        self.lbl_mcp_audit.setObjectName("Hint")
        self.lbl_mcp_audit.setTextFormat(Qt.PlainText)
        self.lbl_mcp_audit.setWordWrap(True)
        self.lbl_mcp_audit.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_mcp_audit.setAccessibleName(i18n.tr("最近审计："))
        card.body.addWidget(self.lbl_mcp_audit)
        self._refresh_mcp_card()

    def _on_mcp_toggle_changed(self, value: bool) -> None:
        """关闭 MCP 总开关时同步撤销写权限，避免下次开启时静默恢复写工具。"""
        if (
            not bool(value)
            and bool(self.config.get("integrations.mcp_allow_control", False))
            and self.config.set("integrations.mcp_allow_control", False)
        ):
            switch = getattr(self, "sw_mcp_control", None)
            if switch is not None:
                switch.blockSignals(True)
                try:
                    switch.setChecked(False, animate=False)
                finally:
                    switch.blockSignals(False)
        self._refresh_mcp_card()

    def _copy_mcp_config(self, target: str) -> None:
        try:
            text = mcp_server.client_config_json(target)
        except Exception:  # noqa: BLE001
            return
        app = QApplication.instance()
        if app is not None:
            try:
                app.clipboard().setText(text)
            except Exception:  # noqa: BLE001 - 离屏/剪贴板不可用时静默跳过
                return
        labels = {"claude": "Claude Desktop", "cursor": "Cursor", "vscode": "VS Code"}
        self.statusMessage.emit(
            i18n.tr("已复制 {target} 的 MCP 配置", target=labels.get(target, target))
        )

    def _refresh_mcp_card(self) -> None:
        if not hasattr(self, "lbl_mcp_command"):
            return
        command, args = mcp_server.mcp_command_line()
        parts = [f'"{command}"' if " " in command else command, *args]
        self.lbl_mcp_command.setText(i18n.tr("启动命令：{cmd}", cmd=" ".join(parts)))
        enabled = bool(self.config.get("integrations.mcp_enabled", False))
        control = bool(self.config.get("integrations.mcp_allow_control", False))
        if not enabled:
            mode_text = i18n.tr("MCP 服务已关闭；开启后默认只读，写工具需再授权控制权限")
        elif control:
            mode_text = i18n.tr("MCP 已开启：读写模式（5 个只读工具 + 2 个受控写工具）")
        else:
            mode_text = i18n.tr("MCP 已开启：只读模式（5 个只读工具）")
        self.lbl_mcp_mode.setText(mode_text)
        control_switch = getattr(self, "sw_mcp_control", None)
        if control_switch is not None:
            control_switch.setEnabled(
                bool(enabled) or self.config.is_managed("integrations.mcp_allow_control")
            )
        lines = [i18n.tr("最近审计：")]
        try:
            entries = mcp_audit.recent_entries(3, path=mcp_audit.audit_path_for(self.config))
        except Exception:  # noqa: BLE001
            entries = []
        if entries:
            for item in entries:
                lines.append(
                    f"· {item.get('ts', '')} · {item.get('tool', '')} · {item.get('status', '')}"
                )
        else:
            lines.append(i18n.tr("暂无 MCP 调用审计记录"))
        self.lbl_mcp_audit.setText("\n".join(lines))

    def _trust_label(self, card: Any, object_name: str) -> QLabel:
        label = QLabel("")
        label.setObjectName("Hint")
        label.setProperty("trustKey", object_name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setAccessibleName(object_name)
        card.body.addWidget(label)
        return label

    def _refresh_trust_center(self) -> None:
        if not hasattr(self, "lbl_trust_version"):
            return
        try:
            snap = trust_center.collect(self.config)
        except Exception as exc:  # noqa: BLE001
            failure = i18n.tr("无法读取信任信息：{error}", error=str(exc))
            self.lbl_trust_version.setText(failure)
            self.lbl_trust_signature.setText(failure)
            self.lbl_trust_update.setText("")
            self.lbl_trust_policy.setText("")
            self.lbl_trust_data.setText("")
            self.lbl_trust_privacy.setText("")
            self.lbl_trust_diagnostics.setText("")
            self._refresh_mcp_card()
            return
        self._trust_snapshot = snap
        build_label = self._trust_build_label(snap.build_kind)
        executable = snap.executable or i18n.tr("未知")
        version_text = i18n.tr(
            "{name} {version} · {build}\n运行环境：{platform}\n可执行文件：{exe}",
            name=snap.app_name,
            version=snap.app_version,
            build=build_label,
            platform=snap.platform,
            exe=executable,
        )
        self.lbl_trust_version.setText(version_text)
        self.lbl_trust_version.setAccessibleName(i18n.tr("构建信息"))

        sig_label = self._trust_signature_label(snap.signature_status)
        sig_detail = snap.signature_detail
        if snap.signature_status == "not_signed":
            sig_detail = i18n.tr("未发现可信 Authenticode 签名")
        elif snap.signature_status == "source":
            sig_detail = i18n.tr("从源码或解释器运行，不适用 Authenticode 签名")
        elif snap.signature_status == "valid" and not sig_detail:
            sig_detail = i18n.tr("签名有效")
        sig_text = i18n.tr(
            "可执行文件 Authenticode 签名：{status}\n{detail}",
            status=sig_label,
            detail=sig_detail or i18n.tr("无附加信息"),
        )
        self.lbl_trust_signature.setText(sig_text)
        self.lbl_trust_signature.setAccessibleName(i18n.tr("签名状态"))

        online_label = (
            i18n.tr("允许（仅安装版且当前非管理员）")
            if snap.online_updates_allowed
            else i18n.tr("不可用（管理员实例、源码运行或仓库未配置）")
        )
        feed = snap.feed_dir or i18n.tr("未配置")
        trust_path = snap.trust_table_path or i18n.tr("未知")
        update_text = i18n.tr(
            "GitHub 仓库：{repo}\n在线更新通道：{channel}（{online}）\n"
            "本地签名更新源：{feed}\n本机受信更新公钥：{keys} 个\n信任表路径：{trust}",
            repo=snap.repository or i18n.tr("未配置"),
            channel=snap.update_channel,
            online=online_label,
            feed=feed,
            keys=snap.trusted_update_keys,
            trust=trust_path,
        )
        self.lbl_trust_update.setText(update_text)
        self.lbl_trust_update.setAccessibleName(i18n.tr("更新来源与信任公钥"))

        policy_text = self._trust_policy_text(snap)
        self.lbl_trust_policy.setText(policy_text)
        self.lbl_trust_policy.setAccessibleName(i18n.tr("生效策略"))

        data_text = i18n.tr(
            "用户数据目录：{roam}\n本地运行数据：{local}",
            roam=snap.user_data_dir or i18n.tr("未知"),
            local=snap.local_data_dir or i18n.tr("未知"),
        )
        self.lbl_trust_data.setText(data_text)
        self.lbl_trust_data.setAccessibleName(i18n.tr("用户数据目录"))

        privacy_lines = [self._trust_privacy_line(key) for key in snap.privacy_topics]
        privacy_text = (
            i18n.tr("隐私声明") + ":\n" + "\n".join(f"· {line}" for line in privacy_lines)
        )
        self.lbl_trust_privacy.setText(privacy_text)
        self.lbl_trust_privacy.setAccessibleName(i18n.tr("隐私声明"))

        diag_lines = [self._trust_diag_line(key) for key in trust_center.DIAGNOSTIC_MEMBERS]
        diag_text = (
            i18n.tr("诊断包内容说明（仅在你主动导出时生成，本地保存，不含对话内容）")
            + ":\n"
            + "\n".join(f"· {line}" for line in diag_lines)
        )
        self.lbl_trust_diagnostics.setText(diag_text)
        self.lbl_trust_diagnostics.setAccessibleName(i18n.tr("诊断包内容说明"))
        self._refresh_mcp_card()

    def _trust_build_label(self, kind: str) -> str:
        mapping = {
            "source": "源码运行",
            "portable": "便携版",
            "installed": "安装版",
            "single": "单文件版",
        }
        return i18n.tr(mapping.get(kind, "未知"))

    def _trust_signature_label(self, status: str) -> str:
        mapping = {
            "valid": "已签名（有效）",
            "not_signed": "未签名（NotSigned）",
            "untrusted": "签名不受信任",
            "expired": "签名已过期",
            "bad_digest": "签名摘要不匹配",
            "invalid": "签名无效",
            "source": "源码运行（不适用）",
            "unknown": "无法检测",
        }
        return i18n.tr(mapping.get(status, "无法检测"))

    def _trust_policy_text(self, snap: Any) -> str:
        if not snap.policy_active:
            return i18n.tr("当前生效策略：未配置企业策略，按本机配置运行")
        source = snap.policy_source or "none"
        signature = snap.policy_signature_status or "none"
        revision = snap.policy_revision or i18n.tr("未标注")
        return i18n.tr(
            "当前生效策略：{source}（版本：{revision}，签名状态：{signature}）",
            source=source,
            revision=revision,
            signature=signature,
        )

    def _trust_privacy_line(self, key: str) -> str:
        mapping = {
            "no_telemetry": "无遥测：程序不会自动上传使用数据、统计或崩溃报告",
            "local_data": "本地数据：配置、清理历史、规则与日志只保存在本机用户目录",
            "no_conversation_access": "不读取对话内容：不会读取 Agent 或其他应用的聊天正文",
            "explicit_network": "联网仅限你主动检查更新或打开外部链接",
            "diagnostic_redaction": "诊断包在导出前脱敏，敏感凭据与令牌会被移除",
        }
        return i18n.tr(mapping.get(key, key))

    def _trust_diag_line(self, key: str) -> str:
        mapping = {
            "summary": "summary.txt：环境、版本、路径与本次状态摘要",
            "doctor": "doctor.json：程序自检结论与可操作建议",
            "config_redacted": "config.json：已脱敏的当前设置",
            "scan_csv": "scan.csv：进程内存扫描摘要",
            "history_csv": "history.csv：清理历史摘要",
            "trend": "trend.json：内存趋势采样（若已启用）",
            "logs_tail": "logs：最近日志尾部（已移除敏感令牌）",
        }
        return i18n.tr(mapping.get(key, key))
