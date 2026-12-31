"""AP87（v0.68.0）：策略可信链——签名、版本、信任表、变更检测、忽略原因与合规导出。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

from app.core import cli, datadir, policy
from app.core.config import Config
from app.ui.settings import SettingsPage
from tools import policy_sign


def _keypair() -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.private_numbers()
    public = numbers.public_numbers
    private_key = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    public_key = {"n": private_key["n"], "e": private_key["e"]}
    return private_key, public_key


@pytest.fixture(scope="module")
def keypair() -> Tuple[Dict[str, str], Dict[str, str]]:
    return _keypair()


def _base_policy(settings: Dict[str, Any] | None = None, **extra: Any) -> Dict[str, Any]:
    payload = policy.build_policy(
        settings if settings is not None else {"monitor.scan_interval_sec": 15},
        organization="Acme",
        updated_at="2026-12-20",
        revision=1,
    )
    payload.update(extra)
    return payload


def _write_json(path: Path, payload: Any) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _signed_file(
    tmp_path: Path,
    private_key: Dict[str, str],
    public_key: Dict[str, str],
    *,
    revision: int = 1,
    settings: Dict[str, Any] | None = None,
    with_trust: bool = True,
) -> Tuple[Path, Path]:
    payload = _base_policy(settings, revision=revision)
    target = _write_json(tmp_path / "policy.json", policy.sign_policy_data(payload, private_key))
    trust = tmp_path / "policy_trust.json"
    if with_trust:
        written, _key_id, error = policy.trust_policy_key(
            public_key, path=trust, label="测试管理员"
        )
        assert written is not None and not error
    return target, trust


@pytest.fixture(autouse=True)
def _clean_datadir():
    datadir.clear_policy_override()
    yield
    datadir.clear_policy_override()
    datadir.clear_override()


def test_revision_template_and_validation(tmp_path) -> None:
    template = policy.template_policy()
    assert template["revision"] == 1
    normalized, error = policy.parse_policy_data(template)
    assert error == "" and normalized["revision"] == 1
    built = policy.build_policy({"monitor.silent_mode": True}, revision=7)
    assert built["revision"] == 7
    for bad in (0, -1, True, "2", 2_147_483_648):
        payload = _base_policy()
        payload["revision"] = bad
        _norm, err = policy.parse_policy_data(payload)
        assert "revision" in err
    payload = _base_policy()
    payload["signature"] = "not-object"
    _norm, err = policy.parse_policy_data(payload)
    assert "signature" in err


def test_signed_policy_needs_trusted_admin_key_then_loads(tmp_path, keypair) -> None:
    private_key, public_key = keypair
    policy_path, trust_path = _signed_file(tmp_path, private_key, public_key, with_trust=False)
    untrusted = policy.load_policy(policy_path, use_registry=False)
    assert not untrusted.ok and not untrusted.file_ok
    assert untrusted.signature_status == "valid_untrusted"
    assert "未受管理员信任" in untrusted.error and untrusted.settings == {}

    trust, key_id, error = policy.trust_policy_key(public_key, path=trust_path, label="管理员")
    assert trust == trust_path and error == "" and len(key_id) == 16
    loaded = policy.load_policy(policy_path, use_registry=False)
    assert loaded.ok and loaded.file_ok and loaded.active
    assert loaded.revision == 1
    assert loaded.signature_status == "valid_trusted"
    assert loaded.signer_key_id == key_id
    assert loaded.trusted_key_ids == (key_id,)
    assert loaded.settings["monitor.scan_interval_sec"] == 15
    assert loaded.public_dict()["sources"]["file"]["signature_status"] == "valid_trusted"


def test_tampered_signed_policy_rejected_as_whole(tmp_path, keypair) -> None:
    private_key, public_key = keypair
    policy_path, _trust = _signed_file(tmp_path, private_key, public_key)
    raw = json.loads(policy_path.read_text(encoding="utf-8"))
    raw["settings"]["monitor.scan_interval_sec"] = 45
    _write_json(policy_path, raw)
    snapshot = policy.load_policy(policy_path, use_registry=False)
    assert not snapshot.ok and not snapshot.file_ok
    assert snapshot.signature_status == "invalid"
    assert "签名无效" in snapshot.error and snapshot.settings == {}
    assert snapshot.ignored and snapshot.ignored[0]["source"] == "file"


def test_unsigned_policy_rejected_when_trust_table_exists(tmp_path) -> None:
    _private_key, public_key = _keypair()
    policy_path = _write_json(tmp_path / "policy.json", _base_policy())
    trust = tmp_path / "policy_trust.json"
    written, _kid, error = policy.trust_policy_key(public_key, path=trust)
    assert written is not None and not error
    snapshot = policy.load_policy(policy_path, use_registry=False)
    assert not snapshot.ok and not snapshot.file_ok
    assert snapshot.signature_status == "invalid"
    assert "未签名" in snapshot.error and snapshot.settings == {}


def test_malformed_trust_table_blocks_unsigned_downgrade(tmp_path) -> None:
    policy_path = _write_json(tmp_path / "policy.json", _base_policy())
    _write_json(
        tmp_path / "policy_trust.json",
        {"schema": policy.POLICY_TRUST_SCHEMA, "version": 1, "keys": []},
    )
    snapshot = policy.load_policy(policy_path, use_registry=False)
    assert not snapshot.ok and not snapshot.file_ok
    assert "策略信任表无效" in snapshot.error and snapshot.trust_error
    assert snapshot.trusted_key_ids == ()


def test_signed_policy_rejects_stale_or_forged_trust_entry(tmp_path, keypair) -> None:
    private_key, _public_key = keypair
    policy_path, trust_path = _signed_file(tmp_path, private_key, keypair[1], with_trust=False)
    forged = _write_json(
        trust_path,
        {
            "schema": policy.POLICY_TRUST_SCHEMA,
            "version": 1,
            "keys": [
                {
                    "key_id": "0000000000000000",
                    "public_key": {"n": "ff" * 256, "e": "10001"},
                }
            ],
        },
    )
    assert forged == trust_path
    snapshot = policy.load_policy(policy_path, use_registry=False)
    assert not snapshot.ok and "信任表无效" in snapshot.error


def test_explicit_trusted_keys_and_legacy_unsigned_warning(tmp_path, keypair) -> None:
    private_key, public_key = keypair
    unsigned = _write_json(tmp_path / "plain.json", _base_policy())
    legacy = policy.load_policy(unsigned, use_registry=False, trusted_keys=[])
    assert legacy.ok and legacy.signature_status == "unsigned"
    assert any("未签名" in w for w in legacy.warnings)

    signed = _write_json(
        tmp_path / "signed.json", policy.sign_policy_data(_base_policy(), private_key)
    )
    loaded = policy.load_policy(signed, use_registry=False, trusted_keys=[public_key])
    assert loaded.ok and loaded.signature_status == "valid_trusted"


def test_machine_trust_path_security_failure_is_rejected(tmp_path, monkeypatch, keypair) -> None:
    private_key, public_key = keypair
    root = tmp_path / "pd" / "RamC"
    root.mkdir(parents=True)
    machine_policy = root / "policy.json"
    _write_json(machine_policy, policy.sign_policy_data(_base_policy(), private_key))
    trust = root / "policy_trust.json"
    _write_json(
        trust,
        {
            "schema": policy.POLICY_TRUST_SCHEMA,
            "version": 1,
            "keys": [
                {
                    "key_id": policy._normalize_policy_key(public_key)["key_id"],
                    "public_key": public_key,
                }
            ],
        },
    )
    monkeypatch.setattr(datadir, "machine_program_data_root", lambda: tmp_path / "pd")
    monkeypatch.setattr(datadir, "machine_policy_path", lambda: machine_policy)

    def reject(*_args: Any, **_kwargs: Any) -> None:
        raise policy.PolicyError("策略信任表允许非管理员主体写入（S-1-5-32-545）")

    monkeypatch.setattr(policy, "_verify_machine_policy_path", reject)
    snapshot = policy.load_policy(machine_policy, use_registry=False)
    assert not snapshot.ok and "策略信任表" in snapshot.error
    written, _kid, error = policy.trust_policy_key(public_key, path=trust)
    assert written is None and "写入策略信任表失败" in error


def test_revision_and_ignored_reasons_in_snapshot(tmp_path) -> None:
    policy_path, _trust = _signed_file(tmp_path, *_keypair())
    snapshot = policy.load_policy(
        policy_path,
        registry_reader=lambda: {"ScanIntervalSec": 99999, "SilentMode": 1},
    )
    assert snapshot.ok and snapshot.file_ok
    assert snapshot.settings["monitor.silent_mode"] is True
    assert any(
        item["source"] == "gpo" and item["value_name"] == "ScanIntervalSec"
        for item in snapshot.ignored
    )
    public = snapshot.public_dict()
    assert public["sources"]["file"]["revision"] == 1
    assert public["sources"]["registry"]["ignored_count"] == 1
    report = policy.compliance_report(snapshot)
    assert report["conclusion"] == "attention" and report["ok"] is True


def test_config_change_detection_reports_restart_required(tmp_path, keypair) -> None:
    private_key, public_key = keypair
    policy_path, trust_path = _signed_file(tmp_path, private_key, public_key, revision=1)
    cfg = Config(
        str(tmp_path / "config.json"), policy_path=policy_path, policy_trust_path=trust_path
    )
    assert cfg.policy.settings["monitor.scan_interval_sec"] == 15
    assert cfg.check_policy_change().changed is False

    updated = policy.sign_policy_data(
        _base_policy({"monitor.scan_interval_sec": 30}, revision=2), private_key
    )
    _write_json(policy_path, updated)
    change = cfg.check_policy_change()
    assert change.changed and change.restart_required and change.ok
    assert change.previous_revision == 1 and change.new_revision == 2
    assert "重启 RamC 后生效" in change.message
    assert change.changed_keys == ("monitor.scan_interval_sec",)
    assert cfg.get("monitor.scan_interval_sec") == 15  # 不热更新
    assert cfg.policy_pending_change is not None and cfg.policy_pending is not None

    # 重启（新 Config）后生效
    reloaded = Config(
        str(tmp_path / "config.json"), policy_path=policy_path, policy_trust_path=trust_path
    )
    assert reloaded.get("monitor.scan_interval_sec") == 30
    assert reloaded.policy_pending_change is None


def test_config_change_detection_broken_policy_keeps_running_snapshot(tmp_path, keypair) -> None:
    private_key, public_key = keypair
    policy_path, trust_path = _signed_file(tmp_path, private_key, public_key)
    cfg = Config(
        str(tmp_path / "config.json"), policy_path=policy_path, policy_trust_path=trust_path
    )
    policy_path.write_text("{broken", encoding="utf-8")
    change = cfg.check_policy_change()
    assert change.changed and not change.ok and not change.restart_required
    assert "校验失败" in change.message
    assert cfg.get("monitor.scan_interval_sec") == 15


def test_cli_status_adds_sources_ignored_and_revision(tmp_path, capsys, monkeypatch) -> None:
    private_key, public_key = _keypair()
    policy_path, _trust = _signed_file(tmp_path, private_key, public_key)
    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(policy_path),
            "--data-dir",
            str(tmp_path / "d1"),
            "--policy-status",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True
    assert payload["source"] == "file" and payload["revision"] == 1
    assert payload["sources"]["file"]["revision"] == 1
    assert payload["signature_status"] == "valid_trusted"
    assert isinstance(payload["ignored"], list)
    assert payload["compliance"]["conclusion"] in ("compliant", "attention")


def test_cli_report_export_and_parse_args(tmp_path, capsys) -> None:
    private_key, public_key = _keypair()
    policy_path, _trust = _signed_file(tmp_path, private_key, public_key, revision=3)
    report_path = tmp_path / "out" / "report.json"
    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(policy_path),
            "--data-dir",
            str(tmp_path / "d2"),
            "--policy-report",
            str(report_path),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True
    assert payload["conclusion"] == "compliant"
    assert report_path.is_file()
    saved = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved["schema"] == "ramc/policy-compliance-report"
    assert saved["conclusion"] == "compliant"
    assert saved["policy"]["revision"] == 3
    assert saved["policy"]["signature_status"] == "valid_trusted"
    assert any(check["id"] == "signature" and check["ok"] for check in saved["checks"])

    parsed = cli.parse_args(["prog", "--policy-report"])
    assert parsed["command"] == "policy_report" and "path" not in parsed["values"]
    parsed = cli.parse_args(["prog", "--policy-report=out.json"])
    assert parsed["values"]["path"] == "out.json"
    parsed = cli.parse_args(["prog", "--trust-policy-key", "pub.json"])
    assert parsed["command"] == "trust_policy_key" and parsed["values"]["key"] == "pub.json"


def test_cli_report_non_compliant_returns_nonzero(tmp_path, capsys) -> None:
    bad = _write_json(tmp_path / "policy.json", _base_policy())
    raw = json.loads(bad.read_text(encoding="utf-8"))
    raw["settings"]["monitor.scan_interval_sec"] = 99999
    _write_json(bad, raw)
    out = tmp_path / "report.json"
    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(bad),
            "--data-dir",
            str(tmp_path / "d3"),
            "--policy-report",
            str(out),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1 and payload["ok"] is False
    assert payload["conclusion"] == "non_compliant"
    assert out.is_file()


def test_cli_trust_policy_key_dispatch(tmp_path, capsys, monkeypatch) -> None:
    _private, public_key = _keypair()
    source = _write_json(tmp_path / "public.json", public_key)
    target = tmp_path / "policy_trust.json"
    seen: Dict[str, Any] = {}

    real_trust = policy.trust_policy_key

    def fake_trust(raw, *, path=None, label=""):
        seen["raw"] = raw
        written, key_id, error = real_trust(raw, path=target, label=label)
        return written, key_id, error

    monkeypatch.setattr(policy, "trust_policy_key", fake_trust)
    code = cli.handle(["prog", "--trust-policy-key", str(source), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True and payload["key_id"] == seen_key(seen["raw"])
    assert target.is_file()


def seen_key(raw: Dict[str, Any]) -> str:
    return str(policy._normalize_policy_key(raw)["key_id"])


def test_policy_sign_tool_sign_verify_trust(tmp_path, capsys) -> None:
    private_key, public_key = _keypair()
    private_file = _write_json(tmp_path / "private.json", private_key)
    public_file = _write_json(tmp_path / "public.json", public_key)
    base_file = _write_json(tmp_path / "base.json", _base_policy())
    signed_file = tmp_path / "signed.json"
    assert (
        policy_sign.main(
            [
                "sign",
                str(base_file),
                "--private",
                str(private_file),
                "--out",
                str(signed_file),
                "--revision",
                "4",
            ]
        )
        == 0
    )
    assert "版本 4" in capsys.readouterr().out
    trust_file = tmp_path / "policy_trust.json"
    assert (
        policy_sign.main(
            [
                "trust-key",
                str(public_file),
                "--store",
                str(trust_file),
                "--label",
                "管理员",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert policy_sign.main(["verify", str(signed_file), "--trust", str(trust_file), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["revision"] == 4
    assert payload["signature_status"] == "valid_trusted"
    # 改内容后验签失败
    raw = json.loads(signed_file.read_text(encoding="utf-8"))
    raw["settings"]["monitor.scan_interval_sec"] = 60
    _write_json(signed_file, raw)
    assert policy_sign.main(["verify", str(signed_file), "--trust", str(trust_file), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["signature_status"] == "invalid"


def test_settings_policy_card_shows_signature_version_and_pending(tmp_path, keypair, qtbot) -> None:
    private_key, public_key = keypair
    policy_path, trust_path = _signed_file(tmp_path, private_key, public_key, revision=1)
    cfg = Config(
        str(tmp_path / "config.json"), policy_path=policy_path, policy_trust_path=trust_path
    )
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    text = page.lbl_policy_state.text()
    assert "版本：1" in text and "已验签" in text
    assert "策略版本：1" in page.lbl_policy_detail.text()

    _write_json(
        policy_path,
        policy.sign_policy_data(
            _base_policy({"monitor.scan_interval_sec": 30}, revision=2), private_key
        ),
    )
    cfg.check_policy_change()
    page._refresh_policy_state()
    assert "重启 RamC 后生效" in page.lbl_policy_state.text()
    assert "检测到策略变更" in page.lbl_policy_detail.text()


def test_installer_validates_and_deploys_policy_trust_table(tmp_path, monkeypatch) -> None:
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap87_under_test", root / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _private, public_key = _keypair()
    key_id = str(policy._normalize_policy_key(public_key)["key_id"])
    trust_doc = {
        "schema": policy.POLICY_TRUST_SCHEMA,
        "version": 1,
        "keys": [{"key_id": key_id, "public_key": public_key, "label": "管理员"}],
    }
    source = _write_json(tmp_path / "policy_trust.json", trust_doc)
    assert module.validate_policy_trust_source(source)["keys"][0]["key_id"] == key_id
    bad = _write_json(tmp_path / "bad_trust.json", {"schema": "x", "version": 1, "keys": []})
    with pytest.raises(ValueError):
        module.validate_policy_trust_source(bad)

    base = tmp_path / "ProgramData"
    base.mkdir()
    monkeypatch.setattr(module, "_program_data_dir", lambda: base)
    monkeypatch.setattr(
        module, "_ensure_secure_policy_dir", lambda target: target.mkdir(exist_ok=True)
    )
    monkeypatch.setattr(module, "_apply_admin_security", lambda path, is_dir: None)
    monkeypatch.setattr(module, "_validate_policy_object", lambda path, is_dir, **kwargs: None)
    target = module.deploy_machine_policy_trust(source)
    assert target == base / "RamC" / "policy_trust.json"
    assert json.loads(target.read_text(encoding="utf-8"))["keys"][0]["key_id"] == key_id


def test_main_window_policy_change_notifies_once(main_window, tmp_path, keypair) -> None:
    private_key, public_key = keypair
    policy_path, _trust = _signed_file(tmp_path, private_key, public_key, revision=1)
    main_window._check_policy_change()
    assert main_window.config.policy_pending_change is not None
    message = main_window.status_strip._message_source or ""
    assert "重启 RamC 后生效" in message
    count = len(main_window.notification_store.items)
    main_window._check_policy_change()
    assert len(main_window.notification_store.items) == count
