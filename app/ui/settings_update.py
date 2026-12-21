"""settings_update.py - 设置页「软件更新」卡（AP95，v0.68.0）。

只负责更新通道 / 本地更新源 / 自动检查开关与只读检查结果展示；
任何暂存、替换与回滚都必须由用户显式操作，设置页不会静默安装。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)

from ..core import datadir, github_update, i18n, update_audit, update_channel
from ..core import update as upd
from ..core.constants import APP_VERSION
from . import tokens as tk
from .components import Segmented, SettingRow
from .safe_text import escape_qt_text
from .update_check_async import UI_CHECK_DEADLINE_S, UpdateCheckBridge, start_update_check

_CHANNEL_VALUES = ("stable", "beta")


class SettingsUpdateMixin:
    """设置页「软件更新」卡片（与 settings.py 通过 mixin 组合）。"""

    def _build_update(self) -> None:
        token = tk.current()
        card = self._card(
            i18n.tr("软件更新"),
            i18n.tr("GitHub 在线更新、本地签名更新源、反馈与打赏入口；安装始终需要你明确确认"),
        )

        # 在线更新与社区支持放在最上方（主路径）；本地签名更新源保留给离线 / 内网场景。
        self._build_online_update_section(card)
        self._build_community_section(card)
        self._add_update_subheading(card, "本地签名更新源（离线 / 企业内网）")

        current = update_channel.normalize_channel(self.config.get("update.channel", "stable"))
        index = _CHANNEL_VALUES.index(current) if current in _CHANNEL_VALUES else 0
        self.seg_update_channel = Segmented(
            [
                i18n.tr("稳定通道（stable）"),
                i18n.tr("测试通道（stable + beta）"),
            ],
            index,
        )
        self.seg_update_channel.setAccessibleName(i18n.tr("更新通道"))
        self.seg_update_channel.changed.connect(self._on_update_channel_changed)
        card.body.addWidget(
            SettingRow(
                i18n.tr("更新通道"),
                i18n.tr("稳定通道只接收稳定版；测试通道可接收稳定版与测试版"),
                self.seg_update_channel,
            )
        )
        self._lock_for_policy(self.seg_update_channel, "update.channel")

        self.edt_update_feed = QLineEdit(str(self.config.get("update.feed_dir", "") or ""))
        self.edt_update_feed.setPlaceholderText(i18n.tr("选择存放签名清单与安装包的本地目录"))
        self.edt_update_feed.setAccessibleName(i18n.tr("本地更新源目录"))
        self.edt_update_feed.setFixedWidth(token.sp(300))
        self.edt_update_feed.editingFinished.connect(self._on_update_feed_edited)
        card.body.addWidget(
            SettingRow(
                i18n.tr("本地更新源目录"),
                i18n.tr("留空即关闭更新检查；程序不联网下载，只读取此目录中的签名清单"),
                self.edt_update_feed,
            )
        )
        self._lock_for_policy(self.edt_update_feed, "update.feed_dir")

        self.sw_update_auto = self._switch_row(
            card,
            i18n.tr("自动检查更新（仅提示）"),
            "update.auto_update",
            i18n.tr(
                "按周期检查 GitHub 在线更新（已配置本地更新源时优先检查本地源）；"
                "发现新版本只提示，不会自动下载、暂存、替换或安装"
            ),
        )

        self.btn_update_check = QPushButton(i18n.tr("检查更新"))
        self.btn_update_check.setAccessibleName(i18n.tr("检查更新"))
        self.btn_update_check.clicked.connect(self._on_update_check_clicked)
        card.body.addWidget(
            SettingRow(
                i18n.tr("立即检查"),
                i18n.tr("只读取本地更新源并验证签名与资产哈希，不修改任何文件"),
                self.btn_update_check,
            )
        )

        self.lbl_update_state = QLabel("")
        self.lbl_update_state.setObjectName("Hint")
        self.lbl_update_state.setTextFormat(Qt.PlainText)
        self.lbl_update_state.setWordWrap(True)
        card.body.addWidget(self.lbl_update_state)

        self.lbl_update_last = QLabel("")
        self.lbl_update_last.setObjectName("Hint")
        self.lbl_update_last.setTextFormat(Qt.PlainText)
        self.lbl_update_last.setWordWrap(True)
        card.body.addWidget(self.lbl_update_last)

        actions = QWidget()
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(8)
        self.btn_update_stage = QPushButton(i18n.tr("暂存更新…"))
        self.btn_update_stage.setAccessibleName(i18n.tr("暂存更新…"))
        self.btn_update_stage.clicked.connect(self._on_update_stage_clicked)
        self.btn_update_apply = QPushButton(i18n.tr("应用暂存更新…"))
        self.btn_update_apply.setAccessibleName(i18n.tr("应用暂存更新…"))
        self.btn_update_apply.clicked.connect(self._on_update_apply_clicked)
        self.btn_update_rollback = QPushButton(i18n.tr("回滚上次备份…"))
        self.btn_update_rollback.setAccessibleName(i18n.tr("回滚上次备份…"))
        self.btn_update_rollback.clicked.connect(self._on_update_rollback_clicked)
        action_layout.addWidget(self.btn_update_stage)
        action_layout.addWidget(self.btn_update_apply)
        action_layout.addWidget(self.btn_update_rollback)
        card.body.addWidget(
            SettingRow(
                i18n.tr("更新操作"),
                i18n.tr("暂存、应用与回滚均需明确确认；程序不会自动下载、自动安装或静默重启"),
                actions,
            )
        )
        self.lbl_update_action = QLabel("")
        self.lbl_update_action.setObjectName("Hint")
        self.lbl_update_action.setTextFormat(Qt.PlainText)
        self.lbl_update_action.setWordWrap(True)
        card.body.addWidget(self.lbl_update_action)

        self._last_update_result: Any = None
        self._last_check_record: Optional[Dict[str, Any]] = None
        self._update_action_state: Optional[Tuple[str, Dict[str, str]]] = None
        self._update_updates_dir_override: Optional[Path] = None
        self._update_check_bridge = UpdateCheckBridge(cast(Any, self))
        self._update_check_bridge.done.connect(self._on_update_check_done)
        self._update_check_bridge.failed.connect(self._on_update_check_failed)
        self._update_check_generation = 0
        self._update_check_running = False
        self._update_check_closed = False
        self._refresh_update_status(None)

    # ------------------------------------------------------------------
    def _on_update_channel_changed(self, index: int) -> None:
        value = _CHANNEL_VALUES[index] if 0 <= index < len(_CHANNEL_VALUES) else "stable"
        if self.config.is_managed("update.channel"):
            self._rollback_update_channel()
            self._warn_policy_blocked("update.channel")
            return
        current = update_channel.normalize_channel(
            self.config.get("update.channel", "stable")
        )
        if value == current:
            self._rollback_update_channel()
            return
        if not self.config.set("update.channel", value):
            self._rollback_update_channel()
            self._warn_save_failed()
            return
        self._on_update_config_changed()

    def _rollback_update_channel(self) -> None:
        current = update_channel.normalize_channel(self.config.get("update.channel", "stable"))
        index = _CHANNEL_VALUES.index(current) if current in _CHANNEL_VALUES else 0
        self.seg_update_channel.blockSignals(True)
        try:
            self.seg_update_channel.setCurrentIndex(index, animate=False)
        except TypeError:
            self.seg_update_channel.setCurrentIndex(index)
        finally:
            self.seg_update_channel.blockSignals(False)

    def _on_update_feed_edited(self) -> None:
        value = self.edt_update_feed.text().strip()
        if self.config.is_managed("update.feed_dir"):
            self.edt_update_feed.setText(str(self.config.get("update.feed_dir", "") or ""))
            self._warn_policy_blocked("update.feed_dir")
            return
        current = str(self.config.get("update.feed_dir", "") or "").strip()
        if value == current:
            if self.edt_update_feed.text() != current:
                self.edt_update_feed.setText(current)
            return
        if not self.config.set("update.feed_dir", value):
            self.edt_update_feed.setText(str(self.config.get("update.feed_dir", "") or ""))
            self._warn_save_failed()
            return
        self._on_update_config_changed()

    def _on_update_config_changed(self) -> None:
        """更新配置实际变化后复位结果与操作按钮，并通知主窗口重排检查。"""
        self._invalidate_update_check_in_flight()
        self._last_update_result = None
        self._clear_update_action()
        self._refresh_update_status(None)
        self.behaviorChanged.emit()

    def _invalidate_update_check_in_flight(self) -> None:
        if not getattr(self, "_update_check_running", False):
            return
        self._update_check_generation += 1
        self._update_check_running = False
        if hasattr(self, "btn_update_check"):
            self._finish_update_check_idle()

    def _reset_update_check_state_from_config(self) -> None:
        """主窗口检测到 update.* 配置变化时同步复位卡片状态（不重复 emit）。"""
        if getattr(self, "_update_check_closed", False):
            return
        self._invalidate_update_check_in_flight()
        self._last_update_result = None
        self._clear_update_action()
        self._refresh_update_status(None)
        if hasattr(self, "_online_bridge"):
            self._online_generation = getattr(self, "_online_generation", 0) + 1
            self._online_check_running = False
            self._online_prepare_running = False
            self._last_online_result: Optional[github_update.OnlineUpdateInfo] = None
            self._online_prepared: Optional[github_update.PreparedUpdate] = None
            if hasattr(self, "lbl_online_update_progress"):
                self.lbl_online_update_progress.setText("")
            self._refresh_online_state()

    def _apply_external_update_result(self, result: Any) -> None:
        """主窗口后台自动检查完成后同步刷新卡片（审计由主窗口记录一次）。"""
        if getattr(self, "_update_check_closed", False):
            return
        self._last_update_result = result
        self._refresh_update_status(result)

    def _on_update_check_clicked(self) -> None:
        self._start_update_check_async()

    def _start_update_check_async(self) -> None:
        if getattr(self, "_update_check_closed", False):
            return
        if getattr(self, "_update_check_running", False):
            return
        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable")
        self._update_check_generation += 1
        self._update_check_running = True
        self.btn_update_check.setEnabled(False)
        self.btn_update_check.setText(i18n.tr("正在检查…"))
        self.lbl_update_state.setText(i18n.tr("正在检查本地更新源…"))
        self._refresh_update_actions()
        start_update_check(
            self._update_check_bridge,
            self._update_check_generation,
            feed,
            channel,
            deadline_s=UI_CHECK_DEADLINE_S,
        )

    def _finish_update_check_idle(self) -> None:
        self._update_check_running = False
        self.btn_update_check.setEnabled(True)
        self.btn_update_check.setText(i18n.tr("检查更新"))
        self._refresh_update_actions()

    def _on_update_check_done(self, generation: int, result: Any) -> None:
        if getattr(self, "_update_check_closed", False):
            return
        if generation != self._update_check_generation:
            return
        self._finish_update_check_idle()
        self._last_update_result = result
        record = update_audit.record_check_result(result, trigger="manual")
        if record is not None:
            self._last_check_record = record
        self._refresh_update_status(result)

    def _on_update_check_failed(self, generation: int, message: str) -> None:
        if getattr(self, "_update_check_closed", False):
            return
        if generation != self._update_check_generation:
            return
        self._finish_update_check_idle()
        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable")
        result = update_channel.UpdateFeedResult(
            ok=False,
            status="error",
            channel=channel,
            feed_dir=feed,
            error=message or "更新检查失败",
        )
        self._last_update_result = result
        record = update_audit.record_check_result(result, trigger="manual")
        if record is not None:
            self._last_check_record = record
        self._refresh_update_status(result)

    def _cancel_update_check(self) -> None:
        """退出 / 页面销毁时让在途结果过期，迟到信号由 generation 丢弃。"""
        self._update_check_closed = True
        self._update_check_generation += 1
        self._update_check_running = False
        cancel_online = getattr(self, "_cancel_online_update", None)
        if callable(cancel_online):
            cancel_online()

    def _retranslate_update_card(self) -> None:
        if not hasattr(self, "lbl_update_state"):
            return
        for button, text in (
            (self.btn_update_stage, "暂存更新…"),
            (self.btn_update_apply, "应用暂存更新…"),
            (self.btn_update_rollback, "回滚上次备份…"),
        ):
            translated = i18n.tr(text)
            button.setText(translated)
            button.setAccessibleName(translated)
        if getattr(self, "_update_check_running", False):
            self.btn_update_check.setText(i18n.tr("正在检查…"))
            self.lbl_update_state.setText(i18n.tr("正在检查本地更新源…"))
            self._refresh_update_last_check()
            self._refresh_update_action_text()
            return
        self.btn_update_check.setText(i18n.tr("检查更新"))
        if not getattr(self, "_update_check_closed", False):
            self._refresh_update_status(getattr(self, "_last_update_result", None))
            self._refresh_update_action_text()
            self._refresh_update_actions()
        retranslate_online = getattr(self, "_retranslate_online_card", None)
        if callable(retranslate_online):
            retranslate_online()

    def check_update_now(self):
        """同步执行一次只读检查并刷新状态；返回 UpdateFeedResult 供测试 / CLI 断言。"""
        self._update_check_generation += 1
        self._update_check_running = False
        if hasattr(self, "btn_update_check"):
            self._finish_update_check_idle()
        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable")
        result = update_channel.check_feed(
            feed, channel, deadline_s=UI_CHECK_DEADLINE_S
        )
        self._last_update_result = result
        record = update_audit.record_check_result(result, trigger="manual")
        if record is not None:
            self._last_check_record = record
        self._refresh_update_status(result)
        return result

    def _refresh_update_status(self, result) -> None:
        if result is None:
            feed = str(self.config.get("update.feed_dir", "") or "").strip()
            if not feed:
                text = i18n.tr("尚未配置本地更新源：留空时不会检查更新（程序不联网下载）")
            else:
                text = i18n.tr("尚未检查：点击「检查更新」按当前通道验证本地更新源")
            self.lbl_update_state.setText(text)
        else:
            self.lbl_update_state.setText(format_update_status(result))
        self._refresh_update_last_check()
        self._refresh_update_actions()

    def _refresh_update_last_check(self) -> None:
        if not hasattr(self, "lbl_update_last"):
            return
        record = getattr(self, "_last_check_record", None)
        if not isinstance(record, dict):
            record = update_audit.latest_check()
            self._last_check_record = record
        if not isinstance(record, dict):
            self.lbl_update_last.setText(i18n.tr("尚未检查过更新"))
            return
        time_text = update_audit.format_timestamp(record.get("ts")) or "—"
        self.lbl_update_last.setText(
            i18n.tr(
                "上次检查：{time} · {summary}",
                time=time_text,
                summary=format_audit_check_summary(record),
            )
        )

    # ------------------------------------------------------------------
    # AP97：显式暂存 / 应用 / 回滚（每一步都必须用户确认，绝不自动安装）
    # ------------------------------------------------------------------
    def _update_updates_root(self) -> Path:
        # AP103：提权实例只使用受保护的机器级更新根，绝不接受用户目录覆盖或默认路径。
        if upd.is_elevated():
            return datadir.machine_update_root()
        override = getattr(self, "_update_updates_dir_override", None)
        if override is not None:
            return Path(override)
        return datadir.local_root() / "updates"

    def _current_update_target(self) -> Optional[Path]:
        try:
            target = upd.default_target_exe()
        except Exception:
            target = None
        return Path(target).expanduser().resolve() if target else None

    def _refresh_update_actions(self) -> None:
        if not hasattr(self, "btn_update_stage"):
            return
        if upd.is_elevated():
            self.btn_update_stage.setEnabled(False)
            self.btn_update_apply.setEnabled(False)
            self.btn_update_rollback.setEnabled(False)
            if getattr(self, "_update_action_state", None) is None:
                self._set_update_action(
                    "当前为管理员提权实例：已禁用用户目录的暂存、应用与回滚；请由管理员使用受保护的机器级更新流程"
                )
            return
        target = self._current_update_target()
        result = getattr(self, "_last_update_result", None)
        busy = bool(getattr(self, "_update_check_running", False))
        can_stage = bool(result is not None and result.can_install and not busy)
        staged = (
            upd.load_staged_update(target, self._update_updates_root())
            if target is not None
            else None
        )
        backup = (
            upd.latest_backup(self._update_updates_root() / "backups", target.name)
            if target is not None
            else None
        )
        self.btn_update_stage.setEnabled(can_stage)
        self.btn_update_apply.setEnabled(bool(staged is not None and not busy))
        self.btn_update_rollback.setEnabled(bool(backup is not None and not busy))

    def _clear_update_action(self) -> None:
        self._update_action_state = None
        if hasattr(self, "lbl_update_action"):
            self.lbl_update_action.setText("")

    def _set_update_action(self, template: str, **params: Any) -> None:
        values = {key: str(value) for key, value in params.items()}
        self._update_action_state = (template, values)
        if hasattr(self, "lbl_update_action"):
            self.lbl_update_action.setText(i18n.tr(template, **values))

    def _refresh_update_action_text(self) -> None:
        if not hasattr(self, "lbl_update_action"):
            return
        state = getattr(self, "_update_action_state", None)
        if state is None:
            self.lbl_update_action.setText("")
            return
        template, params = state
        self.lbl_update_action.setText(i18n.tr(template, **params))

    def _confirm_update_action(self, title: str, body: str) -> bool:
        answer = QMessageBox.question(
            cast(QWidget, self),
            escape_qt_text(title),
            escape_qt_text(body),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _show_update_info(self, title: str, body: str) -> None:
        QMessageBox.information(cast(QWidget, self), escape_qt_text(title), escape_qt_text(body))

    def _show_update_warning(self, title: str, body: str) -> None:
        QMessageBox.warning(cast(QWidget, self), escape_qt_text(title), escape_qt_text(body))

    def _reject_elevated_update_action(self, title: str) -> bool:
        if not upd.is_elevated():
            return False
        text = i18n.tr(
            "当前为管理员提权实例：已禁用用户目录的暂存、应用与回滚；请由管理员使用受保护的机器级更新流程"
        )
        self._set_update_action(text)
        self._show_update_info(i18n.tr(title), text)
        return True

    def _on_update_stage_clicked(self) -> None:
        if self._reject_elevated_update_action("无法暂存更新"):
            return
        result = getattr(self, "_last_update_result", None)
        if result is None or not result.can_install or result.preview is None:
            self._set_update_action("请先检查更新并选择通过验签的候选，再点击「暂存更新…」")
            return
        target = self._current_update_target()
        if target is None:
            self._set_update_action("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版")
            self._show_update_info(
                i18n.tr("无法暂存更新"),
                i18n.tr("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版"),
            )
            return
        preview = result.preview
        asset = preview.asset_by_name(Path(result.asset_path).name) if result.asset_path else None
        fingerprint = preview.signer_key_id or i18n.tr("未知公钥指纹")
        digest = str((asset or {}).get("sha256") or "")
        body = "\n".join(
            (
                i18n.tr(
                    "将暂存更新 v{version}（通道：{channel}）",
                    version=preview.version,
                    channel=result.channel,
                ),
                i18n.tr("公钥指纹：{fingerprint}", fingerprint=fingerprint),
                i18n.tr("资产 SHA-256：{sha256}", sha256=digest),
                i18n.tr("目标程序：{target}", target=str(target)),
                i18n.tr("暂存只写入更新目录，不会自动安装或替换当前程序；应用时需要退出当前程序。"),
            )
        )
        if not self._confirm_update_action(i18n.tr("确认暂存更新"), body):
            return
        staged, error = update_channel.stage_from_result(
            result, target, updates_dir=self._update_updates_root()
        )
        if staged is None:
            update_audit.record_update_event(
                "stage",
                feed=result.feed_dir,
                channel=result.channel,
                status="failed",
                version=str(getattr(preview, "version", "") or ""),
                target=str(target),
                detail=error or "unknown",
            )
            self._set_update_action("暂存更新失败：{error}", error=error or "未知错误")
            self._show_update_warning(
                i18n.tr("暂存更新失败"), i18n.tr("暂存更新失败：{error}", error=error or "未知错误")
            )
            return
        update_audit.record_update_event(
            "stage",
            feed=result.feed_dir,
            channel=result.channel,
            status="ok",
            version=staged.version,
            target=str(target),
            detail=str(staged.stage_dir),
        )
        self._set_update_action(
            "已暂存更新 v{version}：{stage_dir}；尚未替换当前程序，点击「应用暂存更新…」后再退出当前程序完成替换",
            version=staged.version,
            stage_dir=staged.stage_dir,
        )
        self._refresh_update_actions()

    def _on_update_apply_clicked(self) -> None:
        if self._reject_elevated_update_action("无法应用暂存更新"):
            return
        target = self._current_update_target()
        if target is None:
            self._set_update_action("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版")
            self._show_update_info(
                i18n.tr("无法应用暂存更新"),
                i18n.tr("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版"),
            )
            return
        staged = upd.load_staged_update(target, self._update_updates_root())
        if staged is None:
            self._set_update_action("没有找到可用的暂存更新，请先执行「暂存更新…」")
            self._show_update_info(
                i18n.tr("无法应用暂存更新"),
                i18n.tr("没有找到可用的暂存更新，请先执行「暂存更新…」"),
            )
            return
        if Path(staged.target).resolve() != target:
            update_audit.record_update_event(
                "apply",
                channel=staged.channel or "",
                status="refused",
                version=staged.version,
                target=str(target),
                detail="target_mismatch",
            )
            self._set_update_action(
                "目标程序与当前程序路径不一致，已拒绝应用暂存更新"
            )
            self._show_update_warning(
                i18n.tr("无法应用暂存更新"),
                i18n.tr("目标程序与当前程序路径不一致，已拒绝应用暂存更新"),
            )
            return
        fingerprint = staged.signer_key_id or i18n.tr("未知公钥指纹")
        digest = staged.sha256 or i18n.tr("未记录")
        body = "\n".join(
            (
                i18n.tr(
                    "已暂存版本：v{version}（通道：{channel}）",
                    version=staged.version,
                    channel=staged.channel or "stable",
                ),
                i18n.tr("公钥指纹：{fingerprint}", fingerprint=fingerprint),
                i18n.tr("资产 SHA-256：{sha256}", sha256=digest),
                i18n.tr("目标程序：{target}", target=str(target)),
                i18n.tr(
                    "确认后将启动更新脚本；请在 60 秒内退出当前程序以完成替换，"
                    "失败会自动还原，不会静默重启或自动安装。"
                ),
            )
        )
        if not self._confirm_update_action(i18n.tr("确认应用暂存更新"), body):
            return
        pid, error = upd.launch_apply(staged, wait_pid=os.getpid(), restart_args="")
        if pid is None:
            update_audit.record_update_event(
                "apply",
                channel=staged.channel or "",
                status="failed",
                version=staged.version,
                target=str(target),
                detail=error or "unknown",
            )
            self._set_update_action("应用暂存更新失败：{error}", error=error or "未知错误")
            self._show_update_warning(
                i18n.tr("应用暂存更新失败"),
                i18n.tr("应用暂存更新失败：{error}", error=error or "未知错误"),
            )
            return
        update_audit.record_update_event(
            "apply",
            channel=staged.channel or "",
            status="launched",
            version=staged.version,
            target=str(target),
            pid=pid,
        )
        self._set_update_action(
            "已启动更新脚本（PID {pid}）；请在 60 秒内退出当前程序以完成替换，失败会自动还原。",
            pid=pid,
        )
        self._refresh_update_actions()

    def _on_update_rollback_clicked(self) -> None:
        if self._reject_elevated_update_action("无法回滚更新"):
            return
        target = self._current_update_target()
        if target is None:
            self._set_update_action("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版")
            self._show_update_info(
                i18n.tr("无法回滚更新"),
                i18n.tr("当前为源码运行，无法定位要替换的 exe；请使用 --target-exe 命令或打包版"),
            )
            return
        backup_dir = self._update_updates_root() / "backups"
        newest = upd.latest_backup(backup_dir, target.name)
        if newest is None:
            self._set_update_action("没有找到可用的更新备份，无法回滚")
            self._show_update_info(
                i18n.tr("无法回滚更新"), i18n.tr("没有找到可用的更新备份，无法回滚")
            )
            return
        body = "\n".join(
            (
                i18n.tr("将使用备份 {backup} 覆盖目标程序 {target}。", backup=str(newest), target=str(target)),
                i18n.tr("回滚不会联网，也不会删除其他备份；此操作需要明确确认。"),
            )
        )
        if not self._confirm_update_action(i18n.tr("确认回滚上次备份"), body):
            return
        used, error = upd.rollback_update(target, backup_file=newest, backup_dir=backup_dir)
        if used is None:
            update_audit.record_update_event(
                "rollback",
                status="failed",
                target=str(target),
                backup=str(newest),
                detail=error or "unknown",
            )
            self._set_update_action("回滚失败：{error}", error=error or "未知错误")
            self._show_update_warning(
                i18n.tr("回滚失败"), i18n.tr("回滚失败：{error}", error=error or "未知错误")
            )
            return
        update_audit.record_update_event(
            "rollback",
            status="ok",
            target=str(target),
            backup=str(used),
        )
        self._set_update_action(
            "已回滚上一版本：{backup} → {target}", backup=str(used), target=str(target)
        )
        self._refresh_update_actions()


def format_update_status(result) -> str:
    """把 UpdateFeedResult 转成四语可读结论（所有文案均进入 i18n 目录）。"""
    status = result.status
    preview = result.preview
    version = preview.version if preview is not None else ""
    if status == "disabled":
        return i18n.tr("尚未配置本地更新源：留空时不会检查更新（程序不联网下载）")
    if status == "no_feed":
        return i18n.tr("本地更新源目录不存在或不可读：{path}", path=result.feed_dir)
    if status == "invalid_feed":
        return i18n.tr("本地更新源无效：{detail}", detail=result.error or status)
    if status == "invalid_channel":
        return i18n.tr("更新通道无效：{channel}", channel=result.channel)
    if status == "budget_exceeded":
        return i18n.tr(
            "更新检查超出资源预算，已停止并拒绝安装（已校验 {bytes} B，耗时 {elapsed} ms）",
            bytes=result.bytes_verified,
            elapsed=result.elapsed_ms,
        )
    if status == "up_to_date":
        return i18n.tr("已是最新版本（当前 {version}）", version=APP_VERSION)
    if status == "update_available":
        if result.can_install:
            manifest = str(result.manifest_path or "")
            return i18n.tr(
                "发现已验签更新 {version}（{channel} 通道）；不会自动安装，"
                "请点击下方「暂存更新…」明确确认（CLI 等价：--stage-update {manifest} --apply-update）",
                version=version,
                channel=result.channel,
                manifest=manifest,
            )
        entry = next(
            (
                r
                for r in result.rejections
                if r.get("status") == result.error or r.get("detail") == result.error
            ),
            None,
        )
        if entry is None and result.rejections:
            # 上游把多个拒绝原因汇总成一句通用 error 时，至少展示最后一条具体原因，
            # 不再让用户只看到「未通过完整校验（资产校验失败）」这种笼统结论。
            entry = result.rejections[-1]
        detail = str((entry or {}).get("detail") or result.error or status)
        return i18n.tr(
            "发现更新 {version}，但未通过完整校验（{detail}），已拒绝安装",
            version=version or i18n.tr("未知版本"),
            detail=detail,
        )
    if status == "invalid_signature":
        return i18n.tr(
            "候选更新 {version} 验签失败，已拒绝安装",
            version=version or i18n.tr("未知版本"),
        )
    if status == "untrusted_signer":
        return i18n.tr(
            "候选更新 {version} 的签名公钥不受信任，已拒绝安装",
            version=version or i18n.tr("未知版本"),
        )
    if status == "asset_invalid":
        return i18n.tr(
            "候选更新 {version} 的安装包缺失、大小或哈希不匹配，已拒绝安装",
            version=version or i18n.tr("未知版本"),
        )
    if status == "channel_mismatch":
        return i18n.tr(
            "候选更新 {version} 通道与当前通道不匹配，已拒绝安装",
            version=version or i18n.tr("未知版本"),
        )
    if status == "invalid_manifest":
        return i18n.tr("候选更新清单无效：{detail}，已拒绝安装", detail=result.error or status)
    return i18n.tr("更新检查未通过：{detail}", detail=result.error or status)


def _audit_int(record: Dict[str, Any], key: str) -> int:
    try:
        return max(0, int(record.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def format_audit_check_summary(record: Dict[str, Any]) -> str:
    """把审计日志中的检查摘要记录还原为四语可读结论（无资产内容）。"""
    status = str(record.get("status") or "")
    version = str(record.get("version") or "") or i18n.tr("未知版本")
    channel = str(record.get("channel") or "")
    detail = str(record.get("detail") or "")
    if status == "disabled":
        return i18n.tr("尚未配置本地更新源：留空时不会检查更新（程序不联网下载）")
    if status == "no_feed":
        return i18n.tr(
            "本地更新源目录不存在或不可读：{path}",
            path=str(record.get("feed") or ""),
        )
    if status == "invalid_feed":
        return i18n.tr("本地更新源无效：{detail}", detail=detail or status)
    if status == "invalid_channel":
        return i18n.tr("更新通道无效：{channel}", channel=channel)
    if status == "budget_exceeded":
        return i18n.tr(
            "更新检查超出资源预算，已停止并拒绝安装（已校验 {bytes} B，耗时 {elapsed} ms）",
            bytes=_audit_int(record, "bytes_verified"),
            elapsed=_audit_int(record, "elapsed_ms"),
        )
    if status == "up_to_date":
        return i18n.tr("已是最新版本（当前 {version}）", version=APP_VERSION)
    if status == "update_available":
        if bool(record.get("can_install")):
            return i18n.tr(
                "发现已验签更新 {version}（{channel} 通道）",
                version=version,
                channel=channel,
            )
        return i18n.tr(
            "发现更新 {version}，但未通过完整校验（{detail}），已拒绝安装",
            version=version,
            detail=detail or status,
        )
    if status == "invalid_signature":
        return i18n.tr("候选更新 {version} 验签失败，已拒绝安装", version=version)
    if status == "untrusted_signer":
        return i18n.tr(
            "候选更新 {version} 的签名公钥不受信任，已拒绝安装", version=version
        )
    if status == "asset_invalid":
        return i18n.tr(
            "候选更新 {version} 的安装包缺失、大小或哈希不匹配，已拒绝安装",
            version=version,
        )
    if status == "channel_mismatch":
        return i18n.tr(
            "候选更新 {version} 通道与当前通道不匹配，已拒绝安装", version=version
        )
    if status == "invalid_manifest":
        return i18n.tr("候选更新清单无效：{detail}，已拒绝安装", detail=detail or status)
    return i18n.tr("更新检查未通过：{detail}", detail=detail or status)