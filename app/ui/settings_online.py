"""settings_online.py - 设置页「软件更新」里的在线更新与社区支持区块。

块内提供：
  - GitHub Releases 在线检查（异步线程，不阻塞设置页）；
  - 安装版下载 → SHA-256 校验 → 退出后静默安装并重启；
  - 便携版 / 单文件版只展示新版本并跳转 GitHub 发布页下载；
  - GitHub 项目主页、问题反馈、QQ 群 / Telegram 群与打赏入口。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Optional, cast

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QPushButton

from ..core import datadir, github_update, i18n, install_info, project_links
from ..core.constants import APP_VERSION
from . import tokens as tk
from .components import SettingRow, divider, make_flow_host
from .update_check_async import (
    OnlineUpdateBridge,
    start_online_check,
    start_online_prepare,
)


class SettingsOnlineMixin:
    """与 SettingsUpdateMixin 一起组合进 SettingsPage。"""

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _add_update_subheading(self, card: Any, text: str) -> None:
        card.body.addWidget(divider())
        label = QLabel(i18n.tr(text))
        label.setObjectName("FieldLabel")
        label.setTextFormat(Qt.PlainText)
        card.body.addWidget(label)

    def _make_link_button(self, text: str, slot) -> QPushButton:
        button = QPushButton(i18n.tr(text))
        button.setObjectName("Soft")
        button.setCursor(Qt.PointingHandCursor)
        button.setAccessibleName(i18n.tr(text))
        button.clicked.connect(slot)
        return button

    def _build_online_update_section(self, card: Any) -> None:
        self._add_update_subheading(card, "在线更新（GitHub Releases）")
        self._online_build_kind = install_info.detect_build_kind()
        self._last_online_result: Optional[github_update.OnlineUpdateInfo] = None
        self._online_prepared: Optional[github_update.PreparedUpdate] = None
        self._online_check_running = False
        self._online_prepare_running = False
        self._online_closed = False
        self._online_cancel_event = threading.Event()
        self._online_generation = 0

        self.lbl_online_build = QLabel("")
        self.lbl_online_build.setObjectName("Hint")
        self.lbl_online_build.setTextFormat(Qt.PlainText)
        self.lbl_online_build.setWordWrap(True)
        card.body.addWidget(self.lbl_online_build)

        self.lbl_online_update_state = QLabel("")
        self.lbl_online_update_state.setObjectName("Hint")
        self.lbl_online_update_state.setTextFormat(Qt.PlainText)
        self.lbl_online_update_state.setWordWrap(True)
        self.lbl_online_update_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.body.addWidget(self.lbl_online_update_state)

        self.lbl_online_update_progress = QLabel("")
        self.lbl_online_update_progress.setObjectName("Hint")
        self.lbl_online_update_progress.setTextFormat(Qt.PlainText)
        self.lbl_online_update_progress.setWordWrap(True)
        card.body.addWidget(self.lbl_online_update_progress)

        self.btn_online_update_check = QPushButton(i18n.tr("检查在线更新"))
        self.btn_online_update_check.setAccessibleName(i18n.tr("检查在线更新"))
        self.btn_online_update_check.clicked.connect(self._on_online_check_clicked)
        card.body.addWidget(
            SettingRow(
                i18n.tr("检查新版本"),
                i18n.tr("联网读取 GitHub Releases；只比较版本，不下载、不修改任何文件"),
                self.btn_online_update_check,
            )
        )

        self.btn_online_update_install = QPushButton(i18n.tr("下载并安装更新…"))
        self.btn_online_update_install.setObjectName("Primary")
        self.btn_online_update_install.setCursor(Qt.PointingHandCursor)
        self.btn_online_update_install.setAccessibleName(i18n.tr("下载并安装更新…"))
        self.btn_online_update_install.clicked.connect(self._on_online_install_clicked)
        self.btn_online_update_page = QPushButton(i18n.tr("打开 GitHub 发布页"))
        self.btn_online_update_page.setObjectName("Soft")
        self.btn_online_update_page.setCursor(Qt.PointingHandCursor)
        self.btn_online_update_page.setAccessibleName(i18n.tr("打开 GitHub 发布页"))
        self.btn_online_update_page.clicked.connect(self._on_open_release_page_clicked)
        actions = make_flow_host(
            [self.btn_online_update_install, self.btn_online_update_page],
            h_spacing=tk.current().sp(8),
            v_spacing=tk.current().sp(8),
        )
        card.body.addWidget(
            SettingRow(
                i18n.tr("获取更新"),
                i18n.tr(
                    "安装版可在软件内下载、校验并安装；便携版与单文件版仅支持跳转项目页手动下载"
                ),
                actions,
            )
        )

        self._online_bridge = OnlineUpdateBridge(cast(Any, self))
        self._online_bridge.check_done.connect(self._on_online_check_done)
        self._online_bridge.check_failed.connect(self._on_online_check_failed)
        self._online_bridge.prepare_done.connect(self._on_online_prepare_done)
        self._online_bridge.prepare_failed.connect(self._on_online_prepare_failed)
        self._online_bridge.progress.connect(self._on_online_progress)
        self._refresh_online_build_label()
        self._refresh_online_state()
        self._refresh_online_actions()

    def _build_community_section(self, card: Any) -> None:
        self._add_update_subheading(card, "社区与支持")
        hint = QLabel(
            i18n.tr(
                "反馈方式：GitHub Issues、QQ 群或 Telegram 群；打赏二维码与群二维码统一放在 GitHub 项目简介页"
            )
        )
        hint.setObjectName("Hint")
        hint.setTextFormat(Qt.PlainText)
        hint.setWordWrap(True)
        card.body.addWidget(hint)

        self.btn_project_github = self._make_link_button("GitHub 项目主页", self._open_project_home)
        self.btn_project_feedback = self._make_link_button("问题反馈", self._open_project_feedback)
        self.btn_project_donate = self._make_link_button("打赏支持", self._open_project_donate)
        row1 = make_flow_host(
            [self.btn_project_github, self.btn_project_feedback, self.btn_project_donate],
            h_spacing=tk.current().sp(8),
            v_spacing=tk.current().sp(8),
        )
        card.body.addWidget(row1)

        self.btn_project_qq = self._make_link_button("QQ 群", self._open_project_qq)
        self.btn_project_telegram = self._make_link_button(
            "Telegram 群", self._open_project_telegram
        )
        row2 = make_flow_host(
            [self.btn_project_qq, self.btn_project_telegram],
            h_spacing=tk.current().sp(8),
            v_spacing=tk.current().sp(8),
        )
        card.body.addWidget(row2)

    # ------------------------------------------------------------------
    # 外链
    # ------------------------------------------------------------------
    def _open_external_url(self, url: str) -> bool:
        qurl = QUrl(str(url or ""))
        host = (qurl.host() or "").lower()
        allowed_hosts = {"github.com", "t.me", "qm.qq.com"}
        if (
            not qurl.isValid()
            or qurl.scheme().lower() != "https"
            or host not in allowed_hosts
            or bool(qurl.userInfo())
        ):
            self._show_update_warning(
                i18n.tr("无法打开链接"), i18n.tr("链接地址无效：{url}", url=str(url or ""))
            )
            return False
        return bool(QDesktopServices.openUrl(qurl))

    def _open_project_home(self) -> None:
        self._open_external_url(project_links.github_repo_url())

    def _open_project_feedback(self) -> None:
        self._open_external_url(project_links.github_issues_url())

    def _open_project_donate(self) -> None:
        self._open_external_url(project_links.github_donate_url())

    def _open_project_qq(self) -> None:
        target = project_links.feedback_qq_group()
        if not target:
            self._open_external_url(project_links.github_feedback_url())
            return
        if target.lower().startswith(("http://", "https://")):
            self._open_external_url(target)
            return
        from PySide6.QtWidgets import QApplication

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(target)
        self._show_update_info(
            i18n.tr("QQ 群"),
            i18n.tr("QQ 群号：{group}（已复制到剪贴板）", group=target),
        )

    def _open_project_telegram(self) -> None:
        target = project_links.feedback_telegram_url()
        if target:
            self._open_external_url(target)
        else:
            self._open_external_url(project_links.github_feedback_url())

    def _on_open_release_page_clicked(self) -> None:
        info = self._last_online_result
        url = info.release_url if info is not None and info.release_url else ""
        if not url:
            url = project_links.github_releases_url()
        self._open_external_url(url)

    # ------------------------------------------------------------------
    # 状态渲染
    # ------------------------------------------------------------------
    def _refresh_online_build_label(self) -> None:
        if not hasattr(self, "lbl_online_build"):
            return
        kind = getattr(self, "_online_build_kind", install_info.BUILD_SOURCE)
        if kind == install_info.BUILD_INSTALLED:
            mode = i18n.tr("安装版（支持软件内更新）")
        elif kind == install_info.BUILD_PORTABLE:
            mode = i18n.tr("便携版 / 单文件版（仅支持跳转项目页手动下载更新）")
        else:
            mode = i18n.tr("源码运行（仅支持跳转项目页手动下载更新）")
        self.lbl_online_build.setText(
            i18n.tr("当前版本：v{version} · {mode}", version=APP_VERSION, mode=mode)
        )

    def _format_online_status(self, info: Optional[github_update.OnlineUpdateInfo]) -> str:
        if info is None:
            if not project_links.repo_configured():
                return i18n.tr(
                    "尚未配置 GitHub 仓库地址：请在 project_links.py 中把 OWNER/REPO 改为实际仓库后重启"
                )
            return i18n.tr("点击「检查在线更新」从 GitHub Releases 获取最新版本")
        status = info.status
        if status == "unconfigured":
            return i18n.tr(
                "尚未配置 GitHub 仓库地址：请在 project_links.py 中把 OWNER/REPO 改为实际仓库后重启"
            )
        if status == "network_error":
            return i18n.tr("在线检查失败（网络不可用或超时）：{detail}", detail=info.error)
        if status == "invalid_response" or status == "invalid_channel":
            return i18n.tr("在线检查失败：{detail}", detail=info.error or status)
        if status == "no_release":
            return i18n.tr("GitHub 发布页里暂时没有可用的安装包")
        if status == "up_to_date":
            return i18n.tr("已是最新版本（当前 v{version}）", version=APP_VERSION)
        if status == "asset_invalid":
            return i18n.tr("发现新版本，但发布包不可用：{detail}", detail=info.error or status)
        if status == "update_available":
            kind = getattr(self, "_online_build_kind", install_info.BUILD_SOURCE)
            if kind == install_info.BUILD_INSTALLED:
                return i18n.tr(
                    "发现新版本 v{version}（{channel} 通道）：点击「下载并安装更新…」下载并校验后自动安装",
                    version=info.version,
                    channel=info.channel,
                )
            return i18n.tr(
                "发现新版本 v{version}：便携版 / 单文件版不支持应用内更新，请点击「打开 GitHub 发布页」下载",
                version=info.version,
            )
        return i18n.tr("在线更新检查未完成：{detail}", detail=info.error or status)

    def _refresh_online_state(self) -> None:
        if not hasattr(self, "lbl_online_update_state"):
            return
        self._refresh_online_build_label()
        if getattr(self, "_online_prepare_running", False):
            self.lbl_online_update_state.setText(i18n.tr("正在下载并校验安装包…"))
        elif getattr(self, "_online_check_running", False):
            self.lbl_online_update_state.setText(i18n.tr("正在检查在线更新…"))
        else:
            self.lbl_online_update_state.setText(
                self._format_online_status(getattr(self, "_last_online_result", None))
            )
        self._refresh_online_actions()

    def _refresh_online_actions(self) -> None:
        if not hasattr(self, "btn_online_update_install"):
            return
        busy = bool(
            getattr(self, "_online_check_running", False)
            or getattr(self, "_online_prepare_running", False)
        )
        self.btn_online_update_check.setEnabled(not busy)
        self.btn_online_update_check.setText(
            i18n.tr("正在检查…")
            if getattr(self, "_online_check_running", False)
            else i18n.tr("检查在线更新")
        )
        kind = getattr(self, "_online_build_kind", install_info.BUILD_SOURCE)
        prepared = getattr(self, "_online_prepared", None)
        info = getattr(self, "_last_online_result", None)
        prepared_ready = bool(
            prepared is not None and prepared.ok and Path(prepared.installer_path).is_file()
        )
        can_install = bool(
            kind == install_info.BUILD_INSTALLED
            and github_update.online_updates_allowed()
            and not busy
            and (prepared_ready or (info is not None and info.update_available))
        )
        self.btn_online_update_install.setEnabled(can_install)
        if getattr(self, "_online_prepare_running", False):
            self.btn_online_update_install.setText(i18n.tr("正在下载…"))
        elif prepared_ready:
            self.btn_online_update_install.setText(i18n.tr("退出并安装更新…"))
        else:
            self.btn_online_update_install.setText(i18n.tr("下载并安装更新…"))

    # ------------------------------------------------------------------
    # 同步 / 异步检查
    # ------------------------------------------------------------------
    def check_online_now(self) -> github_update.OnlineUpdateInfo:
        """同步执行一次在线检查并刷新状态（供测试与 CLI 断言）。"""
        self._online_generation += 1
        self._online_check_running = False
        info = github_update.check_latest(
            str(self.config.get("update.channel", "stable") or "stable")
        )
        self._last_online_result = info
        self._online_prepared = None
        self._refresh_online_state()
        return info

    def _on_online_check_clicked(self) -> None:
        if getattr(self, "_online_closed", False) or getattr(self, "_online_check_running", False):
            return
        self._online_generation += 1
        self._online_cancel_event.clear()
        self._online_check_running = True
        self._online_prepared = None
        self.lbl_online_update_progress.setText("")
        self._refresh_online_state()
        start_online_check(
            self._online_bridge,
            self._online_generation,
            str(self.config.get("update.channel", "stable") or "stable"),
            cancel_event=self._online_cancel_event,
        )

    def _apply_external_online_result(self, info: Any) -> None:
        """主窗口后台在线检查完成后同步刷新卡片。"""
        if getattr(self, "_online_closed", False):
            return
        if isinstance(info, github_update.OnlineUpdateInfo):
            self._last_online_result = info
            self._refresh_online_state()

    def _on_online_check_done(self, generation: int, info: Any) -> None:
        if getattr(self, "_online_closed", False) or generation != self._online_generation:
            return
        try:
            if isinstance(info, github_update.OnlineUpdateInfo):
                self._last_online_result = info
        finally:
            self._online_check_running = False
            self._refresh_online_state()

    def _on_online_check_failed(self, generation: int, message: str) -> None:
        if getattr(self, "_online_closed", False) or generation != self._online_generation:
            return
        try:
            self._last_online_result = github_update.OnlineUpdateInfo(
                ok=False,
                status="network_error",
                channel=str(self.config.get("update.channel", "stable") or "stable"),
                current_version=APP_VERSION,
                error=message or "在线检查失败",
            )
        finally:
            self._online_check_running = False
            self._refresh_online_state()

    # ------------------------------------------------------------------
    # 下载、校验与安装
    # ------------------------------------------------------------------
    def _on_online_progress(self, received: int, total: int) -> None:
        if getattr(self, "_online_closed", False):
            return
        if total > 0:
            percent = max(0, min(100, int(received * 100 / total)))
            self.lbl_online_update_progress.setText(
                i18n.tr(
                    "正在下载：{percent}%（{received} / {total}）",
                    percent=percent,
                    received=_format_bytes(received),
                    total=_format_bytes(total),
                )
            )
        else:
            self.lbl_online_update_progress.setText(
                i18n.tr("正在下载：{received}", received=_format_bytes(received))
            )

    def _online_updates_dir(self) -> Path:
        return datadir.local_root() / "updates" / "online"

    def _on_online_install_clicked(self) -> None:
        if getattr(self, "_online_closed", False):
            return
        if not github_update.online_updates_allowed():
            self._show_update_warning(
                i18n.tr("仅安装版支持软件内更新"),
                github_update.ELEVATED_UPDATE_ERROR,
            )
            self._refresh_online_state()
            return
        kind = getattr(self, "_online_build_kind", install_info.BUILD_SOURCE)
        info = getattr(self, "_last_online_result", None)
        if info is None or not info.update_available:
            self._show_update_info(
                i18n.tr("没有可用更新"), i18n.tr("请先点击「检查在线更新」确认存在新版本")
            )
            return
        if kind != install_info.BUILD_INSTALLED:
            self._show_update_info(
                i18n.tr("仅安装版支持软件内更新"),
                i18n.tr("便携版 / 单文件版只能在 GitHub 发布页下载新版本；即将为你打开项目发布页"),
            )
            self._on_open_release_page_clicked()
            return
        prepared = getattr(self, "_online_prepared", None)
        if prepared is not None and prepared.ok and Path(prepared.installer_path).is_file():
            self._confirm_apply_prepared(prepared)
            return
        if getattr(self, "_online_prepare_running", False):
            return
        size_text = _format_bytes(info.asset_size) if info.asset_size else i18n.tr("未知大小")
        body = "\n".join(
            (
                i18n.tr("将下载 {asset}（{size}）", asset=info.asset_name, size=size_text),
                i18n.tr(
                    "下载后会按发布页 SHA256SUMS.txt 校验安装包完整性；"
                    "若发布页提供签名更新清单，还会校验发布者签名，校验不通过将自动删除。"
                ),
                i18n.tr(
                    "更新版本：v{version}（当前 v{current}）",
                    version=info.version,
                    current=APP_VERSION,
                ),
                i18n.tr("是否继续下载？"),
            )
        )
        if not self._confirm_update_action(i18n.tr("确认下载更新"), body):
            return
        self._online_generation += 1
        self._online_cancel_event.clear()
        self._online_prepare_running = True
        self.lbl_online_update_progress.setText("")
        self._refresh_online_state()
        start_online_prepare(
            self._online_bridge,
            self._online_generation,
            info,
            self._online_updates_dir(),
            cancel_event=self._online_cancel_event,
        )

    def _on_online_prepare_done(self, generation: int, prepared: Any) -> None:
        if getattr(self, "_online_closed", False) or generation != self._online_generation:
            return
        self._online_prepare_running = False
        if not isinstance(prepared, github_update.PreparedUpdate) or not prepared.ok:
            message = getattr(prepared, "error", "") or "下载或校验失败"
            self.lbl_online_update_progress.setText("")
            self._show_update_warning(i18n.tr("下载更新失败"), message)
            self._refresh_online_state()
            return
        self._online_prepared = prepared
        short_sha = prepared.sha256[:16] + "…"
        if getattr(prepared, "manifest_status", "missing") == "verified":
            self.lbl_online_update_progress.setText(
                i18n.tr(
                    "安装包已通过 SHA-256 与签名更新清单校验（key_id：{key}）：{sha256}",
                    key=getattr(prepared, "signer_key_id", "") or "?",
                    sha256=short_sha,
                )
            )
        else:
            self.lbl_online_update_progress.setText(
                i18n.tr(
                    "安装包已通过 SHA-256 校验（发布页未提供签名更新清单，仅完成哈希校验）：{sha256}",
                    sha256=short_sha,
                )
            )
        self._refresh_online_state()
        self._confirm_apply_prepared(prepared)

    def _on_online_prepare_failed(self, generation: int, message: str) -> None:
        if getattr(self, "_online_closed", False) or generation != self._online_generation:
            return
        self._online_prepare_running = False
        self.lbl_online_update_progress.setText("")
        self._show_update_warning(i18n.tr("下载更新失败"), message or "下载或校验失败")
        self._refresh_online_state()

    def _confirm_apply_prepared(self, prepared: github_update.PreparedUpdate) -> None:
        if getattr(prepared, "manifest_status", "missing") == "verified":
            first_line = i18n.tr(
                "更新 v{version} 已下载并通过 SHA-256 与签名更新清单校验。",
                version=prepared.version or "?",
            )
        else:
            first_line = i18n.tr(
                "更新 v{version} 已下载并通过 SHA-256 校验（发布页未提供签名更新清单，未能做发布者签名验证）。",
                version=prepared.version or "?",
            )
        body = "\n".join(
            (
                first_line,
                i18n.tr("确认后将退出 RamC，由独立安装脚本静默覆盖安装并重新启动。"),
                i18n.tr("安装脚本启动安装器前会再次复算安装包 SHA-256，不一致将中止安装。"),
                i18n.tr("安装期间请不要手动移动安装目录；是否现在安装？"),
            )
        )
        if not self._confirm_update_action(i18n.tr("确认安装更新"), body):
            return
        target = self._current_update_target()
        pid, error = github_update.apply_prepared_update(
            prepared,
            target,
            wait_pid=os.getpid(),
            helper_dir=self._online_updates_dir(),
            launch=True,
        )
        if pid is None:
            self._show_update_warning(i18n.tr("无法启动更新安装"), error or "无法启动安装脚本")
            return
        self.lbl_online_update_progress.setText(
            i18n.tr(
                "已启动更新安装脚本（PID {pid}）；RamC 即将退出，安装完成后会自动重新启动。",
                pid=pid,
            )
        )
        quit_signal = getattr(self, "onlineUpdateQuitRequested", None)
        if quit_signal is not None:
            quit_signal.emit()

    def _cancel_online_update(self) -> None:
        self._online_closed = True
        self._online_generation = (getattr(self, "_online_generation", 0) or 0) + 1
        cancel_event = getattr(self, "_online_cancel_event", None)
        if cancel_event is not None:
            cancel_event.set()
        self._online_check_running = False
        self._online_prepare_running = False

    def _retranslate_online_card(self) -> None:
        if not hasattr(self, "lbl_online_update_state"):
            return
        for button, text in (
            (getattr(self, "btn_online_update_install", None), "下载并安装更新…"),
            (getattr(self, "btn_online_update_page", None), "打开 GitHub 发布页"),
            (getattr(self, "btn_project_github", None), "GitHub 项目主页"),
            (getattr(self, "btn_project_feedback", None), "问题反馈"),
            (getattr(self, "btn_project_donate", None), "打赏支持"),
            (getattr(self, "btn_project_qq", None), "QQ 群"),
            (getattr(self, "btn_project_telegram", None), "Telegram 群"),
        ):
            if button is not None:
                translated = i18n.tr(text)
                if text in ("下载并安装更新…", "打开 GitHub 发布页"):
                    # 动态状态会覆盖安装按钮文字，这里只保证可访问名称与页面按钮
                    if text == "打开 GitHub 发布页":
                        button.setText(translated)
                else:
                    button.setText(translated)
                button.setAccessibleName(translated)
        self._refresh_online_state()


def _format_bytes(value: int) -> str:
    number = max(0, int(value or 0))
    if number < 1024:
        return f"{number} B"
    if number < 1024 * 1024:
        return f"{number / 1024:.1f} KB"
    return f"{number / (1024 * 1024):.1f} MB"
