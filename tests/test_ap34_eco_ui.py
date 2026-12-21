"""AP34（v0.53.0）：省内存模式界面与主窗口接线测试。"""

from __future__ import annotations

from typing import Any, List, Optional

import pytest

from app.core import eco
from app.core.eco import EcoEntry, PlanItem
from app.core.scanner import AgentStatus, ProcessMatch
from app.ui import dashboard as dashboard_module
from app.ui.dashboard import ROLE_ID
from app.ui.settings import SettingsPage


def _win11(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "is_supported", lambda: (True, ""))


class _Win:
    """假 Win32：所有修改都成功，并记录调用。"""

    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.closed: List[int] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "_Win":
        monkeypatch.setattr(eco, "is_supported", lambda: (True, ""))
        monkeypatch.setattr(eco, "foreground_pids", lambda: set())
        monkeypatch.setattr(eco, "is_elevated", lambda: False)
        monkeypatch.setattr(eco, "process_create_time", lambda pid: 1000.0)
        monkeypatch.setattr(eco, "process_name", lambda pid: "doubao.exe")
        monkeypatch.setattr(eco, "_open_process", lambda pid: 700 + int(pid))
        monkeypatch.setattr(eco, "_close_handle", lambda handle: self.closed.append(handle))
        monkeypatch.setattr(eco, "_get_priority", lambda handle: 32)
        monkeypatch.setattr(eco, "_set_priority", self._ok("priority"))
        monkeypatch.setattr(eco, "_set_qos", self._qos)
        monkeypatch.setattr(eco, "_set_memory_priority", self._ok("memory"))
        return self

    def _ok(self, name: str):
        def fn(handle: int, value: int) -> bool:
            self.calls.append((name, handle, value))
            return True

        return fn

    def _qos(self, handle: int, enabled: bool) -> bool:
        self.calls.append(("qos", handle, enabled))
        return True


def _status(rule_id: str = "doubao", name: str = "豆包", pid: int = 4321) -> AgentStatus:
    return AgentStatus(
        rule_id=rule_id,
        name=name,
        running=True,
        processes=[ProcessMatch(pid=pid, name="doubao.exe", memory_mb=200.0, private_mb=100.0)],
        total_memory_mb=200.0,
        total_private_mb=100.0,
        cpu_percent=5.0,
    )


def _agent_item(dashboard, rule_id: str):
    root = dashboard.tree.invisibleRootItem()
    for index in range(root.childCount()):
        item = root.child(index)
        if item is not None and item.data(0, ROLE_ID) == rule_id:
            return item
    raise AssertionError(f"找不到 Agent 行 {rule_id}")


# ---------------- 设置页 ----------------
def test_settings_eco_card_shown_on_win11(config, qtbot, monkeypatch):
    _win11(monkeypatch)
    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert hasattr(page, "lbl_eco_status")
    assert "尚未作用于任何进程" in page.lbl_eco_status.text()
    assert not page.btn_eco_restore.isEnabled()

    config.eco_store.save(
        [
            EcoEntry(
                pid=4321,
                name="chrome.exe",
                rule_id="chrome",
                create_time=1.0,
                applied_ts=2.0,
            )
        ]
    )
    page.refresh_eco_status()
    text = page.lbl_eco_status.text()
    assert "已作用于 1 个 Agent" in text and "1 个进程" in text
    assert "减少调度机会" in text and "不减少内存占用" in text
    assert page.btn_eco_restore.isEnabled()
    assert "chrome.exe（PID 4321）" in page.lbl_eco_status.toolTip()

    seen: List[bool] = []
    page.ecoRestoreRequested.connect(lambda: seen.append(True))
    page.btn_eco_restore.click()
    assert seen == [True]


def test_settings_eco_card_hidden_off_win11(config, qtbot, monkeypatch):
    monkeypatch.setattr(eco, "is_supported", lambda: (False, "仅支持 Windows 11"))
    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert not hasattr(page, "lbl_eco_status")
    assert not hasattr(page, "btn_eco_restore")


