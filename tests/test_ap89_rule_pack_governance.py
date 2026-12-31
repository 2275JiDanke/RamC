"""AP89（v0.68.0）：规则包 schema v2、组织级信任、合规报告与分发审计。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

from app.core import cli, datadir
from app.core import rule_pack as rp
from tools import rule_pack_sign


@pytest.fixture(autouse=True)
def _clean_datadir():
    datadir.clear_override()
    yield
    datadir.clear_override()


@pytest.fixture(scope="module")
def keypair() -> Tuple[Dict[str, str], Dict[str, str]]:
    return _keypair()


@pytest.fixture(scope="module")
def keypair2() -> Tuple[Dict[str, str], Dict[str, str]]:
    return _keypair()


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


def _rule(proc: str = "governance-agent.exe") -> Dict[str, Any]:
    return {
        "name": "治理测试规则",
        "vendor": "TestVendor",
        "process_names": [proc],
        "cmdline_keywords": ["--governance-test"],
    }


def _pack(
    *,
    proc: str = "governance-agent.exe",
    name: str = "治理规则包",
    version: str = "1.0.0",
    requirements: Dict[str, Any] | None = None,
    deprecation: Dict[str, Any] | None = None,
    format_version: int = rp.FORMAT_VERSION,
) -> Dict[str, Any]:
    return rp.build_pack(
        [_rule(proc)],
        name=name,
        version=version,
        publisher="测试发布者",
        description="AP89 单元测试",
        requirements=requirements,
        deprecation=deprecation,
        format_version=format_version,
    )


def _write(pack: Dict[str, Any], path: Path) -> Path:
    saved, error = rp.write_pack(pack, path)
    assert saved is not None, error
    return saved


def _signed(pack: Dict[str, Any], private_key: Dict[str, str], path: Path) -> Path:
    return _write(rp.sign_pack_with_private_key(pack, private_key), path)


def _org_trust(tmp_path: Path, public_key: Dict[str, str], label: str = "团队发布者") -> Path:
    target = tmp_path / "org_rule_pack_trust.json"
    written, key_id, error = rp.trust_organization_key(public_key, label=label, path=target)
    assert written == target and error == ""
    assert key_id == rp.normalize_public_key(public_key)["key_id"]
    return target


def test_build_pack_v2_defaults_and_explicit_policy_roundtrip(tmp_path: Path) -> None:
    plain = _pack(proc="plain.exe")
    assert plain["version"] == 2 and rp.FORMAT_VERSION == 2
    assert plain["requirements"] == {} and plain["deprecation"] == {}

    pack = _pack(
        proc="policy.exe",
        requirements={
            "min_app_version": "0.68.0",
            "max_app_version": "9.0.0",
            "platforms": ["windows", "linux-x64"],
        },
        deprecation={
            "deprecated": True,
            "reason": "旧规则已合并",
            "expires_at": "2027-01-01T00:00:00+08:00",
            "replaced_by": "team-rules@2.0.0",
        },
    )
    preview = rp.load_pack(
        _write(pack, tmp_path / "policy.json"),
        app_version="0.68.0",
        platform_name="windows-x64",
        now=datetime(2026, 12, 20, tzinfo=UTC),
    )
    assert preview.ok and preview.format_version == 2
    assert preview.requirements["min_app_version"] == "0.68.0"
    assert preview.requirements["platforms"] == ["windows", "linux-x64"]
    assert preview.deprecated and not preview.expired and preview.compatible
    assert preview.deprecation["replaced_by"] == "team-rules@2.0.0"
    assert any("已弃用" in item and "旧规则已合并" in item for item in preview.warnings)


def test_v1_pack_remains_compatible_and_cannot_declare_v2_policy(tmp_path: Path) -> None:
    v1 = _pack(format_version=1)
    assert "requirements" not in v1 and "deprecation" not in v1
    preview = rp.load_pack(_write(v1, tmp_path / "v1.json"))
    assert preview.ok and preview.format_version == 1
    assert preview.requirements == {} and preview.deprecation == {}
    with pytest.raises(rp.RulePackError, match="v1 不支持"):
        _pack(format_version=1, requirements={"min_app_version": "0.68.0"})
    with pytest.raises(rp.RulePackError, match="格式版本"):
        rp.build_pack([_rule()], format_version=3)


@pytest.mark.parametrize(
    ("requirements", "deprecation", "message"),
    [
        ({"min_app_version": "abc"}, None, "min_app_version"),
        ({"min_app_version": "2.0.0", "max_app_version": "1.0.0"}, None, "不能高于"),
        ({"platforms": ["solaris"]}, None, "不支持的平台"),
        ({"unknown": 1}, None, "未知字段"),
        (None, {"deprecated": False, "reason": "x"}, "deprecated=true"),
        (None, {"deprecated": True, "expires_at": "2027-01-01T00:00:00"}, "必须带时区"),
        (None, {"deprecated": True, "expires_at": "not-a-date"}, "ISO-8601"),
        (None, {"deprecated": True, "extra": 1}, "未知字段"),
    ],
)
def test_v2_declaration_validation_rejects_bad_schema(
    requirements: Dict[str, Any] | None,
    deprecation: Dict[str, Any] | None,
    message: str,
) -> None:
    with pytest.raises(rp.RulePackError, match=message):
        _pack(requirements=requirements, deprecation=deprecation)


def test_v2_loaded_pack_rejects_bad_declarations_after_checksum(tmp_path: Path) -> None:
    raw = _pack()
    raw["requirements"] = {"min_app_version": "bad"}
    raw["checksum"] = {"algorithm": "sha256", "value": rp.digest_payload(raw)}
    preview = rp.load_pack(_write(raw, tmp_path / "bad.json"))
    assert not preview.ok and "min_app_version" in preview.error


def test_min_max_app_version_enforced(tmp_path: Path) -> None:
    pack = _pack(requirements={"min_app_version": "0.68.0", "max_app_version": "0.68.5"})
    target = _write(pack, tmp_path / "ver.json")
    low = rp.load_pack(target, app_version="0.67.0")
    assert not low.ok and ">= 0.68.0" in low.error and not low.compatible
    ok = rp.load_pack(target, app_version="0.68.3")
    assert ok.ok and ok.compatible
    high = rp.load_pack(target, app_version="0.69.0")
    assert not high.ok and "<= 0.68.5" in high.error and not high.compatible
    # 1~4 段版本号按补零比较
    assert rp.evaluate_requirements({"min_app_version": "0.68"}, app_version="0.68.0")[0]
    assert (
        rp.evaluate_requirements({"max_app_version": "0.68.0.1"}, app_version="0.68.1")[0] is False
    )


def test_platform_requirement_enforced(tmp_path: Path) -> None:
    generic = _write(_pack(requirements={"platforms": ["windows"]}), tmp_path / "win.json")
    assert rp.load_pack(generic, platform_name="windows-x64").ok
    assert rp.load_pack(generic, platform_name="windows-arm64").ok
    linux_only = _write(_pack(requirements={"platforms": ["linux-x64"]}), tmp_path / "linux.json")
    rejected = rp.load_pack(linux_only, platform_name="windows-x64")
    assert not rejected.ok and not rejected.platform_supported
    assert "不支持当前平台 windows-x64" in rejected.error
    assert rp.load_pack(linux_only, platform_name="linux-x64").ok


def test_deprecation_warns_before_expiry_and_rejects_at_or_after_expiry(tmp_path: Path) -> None:
    pack = _pack(
        deprecation={
            "deprecated": True,
            "reason": "迁移到 v2",
            "replaced_by": "team-rules@2.0.0",
            "expires_at": "2027-01-01T00:00:00+00:00",
        }
    )
    target = _write(pack, tmp_path / "dep.json")
    warned = rp.load_pack(target, now=datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC))
    assert warned.ok and warned.deprecated and not warned.expired
    assert any("迁移到 v2" in item and "team-rules@2.0.0" in item for item in warned.warnings)
    expired = rp.load_pack(target, now=datetime(2027, 1, 1, tzinfo=UTC))
    assert not expired.ok and expired.expired and "已过期" in expired.error
    later = rp.load_pack(target, now=datetime(2027, 1, 2, tzinfo=UTC))
    assert not later.ok and later.expired
    # 仅填 expires_at 时自动视为 deprecated
    auto = _pack(deprecation={"expires_at": "2027-01-01T00:00:00+00:00"})
    assert auto["deprecation"]["deprecated"] is True


def test_organization_trust_store_write_and_enforcement(tmp_path: Path, keypair, keypair2) -> None:
    private_key, public_key = keypair
    other_private, _other_public = keypair2
    org = _org_trust(tmp_path, public_key)
    stored = rp.load_organization_trust(org)
    assert stored.exists and stored.enforced and not stored.error
    assert stored.key_ids == (rp.normalize_public_key(public_key)["key_id"],)
    raw = json.loads(org.read_text(encoding="utf-8"))
    assert raw["schema"] == rp.ORG_TRUST_SCHEMA and raw["version"] == 1
    assert raw["keys"][0]["label"] == "团队发布者"

    trusted_pack = _signed(_pack(proc="ok.exe"), private_key, tmp_path / "trusted.json")
    preview = rp.load_pack(trusted_pack, org_trust_path=org)
    assert preview.ok and preview.signature_status == "valid_trusted"
    assert preview.trust_source == "organization" and preview.organization_enforced

    other_pack = _signed(_pack(proc="other.exe"), other_private, tmp_path / "other.json")
    untrusted = rp.load_pack(other_pack, org_trust_path=org)
    assert not untrusted.ok and untrusted.signature_status == "valid_untrusted"
    assert untrusted.organization_enforced and "未受组织信任" in untrusted.error
    assert untrusted.trust_source == "none"

    unsigned = rp.load_pack(
        _write(_pack(proc="unsigned.exe"), tmp_path / "unsigned.json"), org_trust_path=org
    )
    assert not unsigned.ok and unsigned.signature_status == "unsigned"
    assert "未签名规则包被拒绝" in unsigned.error


def test_corrupt_or_missing_org_trust_fails_closed(tmp_path: Path, keypair, monkeypatch) -> None:
    private_key, _public_key = keypair
    pack = _signed(_pack(proc="failclosed.exe"), private_key, tmp_path / "signed.json")
    monkeypatch.setattr(
        datadir, "organization_rule_pack_trust_path", lambda: tmp_path / "missing.json"
    )
    normal = rp.load_pack(pack)
    assert normal.ok and normal.signature_status == "valid_untrusted"
    assert not normal.organization_enforced
    assert normal.trust_source == "none"

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
    store = rp.load_organization_trust(corrupt)
    assert store.exists and store.enforced and "组织级规则包信任表无效" in store.error
    rejected = rp.load_pack(pack, org_trust_path=corrupt)
    assert not rejected.ok and rejected.organization_enforced
    assert "规则包被拒绝" in rejected.error and "组织级规则包信任表无效" in rejected.error


def test_user_trust_cannot_bypass_organization_trust(tmp_path: Path, keypair, keypair2) -> None:
    _private_key, public_key = keypair
    other_private, other_public = keypair2
    datadir.set_override(tmp_path / "data")
    user_trust = tmp_path / "data" / "rule_pack_trust.json"
    key_id, error = rp.trust_key(other_public, label="本机用户信任", path=user_trust)
    assert key_id and not error
    existing = rp.load_trusted_keys(user_trust)
    assert any(item.get("key_id") == key_id for item in existing)
    org = _org_trust(tmp_path, public_key)
    pack = _signed(_pack(proc="bypass.exe"), other_private, tmp_path / "signed.json")
    rejected = rp.load_pack(pack, org_trust_path=org)
    assert not rejected.ok and rejected.signature_status == "valid_untrusted"
    assert rejected.organization_enforced and "未受组织信任" in rejected.error


def test_audit_log_records_applied_rejected_and_caps_entries(tmp_path: Path, monkeypatch) -> None:
    datadir.set_override(tmp_path / "data")
    good = _pack(proc="audit-good.exe")
    good_path = _write(good, tmp_path / "good.json")
    good_preview = rp.load_pack(good_path)
    assert not rp.record_pack_audit(
        good_preview, action="import", applied=True, added=1, actor="cli", source=str(good_path)
    )
    expired_path = _write(
        _pack(
            proc="audit-expired.exe",
            deprecation={
                "deprecated": True,
                "reason": "过期",
                "expires_at": "2026-01-01T00:00:00+00:00",
            },
        ),
        tmp_path / "expired.json",
    )
    expired_preview = rp.load_pack(expired_path, now=datetime(2026, 12, 20, tzinfo=UTC))
    assert not rp.record_pack_audit(
        expired_preview,
        action="import",
        applied=False,
        error=expired_preview.error,
        source=str(expired_path),
    )
    log, error = rp.load_audit_log()
    assert error == "" and log["schema"] == rp.AUDIT_SCHEMA and len(log["entries"]) == 2
    first, second = log["entries"]
    assert first["action"] == "import" and first["applied"] is True and first["added"] == 1
    assert first["checksum"] == good_preview.checksum and first["source_name"] == "good.json"
    assert second["ok"] is False and "已过期" in second["error"]

    monkeypatch.setattr(rp, "MAX_AUDIT_ENTRIES", 3)
    for index in range(5):
        assert not rp.record_audit_event({"action": "probe", "index": index})
    capped, error = rp.load_audit_log()
    assert error == "" and [item["index"] for item in capped["entries"]] == [2, 3, 4]
    assert (
        json.loads((tmp_path / "data" / "rule_pack_audit.json").read_text(encoding="utf-8"))[
            "version"
        ]
        == 1
    )


def test_corrupt_audit_log_returns_error_and_refuses_overwrite(tmp_path: Path) -> None:
    audit_file = tmp_path / "rule_pack_audit.json"
    original = "{not-json"
    audit_file.write_text(original, encoding="utf-8")
    log, error = rp.load_audit_log(audit_file)
    assert log["entries"] == [] and "读取规则包审计日志失败" in error
    write_error = rp.record_audit_event({"action": "probe"}, path=audit_file)
    assert "读取规则包审计日志失败" in write_error
    assert audit_file.read_text(encoding="utf-8") == original


def test_compliance_report_conclusions_and_audit_summary(tmp_path: Path, keypair, keypair2) -> None:
    private_key, public_key = keypair
    other_private, _other_public = keypair2
    org = _org_trust(tmp_path, public_key)
    signed = _signed(_pack(proc="report-good.exe"), private_key, tmp_path / "signed.json")
    unsigned = _write(_pack(proc="report-unsigned.exe"), tmp_path / "unsigned.json")
    expired = _signed(
        _pack(
            proc="report-expired.exe",
            deprecation={
                "deprecated": True,
                "reason": "过期",
                "expires_at": "2026-01-01T00:00:00+00:00",
            },
        ),
        private_key,
        tmp_path / "expired.json",
    )
    untrusted = _signed(
        _pack(proc="report-untrusted.exe"), other_private, tmp_path / "untrusted.json"
    )
    audit = tmp_path / "audit.json"
    rp.record_audit_event({"action": "import", "ok": True, "applied": True, "added": 1}, path=audit)
    rp.record_audit_event(
        {"action": "import", "ok": False, "applied": False, "error": "过期"}, path=audit
    )

    report = rp.build_compliance_report(
        [signed, unsigned, expired, untrusted],
        [],
        app_version="0.68.0",
        platform_name="windows-x64",
        now=datetime(2026, 12, 20, tzinfo=UTC),
        org_trust_path=org,
        audit_path_override=audit,
    )
    assert report["schema"] == rp.REPORT_SCHEMA and report["version"] == 1
    assert report["conclusion"] == "non_compliant" and report["ok"] is False
    assert [item["conclusion"] for item in report["packs"]] == [
        "compliant",
        "rejected",
        "rejected",
        "rejected",
    ]
    assert report["organization_trust"]["enforced"] is True
    assert report["audit"]["count"] == 2
    assert report["audit"]["applied_count"] == 1 and report["audit"]["rejected_count"] == 1
    checks = {item["id"]: item for item in report["checks"]}
    assert checks["organization_trust_store"]["ok"] is True
    assert checks["audit_log"]["ok"] is True
    assert checks["pack_compliance"]["ok"] is False

    compliant = rp.build_compliance_report(
        [signed],
        [],
        org_trust_path=org,
        audit_path_override=audit,
        now=datetime(2026, 12, 20, tzinfo=UTC),
    )
    assert compliant["conclusion"] == "compliant" and compliant["ok"] is True
    no_packs = rp.build_compliance_report([], [], org_trust_path=org, audit_path_override=audit)
    assert no_packs["conclusion"] == "attention" and no_packs["ok"] is True

    deprecated_pack = _signed(
        _pack(proc="report-deprecated.exe", deprecation={"deprecated": True, "reason": "将下线"}),
        private_key,
        tmp_path / "deprecated.json",
    )
    dep_report = rp.build_compliance_report(
        [deprecated_pack],
        [],
        org_trust_path=org,
        audit_path_override=audit,
        now=datetime(2026, 12, 20, tzinfo=UTC),
    )
    assert dep_report["packs"][0]["conclusion"] == "attention"
    assert dep_report["conclusion"] == "attention" and dep_report["ok"] is True

    bad_org = tmp_path / "bad_org.json"
    bad_org.write_text("{}", encoding="utf-8")
    bad_report = rp.build_compliance_report(
        [signed], [], org_trust_path=bad_org, audit_path_override=audit
    )
    assert bad_report["conclusion"] == "non_compliant" and bad_report["ok"] is False

    target, error = rp.write_compliance_report(tmp_path / "report.json", compliant)
    assert target == tmp_path / "report.json" and error == ""
    assert json.loads(target.read_text(encoding="utf-8"))["conclusion"] == "compliant"


def test_cli_parse_report_and_audit_options() -> None:
    parsed = cli.parse_args(
        [
            "prog",
            "--rule-pack-report",
            "out.json",
            "--rule-pack",
            "a.json",
            "--rule-pack",
            "b.json",
        ]
    )
    assert parsed["command"] == "rule_pack_report"
    assert parsed["values"]["path"] == "out.json"
    assert parsed["values"]["packs"] == ["a.json", "b.json"]
    parsed = cli.parse_args(["prog", "--rule-pack-report=out2.json"])
    assert parsed["command"] == "rule_pack_report" and parsed["values"]["path"] == "out2.json"
    parsed = cli.parse_args(["prog", "--rule-pack-audit", "--json"])
    assert parsed["command"] == "rule_pack_audit" and "json" in parsed["flags"]


def test_cli_import_audit_and_rejection_under_org_trust(
    tmp_path: Path, keypair, keypair2, monkeypatch
) -> None:
    private_key, public_key = keypair
    other_private, _other_public = keypair2
    data_dir = tmp_path / "data"
    org = _org_trust(tmp_path, public_key)
    monkeypatch.setattr(datadir, "organization_rule_pack_trust_path", lambda: org)
    unsigned = _write(_pack(proc="cli-unsigned.exe"), tmp_path / "unsigned.json")
    rejected_code = cli.handle(
        [
            "prog",
            "--data-dir",
            str(data_dir),
            "--import-pack",
            str(unsigned),
            "--apply",
            "--json",
        ]
    )
    assert rejected_code == 1
    log, error = rp.load_audit_log(data_dir / "rule_pack_audit.json")
    assert error == "" and len(log["entries"]) == 1
    assert log["entries"][0]["ok"] is False and log["entries"][0]["organization_enforced"] is True
    assert "未签名规则包被拒绝" in log["entries"][0]["error"]

    trusted = _signed(_pack(proc="cli-trusted.exe"), private_key, tmp_path / "trusted.json")
    ok_code = cli.handle(
        [
            "prog",
            "--data-dir",
            str(data_dir),
            "--import-pack",
            str(trusted),
            "--apply",
            "--json",
        ]
    )
    assert ok_code == 0
    log, error = rp.load_audit_log(data_dir / "rule_pack_audit.json")
    assert error == "" and len(log["entries"]) == 2
    assert log["entries"][1]["applied"] is True and log["entries"][1]["added"] == 1
    assert log["entries"][1]["trust_source"] == "organization"


def test_cli_report_and_audit_commands(tmp_path: Path, keypair, monkeypatch, capsys) -> None:
    private_key, public_key = keypair
    data_dir = tmp_path / "data"
    org = _org_trust(tmp_path, public_key)
    monkeypatch.setattr(datadir, "organization_rule_pack_trust_path", lambda: org)
    good = _signed(_pack(proc="cli-report-good.exe"), private_key, tmp_path / "good.json")
    expired = _signed(
        _pack(
            proc="cli-report-expired.exe",
            deprecation={
                "deprecated": True,
                "reason": "过期",
                "expires_at": "2026-01-01T00:00:00+00:00",
            },
        ),
        private_key,
        tmp_path / "expired.json",
    )
    bad_out = tmp_path / "bad_report.json"
    code = cli.handle(
        [
            "prog",
            "--data-dir",
            str(data_dir),
            "--rule-pack-report",
            str(bad_out),
            "--rule-pack",
            str(expired),
            "--json",
        ]
    )
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["conclusion"] == "non_compliant"
    assert json.loads(bad_out.read_text(encoding="utf-8"))["conclusion"] == "non_compliant"

    good_out = tmp_path / "good_report.json"
    code = cli.handle(
        [
            "prog",
            "--data-dir",
            str(data_dir),
            "--rule-pack-report",
            str(good_out),
            "--rule-pack",
            str(good),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["conclusion"] == "compliant"
    assert payload["packs"][0]["signature_status"] == "valid_trusted"

    code = cli.handle(["prog", "--data-dir", str(data_dir), "--rule-pack-audit", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "rule_pack_audit" and payload["ok"] is True
    assert payload["path"].endswith("rule_pack_audit.json")


def test_sign_tool_org_trust_key_and_verify(tmp_path: Path, keypair, capsys) -> None:
    private_key, public_key = keypair
    key_file = tmp_path / "public_key.json"
    key_file.write_text(json.dumps(public_key), encoding="utf-8")
    org = tmp_path / "org_trust.json"
    assert (
        rule_pack_sign.trust_key_file(key_file, label="签名工具", organization=True, trust_file=org)
        == 0
    )
    assert "组织级=True" in capsys.readouterr().out
    stored = rp.load_organization_trust(org)
    assert stored.ok and stored.keys[0]["label"] == "签名工具"
    pack = _signed(_pack(proc="tool-verify.exe"), private_key, tmp_path / "pack.json")
    assert rule_pack_sign.verify_pack(pack, org_trust=org) == 0
    out = capsys.readouterr().out
    assert "信任来源：组织级强制验签（organization）" in out
    bad_key = tmp_path / "bad.json"
    bad_key.write_text("{bad", encoding="utf-8")
    assert rule_pack_sign.trust_key_file(bad_key, organization=True, trust_file=org) == 1
