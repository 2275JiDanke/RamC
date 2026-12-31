"""0.46.0 安全与深度审查报告的回归用例（SEC-1~SEC-8 / B1 / B5~B8）。"""

from __future__ import annotations

import csv
import ctypes
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

from app.core import autostart, datadir, diagnostic, elevate, watchdog
from app.core.config import Config
from app.core.history_store import history_csv, write_csv_rows
from app.core.scan_export import csv_text, rows_from_statuses
from app.core.scanner import AgentStatus, ProcessMatch
from app.core.settle import SettleResult
from app.ui.main_window import MainWindow


def _status(name: str, cmdline: str) -> AgentStatus:
    proc = ProcessMatch(
        pid=1234,
        name="Doubao.exe",
        memory_mb=100.0,
        private_mb=50.0,
        cpu_percent=1.0,
        cmdline=cmdline,
        can_clean=True,
        keep_hint="",
        match_reason=f"cmd {cmdline}",
    )
    return AgentStatus(
        rule_id="doubao",
        name=name,
        running=True,
        processes=[proc],
        total_memory_mb=100.0,
        total_private_mb=50.0,
        cpu_percent=1.0,
    )


# ---------- SEC-1 / B8 诊断包脱敏 ----------
def test_redact_replaces_command_line_secrets() -> None:
    out = diagnostic.redact("node x --token=SUPERSECRET --password 'p w' --api-key=K123 --key=abc")
    assert "SUPERSECRET" not in out
    assert "p w" not in out
    assert "K123" not in out
    assert "abc" not in out
    assert out.count("<REDACTED>") >= 4


def test_diagnostic_pack_redacts_scan_history_and_settles(tmp_path, monkeypatch) -> None:
    import getpass

    home = str(Path.home())
    user = getpass.getuser()
    secret = "SUPERSECRET"
    cmd = f"node x --token={secret} --password hunter2 {home}\\a.txt"
    fake_status = _status(f"{user} Agent", cmd)

    class FakeScanner:
        def __init__(self, _config: Any) -> None:
            self.last_scan_ms = 1.0
            self.last_timings = None

        def scan(self, _rules: Any) -> List[AgentStatus]:
            return [fake_status]

    monkeypatch.setattr(diagnostic, "AgentScanner", FakeScanner)

    config = Config(str(tmp_path / "config.json"))
    config.add_history(
        {
            "ts": 1_700_000_000.0,
            "scope": f"一键优化 --token={secret} {home}\\logs",
            "agents": [{"name": f"{user}-agent", "mb": 10}],
        }
    )
    config.settle_store.put(
        SettleResult(
            1_700_000_000.0,
            10.0,
            20.0,
            10.0,
            10.0,
            0.0,
            agents=[{"id": "doubao", "name": f"{user}-agent", "dropped_mb": 10.0}],
        )
    )
    pack = diagnostic.build_pack(config, tmp_path / "diag.zip", scan=True)
    with zipfile.ZipFile(pack) as bundle:
        members = {
            name: bundle.read(name).decode("utf-8", errors="replace") for name in bundle.namelist()
        }

    assert "scan.csv" in members and "history.csv" in members and "settles.json" in members
    for name, text in members.items():
        assert secret not in text, f"{name} leaked token"
        assert "hunter2" not in text, f"{name} leaked password"
        assert home not in text, f"{name} leaked home"
        if len(user) >= 3:
            assert user not in text, f"{name} leaked username"
    assert "<REDACTED>" in members["scan.csv"]
    assert "<HOME>" in members["history.csv"] or "<USER>" in members["history.csv"]


def test_build_pack_log_tail_parameter_works(tmp_path) -> None:
    datadir.set_override(tmp_path)
    try:
        log_dir = datadir.log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "ramc.log").write_text(
            "line-1\nline-2\nline-3\nline-4\nline-5\n", encoding="utf-8"
        )
        config = Config(str(tmp_path / "config.json"))
        pack = diagnostic.build_pack(config, tmp_path / "diag.zip", scan=False, log_tail=2)
        with zipfile.ZipFile(pack) as bundle:
            logs = bundle.read("logs/ramc.log").decode("utf-8")
        assert logs.strip().splitlines() == ["line-4", "line-5"]
    finally:
        datadir.clear_override()


# ---------- SEC-2 CSV 公式注入 ----------
def test_scan_csv_neutralizes_formula_cells() -> None:
    status = AgentStatus(
        rule_id="x",
        name="=1+1",
        running=True,
        processes=[
            ProcessMatch(
                pid=1,
                name="@evil.exe",
                memory_mb=10.0,
                private_mb=5.0,
                cmdline="-cmd",
                keep_hint="+SUM(A1)",
                match_reason="\t=cmd",
            )
        ],
        total_memory_mb=10.0,
        total_private_mb=5.0,
        cpu_percent=0.0,
    )
    text = csv_text(rows_from_statuses([status]))
    rows = list(csv.DictReader(io.StringIO(text)))
    row = rows[0]
    assert row["agent_name（Agent）"] == "'=1+1"
    assert row["process_name（进程名）"] == "'@evil.exe"
    assert row["cmdline（命令行）"] == "'-cmd"
    assert row["keep_hint（保留原因）"] == "'+SUM(A1)"
    assert row["total_mb（工作集合计(MB)）"] == "10.0"


