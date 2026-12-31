"""AP59：外部审计 P2 第一批（P2-14 + P2-15）回归测试。"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox

import app.ui.settings_backup as settings_backup_module
import app.ui.settings_rules as settings_rules_module
from app.core import cli
from app.core.config import Config
from app.core.notifications import NotificationStore
from app.core.rule_pack import PackPreview
from app.ui.notifications_dialog import NotificationCenterDialog
from app.ui.report_dialog import ReportDialog
from app.ui.rule_pack_dialog import RulePackPreviewDialog
from app.ui.settings import SettingsPage


# ---------------------------------------------------------------------------
# P2-14：外部字符串纯文本化、CLI 控制字符净化
# ---------------------------------------------------------------------------
def test_rule_pack_preview_labels_use_plain_text(qtbot):
    preview = PackPreview(
        ok=True,
        name="<b>包</b>",
        version="1.0.0",
        publisher="<i>发布者</i>",
        description='<a href="http://evil">详情</a>',
        checksum="a" * 64,
        signature_status="unsigned",
        signature_detail="<script>x</script>",
        rules=[{"id": "r1", "name": "Rule", "process_names": ["r.exe"]}],
        fresh=[{"id": "r1", "name": "Rule", "process_names": ["r.exe"]}],
        warnings=["<img src=x>"],
    )
    dialog = RulePackPreviewDialog(preview)
    qtbot.addWidget(dialog)
    labels = dialog.findChildren(QLabel)
    assert labels
    assert all(label.textFormat() == Qt.PlainText for label in labels)


def test_notification_dialog_labels_use_plain_text(qtbot, tmp_path):
    store = NotificationStore(tmp_path / "notifications.json")
    store.add("alert", "<b>标题</b>", "<img src=x>正文", level="warn")
    dialog = NotificationCenterDialog(store)
    qtbot.addWidget(dialog)
    assert dialog.cards
    card = dialog.cards[0]
    assert card.lbl_body is not None
    labels = [
        label
        for label in card.findChildren(QLabel)
        if label.objectName() in {"NotifTitle", "FieldDesc", "ChipDim"}
    ]
    assert {label.objectName() for label in labels} == {"NotifTitle", "FieldDesc", "ChipDim"}
    assert all(label.textFormat() == Qt.PlainText for label in labels)


def test_report_dialog_dynamic_labels_use_plain_text(qtbot, config):
    dialog = ReportDialog(config)
    qtbot.addWidget(dialog)
    for name in (
        "lbl_period",
        "lbl_conclusion",
        "lbl_cost",
        "lbl_memory",
        "lbl_skip",
        "lbl_advice",
        "lbl_schedule",
    ):
        assert getattr(dialog, name).textFormat() == Qt.PlainText, name


def test_cli_sanitize_terminal_text_escapes_controls_keeps_newlines():
    raw = "\x1b[31m红\x9b2J\x7f\x07\r\n\tOK"
    cleaned = cli.sanitize_terminal_text(raw)
    assert "\x1b" not in cleaned
    assert "\x9b" not in cleaned
    assert "\x7f" not in cleaned
    assert "\x07" not in cleaned
    assert cleaned.endswith("\r\n\tOK")
    assert "\\x1b[31m" in cleaned and "\\x9b2J" in cleaned


def test_cli_out_sanitizes_terminal_controls(capsys):
    cli._out("\x1b[31m危险\x9b2J\n")
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\x9b" not in out
    assert "\\x1b[31m" in out and "\\x9b2J" in out


def test_cli_json_escapes_del_and_c1(capsys):
    cli._emit_json({"text": "a\x7fb\x9bc"})
    out = capsys.readouterr().out
    assert "\x7f" not in out and "\x9b" not in out
    assert "\\u007f" in out.lower()
    assert "\\u009b" in out.lower()


# ---------------------------------------------------------------------------
# P2-15：设置页策略锁定 / 回滚 / 统计 / 备份
# ---------------------------------------------------------------------------
def test_managed_numeric_change_rolls_back_and_warns(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    key = "monitor.scan_interval_sec"
    widget = page._bound_widgets[key]
    before = widget.value()
    messages = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(cfg, "is_managed", lambda k: k == key)
    assert page._on_value_changed(key, before + 5, widget) is False
    assert widget.value() == before
    assert cfg.get(key) == before
    assert any("企业策略" in msg or "策略管理" in msg for msg in messages)


def test_llm_port_and_timeout_are_policy_locked_and_rollback(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    managed = {"llm.ollama_port", "llm.timeout_sec"}
    monkeypatch.setattr(cfg, "is_managed", lambda k: k in managed)
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    port = page.spin_llm_ollama_port
    timeout = page.spin_llm_timeout
    assert port.isEnabled() is False
    assert timeout.isEnabled() is False
    assert "企业策略" in port.toolTip()
    assert "企业策略" in timeout.toolTip()

    old_port = port.value()
    port.setValue(old_port + 1 if old_port < 65535 else old_port - 1)
    assert port.value() == old_port
    assert cfg.get("llm.ollama_port") == old_port

    old_timeout = timeout.value()
    timeout.setValue(old_timeout + 5)
    assert timeout.value() == old_timeout
    assert cfg.get("llm.timeout_sec") == old_timeout


def test_managed_schedule_times_stay_disabled_after_toggle(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("cleanup.schedule_enabled", True)
    managed = "cleanup.schedule_times"
    monkeypatch.setattr(cfg, "is_managed", lambda k: k == managed)
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    assert page.time_new.isEnabled() is False
    assert page.btn_add_time.isEnabled() is False
    before = list(page._schedule_times)

    # 总开关来回切换后，托管控件仍保持禁用
    page.sw_schedule.toggle()
    page.sw_schedule.toggle()
    assert page.time_new.isEnabled() is False
    assert page.btn_add_time.isEnabled() is False

    # 模拟 _on_add_time / _remove_time：先改内存列表，再传 previous 回滚
    candidate = [*before, "23:30"]
    page._schedule_times = candidate
    assert page._persist_times(before) is False
    assert page._schedule_times == before
    page._on_add_time()
    assert page._schedule_times == before


def test_schedule_battery_switch_disabled_when_schedule_off(tmp_path, qtbot):
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("cleanup.schedule_enabled", False)
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    assert page.sw_schedule_battery.isEnabled() is False
    page.sw_schedule.toggle()
    assert page.sw_schedule.isChecked() is True
    assert page.sw_schedule_battery.isEnabled() is True
    page.sw_schedule.toggle()
    assert page.sw_schedule_battery.isEnabled() is False


def test_task_hint_does_not_call_schtasks_on_timer_or_spin(tmp_path, qtbot, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "app.core.schedule_task.describe",
        lambda *a, **k: calls.append(1) or ("ok", "就绪"),
    )
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    initial = len(calls)
    assert initial >= 1

    for _ in range(5):
        page._refresh_schedule_hint()
    assert len(calls) == initial

    page.spin_schedule_idle.setValue(page.spin_schedule_idle.value() + 2)
    assert len(calls) == initial

    # 计划配置变化时才重新计算
    page.sw_schedule_task.toggle()
    assert len(calls) == initial + 1
    page._refresh_schedule_hint()
    assert len(calls) == initial + 1


def test_restore_backup_blocks_save_before_modal_notice(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    page._save_timer.start(1000)
    info = SimpleNamespace(
        app_version="0.65.3",
        rules_count=2,
        created_text=lambda: "2026-12-19 10:00",
    )
    fake_backup = tmp_path / "backup.zip"
    fake_backup.write_bytes(b"x")
    observed = {}

    monkeypatch.setattr(
        settings_backup_module,
        "QFileDialog",
        SimpleNamespace(getOpenFileName=lambda *a, **k: (str(fake_backup), "")),
    )
    monkeypatch.setattr(
        settings_backup_module,
        "load_backup",
        lambda _path: SimpleNamespace(info=info, config_text="{}", rules_text=None, digest=""),
    )
    monkeypatch.setattr(
        settings_backup_module,
        "restore_backup_snapshot",
        lambda _snapshot, _cfg, _rules: (info, tmp_path / "restore-before"),
    )

    def fake_information(*_args, **_kwargs):
        observed["blocked"] = bool(cfg._save_blocked)
        observed["timer"] = page._save_timer.isActive()
        return QMessageBox.Ok

    class FakeMsgBox:
        Yes = QMessageBox.Yes
        No = QMessageBox.No
        Ok = QMessageBox.Ok

        @staticmethod
        def question(*a, **k):
            return QMessageBox.Yes

        @staticmethod
        def information(*a, **k):
            return fake_information(*a, **k)

        @staticmethod
        def warning(*a, **k):
            return QMessageBox.Ok

    monkeypatch.setattr(settings_backup_module, "QMessageBox", FakeMsgBox)
    emitted = []
    page.backupRestored.connect(lambda: emitted.append(1))
    page._restore_backup()
    assert observed == {"blocked": True, "timer": False}
    assert bool(cfg._save_blocked) is True
    assert cfg.save() is False
    assert page._save_timer.isActive() is False
    assert emitted == [1]


def test_ignore_scope_notice_failure_keeps_notice_and_reports(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    page.lbl_ignore_scope_notice.show()
    orig_set = cfg.set

    def fake_set(key, value, autosave=True):
        if key == "monitor.ignore_scope_notice":
            return False
        return orig_set(key, value, autosave)

    messages = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(cfg, "set", fake_set)
    page._ack_ignore_scope_notice()
    assert page.lbl_ignore_scope_notice.isHidden() is False
    assert any("失败" in msg for msg in messages)


def test_unmatched_ignore_writes_failure_keeps_ui_and_emits_nothing(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    orig_set = cfg.set

    def fake_set(key, value, autosave=True):
        if key == "monitor.unmatched_ignore":
            return False
        return orig_set(key, value, autosave)

    messages = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(cfg, "set", fake_set)
    old = list(cfg.get("monitor.unmatched_ignore"))
    fired = []
    page.scanFilterChanged.connect(lambda: fired.append(1))
    assert page._apply_unmatched_entries(["notepad.exe"]) is False
    assert list(cfg.get("monitor.unmatched_ignore")) == old
    assert fired == []
    assert any("失败" in msg for msg in messages)

    # 恢复/迁移同样尊重失败：标签保持提示文案
    assert page._restore_unmatched_ignore() is False
    assert list(cfg.get("monitor.unmatched_ignore")) == old
    assert fired == []


def test_rules_table_tolerates_malformed_fields(tmp_path, qtbot):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    cfg.data.setdefault("agents", {})["rules"] = [
        "not-a-dict",
        42,
        {
            "id": "weird",
            "name": 123,
            "vendor": None,
            "process_names": "single.exe",
            "cmdline_keywords": 7,
            "alert_mb": {"bad": 1},
            "enabled": True,
        },
    ]
    page._load_rules()
    assert page.rules_table.rowCount() == 1
    # 列：0 启用 / 1 名称 / 2 厂商 / 3 进程名 / 4 命令行关键字 / 5 子进程 / 6 限值 / 7 来源
    assert page.rules_table.item(0, 1).text() == "123"
    assert page.rules_table.item(0, 3).text() == "single.exe"
    assert page.rules_table.item(0, 4) is not None
    assert page.rules_table.item(0, 6) is not None


def test_rule_toggle_refreshes_enabled_stat(tmp_path, qtbot):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    before = page.lbl_rule_stat_enabled.text()
    item = page.rules_table.item(0, 0)
    assert item is not None
    new_state = Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
    item.setCheckState(new_state)
    after = page.lbl_rule_stat_enabled.text()
    assert after != before


def test_rule_edit_overridden_field_ignores_unchanged_values(tmp_path, qtbot, monkeypatch):
    cfg_path = tmp_path / "config.json"
    cfg = Config(str(cfg_path))
    cfg.rules_path.write_text(
        '{"rules": [{"id": "workbuddy", "process_names": ["custom-kw.exe"]}]}',
        encoding="utf-8",
    )
    cfg = Config(str(cfg_path))
    effective = cfg.get_rule("workbuddy")
    assert "process_names" in cfg.rule_external_fields("workbuddy")
    assert effective["process_names"] == ["custom-kw.exe"]

    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    page._select_rule("workbuddy")

    class FakeDialog:
        def __init__(self, rule=None, parent=None):
            self._rule = dict(rule or {})
            self.chk_enabled = SimpleNamespace(isChecked=lambda: True)

        def exec(self):
            return QDialog.Accepted

        def values(self):
            base = {
                "name": self._rule.get("name") or "",
                "vendor": self._rule.get("vendor") or "",
                "process_names": list(self._rule.get("process_names") or []),
                "cmdline_keywords": list(self._rule.get("cmdline_keywords") or []),
                "alert_mb": self._rule.get("alert_mb") or 0,
            }
            base["vendor"] = "新供应商"
            return base

    monkeypatch.setattr(settings_rules_module, "RuleDialog", FakeDialog)
    page._edit_rule()
    updated = cfg.get_rule("workbuddy")
    assert updated["vendor"] == "新供应商"
    assert updated["process_names"] == ["custom-kw.exe"]
    assert "rules.json" not in cfg.last_rule_error


def test_reset_rules_prompt_explains_custom_rules_are_kept(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    prompts = []

    class FakeMsgBox:
        Yes = QMessageBox.Yes

        @staticmethod
        def question(*args, **kwargs):
            prompts.append(args[2] if len(args) > 2 else "")
            return QMessageBox.No

    monkeypatch.setattr(settings_rules_module, "QMessageBox", FakeMsgBox)
    page._reset_rules()
    assert prompts
    assert "自定义规则会保留" in prompts[0]


def test_reset_appearance_failure_restores_low_motion_level(tmp_path, qtbot, monkeypatch):
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("ui.motion_level", "low")
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    monkeypatch.setattr(
        "app.core.config.store.save",
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
    )

    class FakeMsgBox:
        Yes = QMessageBox.Yes
        No = QMessageBox.No

        @staticmethod
        def question(*args, **kwargs):
            return QMessageBox.Yes

    messages = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr("app.ui.settings_appearance.QMessageBox", FakeMsgBox)
    page._reset_appearance()
    assert cfg.get("ui.motion_level") == "low"
    assert cfg.get("ui.show_animations") is True
    assert any("失败" in msg for msg in messages)
