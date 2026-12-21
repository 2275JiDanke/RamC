"""AP61：外部审计 P2 第三批（app/core + main.py 核心低风险项）回归测试。"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import (
    autostart,
    backup,
    cli,
    cli_update,
    disk_clean,
    elevate,
    llm,
    policy,
    scene_presets,
    startup_items,
    url_protocol,
)
from app.core.cli import run_scheduled_clean
from app.core.config import Config
from app.core.presence import Presence
from app.core.scanner import AgentStatus, ProcessMatch
from app.session import describe as describe_session

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Config：非对象规则条目过滤 / 策略托管返回值 / reset_rules 重放 rules.json
# ---------------------------------------------------------------------------
def test_config_filters_non_dict_rule_entries(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "agents": {
                    "rules": [
                        {"id": "doubao", "name": "豆包", "enabled": True},
                        "broken",
                        123,
                        None,
                        ["list"],
                    ]
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "rules.json").write_text(
        json.dumps({"rules": [{"id": "doubao", "enabled": False}]}),
        encoding="utf-8",
    )
    cfg = Config(str(cfg_path))
    assert cfg.rules and all(isinstance(rule, dict) for rule in cfg.rules)
    doubao = cfg.get_rule("doubao")
    assert doubao is not None and doubao["enabled"] is False
    assert "enabled" in cfg.rule_external_fields("doubao")


def test_policy_managed_cleanup_lists_report_failure(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(policy, "_read_registry_values", lambda: {})
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(
        json.dumps(
            {
                "schema": policy.POLICY_SCHEMA,
                "version": policy.POLICY_VERSION,
                "settings": {
                    "cleanup.skip_rule_ids": ["doubao"],
                    "cleanup.protected_process_names": ["keep.exe"],
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = Config(str(tmp_path / "config.json"), policy_path=str(policy_path))
    assert cfg.cleanup_skip_ids() == ["doubao"]
    assert cfg.protected_process_names() == ["keep.exe"]

    assert cfg.set_cleanup_skip("cursor", True) is False
    assert cfg.cleanup_skip_ids() == ["doubao"]
    assert "cleanup.skip_rule_ids" in cfg.last_policy_error

    assert cfg.clear_cleanup_skips() is False
    assert cfg.cleanup_skip_ids() == ["doubao"]

    assert cfg.set_protected_process_names(["other.exe"]) is False
    assert cfg.protected_process_names() == ["keep.exe"]


def test_reset_rules_replays_rules_json_overlay(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = Config(str(cfg_path))
    cfg.rules_path.write_text(
        json.dumps(
            {
                "rules": [
                    {"id": "doubao", "enabled": False},
                    {"id": "ext-agent", "name": "外部", "process_names": ["ext.exe"]},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cfg = Config(str(cfg_path))
    assert cfg.get_rule("doubao")["enabled"] is False
    assert cfg.is_external_rule("ext-agent")

    assert cfg.reset_rules() is True
    # 内存里覆盖层重新生效，外部规则仍在且账本重建
    assert cfg.get_rule("doubao")["enabled"] is False
    assert cfg.get_rule("ext-agent") is not None
    assert cfg.is_external_rule("ext-agent")
    assert "enabled" in cfg.rule_external_fields("doubao")
    # 磁盘上的 config.json 只保存用户层基线：内置规则已重置、外部规则不落盘
    disk = json.loads(cfg_path.read_text(encoding="utf-8"))
    disk_rules = {rule["id"]: rule for rule in disk["agents"]["rules"]}
    assert "ext-agent" not in disk_rules
    assert disk_rules["doubao"]["enabled"] is True


# ---------------------------------------------------------------------------
# 2. autostart / elevate / url_protocol：源码模式脚本路径
# ---------------------------------------------------------------------------
def test_autostart_source_command_uses_absolute_script(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.chdir(tmp_path)
    command = autostart.current_command()
    args = autostart._split_command_args(command)
    assert "--autostart" in args
    script = next(arg for arg in args if arg.endswith("main.py"))
    assert os.path.isabs(script)
    assert Path(script) == tmp_path / "main.py"


def test_autostart_validates_script_exists_for_python_commands(tmp_path: Path) -> None:
    script = tmp_path / "missing.py"
    command = subprocess.list2cmdline([sys.executable, str(script), "--autostart"])
    assert autostart.command_is_valid(command) is False
    script.write_text("print('ok')", encoding="utf-8")
    assert autostart.command_is_valid(command) is True


def test_elevate_entry_launcher_is_not_passed_as_python_script(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", sys.executable)
    monkeypatch.setattr(
        sys,
        "argv",
        [r"C:\venv\Scripts\ramc.exe", "--data-dir", str(tmp_path / "data")],
    )
    _exe, params = elevate.current_target()
    assert "ramc" not in params
    assert "--data-dir" in params


def test_protocol_command_resolves_relative_py_script(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.chdir(tmp_path)
    command = url_protocol.protocol_command()
    expected = str((tmp_path / "main.py").resolve())
    assert f'"{expected}"' in command
    assert '"main.py"' not in command


# ---------------------------------------------------------------------------
# 3. CLI：scheduled-clean 仅 L1、执行阶段 ValueError、rollback expanduser
# ---------------------------------------------------------------------------
def _status(pid: int = 4321) -> AgentStatus:
    proc = ProcessMatch(
        pid=pid, name="doubao.exe", memory_mb=1500.0, private_mb=1500.0
    )
    return AgentStatus(
        rule_id="doubao",
        name="豆包",
        running=True,
        processes=[proc],
        total_memory_mb=1500.0,
        total_private_mb=1500.0,
        cpu_percent=1.0,
        idle_sec=600.0,
    )


def _prepare_scheduled(
    cfg: Config,
    monkeypatch,
    cleanup_calls: list,
) -> None:
    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr("app.core.presence.detect", lambda: Presence())
    cfg.set("cleanup.schedule_enabled", True)

    def fake_cleanup(pids, options, respect_min_size=False):
        cleanup_calls.append((list(pids), dict(options)))
        return SimpleNamespace(
            success=True,
            freed_mb=128.0,
            reclaimed_mb=128.0,
            cache_freed_mb=0.0,
            cleaned_processes=len(pids),
            skipped_processes=0,
            system_actions=[],
            notes=[],
            errors=[],
            duration_ms=5.0,
            refaults=0,
            io_read_mb=0.0,
            io_write_mb=0.0,
        )

    monkeypatch.setattr("app.core.cli.AgentScanner.scan", lambda self, rules: [_status()])
    monkeypatch.setattr("app.core.memory.cleanup", fake_cleanup)


def test_scheduled_clean_forces_l1_only(config: Config, monkeypatch) -> None:
    calls: list = []
    _prepare_scheduled(config, monkeypatch, calls)
    config.set("cleanup.system_cache_enabled", True)
    assert run_scheduled_clean(config) == 0
    assert len(calls) == 1
    options = calls[0][1]
    assert options["process_working_set"] is True
    assert options["system_cache_enabled"] is False


def test_scheduled_clean_skips_without_marking_when_l1_disabled(
    config: Config, monkeypatch
) -> None:
    calls: list = []
    _prepare_scheduled(config, monkeypatch, calls)
    config.set("cleanup.process_working_set", False)
    config.set("cleanup.system_cache_enabled", True)
    assert run_scheduled_clean(config) == 0
    assert calls == []
    assert config.get("meta.schedule_last_ts", 0) == 0
    assert config.history() == []


def test_cli_handle_catches_dispatch_value_error(tmp_path: Path, capsys) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    code = cli.handle(["app", "--trim", "--layer", "l3", "--apply"], config=cfg)
    out = capsys.readouterr().out
    assert code == 2
    assert "参数错误" in out and "l3" in out


def test_rollback_update_rejects_tilde_and_accepts_absolute_backup(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    captured: dict = {}

    def fake_rollback(target: Path, backup: Path | None):
        captured["target"] = target
        captured["backup"] = backup
        return backup or target, ""

    monkeypatch.setattr(cli_update.upd, "rollback_update", fake_rollback)
    target = tmp_path / "RES.exe"
    target.write_bytes(b"MZ")
    # AP103：CLI --backup 只接受本地绝对盘普通文件，拒绝 ~ 展开 / 相对路径
    code = cli_update.run_rollback_update("~/res-backup", str(target))
    out = capsys.readouterr().out
    assert code == 2 and "参数错误" in out
    assert captured == {}

    backup = tmp_path / "res-backup.bak"
    backup.write_bytes(b"OLD")
    code = cli_update.run_rollback_update(str(backup), str(target))
    assert code == 0
    assert captured["backup"] == backup
    assert captured["target"] == target


# ---------------------------------------------------------------------------
# 4. disk_clean：非 BMP 路径的回收站缓冲区
# ---------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="回收站调用仅 Windows")
def test_send_to_recycle_bin_handles_non_bmp_path(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "emoji_😀_file.txt"
    path.write_text("x", encoding="utf-8")

    class FakeShellOperation:
        restype = None

        def __init__(self) -> None:
            self.text = ""

        def __call__(self, pointer) -> int:
            operation = pointer._obj
            self.text = ctypes.wstring_at(operation.pFrom)
            Path(self.text).unlink()
            return 0

    fake_fn = FakeShellOperation()
    fake_shell32 = SimpleNamespace(SHFileOperationW=fake_fn)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(shell32=fake_shell32))

    ok, error = disk_clean.send_to_recycle_bin(path)
    assert ok, error
    assert fake_fn.text == str(path)
    assert not path.exists()


# ---------------------------------------------------------------------------
# 5. backup：加密/不支持压缩方式包装、元数据按真实内容重算
# ---------------------------------------------------------------------------
def _write_zip(path: Path, entries: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)


def _mutate_zip_flag_method(path: Path, *, encrypted: bool = False, method: int | None = None) -> None:
    data = bytearray(path.read_bytes())
    if encrypted:
        data[6] |= 1
        idx = data.find(b"PK\x01\x02")
        assert idx >= 0
        data[idx + 8] |= 1
    if method is not None:
        data[8:10] = int(method).to_bytes(2, "little")
        idx = data.find(b"PK\x01\x02")
        assert idx >= 0
        data[idx + 10 : idx + 12] = int(method).to_bytes(2, "little")
    path.write_bytes(bytes(data))


def test_inspect_backup_wraps_encrypted_zip_error(tmp_path: Path) -> None:
    archive = tmp_path / "encrypted.zip"
    _write_zip(
        archive,
        {"backup.json": json.dumps({"format": 1}), "config.json": "{}"},
    )
    _mutate_zip_flag_method(archive, encrypted=True)
    with pytest.raises(backup.BackupError, match="读取备份失败"):
        backup.inspect_backup(archive)


def test_inspect_backup_wraps_unsupported_compression_error(tmp_path: Path) -> None:
    archive = tmp_path / "unsupported.zip"
    _write_zip(
        archive,
        {"backup.json": json.dumps({"format": 1}), "config.json": "{}"},
    )
    _mutate_zip_flag_method(archive, method=99)
    with pytest.raises(backup.BackupError, match="读取备份失败"):
        backup.inspect_backup(archive)


def test_inspect_backup_recomputes_metadata_from_actual_content(tmp_path: Path) -> None:
    archive = tmp_path / "fake-manifest.zip"
    _write_zip(
        archive,
        {
            "backup.json": json.dumps(
                {
                    "format": 1,
                    "app_version": "v0.1\n伪造信息" + "x" * 80,
                    "config_version": 5,
                    "created_at": 0,
                    "rules_count": 999,
                    "has_rules": False,
                }
            ),
            "config.json": "{}",
            "rules.json": json.dumps({"rules": [{"id": "a"}, {"id": "b"}]}),
        },
    )
    info = backup.inspect_backup(archive)
    assert info.has_rules is True
    assert info.rules_count == 2
    assert "\n" not in info.app_version
    assert len(info.app_version) <= 32

    no_rules = tmp_path / "fake-rules-count.zip"
    _write_zip(
        no_rules,
        {
            "backup.json": json.dumps(
                {
                    "format": 1,
                    "config_version": 5,
                    "created_at": 0,
                    "rules_count": 7,
                    "has_rules": True,
                }
            ),
            "config.json": "{}",
        },
    )
    info2 = backup.inspect_backup(no_rules)
    assert info2.has_rules is False
    assert info2.rules_count == 0


# ---------------------------------------------------------------------------
# 6. llm / scene_presets / startup_items / session
# ---------------------------------------------------------------------------
def test_llm_int_handles_non_finite_and_overflow() -> None:
    assert llm._int("inf") == 0
    assert llm._int("nan") == 0
    assert llm._int("1e400") == 0
    assert llm._int(10**400) == 0
    assert llm._int("12.6") == 13
    assert llm._int(-5) == 0


def test_apply_preset_failure_restores_old_scene_key(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert scene_presets.apply_preset(cfg, "focus")[0] is True
    monkeypatch.setattr(cfg, "save", lambda: False)
    ok, _message = scene_presets.apply_preset(cfg, "gaming")
    assert ok is False
    assert cfg.get("scene.preset") == "focus"


def _startup_manager(tmp_path: Path) -> startup_items.StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    registry = SimpleNamespace(
        enum_strings=lambda *a: [],
        query_binary=lambda *a: None,
    )
    return startup_items.StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=registry,
        task_provider=lambda: ([], None),
    )


def test_startup_stale_manifest_record_can_be_disabled_again(tmp_path: Path) -> None:
    manager = _startup_manager(tmp_path)
    shortcut = manager.user_folder / "Stale.lnk"
    shortcut.write_text("one", encoding="utf-8")
    item = startup_items.StartupItem(
        id=f"{startup_items.SOURCE_FOLDER_USER}:Stale.lnk",
        source=startup_items.SOURCE_FOLDER_USER,
        source_label=startup_items.SOURCE_LABELS[startup_items.SOURCE_FOLDER_USER],
        name="Stale.lnk",
        command="",
        location=str(manager.user_folder),
        enabled=True,
        can_toggle=True,
    )
    ok, message = manager.set_enabled(item, False)
    assert ok, message

    # 模拟旧记录过期：原位置又出现同名文件（记录仍指向旧禁用副本）
    shortcut.write_text("two", encoding="utf-8")
    ok, message = manager.set_enabled(item, False)
    assert ok, message
    assert not shortcut.exists()
    manifest = json.loads(manager.manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["disabled"]) == 1

    ok, message = manager.set_enabled(replace(item, enabled=False), True)
    assert ok, message
    assert shortcut.read_text(encoding="utf-8") == "two"


def test_session_describe_tolerates_bad_pid() -> None:
    for pid in ("bad", {}, [], float("nan"), "1e400", None):
        text = describe_session(
            {"started_at": "2026-12-19", "version": "0.65.3", "pid": pid}
        )
        assert "2026-12-19" in text
        assert "PID" not in text
    assert "PID 42" in describe_session({"started_at": "t", "version": "v", "pid": "42"})


# ---------------------------------------------------------------------------
# 7. main：退出标记清理时机、规则包消息字符边界
# ---------------------------------------------------------------------------
def test_main_clears_user_quit_only_after_primary_instance_check() -> None:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert source.count("session.clear_user_quit()") == 1
    primary = source.index("if not _is_primary_instance")
    clear = source.index("session.clear_user_quit()")
    begin = source.index("session.begin(")
    assert primary < clear < begin


def test_instance_message_does_not_split_utf8(tmp_path: Path) -> None:
    import main as entry

    url = "ramc://import?path=C:\\" + "中" * 2000
    assert len(url) <= url_protocol.MAX_URL_LENGTH
    assert entry._rule_pack_url(["prog", url]) == url
    message = entry._instance_message(["prog", url], False, True)
    decoded = message.decode("utf-8")
    assert decoded == main_prefix(entry) + url

    # 即使超过消息上限，也按完整字符截断，解码不能抛 UnicodeDecodeError
    bounded = entry._bounded_utf8("ab中" * 1000, 50)
    assert len(bounded) <= 50
    assert bounded.decode("utf-8")


def main_prefix(entry) -> str:
    return entry.RULEPACK_MESSAGE_PREFIX