# ---------------- 控制台右键 ----------------
class _FakeAction:
    def __init__(self, text: str) -> None:
        self._text = text
        self._enabled = True

    def text(self) -> str:
        return self._text

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802 - Qt 命名
        self._enabled = bool(enabled)

    def isEnabled(self) -> bool:  # noqa: N802 - Qt 命名
        return self._enabled


def _capture_menu(monkeypatch, pick: str) -> List[List[tuple]]:
    """替换模块里的 QMenu：不弹真实模态菜单，记录条目并按 pick 返回被点的一项。"""
    seen: List[List[tuple]] = []

    class FakeMenu:
        def __init__(self, parent: Any = None) -> None:
            self._actions: List[_FakeAction] = []

        def addAction(self, text: str) -> _FakeAction:  # noqa: N802
            action = _FakeAction(text)
            self._actions.append(action)
            return action

        def addSeparator(self) -> None:  # noqa: N802
            self._actions.append(_FakeAction("---"))

        def actions(self) -> List[_FakeAction]:
            return list(self._actions)

        def exec(self, pos: Any = None) -> Optional[_FakeAction]:
            seen.append([(action.text(), action.isEnabled()) for action in self._actions])
            if not pick:
                return None
            for action in self._actions:
                if pick in action.text():
                    return action
            return None

    monkeypatch.setattr(dashboard_module, "QMenu", FakeMenu)
    return seen


def test_dashboard_menu_hidden_on_unsupported(main_window, monkeypatch):
    dashboard = main_window.dashboard
    dashboard.set_statuses([_status()])
    item = _agent_item(dashboard, "doubao")
    monkeypatch.setattr(dashboard.tree, "itemAt", lambda pos: item)
    monkeypatch.setattr(eco, "is_supported", lambda: (False, "仅 Windows 11"))
    seen = _capture_menu(monkeypatch, "不会匹配")
    dashboard._show_tree_menu(dashboard.tree.visualItemRect(item).center())
    labels = [text for text, _enabled in seen[0]]
    assert not any("省内存" in text for text in labels)


def test_dashboard_menu_disabled_hint_when_eco_off(main_window, monkeypatch):
    dashboard = main_window.dashboard
    main_window.config.set("eco.enabled", False, autosave=False)
    dashboard.set_statuses([_status()])
    item = _agent_item(dashboard, "doubao")
    monkeypatch.setattr(dashboard.tree, "itemAt", lambda pos: item)
    _win11(monkeypatch)
    seen = _capture_menu(monkeypatch, "不会匹配")
    dashboard._show_tree_menu(dashboard.tree.visualItemRect(item).center())
    labels = seen[0]
    hint = [pair for pair in labels if "省内存模式" in pair[0]]
    assert hint and hint[0][1] is False
    assert "设置 → 清理策略" in hint[0][0]


def test_dashboard_menu_apply_and_restore_signals(main_window, monkeypatch):
    dashboard = main_window.dashboard
    main_window.config.set("eco.enabled", True, autosave=False)
    _win11(monkeypatch)
    dashboard.set_statuses([_status()])
    item = _agent_item(dashboard, "doubao")
    monkeypatch.setattr(dashboard.tree, "itemAt", lambda pos: item)
    applied: List[str] = []
    restored: List[str] = []
    dashboard.ecoApplyRequested.connect(applied.append)
    dashboard.ecoRestoreRequested.connect(restored.append)

    _capture_menu(monkeypatch, "开启省内存模式")
    dashboard._show_tree_menu(dashboard.tree.visualItemRect(item).center())
    assert applied == ["doubao"]

    # 账本里已有该 Agent：菜单显示「重新应用」与可用的「恢复默认调度」
    main_window.config.eco_store.save(
        [EcoEntry(pid=4321, name="doubao.exe", rule_id="doubao", create_time=1000.0)]
    )
    dashboard.set_statuses([_status()])
    seen = _capture_menu(monkeypatch, "恢复默认调度")
    dashboard._show_tree_menu(dashboard.tree.visualItemRect(item).center())
    labels = dict(seen[-1])
    assert any(text.startswith("重新应用省内存模式") for text in labels)
    assert labels["恢复默认调度（此 Agent）"] is True
    assert restored == ["doubao"]


