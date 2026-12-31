"""AP42（v0.61.0）C5：签名更新、暂存/回滚与 winget / Scoop 清单测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import cli, datadir  # noqa: E402
from app.core import update as upd  # noqa: E402
from tools import make_distribution, update_sign  # noqa: E402


def _rsa_keypair(bits: int = 2048) -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    numbers = private_key.private_numbers()
    public = numbers.public_numbers
    private = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    pub = {"n": format(public.n, "x"), "e": format(public.e, "x")}
    return private, pub


@pytest.fixture()
def case(tmp_path: Path):
    private, public = _rsa_keypair()
    artifact = tmp_path / "RamC-9.9.9.exe"
    artifact.write_bytes(b"MZ" + os.urandom(1024))
    manifest = upd.build_manifest(
        "9.9.9",
        upd.assets_from_paths([artifact], ["exe"]),
        channel="stable",
        notes="测试更新",
    )
    signed = upd.sign_manifest(manifest, private)
    manifest_path = tmp_path / "manifest.json"
    upd.write_manifest(signed, manifest_path)
    trust_path = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, "test", path=trust_path)
    assert not error and key_id == signed["signature"]["key_id"]
    return {
        "private": private,
        "public": public,
        "artifact": artifact,
        "manifest": manifest,
        "signed": signed,
        "manifest_path": manifest_path,
        "trust_path": trust_path,
        "key_id": key_id,
    }


def test_manifest_signed_and_trusted(case) -> None:
    preview = upd.load_manifest(case["manifest_path"], trust_path=case["trust_path"])
    assert preview.ok and preview.can_apply and preview.is_newer
    assert preview.signature_status == "valid_trusted"
    assert preview.version == "9.9.9" and len(preview.assets) == 1
    assert preview.signer_key_id == case["key_id"]


def test_manifest_unsigned_rejected(case, tmp_path: Path) -> None:
    unsigned = tmp_path / "unsigned.json"
    upd.write_manifest(case["manifest"], unsigned)
    preview = upd.load_manifest(unsigned, trust_path=case["trust_path"])
    assert not preview.ok and not preview.can_apply
    assert preview.signature_status == "unsigned"


def test_manifest_tampered_rejected(case, tmp_path: Path) -> None:
    tampered = json.loads(case["manifest_path"].read_text(encoding="utf-8"))
    tampered["notes"] = "被改过"
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(tampered), encoding="utf-8")
    preview = upd.load_manifest(path, trust_path=case["trust_path"])
    assert not preview.ok and preview.signature_status == "invalid"
    assert "签名校验失败" in preview.error


def test_manifest_untrusted_valid_signature(case, tmp_path: Path) -> None:
    preview = upd.load_manifest(case["manifest_path"], trust_path=tmp_path / "empty_trust.json")
    assert preview.ok and not preview.can_apply
    assert preview.signature_status == "valid_untrusted"
    assert preview.warnings


def test_manifest_schema_errors(case, tmp_path: Path) -> None:
    bad = dict(case["manifest"])
    bad["schema"] = "other"
    p = tmp_path / "bad_schema.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    assert not upd.load_manifest(p).ok

    missing = tmp_path / "missing.json"
    assert "不存在" in upd.load_manifest(missing).error

    not_json = tmp_path / "not.json"
    not_json.write_text("{", encoding="utf-8")
    assert not upd.load_manifest(not_json).ok

    big = tmp_path / "big.json"
    big.write_bytes(b"{" + b" " * (upd.MAX_MANIFEST_BYTES + 1) + b"}")
    assert "过大" in upd.load_manifest(big).error


def test_signature_block_validation(case, tmp_path: Path) -> None:
    base = json.loads(case["manifest_path"].read_text(encoding="utf-8"))
    for mutate, expect in [
        (lambda s: s.update({"algorithm": "rsa-sha1"}), "算法"),
        (lambda s: s.update({"key_id": "deadbeef"}), "key_id"),
        (lambda s: s.update({"value": "***"}), "base64"),
        (lambda s: s["public_key"].update({"n": "1"}), "公钥"),
    ]:
        doc = json.loads(json.dumps(base))
        mutate(doc["signature"])
        p = tmp_path / "mut.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        preview = upd.load_manifest(p, trust_path=case["trust_path"])
        assert not preview.ok and preview.signature_status == "invalid"
        assert expect in preview.error or expect in preview.signature_detail


def test_build_manifest_validation() -> None:
    with pytest.raises(upd.UpdateError):
        upd.parse_version("1.2")
    with pytest.raises(upd.UpdateError):
        upd.build_manifest("1.2.3", [])
    with pytest.raises(upd.UpdateError):
        upd.build_manifest("1.2.3", [{"name": "../x.exe", "sha256": "0" * 64, "size": 1}])
    with pytest.raises(upd.UpdateError):
        upd.build_manifest("1.2.3", [{"name": "x.exe", "sha256": "bad", "size": 1}])
    with pytest.raises(upd.UpdateError):
        upd.build_manifest("1.2.3", [{"name": "x.exe", "sha256": "0" * 64, "size": 0}])
    ok = upd.build_manifest(
        "1.2.3", [{"name": "x.exe", "sha256": "a" * 64, "size": 10, "kind": "portable"}]
    )
    assert ok["schema"] == upd.MANIFEST_SCHEMA and ok["assets"][0]["kind"] == "portable"


def test_verify_asset(case, tmp_path: Path) -> None:
    preview = upd.load_manifest(case["manifest_path"], trust_path=case["trust_path"])
    good = upd.verify_asset(preview, case["artifact"])
    assert good.ok and good.size == case["artifact"].stat().st_size and good.kind == "exe"

    wrong_size = tmp_path / "wrong-size.exe"
    wrong_size.write_bytes(b"MZshort")
    bad = upd.verify_asset(preview, wrong_size, "RamC-9.9.9.exe")
    assert not bad.ok and "大小" in bad.error

    same_size = tmp_path / "copy"
    same_size.write_bytes(case["artifact"].read_bytes())
    assert upd.verify_asset(preview, same_size, "RamC-9.9.9.exe").ok
    tampered = tmp_path / "tampered.exe"
    data = bytearray(case["artifact"].read_bytes())
    data[-1] ^= 0xFF
    tampered.write_bytes(bytes(data))
    bad_hash = upd.verify_asset(preview, tampered, "RamC-9.9.9.exe")
    assert not bad_hash.ok and "SHA-256" in bad_hash.error

    missing = upd.verify_asset(preview, tmp_path / "nope.exe", "RamC-9.9.9.exe")
    assert not missing.ok
    unknown = upd.verify_asset(preview, case["artifact"], "other.exe")
    assert not unknown.ok and "没有名为" in unknown.error


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 更新脚本")
def test_stage_apply_script_and_rollback(case, tmp_path: Path) -> None:
    preview = upd.load_manifest(case["manifest_path"], trust_path=case["trust_path"])
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD-BINARY")
    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(preview, case["artifact"], target, updates_dir=updates_dir)
    assert staged is not None, error
    # 暂存阶段绝不替换目标
    assert target.read_bytes() == b"OLD-BINARY"
    assert Path(staged.new_file).read_bytes() == case["artifact"].read_bytes()
    assert Path(staged.script_path).is_file() and Path(staged.cmd_path).is_file()

    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            staged.script_path,
            "-WaitPid",
            "0",
            "-Target",
            staged.target,
            "-NewFile",
            staged.new_file,
            "-BackupDir",
            staged.backup_dir,
            "-LogFile",
            staged.log_file,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert target.read_bytes() == case["artifact"].read_bytes()
    backups = list((updates_dir / "backups").glob("RamC.exe.*.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == b"OLD-BINARY"
    assert Path(staged.log_file).is_file()

    used, err = upd.rollback_update(target, backup_dir=updates_dir / "backups")
    assert used is not None and not err
    assert target.read_bytes() == b"OLD-BINARY"


def test_stage_rejections(case, tmp_path: Path) -> None:
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    preview = upd.load_manifest(case["manifest_path"], trust_path=case["trust_path"])
    assert upd.stage_update(preview, case["artifact"], tmp_path / "missing.exe")[0] is None
    not_exe = tmp_path / "note.txt"
    not_exe.write_bytes(b"x")
    assert upd.stage_update(preview, case["artifact"], not_exe)[0] is None
    untrusted = upd.load_manifest(case["manifest_path"], trust_path=tmp_path / "none.json")
    assert upd.stage_update(untrusted, case["artifact"], target)[0] is None


def test_stage_rejects_not_newer(case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upd, "APP_VERSION", "9.9.9")
    preview = upd.load_manifest(case["manifest_path"], trust_path=case["trust_path"])
    assert preview.ok and preview.can_apply and not preview.is_newer
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    staged, error = upd.stage_update(preview, case["artifact"], target)
    assert staged is None and "不高于当前版本" in error


def test_rollback_without_backup(tmp_path: Path) -> None:
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"X")
    backup, error = upd.rollback_update(target, backup_dir=tmp_path / "none")
    assert backup is None and "没有找到" in error


def test_cli_parse_update_commands() -> None:
    parsed = cli.parse_args(["RamC", "--verify-update", "m.json", "--asset", "a.exe", "--json"])
    assert parsed["command"] == "verify_update"
    assert parsed["values"] == {"manifest": "m.json", "asset": "a.exe"}
    parsed = cli.parse_args(
        ["RamC", "--apply-update=m.json", "--asset=a.exe", "--target-exe=t.exe", "--restart"]
    )
    assert parsed["command"] == "apply_update" and parsed["values"]["target_exe"] == "t.exe"
    assert "restart" in parsed["flags"]
    parsed = cli.parse_args(["RamC", "--rollback-update"])
    assert parsed["command"] == "rollback_update" and "backup" not in parsed["values"]
    parsed = cli.parse_args(["RamC", "--rollback-update", "b.bak", "--target-exe", "t.exe"])
    assert parsed["values"]["backup"] == "b.bak"
    parsed = cli.parse_args(["RamC", "--trust-update-key", "k.json"])
    assert parsed["command"] == "trust_update_key" and parsed["values"]["key"] == "k.json"
    with pytest.raises(ValueError):
        cli.parse_args(["RamC", "--verify-update"])


def test_cli_verify_trust_stage_rollback(
    case, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    public_file = tmp_path / "public.json"
    public_file.write_text(json.dumps(case["public"]), encoding="utf-8")
    code = cli.handle(
        ["RamC", "--data-dir", str(data_dir), "--trust-update-key", str(public_file), "--json"]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] and payload["key_id"] == case["key_id"]
    assert (data_dir / "update_trust.json").is_file()

    # 注意 --data-dir 会留下 datadir override，测试结束清掉
    try:
        code = cli.handle(
            [
                "RamC",
                "--data-dir",
                str(data_dir),
                "--verify-update",
                str(case["manifest_path"]),
                "--asset",
                str(case["artifact"]),
                "--json",
            ]
        )
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] and payload["can_apply"] and payload["asset_check"]["ok"]

        target = tmp_path / "RamC.exe"
        target.write_bytes(b"OLD")
        code = cli.handle(
            [
                "RamC",
                "--stage-update",
                str(case["manifest_path"]),
                "--asset",
                str(case["artifact"]),
                "--target-exe",
                str(target),
                "--json",
            ]
        )
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] and Path(payload["stage_dir"]).is_dir()
        assert target.read_bytes() == b"OLD"

        backup = tmp_path / "manual.bak"
        backup.write_bytes(b"RESTORED")
        code = cli.handle(
            [
                "RamC",
                "--rollback-update",
                str(backup),
                "--target-exe",
                str(target),
                "--json",
            ]
        )
        assert code == 0
        assert target.read_bytes() == b"RESTORED"
        capsys.readouterr()
    finally:
        datadir.clear_override()


def test_cli_verify_rejects_untrusted(
    case, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        code = cli.handle(
            [
                "RamC",
                "--data-dir",
                str(tmp_path / "fresh"),
                "--verify-update",
                str(case["manifest_path"]),
                "--asset",
                str(case["artifact"]),
                "--json",
            ]
        )
        assert code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["signature_status"] == "valid_untrusted" and not payload["applicable"]
    finally:
        datadir.clear_override()


def test_update_sign_tool_build_and_verify(
    case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    priv_path = tmp_path / "private.json"
    priv_path.write_text(json.dumps(case["private"]), encoding="utf-8")
    out = tmp_path / "tool-manifest.json"
    code = update_sign.main(
        [
            "build",
            "--version",
            "9.9.9",
            "--asset",
            str(case["artifact"]),
            "--private",
            str(priv_path),
            "--out",
            str(out),
            "--notes",
            "tool test",
        ]
    )
    assert code == 0 and out.is_file()
    capsys.readouterr()
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust_path"])
    code = update_sign.main(["verify", str(out), "--asset", str(case["artifact"]), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["applicable"] and payload["version"] == "9.9.9"


def test_public_key_file_variants(tmp_path: Path) -> None:
    _, public = _rsa_keypair()
    nested = tmp_path / "nested.json"
    nested.write_text(json.dumps({"label": "L", "public_key": public}), encoding="utf-8")
    key = upd.import_public_key_file(nested)
    assert key["label"] == "L" and key["bits"] == 2048
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(upd.UpdateError):
        upd.import_public_key_file(bad)


def test_make_distribution_generates_winget_and_scoop(tmp_path: Path) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    exe = release_dir / "RamC-0.61.0.exe"
    exe.write_bytes(b"x")
    sha = "a" * 64
    (release_dir / "SHA256SUMS.txt").write_text(
        f"{sha}  RamC-0.61.0.exe  123\n{'b' * 64}  other.zip  4\n", encoding="utf-8"
    )
    out = tmp_path / "packaging"
    written = make_distribution.generate(
        "v0.61.0", release_dir, "https://github.com/acme/ramc/", out
    )
    names = [p.name for p in written]
    assert "RamC.RamC.yaml" in names
    assert "RamC.RamC.installer.yaml" in names
    assert "RamC.RamC.locale.zh-CN.yaml" in names
    assert "ramc.json" in names
    installer = next(p for p in written if p.name.endswith(".installer.yaml")).read_text(
        encoding="utf-8"
    )
    assert "PackageVersion: 0.61.0" in installer
    assert "InstallerType: portable" in installer
    assert f"InstallerSha256: {sha.upper()}" in installer
    assert "https://github.com/acme/ramc/releases/download/v0.61.0/RamC-0.61.0.exe" in installer
    locale = next(p for p in written if p.name.endswith(".locale.zh-CN.yaml")).read_text(
        encoding="utf-8"
    )
    assert "License: Apache-2.0" in locale and "License: MIT" not in locale
    scoop = json.loads(
        next(p for p in written if p.name == "ramc.json").read_text(encoding="utf-8")
    )
    assert scoop["version"] == "0.61.0" and scoop["architecture"]["64bit"]["hash"] == sha
    assert scoop["bin"] == [["RamC-0.61.0.exe", "ramc"]]
    assert scoop["checkver"]["github"] == "https://github.com/acme/ramc"

    missing = tmp_path / "empty"
    missing.mkdir()
    with pytest.raises(FileNotFoundError):
        make_distribution.generate("0.61.0", missing, make_distribution.DEFAULT_REPO, out)


def test_make_distribution_cli_placeholder_notice(tmp_path: Path, capsys) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "RamC-0.61.0.exe").write_bytes(b"x")
    (release_dir / "SHA256SUMS.txt").write_text(
        f"{'c' * 64}  RamC-0.61.0.exe  1\n", encoding="utf-8"
    )
    code = make_distribution.main(
        [
            "--version",
            "0.61.0",
            "--release-dir",
            str(release_dir),
            "--out-dir",
            str(tmp_path / "out"),
            "--repo-url",
            "https://github.com/OWNER/REPO",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0 and "OWNER/REPO" in out


def test_sign_release_ps1_parses() -> None:
    script = ROOT / "tools" / "sign_release.ps1"
    assert script.is_file()
    if os.name != "nt":
        pytest.skip("仅 Windows PowerShell 可解析")
    cmd = (
        "$errors = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($env:TEST_SCRIPT, [ref]$null, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 } else { exit 0 }"
    )
    env = dict(os.environ)
    env["TEST_SCRIPT"] = str(script)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
