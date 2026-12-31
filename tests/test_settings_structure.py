"""
test_settings_structure.py - 设置页拆分后的结构约束

v0.25.4 把 settings.py 拆成四块（页面 / 规则子页 / 对话框 / 表格）。
功能测试只能证明「现在还能用」，这几条断言负责盯住「拆散的形状」：

1. 旧路径 `from app.ui.settings import ...` 仍然拿到同一批对象，
   外部代码与测试不必跟着改 import；
2. 规则子页确实住在 settings_rules，而不是又被塞回页面里；
3. settings.py 不能再长回去——行数是这次拆分最容易被悄悄破坏的指标。
"""

from __future__ import annotations

from pathlib import Path


def test_legacy_exports_point_to_split_modules() -> None:
    """旧 import 路径仍可用，且与拆分后的模块是同一个类对象。"""
    from app.ui import settings, settings_dialogs, settings_widgets
    from app.ui.settings import CleanupSkipDialog, RuleTable, SettingsPage

    assert RuleTable is settings_widgets.RuleTable
    assert CleanupSkipDialog is settings_dialogs.CleanupSkipDialog
    assert SettingsPage is settings.SettingsPage


def test_settings_page_inherits_rules_mixin() -> None:
    """规则子页通过 mixin 装配，方法本体只存在于 settings_rules。"""
    from app.ui.settings import SettingsPage
    from app.ui.settings_rules import SettingsRulesMixin

    assert issubclass(SettingsPage, SettingsRulesMixin)
    assert SettingsPage._build_rules is SettingsRulesMixin._build_rules
    assert SettingsPage._load_rules is SettingsRulesMixin._load_rules
    assert SettingsPage._on_rows_moved is SettingsRulesMixin._on_rows_moved


def test_settings_page_inherits_monitor_and_cleanup_mixins() -> None:
    """v0.27.0：监控 / 扫描性能与清理策略也各自成块，页面里不该再有方法体。"""
    from app.ui.settings import SettingsPage
    from app.ui.settings_cleanup import SettingsCleanupMixin
    from app.ui.settings_monitor import SettingsMonitorMixin

    assert issubclass(SettingsPage, SettingsMonitorMixin)
    assert issubclass(SettingsPage, SettingsCleanupMixin)
    assert SettingsPage._build_monitor is SettingsMonitorMixin._build_monitor
    assert SettingsPage.update_scan_timings is SettingsMonitorMixin.update_scan_timings
    assert SettingsPage._build_scan_performance is SettingsMonitorMixin._build_scan_performance
    assert SettingsPage._build_cleanup is SettingsCleanupMixin._build_cleanup
    assert SettingsPage.refresh_cleanup_skip is SettingsCleanupMixin.refresh_cleanup_skip
    # 拆出去的方法不该在页面模块里再留一份
    own = vars(SettingsPage)
    for name in ("_build_monitor", "_build_scan_performance", "_build_cleanup"):
        assert name not in own, f"{name} 还在 SettingsPage 里，说明方法体没有真正搬走"


def test_settings_module_stays_under_budget() -> None:
    """settings.py 只留装配与外观/运行子页，超过 900 行说明有人在往里塞东西。"""
    source = Path(__file__).resolve().parents[1] / "app" / "ui" / "settings.py"
    lines = source.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 900, f"settings.py 已涨到 {len(lines)} 行，应拆到 settings_*.py"
