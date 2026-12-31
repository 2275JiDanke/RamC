"""中等严重度审查项 M1–M16 的回归测试。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMessageBox

from app.core.config import Config
from app.core.scan_diff import AgentDiff, summarize
from app.core.scanner import AgentStatus, ProcessMatch
from app.ui import tokens as tk
from app.ui.components.controls import Segmented
from app.ui.components.gauge import StatBlock
from app.ui.components.toast import Toast


# ---------------------------------------------------------------------------
# M1 / M10 / M16 配置写盘与 rules.json 覆盖
# ---------------------------------------------------------------------------
def test_rules_json_override_rejects_ui_edit_and_explains(config):
    config.rules_path.write_text(
        '{"rules": ['
        '{"id": "workbuddy", "process_names": ["custom-kw.exe"]},'
        '{"id": "extra_tool", "name": "Extra", "process_names": ["extra.exe"]}'
        "]}",
        encoding="utf-8",
    )
    cfg = Config(config.path)
    assert "process_names" in cfg.rule_external_fields("workbuddy")

    before = cfg.get_rule("workbuddy")["process_names"]
    assert not cfg.update_rule("workbuddy", {"process_names": ["new.exe"]})
    assert cfg.get_rule("workbuddy")["process_names"] == before
    assert "rules.json" in cfg.last_rule_error

    # 未被覆盖的字段仍可正常修改并落盘
    assert cfg.update_rule("workbuddy", {"alert_mb": 1234})
    assert Config(config.path).get_rule("workbuddy")["alert_mb"] == 1234

    # rules.json 追加的规则不能在 UI 里改 / 删
    assert cfg.is_external_rule("extra_tool")
    assert not cfg.update_rule("extra_tool", {"enabled": False})
    assert not cfg.remove_rule("extra_tool")
    assert "rules.json" in cfg.last_rule_error


def test_rule_save_failure_rolls_back_memory(config, monkeypatch):
    cfg = config
    assert cfg.add_rule({"id": "custom_test", "name": "自定义", "process_names": ["c.exe"]})
    rule_id = "custom_test"
    old_name = cfg.get_rule(rule_id)["name"]

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.core.config.store.save", boom)

    assert not cfg.update_rule(rule_id, {"name": "改名失败"})
    assert cfg.get_rule(rule_id)["name"] == old_name
    assert "保存配置失败" in cfg.last_rule_error

    before_ids = [r["id"] for r in cfg.rules]
    assert not cfg.add_rule({"id": "brand_new", "name": "N", "process_names": ["n.exe"]})
    assert [r["id"] for r in cfg.rules] == before_ids

    assert not cfg.move_rule(before_ids[0], 1)
    assert [r["id"] for r in cfg.rules] == before_ids

    assert not cfg.remove_rule(rule_id)
    assert [r["id"] for r in cfg.rules] == before_ids

    assert not cfg.reset_rules()
    assert [r["id"] for r in cfg.rules] == before_ids


def test_config_set_returns_false_and_rolls_back_on_save_failure(config, monkeypatch):
    cfg = config
    old = cfg.get("ui.density")
    monkeypatch.setattr(
        "app.core.config.store.save", lambda *_a, **_k: (_ for _ in ()).throw(OSError("ro"))
    )
    assert cfg.set("ui.density", "comfortable") is False
    assert cfg.get("ui.density") == old
    assert cfg.set("ui.density", "compact", autosave=False) is True
    assert cfg.get("ui.density") == "compact"


def test_config_save_failure_notifies_listener(config, monkeypatch):
    cfg = config
    seen: list[str] = []
    cfg.add_save_failed_listener(seen.append)
    monkeypatch.setattr(
        "app.core.config.store.save", lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full"))
    )
    assert cfg.save() is False
    assert seen and "保存配置失败" in seen[0]


def test_settings_flush_save_warns_on_failure(main_window, monkeypatch):
    page = main_window.settings_page
    messages: list[str] = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(main_window.config, "save", lambda: False)
    page._flush_save()
    assert messages and "保存设置失败" in messages[0]


# ---------------------------------------------------------------------------
# M2 对比度
# ---------------------------------------------------------------------------
class _FakeConfig:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def test_ensure_contrast_all_presets_both_modes():
    for mode in ("dark", "light"):
        for preset in tk.ACCENT_PRESETS:
            token = tk.Tokens(
                _FakeConfig(
                    **{
                        "ui.theme_mode": mode,
                        "ui.accent": preset["hex"],
                        "ui.font_scale": 100,
                    }
                )
            )
            ratio = tk.contrast_ratio(token.accent_text, token.surface)
            assert ratio >= 4.5, f"{mode}/{preset['name']} 对比度不足：{ratio:.2f}"
            assert token.accent_text != "#000000" or mode == "light"


# ---------------------------------------------------------------------------
# M3 / M12 / M13 / M15 组件
# ---------------------------------------------------------------------------
def test_stat_block_keeps_unit_when_not_passed(qt_application):
    block = StatBlock("次数", "0", "次")
    block.set_value("5")
    assert block.unit.text() == "次"
    block.set_value("6", "MB")
    assert block.unit.text() == "MB"


def test_toast_cancel_hide_when_new_message_arrives(qt_application):
    from PySide6.QtWidgets import QWidget

    parent = QWidget()
    parent.resize(400, 300)
    parent.show()
    toast = Toast(parent)
    toast.show_message("第一条")
    toast._fade_out()
    assert toast._hide_timer.isActive()
    toast.show_message("第二条")
    assert not toast._hide_timer.isActive()
    assert toast.isVisible()
    parent.close()


def test_segmented_recomputes_geometry_on_theme_apply(qt_application):
    seg = Segmented(["短", "长文本选项"])
    before_w = seg.minimumWidth()
    before_h = seg.minimumHeight()
    with tk.use(tk.Tokens(_FakeConfig(**{"ui.font_scale": 160, "ui.density": "comfortable"}))):
        seg.apply_theme()
    assert seg.minimumWidth() > before_w
    assert seg.minimumHeight() >= before_h


def test_status_strip_stops_old_timer_on_persistent_message(main_window):
    strip = main_window.status_strip
    strip.show_message("临时提示", 3000)
    assert strip._timer.isActive()
    strip.show_message("正在清理…", 0)
    assert not strip._timer.isActive()
    strip._reset_message()
    assert strip.message.text() == "就绪"


# ---------------------------------------------------------------------------
# M4 记录页健壮性与口径
# ---------------------------------------------------------------------------
def test_history_page_survives_dirty_records(config):
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": "bad",
            "freed": "oops",
            "scope": "一键优化",
            "settle": {"dropped_mb": "bad", "freed_mb": "bad", "rebound_mb": "bad"},
            "agents": [{"id": "x", "name": "X", "mb": "bad", "procs": "bad"}],
        }
    )
    config.add_history({"ts": 1e20, "freed": 12.0, "scope": "选中清理"})
    page = HistoryPage(config)
    QApplication.processEvents()
    assert page.tree.topLevelItemCount() == 2
    assert page.tree.topLevelItem(1).text(0) == "—"


def test_history_weekly_view_follows_agent_filter(config):
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 1_700_000_000,
            "freed": 600,
            "scope": "一键优化",
            "agents": [{"id": "doubao", "name": "豆包", "mb": 600.0, "procs": 1}],
        }
    )
    config.add_history(
        {
            "ts": 1_700_000_100,
            "freed": 300,
            "scope": "选中清理",
            "agents": [{"id": "cursor", "name": "Cursor", "mb": 300.0, "procs": 1}],
        }
    )
    page = HistoryPage(config)
    QApplication.processEvents()
    page.filter_agent("cursor", "Cursor")
    page._on_view_changed(2)
    page.refresh()
    QApplication.processEvents()
    assert page.week_tree.topLevelItemCount() == 1
    assert "仅看 Cursor" in page.week_hint.text()


def test_history_clear_confirm_and_failure_does_not_claim_success(config, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history({"ts": 1, "freed": 10})
    page = HistoryPage(config)
    QApplication.processEvents()
    cleared: list[bool] = []
    page.cleared.connect(lambda: cleared.append(True))
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page._on_clear()
    assert not cleared and config.history()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(str(a)))
    monkeypatch.setattr(config, "clear_history", lambda: False)
    page._on_clear()
    assert not cleared and warnings


# ---------------------------------------------------------------------------
# M5 / M6 指标口径与状态机
# ---------------------------------------------------------------------------
def _status_with_procs(**kwargs) -> AgentStatus:
    procs = kwargs.pop("processes")
    kwargs.setdefault("rule_id", "x")
    kwargs.setdefault("name", "X")
    kwargs.setdefault("running", True)
    return AgentStatus(**kwargs, processes=procs)


def test_reclaimable_summary_matches_cleanup_rules():
    from app.core.memory import reclaimable_summary

    statuses = [
        _status_with_procs(
            total_memory_mb=350.0,
            processes=[
                ProcessMatch(1, "a.exe", 300.0, 100.0, can_clean=True),
                ProcessMatch(2, "b.exe", 40.0, 10.0, can_clean=True),
                ProcessMatch(3, "c.exe", 999.0, 100.0, can_clean=False),
            ],
        ),
        _status_with_procs(
            rule_id="skip",
            total_memory_mb=500.0,
            processes=[
                ProcessMatch(4, "d.exe", 500.0, 100.0, can_clean=True),
            ],
        ),
    ]
    mb, count, skipped = reclaimable_summary(statuses, ["skip"], 50, True)
    assert (mb, count, skipped) == (300.0, 1, 1)


def test_dashboard_summary_reclaim_excludes_keep_processes(main_window):
    status = _status_with_procs(
        total_memory_mb=500.0,
        total_private_mb=400.0,
        processes=[
            ProcessMatch(1, "a.exe", 300.0, 200.0, can_clean=True),
            ProcessMatch(2, "b.exe", 200.0, 100.0, can_clean=False),
        ],
    )
    dashboard = main_window.dashboard
    dashboard.set_statuses([status])
    assert "300" in dashboard.stat_reclaim.value.text()
    assert "300" not in dashboard.stat_reclaim.unit.text()


def test_dashboard_row_highlight_uses_per_agent_limit(main_window):
    status = AgentStatus(
        rule_id="x",
        name="X",
        running=True,
        total_memory_mb=500.0,
        total_private_mb=500.0,
        alert_mb=300,
        processes=[ProcessMatch(1, "a.exe", 500.0, 500.0, can_clean=True)],
    )
    dashboard = main_window.dashboard
    dashboard.set_statuses([status])
    item = dashboard.tree.topLevelItem(0)
    assert item is not None
    assert item.foreground(5).color().name() == QColor(tk.current().warning).name()


def test_dashboard_busy_survives_rebuild(main_window):
    status = _status_with_procs(
        total_memory_mb=100.0,
        total_private_mb=50.0,
        processes=[ProcessMatch(1, "a.exe", 100.0, 50.0, can_clean=True)],
    )
    dashboard = main_window.dashboard
    dashboard.set_statuses([status])
    item = dashboard.tree.topLevelItem(0)
    assert item is not None
    item.setCheckState(0, Qt.Checked)
    assert dashboard._checked_pids()
    dashboard.set_busy(True)
    assert not dashboard.btn_selected.isEnabled()
    dashboard.set_statuses([status])
    assert not dashboard.btn_selected.isEnabled()
    assert not dashboard.btn_all.isEnabled()
    dashboard.set_busy(False)
    assert dashboard.btn_selected.isEnabled()


def test_checked_pids_includes_hidden_checked_processes(main_window):
    status = _status_with_procs(
        total_memory_mb=100.0,
        total_private_mb=50.0,
        processes=[
            ProcessMatch(1, "alpha.exe", 60.0, 30.0, can_clean=True),
            ProcessMatch(2, "beta.exe", 40.0, 20.0, can_clean=True),
        ],
    )
    dashboard = main_window.dashboard
    dashboard.set_statuses([status])
    dashboard.search.setText("alpha.exe")
    dashboard._apply_filter()
    parent = dashboard.tree.topLevelItem(0)
    assert parent is not None
    parent.setCheckState(0, Qt.Checked)
    assert sorted(dashboard._checked_pids()) == [1, 2]


# ---------------------------------------------------------------------------
# M7 自动回收的提示与冷却
# ---------------------------------------------------------------------------
def test_auto_clean_failure_does_not_claim_or_start_cooldown(main_window, monkeypatch):
    alerts = main_window.alerts
    calls: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False: calls.append(
            {"reason": reason, "auto": auto_cleaned}
        ),
    )
    main_window.config.set("monitor.agent_limit_enabled", True, autosave=False)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)
    main_window.config.set("monitor.agent_limit_auto_clean", True, autosave=False)
    results = iter([False, False, True, True])
    seen: list[str] = []
    alerts.clean_handler = lambda rid: (seen.append(rid), next(results))[1]
    status = AgentStatus(rule_id="x", name="X", running=True, total_memory_mb=2000.0)
    snap = type("S", (), {"percent": 10.0})()
    alerts.check([status], snap)
    assert calls and calls[-1]["auto"] is False
    assert not any(key.endswith("|limit") for key in alerts._last_alert), "失败不应写冷却"
    alerts.check([status], snap)
    assert len(seen) == 2
    alerts.check([status], snap)
    assert calls[-1]["auto"] is True
    assert any(key.endswith("|limit") for key in alerts._last_alert)


# ---------------------------------------------------------------------------
# M9 扫描对比汇总
# ---------------------------------------------------------------------------
def test_summarize_threshold_keeps_before_after_delta_consistent():
    diffs = [
        AgentDiff("a", "A", 1000.0, 1300.0, 1, 1, False, False),
        AgentDiff("b", "B", 1000.0, 1020.0, 1, 1, False, False),
    ]
    full = summarize(diffs)
    assert full["after_mb"] - full["before_mb"] == full["delta_mb"]
    big = summarize(diffs, 50)
    assert big["before_mb"] == 1000.0 and big["after_mb"] == 1300.0
    assert big["delta_mb"] == 300.0
    assert big["agents"] == 1


def test_scan_compare_empty_resets_summary(qt_application):
    from app.ui.scan_compare_dialog import ScanCompareDialog

    dialog = ScanCompareDialog()
    # 只有对比成功且没有差异时才显示「完全一致」；未对比状态不能误报
    dialog.lbl_summary.setText("旧汇总")
    dialog._diffs = []
    dialog._fill()
    assert "完全一致" not in dialog.lbl_summary.text()
    dialog._compare_state = "ok"
    dialog._fill()
    assert "完全一致" in dialog.lbl_summary.text()


# ---------------------------------------------------------------------------
# M11 安装器脚本安全
# ---------------------------------------------------------------------------
def test_setup_app_quotes_powershell_and_scopes_process_kill(tmp_path, monkeypatch):
    from installer import setup_app

    quoted = setup_app._ps_quote(r"C:\Users\O'Brien\AppData\Local\Programs\RamC")
    assert "''" in quoted and quoted.startswith("'") and quoted.endswith("'")

    target = tmp_path / "O'Brien" / "RamC"
    target.mkdir(parents=True)
    setup_app.write_uninstaller(target)
    text = (target / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert "O''Brien" in text
    assert "Where-Object" in text and "-ieq $exe" in text
    assert "Stop-Process -Force" not in text
    assert "Uninstall\\RamC" in text and "Uninstall\\RamC" in text
    assert "Join-Path $full 'RamC.exe'" in text

    def fake_run(*_args, **_kwargs):
        return subprocess.CompletedProcess([], 1, b"", b"boom")

    monkeypatch.setattr(setup_app.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="boom"):
        setup_app._powershell("throw 'boom'")


def test_install_and_uninstall_scripts_guard_target_and_key():
    root = Path(__file__).resolve().parents[1] / "installer"
    install = (root / "install.ps1").read_text(encoding="utf-8")
    uninstall = (root / "uninstall.ps1").read_text(encoding="utf-8")
    assert "Assert-SafeTarget" in install
    assert "Uninstall\\RamC" in install and "Uninstall\\RamC" in install
    assert "GetFolderPath('Desktop')" in uninstall
    assert "拒绝卸载受保护目录" in uninstall
    assert "RamC.exe" in uninstall and "uninstall.ps1" in uninstall