def test_dashboard_tooltip_marks_eco_applied(main_window, monkeypatch):
    dashboard = main_window.dashboard
    _win11(monkeypatch)
    main_window.config.eco_store.save(
        [EcoEntry(pid=4321, name="doubao.exe", rule_id="doubao", create_time=1000.0)]
    )
    dashboard.set_statuses([_status()])
    item = _agent_item(dashboard, "doubao")
    assert "省内存模式：已开启（减少调度机会，不减少内存占用）" in item.toolTip(1)


# ---------------- 主窗口接线 ----------------
def test_main_window_apply_requires_enabled(main_window, monkeypatch):
    main_window.config.set("eco.enabled", False, autosave=False)
    main_window.statuses = [_status()]
    win = _Win().install(monkeypatch)
    main_window._on_eco_apply("doubao")
    assert win.calls == []
    assert main_window.config.eco_store.load() == []


def test_main_window_apply_and_restore_rule(main_window, monkeypatch):
    main_window.config.set("eco.enabled", True, autosave=False)
    main_window.statuses = [_status()]
    win = _Win().install(monkeypatch)

    main_window._on_eco_apply("doubao")
    entries = main_window.config.eco_store.load()
    assert len(entries) == 1
    assert entries[0].pid == 4321 and entries[0].rule_id == "doubao"
    assert entries[0].priority_changed and entries[0].qos_changed and entries[0].memory_changed
    assert entries[0].original_priority == 32
    assert ("qos", 700 + 4321, True) in win.calls
    assert win.closed == [700 + 4321]

    main_window._on_eco_restore_rule("doubao")
    assert main_window.config.eco_store.load() == []
    assert ("priority", 700 + 4321, 32) in win.calls
    assert ("qos", 700 + 4321, False) in win.calls
    assert ("memory", 700 + 4321, eco.MEMORY_PRIORITY_NORMAL) in win.calls


def test_main_window_restore_all(main_window, monkeypatch):
    main_window.config.eco_store.save(
        [
            EcoEntry(
                pid=4321,
                name="doubao.exe",
                rule_id="doubao",
                create_time=1000.0,
                applied_ts=1.0,
                priority_changed=True,
                original_priority=32,
                qos_changed=True,
                memory_changed=True,
            )
        ]
    )
    _Win().install(monkeypatch)
    main_window._on_eco_restore_all()
    assert main_window.config.eco_store.load() == []


def test_main_window_restore_all_empty(main_window):
    main_window._on_eco_restore_all()
    assert main_window.config.eco_store.load() == []


def test_toggle_eco_off_restores_processes(main_window, monkeypatch):
    main_window.config.set("eco.enabled", True, autosave=False)
    main_window.statuses = [_status()]
    win = _Win().install(monkeypatch)
    main_window._on_eco_apply("doubao")
    assert len(main_window.config.eco_store.load()) == 1

    # 关闭总开关 → 行为刷新时自动恢复并清账
    main_window.config.set("eco.enabled", False, autosave=False)
    main_window._on_behavior_changed()
    assert main_window.config.eco_store.load() == []
    assert ("qos", 700 + 4321, False) in win.calls


def test_startup_restores_leftover_ledger_when_disabled(config, qtbot, monkeypatch):
    """配置写盘失败/异常退出留下账本且总开关关闭：下次启动恢复默认调度。"""
    from app.ui.main_window import MainWindow

    _Win().install(monkeypatch)
    config.eco_store.save(
        [
            EcoEntry(
                pid=4321,
                name="doubao.exe",
                rule_id="doubao",
                create_time=1000.0,
                applied_ts=1.0,
                priority_changed=True,
                original_priority=32,
                qos_changed=True,
                memory_changed=True,
            )
        ]
    )
    config.set("monitor.auto_scan", False)
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        assert config.eco_store.load() == []
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_plan_item_type_importable() -> None:
    # 冒烟：测试辅助引用的数据类字段保持稳定
    item = PlanItem(pid=1, name="a.exe", rule_id="a")
    assert item.pid == 1 and item.rule_id == "a"