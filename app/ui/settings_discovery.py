"""settings_discovery.py - 规则页“发现本机大内存应用”入口 Mixin。"""

from __future__ import annotations

from typing import Any


class SettingsDiscoveryMixin:
    """给设置页规则分区接入发现对话框；刷新逻辑复用现有规则表加载。"""

    def _open_app_discovery(self) -> None:
        from .app_discovery_dialog import AppDiscoveryDialog

        host: Any = self
        dialog = AppDiscoveryDialog(host.config, host)
        dialog.rulesAdded.connect(self._on_discovery_rules_added)
        dialog.exec()

    def _on_discovery_rules_added(self, _count: int) -> None:
        host: Any = self
        load_rules = getattr(host, "_load_rules", None)
        if callable(load_rules):
            load_rules()
        apply_filter = getattr(host, "_apply_rule_filter", None)
        if callable(apply_filter):
            apply_filter()
        changed = getattr(host, "rulesChanged", None)
        emit = getattr(changed, "emit", None)
        if callable(emit):
            emit()
