"""AP69（v0.66.0 审计 P0 批次）：H-1 / M-1 / M-2 / M-3 / L-1 回归。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Tuple

import pytest

from app.core import cli, datadir, eco, policy
from app.core.config import Config
from app.core.eco import EcoEntry, EcoStore, PlanItem


def _policy_doc(settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": policy.POLICY_SCHEMA,
        "version": policy.POLICY_VERSION,
        "organization": "Acme",
        "description": "AP69 regression",
        "updated_at": "2026-12-20",
        "settings": settings,
    }


def _write_policy(path: Path, settings: dict[str, Any]) -> Path:
    path.write_text(json.dumps(_policy_doc(settings), ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# H-1：省内存账本提权恢复
# ---------------------------------------------------------------------------
def _seed_entry(store: EcoStore, **overrides: Any) -> EcoEntry:
    values: dict[str, Any] = {
        "pid": 100,
        "name": "p100.exe",
        "rule_id": "chrome",
        "create_time": 1100.0,
        "applied_ts": 1.0,
        "priority_changed": True,
        "original_priority": eco.NORMAL_PRIORITY_CLASS,
        "memory_changed": False,
        "qos_changed": False,
    }
    values.update(overrides)
    entry = EcoEntry(**values)
    store.save([entry])
    return entry


def test_eco_from_dict_rejects_realtime_priority() -> None:
    raw = {
        "pid": 100,
        "name": "p100.exe",
        "create_time": 1100.0,
        "priority_changed": True,
        "original_priority": 0x100,
    }
    assert EcoEntry.from_dict(raw) is None
    raw["original_priority"] = eco.HIGH_PRIORITY_CLASS
    assert EcoEntry.from_dict(raw) is not None


def test_eco_same_process_requires_positive_create_time_and_name() -> None:
    entry = EcoEntry(pid=100, name="p100.exe", create_time=0.0)
    assert not eco._same_process(entry, 1100.0, "p100.exe")
    entry = EcoEntry(pid=100, name="p100.exe", create_time=1100.0)
    assert not eco._same_process(entry, 1100.0, "other.exe")
    assert not eco._same_process(entry, 1100.0, None)
    assert eco._same_process(entry, 1100.0, "P100.EXE")


def test_eco_restore_refuses_when_elevated(tmp_path, monkeypatch) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    _seed_entry(store)
    opened: List[int] = []
    calls: List[Tuple[str, Any]] = []
    monkeypatch.setattr(eco, "is_elevated", lambda: True)
    monkeypatch.setattr(eco, "process_create_time", lambda pid: 1100.0)
    monkeypatch.setattr(eco, "process_name", lambda pid: "p100.exe")
    monkeypatch.setattr(eco, "_open_process", lambda pid: opened.append(pid) or 1100)
    monkeypatch.setattr(eco, "_set_priority", lambda h, p: calls.append(("priority", p)) or True)
    result = eco.restore_all(store)
    assert result.restored_count == 0
    assert result.failed == [] and opened == [] and calls == []
    # AP106：提权实例在读取 / 恢复入口即短路，且不把用户账本覆盖为空
    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    assert [entry.pid for entry in store.load()] == [100]


def test_eco_restore_expires_name_mismatch_and_bad_priority(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    monkeypatch.setattr(eco, "process_create_time", lambda pid: 1100.0)
    monkeypatch.setattr(eco, "process_name", lambda pid: "other.exe")
    opened: List[int] = []
    monkeypatch.setattr(eco, "_open_process", lambda pid: opened.append(pid) or 1100)
    store = EcoStore(str(tmp_path / "eco.json"))
    _seed_entry(store)
    result = eco.restore_all(store)
    assert [entry.pid for entry in result.expired] == [100]
    assert opened == [] and store.load() == []

    store2 = EcoStore(str(tmp_path / "eco2.json"))
    _seed_entry(store2, original_priority=0x100)
    # 从磁盘读入时非法优先级条目直接被丢弃
    assert store2.load() == []
    direct = EcoEntry(
        pid=100,
        name="p100.exe",
        rule_id="chrome",
        create_time=1100.0,
        priority_changed=True,
        original_priority=0x100,
    )
    result2 = eco._restore_entries([direct])
    assert result2.restored_count == 0 and result2.expired
    assert opened == []


def test_eco_restore_skips_protected_process(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    monkeypatch.setattr(eco, "process_create_time", lambda pid: 1100.0)
    monkeypatch.setattr(eco, "process_name", lambda pid: "p100.exe")
    opened: List[int] = []
    monkeypatch.setattr(eco, "_open_process", lambda pid: opened.append(pid) or 1100)
    store = EcoStore(str(tmp_path / "eco.json"))
    _seed_entry(store)
    result = eco.restore_all(store, protected={"p100.exe"})
    assert result.restored_count == 0 and result.expired
    assert opened == [] and store.load() == []


def test_eco_apply_skips_realtime_original_priority(tmp_path, monkeypatch) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    calls: List[Tuple[str, Any]] = []
    monkeypatch.setattr(eco, "is_supported", lambda: (True, ""))
    monkeypatch.setattr(eco, "foreground_pids", lambda: set())
    monkeypatch.setattr(eco, "process_create_time", lambda pid: 1100.0)
    monkeypatch.setattr(eco, "process_name", lambda pid: "p100.exe")
    monkeypatch.setattr(eco, "_open_process", lambda pid: 1100)
    monkeypatch.setattr(eco, "_close_handle", lambda handle: None)
    monkeypatch.setattr(
        eco, "_get_priority", lambda handle: 0x100
    )
    monkeypatch.setattr(
        eco, "_set_priority", lambda handle, cls: calls.append(("priority", cls)) or True
    )
    monkeypatch.setattr(eco, "_set_qos", lambda handle, enabled: True)
    monkeypatch.setattr(eco, "_set_memory_priority", lambda handle, level: False)
    result = eco.apply_to_processes([PlanItem(100, "p100.exe", "chrome")], store)
    assert result.applied_count == 1
    entry = result.applied[0]
    assert entry.priority_changed is False and entry.original_priority == 0
    assert not any(name == "priority" for name, _ in calls)


# ---------------------------------------------------------------------------
# M-1：企业策略不能被 --policy-file / 环境变量在运行期覆盖
# ---------------------------------------------------------------------------
def test_cli_policy_file_ignored_for_gui_and_exec_commands(tmp_path, capsys) -> None:
    datadir.clear_policy_override()
    user_policy = _write_policy(tmp_path / "user.json", {"monitor.silent_mode": True})
    try:
        assert cli.handle(["prog", "--policy-file", str(user_policy)]) is None
        assert datadir._policy_override is None
        code = cli.handle(["prog", "--policy-file", str(user_policy), "--paths"])
        assert code == 0
        assert datadir._policy_override is None
    finally:
        datadir.clear_policy_override()
    capsys.readouterr()


def test_config_ignores_policy_env_and_gui_policy_file(tmp_path, monkeypatch, capsys) -> None:
    datadir.clear_policy_override()
    machine = tmp_path / "pd" / "RamC" / "policy.json"
    monkeypatch.setattr(datadir, "machine_program_data_root", lambda: tmp_path / "pd")
    monkeypatch.setattr(datadir, "machine_policy_path", lambda: machine)
    user_policy = _write_policy(tmp_path / "user.json", {"monitor.silent_mode": True})
    monkeypatch.setenv(datadir.POLICY_ENV_VAR, str(user_policy))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    try:
        assert cli.handle(["prog", "--policy-file", str(user_policy)]) is None
        cfg = Config()
        assert cfg.policy_path == machine
        assert not cfg.policy.active
        assert not cfg.is_managed("monitor.silent_mode")
    finally:
        datadir.clear_policy_override()
    capsys.readouterr()


# ---------------------------------------------------------------------------
# M-2：--trim 不得覆盖策略托管的 cleanup 键
# ---------------------------------------------------------------------------
def test_build_cleanup_plan_respects_managed_cleanup_keys(tmp_path) -> None:
    pol = _write_policy(
        tmp_path / "policy.json",
        {
            "cleanup.process_working_set": False,
            "cleanup.system_cache_enabled": False,
            "cleanup.cost_sample_ms": 500,
        },
    )
    cfg = Config(str(tmp_path / "config.json"), policy_path=pol)
    pids, options, notes = cli.build_cleanup_plan(
        cfg, {"pid": "123", "layer": "all", "sample_ms": "900"}
    )
    assert pids == [123]
    assert options["process_working_set"] is False
    assert options["system_cache_enabled"] is False
    assert options["cost_sample_ms"] == 500
    assert any("企业策略" in note for note in notes)


# ---------------------------------------------------------------------------
# M-3 / L-1：策略读取端安全校验与深层 JSON
# ---------------------------------------------------------------------------
def test_policy_security_snapshot_rules(tmp_path) -> None:
    target = tmp_path / "policy.json"
    assert (
        policy.validate_policy_security_snapshot(
            path=target,
            is_dir=False,
            owner_sid=policy._ADMIN_SID,
            aces=[(0, policy._ADMIN_SID, 0x1F01FF)],
            reparse=False,
        )
        == ""
    )
    assert "属主" in policy.validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid="S-1-5-21-1000",
        aces=[],
        reparse=False,
    )
    assert "非管理员" in policy.validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=policy._ADMIN_SID,
        aces=[(0, "S-1-5-32-545", 0x2)],
        reparse=False,
    )
    assert "重解析" in policy.validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=policy._ADMIN_SID,
        aces=[],
        reparse=True,
    )
    assert "ACE 类型" in policy.validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=policy._ADMIN_SID,
        aces=[(5, policy._ADMIN_SID, 0x2)],
        reparse=False,
    )


def test_load_policy_rejects_insecure_machine_policy(tmp_path, monkeypatch) -> None:
    machine = tmp_path / "policy.json"
    _write_policy(machine, {"monitor.silent_mode": True})
    monkeypatch.setattr(datadir, "machine_policy_path", lambda: machine)

    def reject(_target: Path) -> None:
        raise policy.PolicyError("策略目录允许非管理员主体写入（S-1-5-32-545）")

    monkeypatch.setattr(policy, "_verify_machine_policy_path", reject)
    snapshot = policy.load_policy(machine, use_registry=False)
    assert not snapshot.file_ok and not snapshot.ok
    assert "无效" in snapshot.error and "非管理员" in snapshot.error
    assert snapshot.settings == {}


@pytest.mark.parametrize("via_config", [False, True])
def test_deeply_nested_policy_json_is_rejected_not_crash(tmp_path, via_config) -> None:
    deep = "[" * 2000 + "]" * 2000
    if via_config:
        (tmp_path / "policy.json").write_text(deep, encoding="utf-8")
        cfg = Config(str(tmp_path / "config.json"))
        assert not cfg.policy.ok and "无效" in cfg.policy.error
        assert cfg.policy.settings == {}
    else:
        path = tmp_path / "policy.json"
        path.write_text(deep, encoding="utf-8")
        snapshot = policy.load_policy(path, use_registry=False)
        assert not snapshot.ok and "无效" in snapshot.error
        assert snapshot.settings == {}


def test_deploy_policy_script_hardens_directory_and_rejects_reparse() -> None:
    script = Path(__file__).resolve().parents[1] / "tools" / "deploy_policy.ps1"
    text = script.read_text(encoding="utf-8")
    assert "Assert-TrustedOwner" in text
    assert "Set-AdminOnlyAcl" in text
    assert "ReparsePoint" in text
    assert 'Write-Warning "收紧策略文件权限失败' not in text