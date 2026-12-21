"""welcome_dialog.py - 首次打开 RamC 时的欢迎与使用提示弹窗。

两个明确选项：
  - 以后不再弹出：写入 ``meta.welcome_notice_dismissed``；
  - 仅关闭这次弹窗（或直接点右上角关闭）：不写配置，下次启动仍会提示。
"""

from __future__ import annotations

import contextlib
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import i18n
from ..core.constants import APP_NAME, APP_VERSION


class WelcomeDialog(QDialog):
    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.dismissed_forever = False
        self.setObjectName("WelcomeDialog")
        self.setWindowTitle(f"{APP_NAME} · v{APP_VERSION}")
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setMaximumWidth(600)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(12)

        title = QLabel(i18n.tr("欢迎使用 {name}", name=APP_NAME))
        title.setObjectName("CardTitle")
        title.setTextFormat(Qt.PlainText)
        layout.addWidget(title)

        version = QLabel(
            i18n.tr("当前版本 v{version} · 开源协议 Apache-2.0", version=APP_VERSION)
        )
        version.setObjectName("Hint")
        version.setTextFormat(Qt.PlainText)
        layout.addWidget(version)

        intro = QLabel(
            i18n.tr(
                "RamC 用于监控 Windows 上 AI Agent 辅助进程的内存占用，"
                "并在你明确确认后按规则回收闲置进程、释放内存。"
            )
        )
        intro.setObjectName("FieldDesc")
        intro.setTextFormat(Qt.PlainText)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        features_box = QWidget()
        features_layout = QVBoxLayout(features_box)
        features_layout.setContentsMargins(0, 4, 0, 4)
        features_layout.setSpacing(6)
        for line in (
            "控制台实时查看各 Agent 内存、趋势与清理回读结果",
            "清理、暂存更新与管理员操作都需要明确确认；不上传遥测数据",
            "安装版可在「设置 → 运行 → 维护 → 软件更新」中检查并安装在线更新",
            "便携版与单文件版请到 GitHub 发布页手动下载新版本",
            "项目主页、问题反馈、QQ 群 / Telegram 群与打赏入口都在「软件更新」设置卡中",
        ):
            label = QLabel("• " + i18n.tr(line))
            label.setObjectName("FieldDesc")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            features_layout.addWidget(label)
        layout.addWidget(features_box)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch(1)
        self.btn_close_once = QPushButton(i18n.tr("仅关闭这次弹窗"))
        self.btn_close_once.setObjectName("Soft")
        self.btn_close_once.setCursor(Qt.PointingHandCursor)
        self.btn_close_once.setAccessibleName(i18n.tr("仅关闭这次弹窗"))
        self.btn_close_once.clicked.connect(self.reject)
        self.btn_never = QPushButton(i18n.tr("以后不再弹出"))
        self.btn_never.setObjectName("Primary")
        self.btn_never.setCursor(Qt.PointingHandCursor)
        self.btn_never.setAccessibleName(i18n.tr("以后不再弹出"))
        self.btn_never.clicked.connect(self._dismiss_forever)
        actions.addWidget(self.btn_close_once)
        actions.addWidget(self.btn_never)
        layout.addLayout(actions)

        self._apply_support()

    def _apply_support(self) -> None:
        try:
            from .accessibility import apply_ui_support

            apply_ui_support(self)
        except Exception:  # noqa: BLE001 - 无障碍是增强能力，不能阻断首启弹窗
            pass

    def _dismiss_forever(self) -> None:
        self.dismissed_forever = True
        self.config.set("meta.welcome_notice_dismissed", True)
        with contextlib.suppress(Exception):  # 保存失败时仍关闭弹窗，下次再提示
            self.config.save()
        self.accept()


def should_show_welcome(config: Any) -> bool:
    try:
        return not bool(config.get("meta.welcome_notice_dismissed", False))
    except Exception:
        return True