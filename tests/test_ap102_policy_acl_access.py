"""AP102：机器策略 / 信任表 ACL 与安全读取（H-1）回归测试。"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app.core import admin_view, cli, datadir, policy, rule_pack, winpath
from app.core.config import Config

ROOT = Path(__file__).resolve().parents[1]
_USERS = "S-1-5-32-545"
_FILE_READ = 0x120089
_DIR_READ_EXECUTE = 0x1200A9


def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap102", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_policy(path: Path, settings: Dict[str, Any] | None = None) -> Path:
    payload = {
        "schema": "ramc/policy",
        "version": 1,
        "revision": 1,
        "settings": settings if settings is not None else {"monitor.silent_mode": True},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _admin_aces(users_mask: int | None = None) -> List[tuple[int, str, int]]:
    aces = [
        (0, policy._ADMIN_SID, 0x1F01FF),
        (0, policy._SYSTEM_SID, 0x1F01FF),
    ]
    if users_mask is not None:
        aces.append((0, _USERS, users_mask))
    return aces


def test_installer_sddl_grants_users_read_only_and_parses() -> None:
    module = _load_setup_app()
    dir_sddl = module._admin_security_sddl(True)
    file_sddl = module._admin_security_sddl(False)
    assert dir_sddl.endswith("(A;OICI;FRFX;;;S-1-5-32-545)")
    assert file_sddl.endswith("(A;;FR;;;S-1-5-32-545)")
    assert "(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)" in dir_sddl
    assert "(A;;FA;;;SY)(A;;FA;;;BA)" in file_sddl

    with pytest.raises(OSError, match="Users 只读"):
        module._validate_policy_security(
            Path("C:/ProgramData/RamC"),
            is_dir=True,
            owner_sid=module._ADMIN_SID,
            aces=[
                (0, module._ADMIN_SID, 0x1F01FF),
                (0, module._SYSTEM_SID, 0x1F01FF),
            ],
            reparse=False,
            require_users_read=True,
        )
    module._validate_policy_security(
        Path("C:/ProgramData/RamC"),
        is_dir=True,
        owner_sid=module._ADMIN_SID,
        aces=[
            (0, module._ADMIN_SID, 0x1F01FF),
            (0, module._SYSTEM_SID, 0x1F01FF),
            (0, module._USERS_SID, _DIR_READ_EXECUTE),
        ],
        reparse=False,
        require_users_read=True,
    )
    with pytest.raises(OSError, match="非管理员主体写入"):
        module._validate_policy_security(
            Path("C:/ProgramData/RamC/policy.json"),
            is_dir=False,
            owner_sid=module._ADMIN_SID,
            aces=[
                (0, module._ADMIN_SID, 0x1F01FF),
                (0, module._USERS_SID, _FILE_READ),
                (0, module._USERS_SID, 0x00000002),
            ],
            reparse=False,
            require_users_read=True,
        )

    if os.name == "nt":
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = ctypes.c_int
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        for sddl in (dir_sddl, file_sddl):
            descriptor = ctypes.c_void_p()
            ok = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, ctypes.byref(descriptor), None
            )
            assert ok, f"SDDL 无法解析：{sddl}"
            kernel32.LocalFree(descriptor)


def test_policy_security_snapshot_allows_users_read_only() -> None:
    target = Path("C:/ProgramData/RamC/policy.json")
    assert (
        policy.validate_policy_security_snapshot(
            path=target,
            is_dir=False,
            owner_sid=policy._ADMIN_SID,
            aces=_admin_aces(),
            reparse=False,
            require_users_read=True,
        ).find("Users 只读")
        >= 0
    )
    assert (
        policy.validate_policy_security_snapshot(
            path=target,
            is_dir=False,
            owner_sid=policy._ADMIN_SID,
            aces=_admin_aces(_FILE_READ),
            reparse=False,
            require_users_read=True,
        )
        == ""
    )
    assert (
        policy.validate_policy_security_snapshot(
            path=target,
            is_dir=False,
            owner_sid=policy._ADMIN_SID,
            aces=_admin_aces(0x80000000 | 0x20000000),
            reparse=False,
            require_users_read=True,
        )
        == ""
    )
    assert "未授予 Users 只读/遍历" in policy.validate_policy_security_snapshot(
        path=Path("C:/ProgramData/RamC"),
        is_dir=True,
        owner_sid=policy._ADMIN_SID,
        aces=_admin_aces(_FILE_READ),
        reparse=False,
        require_users_read=True,
    )
    assert "非管理员主体写入" in policy.validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=policy._ADMIN_SID,
        aces=_admin_aces(_FILE_READ) + [(0, _USERS, 0x00000002)],
        reparse=False,
    )


def test_probe_path_access_does_not_swallow_access_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.json"
    present = tmp_path / "present.json"
    present.write_text("{}", encoding="utf-8")
    assert policy.probe_path_access(missing) == "missing"
    assert policy.probe_path_access(present) == "present"

    real_lstat = policy.os.lstat

    def denied(path: Any) -> Any:
        if Path(path) == missing:
            raise PermissionError(13, "Access is denied")
        return real_lstat(path)

    monkeypatch.setattr(policy.os, "lstat", denied)
    with pytest.raises(policy.PolicyError, match="Access Denied"):
        policy.probe_path_access(missing)

    # 非 PermissionError 子类、但 errno=EACCES 的 OSError 同样必须失败关闭。
    class RawAccessDenied(OSError):
        pass

    def denied_errno(path: Any) -> Any:
        if Path(path) == missing:
            raise RawAccessDenied(13, "Access is denied")
        return real_lstat(path)

    monkeypatch.setattr(policy.os, "lstat", denied_errno)
    with pytest.raises(policy.PolicyError, match="Access Denied"):
        policy.probe_path_access(missing)


def test_harden_machine_temp_grants_users_read_and_verifies_final_acl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine_dir = tmp_path / "ProgramData" / "RamC"
    machine_dir.mkdir(parents=True)
    machine_policy = machine_dir / "policy.json"
    fake_system32 = tmp_path / "System32"
    fake_system32.mkdir()
    (fake_system32 / "icacls.exe").write_bytes(b"MZ")
    monkeypatch.setattr(datadir, "machine_policy_path", lambda: machine_policy)
    monkeypatch.setattr(winpath, "system_directory", lambda: fake_system32)

    calls: List[List[str]] = []

    def fake_run(args: List[str], **kwargs: Any) -> SimpleNamespace:
        calls.append(list(args))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(policy.subprocess, "run", fake_run)

    file_stage = machine_dir / "policy-trust.tmp"
    file_stage.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        policy,
        "_query_security",
        lambda _path: (policy._ADMIN_SID, _admin_aces(_FILE_READ)),
    )
    policy.harden_machine_temp(file_stage, machine_dir / "policy_trust.json")
    assert len(calls) == 2
    assert calls[0][2:] == ["/setowner", "*S-1-5-32-544"]
    assert calls[1][2:] == [
        "/inheritance:r",
        "/grant:r",
        "*S-1-5-18:F",
        "*S-1-5-32-544:F",
        "*S-1-5-32-545:R",
    ]

    dir_stage = machine_dir / "stage-dir"
    dir_stage.mkdir()
    calls.clear()
    monkeypatch.setattr(
        policy,
        "_query_security",
        lambda _path: (policy._ADMIN_SID, _admin_aces(_DIR_READ_EXECUTE)),
    )
    policy.harden_machine_temp(dir_stage, machine_dir / "policy.json")
    assert calls[1][-1] == "*S-1-5-32-545:(OI)(CI)RX"

    calls.clear()
    monkeypatch.setattr(
        policy,
        "_query_security",
        lambda _path: (policy._ADMIN_SID, _admin_aces()),
    )
    with pytest.raises(OSError, match="Users 只读"):
        policy.harden_machine_temp(file_stage, machine_dir / "policy_trust.json")

    calls.clear()
    monkeypatch.setattr(
        policy,
        "_lstat_reparse",
        lambda path: (None, str(path) == str(machine_dir.parent)),
    )
    with pytest.raises(policy.PolicyError, match="重解析点"):
        policy.harden_machine_temp(file_stage, machine_dir / "policy_trust.json")
    assert calls == []


def test_load_policy_permission_error_is_fail_closed_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _write_policy(tmp_path / "policy.json")
    monkeypatch.setattr(
        policy.Path,
        "is_file",
        lambda self: (_ for _ in ()).throw(PermissionError(13, "Access is denied")),
    )
    snapshot = policy.load_policy(target, use_registry=False, trusted_keys=[])
    assert snapshot.access_denied is True
    assert snapshot.ok is False and snapshot.file_ok is False
    assert "Access Denied" in snapshot.error and str(target) in snapshot.error
    assert snapshot.settings == {}

    report = policy.compliance_report(snapshot)
    assert report["conclusion"] == "non_compliant"
    assert report["ok"] is False and report["access_denied"] is True
    assert report["policy_path"] == str(target)
    assert any(item["id"] == "access" and item["ok"] is False for item in report["checks"])

    validated, ok = policy.validate_policy_file(target)
    assert validated.access_denied is True
    assert ok is False and "Access Denied" in validated.error


def test_load_policy_probe_permission_error_when_is_file_returns_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _write_policy(tmp_path / "policy.json")
    monkeypatch.setattr(policy.Path, "is_file", lambda self: False)

    def denied_lstat(path: Any) -> Any:
        if Path(path) == target:
            raise PermissionError(13, "Access is denied")
        return os.lstat(path)

    monkeypatch.setattr(policy.os, "lstat", denied_lstat)
    snapshot = policy.load_policy(target, use_registry=False, trusted_keys=[])
    assert snapshot.access_denied is True
    assert snapshot.ok is False and "Access Denied" in snapshot.error


def test_trust_table_access_denied_never_downgrades_to_no_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy_path = _write_policy(tmp_path / "policy.json")
    trust = tmp_path / "policy_trust.json"
    real_probe = policy.probe_path_access

    def denied_trust(path: Any) -> str:
        if Path(path) == trust:
            raise policy.PolicyError(
                f"无权限访问路径（Access Denied），已拒绝按“不存在”处理：{trust}"
            )
        return real_probe(Path(path))

    monkeypatch.setattr(policy, "probe_path_access", denied_trust)
    keys, error = policy.load_trusted_policy_keys(trust)
    assert keys == [] and "策略信任表无效" in error and "Access Denied" in error

    missing_policy = tmp_path / "missing.json"
    snapshot = policy.load_policy(missing_policy, use_registry=False, trust_path=trust)
    assert snapshot.access_denied is True
    assert snapshot.ok is False and snapshot.trust_error
    assert snapshot.source == "missing"
    report = policy.compliance_report(snapshot)
    assert report["conclusion"] == "non_compliant"
    assert report["ok"] is False and report["access_denied"] is True
    assert report["trust_path"] == str(trust)

    # 策略文件存在但未签名时，即使信任表不可访问也必须失败关闭，不能按兼容模式接受。
    signed = policy.load_policy(policy_path, use_registry=False, trust_path=trust)
    assert signed.ok is False and signed.file_ok is False
    assert "策略信任表无效" in signed.error and "Access Denied" in signed.error
    assert signed.signature_status == "invalid"


def test_trust_table_open_permission_error_is_explicit_access_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trust = tmp_path / "policy_trust.json"
    trust.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(policy, "_verify_machine_policy_path", lambda *_a, **_k: None)

    def denied_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == trust:
            raise PermissionError(13, "Access is denied")
        return open(self, *args, **kwargs)

    monkeypatch.setattr(policy.Path, "open", denied_open)
    keys, error = policy.load_trusted_policy_keys(trust)
    assert keys == []
    assert "Access Denied" in error and "无权限访问策略信任表" in error

    monkeypatch.setattr(
        policy,
        "load_trusted_policy_keys",
        lambda _path: (
            [],
            f"策略信任表无效：无权限访问策略信任表（Access Denied）：{trust}",
        ),
    )
    snapshot = policy.load_policy(
        _write_policy(tmp_path / "policy.json"),
        use_registry=False,
        trust_path=trust,
    )
    assert snapshot.access_denied is True
    assert snapshot.ok is False and snapshot.file_ok is False
    assert "Access Denied" in snapshot.error


def test_organization_trust_access_denied_stays_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "rule_pack_trust.json"

    def denied(_path: Any) -> str:
        raise policy.PolicyError("无权限访问路径（Access Denied）")

    monkeypatch.setattr(policy, "probe_path_access", denied)
    store = rule_pack.load_organization_trust(target)
    assert store.exists is True and store.enforced is True and store.ok is False
    assert "组织级规则包信任表无效" in store.error and "Access Denied" in store.error


def test_cli_policy_status_reports_access_denied_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = Config(
        str(tmp_path / "config.json"),
        policy_path=tmp_path / "policy.json",
        policy_trust_path=tmp_path / "policy_trust.json",
    )
    config.policy = policy.Policy(
        path=tmp_path / "policy.json",
        exists=False,
        error="策略文件不可访问，已拒绝按未配置降级：Access Denied",
        signature_status="error",
        signature_detail="Access Denied",
        trust_path=tmp_path / "policy_trust.json",
        access_denied=True,
    )
    monkeypatch.setattr(admin_view, "build_admin_view", lambda *_args, **_kwargs: {})
    code = cli.run_policy_status(config, json_out=True)
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert payload["access_denied"] is True
    assert payload["compliance"]["conclusion"] == "non_compliant"


def test_policy_card_shows_trust_error_instead_of_unconfigured() -> None:
    from app.ui.settings_policy import policy_card_text

    token = SimpleNamespace(warning="#f00", text_dim="#666")
    config = SimpleNamespace(
        policy=policy.Policy(
            path=Path("C:/ProgramData/RamC/policy.json"),
            trust_path=Path("C:/ProgramData/RamC/policy_trust.json"),
            trust_error="策略信任表无效：Access Denied",
            access_denied=True,
        ),
        policy_pending_change=None,
        get=lambda key, default=None: default,
    )
    state, _color, details = policy_card_text(config, token)
    assert "Access Denied" in state
    assert "未配置企业策略" not in state
    assert "（不存在）" not in details