def test_history_and_weekly_csv_neutralize_formula_cells(tmp_path) -> None:
    text = history_csv(
        [{"ts": 1_700_000_000.0, "scope": "=HYPERLINK(1)", "agents": [{"name": "@a", "mb": 1}]}]
    )
    row = list(csv.reader(io.StringIO(text)))[1]
    assert row[1] == "'=HYPERLINK(1)"
    assert row[-1].startswith("'@a")

    target = write_csv_rows(
        tmp_path / "weekly.csv", ["日期", "备注"], [["2026-01-01", "=1+1"], ["x", 2]]
    )
    rows = list(csv.reader(io.StringIO(target.read_text(encoding="utf-8-sig"))))
    assert rows[1][1] == "'=1+1"
    assert rows[2][1] == "2"


# ---------- SEC-3 / B2 便携 --data-dir 启动链 ----------
def test_portable_data_dir_is_propagated_to_autostart_watchdog_and_restart(
    tmp_path, monkeypatch
) -> None:
    portable = tmp_path / "Portable Data"
    datadir.set_override(portable)
    try:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Apps\RamC\RamC.exe")
        command = autostart.current_command()
        assert "--data-dir" in command
        assert str(portable) in command
        assert autostart.command_exe_path(command) == r"C:\Apps\RamC\RamC.exe"

        xml = watchdog.build_task_xml(r"C:\Apps\RES.exe", "PC\\user")
        import xml.etree.ElementTree as ET

        root = ET.fromstring(xml.encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        args = root.find("t:Actions/t:Exec/t:Arguments", ns)
        assert args is not None
        assert args.text == subprocess.list2cmdline(["--recover", "--data-dir", str(portable)])

        captured: List[str] = []

        def fake_register(args: str, flags: int) -> int:
            captured.append(args)
            return 0

        fake_windll = SimpleNamespace(
            kernel32=SimpleNamespace(RegisterApplicationRestart=fake_register)
        )
        monkeypatch.setattr(ctypes, "windll", fake_windll)
        assert autostart.register_restart() is True
        assert captured and str(portable) in captured[0]
        assert "--recover" in captured[0]
    finally:
        datadir.clear_override()


def test_watchdog_sync_updates_when_data_dir_arguments_changed(tmp_path, monkeypatch) -> None:
    portable = tmp_path / "Portable"
    datadir.set_override(portable)
    exe = r"C:\Apps\RES.exe"
    calls: List[List[str]] = []
    created: List[str] = []

    class Fake:
        def __call__(self, args: Any) -> Any:
            call = list(args)
            calls.append(call)
            if call[0] == "/Query":
                return (
                    0,
                    f"<Task><Command>{exe}</Command><Arguments>--recover</Arguments></Task>",
                    "",
                )
            if call[0] == "/Create":
                xml_path = Path(call[call.index("/XML") + 1])
                created.append(xml_path.read_text(encoding="utf-16"))
                return 0, "", ""
            return 1, "", ""

    monkeypatch.setattr(watchdog, "current_exe", lambda: exe)
    monkeypatch.setattr(watchdog, "current_user", lambda: "PC\\user")
    monkeypatch.setattr(watchdog, "_run_schtasks", Fake())
    try:
        assert "更新" in watchdog.sync(True)
        assert created and str(portable) in created[0]
    finally:
        datadir.clear_override()


# ---------- SEC-4 / B3 相对 data-dir 绝对化 ----------
def test_relative_data_dir_is_absolutized(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    datadir.set_override("relative_dir_test")
    try:
        resolved = datadir.override()
        assert resolved is not None and resolved.is_absolute()
        assert resolved == (tmp_path / "relative_dir_test").resolve()
    finally:
        datadir.clear_override()

    monkeypatch.setenv(datadir.ENV_VAR, "env_relative")
    assert datadir.override() == (tmp_path / "env_relative").resolve()
    monkeypatch.delenv(datadir.ENV_VAR, raising=False)


def test_elevate_normalizes_relative_data_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\RES.exe")
    monkeypatch.setattr(sys, "argv", ["RES.exe", "--data-dir", "relative_dir", "--recover"])
    _exe, params = elevate.current_target()
    assert str((tmp_path / "relative_dir").resolve()) in params


def test_user_profile_heuristic(tmp_path, monkeypatch) -> None:
    profile = tmp_path / "profile"
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: profile))
    assert datadir.is_under_user_profile(profile / "Portable") is True
    assert datadir.is_under_user_profile(tmp_path / "PublicDir") is False


