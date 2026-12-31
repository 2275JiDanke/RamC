"""settings_protocol.py - 设置页「ramc:// 协议」状态与注册控制。

从 settings.py 拆出，避免设置页主模块继续膨胀；只负责展示协议状态与执行注册/取消注册。
"""

from __future__ import annotations

from typing import cast

from PySide6.QtWidgets import QMessageBox, QWidget

from ..core import i18n, url_protocol
from .safe_text import escape_qt_text


class SettingsProtocolMixin:
    """设置页 ramc:// 协议注册卡片（与 settings.py 通过 mixin 组合）。"""

    def _refresh_protocol_state(self) -> None:
        status = url_protocol.protocol_status()
        if not status["supported"]:
            self.lbl_protocol_state.setText(i18n.tr("· 当前系统不支持 ramc:// 协议注册"))
            self.btn_protocol.setEnabled(False)
            return
        if status["registered"]:
            self.lbl_protocol_state.setText(
                i18n.tr("✓ 已注册：{command}", command=status["command"])
            )
            self.btn_protocol.setText(i18n.tr("取消注册"))
        else:
            self.lbl_protocol_state.setText(
                i18n.tr("· 未注册：规则包仍可在「规则 → 导入规则包」手动选择")
            )
            self.btn_protocol.setText(i18n.tr("注册链接协议"))
        self.btn_protocol.setEnabled(True)

    def _toggle_protocol(self) -> None:
        from .error_guidance import with_next_step

        action = (
            url_protocol.unregister_protocol
            if url_protocol.is_registered()
            else url_protocol.register_protocol
        )
        ok, message = action()
        self._refresh_protocol_state()
        self.statusMessage.emit(message)
        if not ok:
            QMessageBox.warning(
                cast(QWidget, self),
                i18n.tr("ramc:// 协议"),
                escape_qt_text(with_next_step(i18n.translate_text(message), "protocol_failed")),
            )