# ---------- SEC-5 卸载脚本路径匹配 ----------
def test_uninstall_scripts_match_exact_exe_path(tmp_path) -> None:
    source = Path(__file__).resolve().parents[1] / "installer" / "uninstall.ps1"
    text = source.read_text(encoding="utf-8")
    assert ".StartsWith($Target" not in text
    assert "-ieq $exePath" in text

    from installer import setup_app

    target = tmp_path / "RamC"
    target.mkdir()
    setup_app.write_uninstaller(target)
    generated = (target / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert ".StartsWith($dir" not in generated
    assert "-ieq $exe" in generated


# ---------- SEC-6 唤醒守护随机临时文件 ----------
def test_watchdog_create_uses_random_temp_file_and_cleans_it(monkeypatch) -> None:
    seen: List[Path] = []

    def fake_run(args: Any) -> Any:
        xml_path = Path(args[args.index("/XML") + 1])
        assert xml_path.exists()
        seen.append(xml_path)
        assert xml_path.name != "ramc_wakeguard.xml"
        assert xml_path.name.startswith("ramc_wakeguard_")
        return 0, "", ""

    monkeypatch.setattr(watchdog, "_run_schtasks", fake_run)
    assert watchdog._create(r"C:\Apps\RES.exe", "PC\\user") is True
    assert len(seen) == 1 and not seen[0].exists()
    assert watchdog.task_xml_path_hint() is None


# ---------- B1 外部规则排序 ----------
def test_reorder_and_move_with_external_rule(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.save()
    (tmp_path / "rules.json").write_text(
        json.dumps({"rules": [{"id": "extra", "name": "外部规则", "process_names": ["x.exe"]}]}),
        encoding="utf-8",
    )
    config = Config(str(tmp_path / "config.json"))
    ids = [str(rule["id"]) for rule in config.rules]
    assert ids[-1] == "extra" and config.is_external_rule("extra")

    # 普通规则之间自由重排（外部规则保持末尾）
    reordered = [ids[1], ids[0], *ids[2:]]
    assert config.reorder_rules(reordered) is True
    assert [rule["id"] for rule in config.rules[:2]] == [ids[1], ids[0]]
    assert config.rules[-1]["id"] == "extra"

    # 把外部规则插到中间 / 调整外部规则顺序都应拒绝
    mixed = [ids[0], "extra", ids[1], *[rid for rid in ids[2:] if rid != "extra"]]
    assert config.reorder_rules(mixed) is False
    assert "rules.json" in config.last_rule_error

    # 上移/下移外部规则应给出明确错误
    assert config.move_rule("extra", -1) is False
    assert "rules.json" in config.last_rule_error
    # 普通规则不能下移跨进外部规则区域
    last_normal = [rule["id"] for rule in config.rules if not config.is_external_rule(rule["id"])][
        -1
    ]
    assert config.move_rule(last_normal, 1) is False
    assert "rules.json" in config.last_rule_error
    # 普通规则之间仍可移动
    assert config.move_rule(ids[0], 1) is True


# ---------- B5 保存失败 UI 回滚 ----------
def test_settings_widgets_rollback_when_save_fails(main_window, monkeypatch) -> None:
    page = main_window.settings_page
    messages: List[str] = []
    page.statusMessage.connect(messages.append)

    import app.core.config as config_mod

    def fail_save(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(config_mod.store, "save", fail_save)

    original_checked = page.sw_start_min.isChecked()
    page.sw_start_min.toggle()
    assert page.sw_start_min.isChecked() is original_checked

    original_index = page.seg_standby.currentIndex()
    target_index = 0 if original_index != 0 else 1
    page.seg_standby.setCurrentIndex(target_index)
    page.seg_standby.changed.emit(target_index)
    assert page.seg_standby.currentIndex() == original_index
    assert messages and "失败" in messages[-1]


# ---------- B7 启动 rules.json 错误可见 ----------
def test_broken_rules_json_error_is_visible_in_settings_and_status(tmp_path, qtbot) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.set("monitor.auto_scan", False)
    (tmp_path / "rules.json").write_text("{broken json", encoding="utf-8")
    reloaded = Config(str(tmp_path / "config.json"))
    assert reloaded.rules_load_error

    window = MainWindow(reloaded)
    qtbot.addWidget(window)
    try:
        assert "rules.json" in window.status_strip.message.text()
        page = window.settings_page
        assert "rules.json" in page.lbl_rule_file_error.text()
        assert not page.lbl_rule_file_error.isHidden()

        (tmp_path / "rules.json").write_text(
            json.dumps({"rules": [{"id": "extra", "name": "ok", "process_names": ["x.exe"]}]}),
            encoding="utf-8",
        )
        page._reload_rules()
        assert reloaded.rules_load_error == ""
        assert page.lbl_rule_file_error.isHidden()
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()


# ---------- B6 退出等待优化 ----------
def test_cleanup_service_request_cancel_is_non_blocking(qt_application) -> None:
    from app.services.cleanup_service import CleanupService

    service = CleanupService()
    service.request_cancel()
    assert service._cancel.is_set()
    assert service.shutdown(50) is True
