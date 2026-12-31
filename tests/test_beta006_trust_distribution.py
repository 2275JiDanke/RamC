"""Stage 3 (AP139-AP143): trust center, signing hooks and distribution checks."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Dict, Tuple

import pytest

from app.core import constants, github_update, i18n, trust_center
from app.core import update as upd
from tools import make_distribution, make_update_manifest, verify_distribution, verify_release_trust

_CJK = re.compile(r"[\u4e00-\u9fff]")


def _rsa_keypair(bits: int = 2048) -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    numbers = key.private_numbers()
    public = numbers.public_numbers
    private = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    pub = {"n": format(public.n, "x"), "e": format(public.e, "x")}
    return private, pub


def _write_sums(release: Path, names: list[str]) -> Dict[str, str]:
    sums: Dict[str, str] = {}
    lines = []
    for name in names:
        path = release / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sums[name] = digest
        lines.append(f"{digest}  {name}  {path.stat().st_size}")
    (release / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sums


def _make_release(tmp_path: Path, version: str = "9.9.9") -> Path:
    release = tmp_path / f"v{version}"
    release.mkdir()
    for name in (
        f"RamC-{version}.exe",
        f"RamC-{version}-portable.zip",
        f"RamC-{version}-Setup.zip",
        f"RamC-{version}-source.zip",
    ):
        (release / name).write_bytes(f"ramc-test-{name}".encode())
    _write_sums(
        release,
        [
            f"RamC-{version}.exe",
            f"RamC-{version}-portable.zip",
            f"RamC-{version}-Setup.zip",
            f"RamC-{version}-source.zip",
        ],
    )
    return release


def _signed_manifest(tmp_path: Path, version: str, exe_bytes: bytes) -> Tuple[Path, Path, bytes]:
    private, public = _rsa_keypair()
    asset_path = tmp_path / f"RamC-{version}-Setup.exe"
    asset_path.write_bytes(exe_bytes)
    manifest = upd.build_manifest(
        version,
        upd.assets_from_paths([asset_path], ["setup"]),
        channel="beta",
    )
    signed = upd.sign_manifest(manifest, private)
    manifest_path = tmp_path / "update-manifest.json"
    upd.write_manifest(signed, manifest_path)
    trust_path = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, path=trust_path)
    assert key_id and not error
    return manifest_path, trust_path, json.dumps(signed).encode("utf-8")


# ---------------------------------------------------------------------------
# AP139: trust center core & UI
# ---------------------------------------------------------------------------
def test_trust_center_collect_reports_source_signature_and_fields(config, monkeypatch):
    monkeypatch.setattr(
        trust_center, "detect_authenticode_signature", lambda: ("source", "python-source")
    )
    snap = trust_center.collect(config)
    assert snap.app_version == constants.APP_VERSION
    assert snap.build_kind == "source"
    assert snap.signature_status == "source"
    assert "2275JiDanke/RamC" in snap.repository
    assert snap.user_data_dir and snap.local_data_dir
    assert "no_telemetry" in snap.privacy_topics
    assert "summary" in snap.diagnostics


def test_authenticode_status_classification(monkeypatch, tmp_path):
    assert trust_center._classify_verify_result(0, "")[0] == "valid"
    assert trust_center._classify_verify_result(0x800B0100, "")[0] == "not_signed"
    assert trust_center._classify_verify_result(0x800B0004, "")[0] == "untrusted"
    assert trust_center._classify_verify_result(0x800B0101, "")[0] == "expired"
    assert trust_center._classify_verify_result(0x80096010, "")[0] == "bad_digest"
    assert trust_center._classify_verify_result(-1, "unavailable")[0] == "unknown"
    script = tmp_path / "demo.py"
    script.write_text("print('x')\n", encoding="utf-8")
    assert trust_center.detect_authenticode_signature(script)[0] == "not_signed"
    assert trust_center.detect_authenticode_signature(tmp_path / "missing.exe")[0] == "unknown"


def test_trust_center_ui_shows_real_signature_and_switches_language(config, qtbot, monkeypatch):
    from app.ui.settings import SettingsPage

    monkeypatch.setattr(
        trust_center, "detect_authenticode_signature", lambda: ("not_signed", "0x800B0100")
    )
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page.seg_section.setCurrentIndex(1)
    page._switch_section(1)
    page.seg_runtime.setCurrentIndex(3)
    page._switch_runtime_tab(3)
    assert constants.APP_VERSION in page.lbl_trust_version.text()
    assert "未签名（NotSigned）" in page.lbl_trust_signature.text()
    assert "已签名（有效）" not in page.lbl_trust_signature.text()
    assert "2275JiDanke/RamC" in page.lbl_trust_update.text()
    assert "隐私声明" in page.lbl_trust_privacy.text()
    assert "summary.txt" in page.lbl_trust_diagnostics.text()
    assert page.btn_trust_refresh.accessibleName() == "重新检测签名与信任信息"
    try:
        i18n.set_language("en")
        page.retranslate_dynamic()
        for label in (
            page.lbl_trust_version,
            page.lbl_trust_signature,
            page.lbl_trust_update,
            page.lbl_trust_policy,
            page.lbl_trust_data,
            page.lbl_trust_privacy,
            page.lbl_trust_diagnostics,
        ):
            assert not _CJK.search(label.text()), label.text()
        assert "Not signed" in page.lbl_trust_signature.text()
    finally:
        i18n.set_language("zh-CN")


# ---------------------------------------------------------------------------
# AP140: signed online manifest verification
# ---------------------------------------------------------------------------
def _prepare_env(
    tmp_path,
    monkeypatch,
    manifest_bytes: bytes | None,
    *,
    download_bytes: bytes,
    trust_path: Path | None,
    asset_name: str,
):
    monkeypatch.setattr(upd, "is_elevated", lambda: False)
    checksums = {asset_name.casefold(): hashlib.sha256(download_bytes).hexdigest()}
    monkeypatch.setattr(
        github_update,
        "fetch_checksums",
        lambda *args, **kwargs: (checksums, ""),
    )

    def fake_download(url, destination, **kwargs):
        Path(destination).write_bytes(download_bytes)
        return True, hashlib.sha256(download_bytes).hexdigest(), "", len(download_bytes)

    monkeypatch.setattr(github_update, "download_asset", fake_download)
    if manifest_bytes is not None:
        monkeypatch.setattr(
            github_update,
            "fetch_release_manifest",
            lambda *args, **kwargs: (manifest_bytes, ""),
        )
        monkeypatch.setattr(upd, "trusted_keys_path", lambda: trust_path)
    info = github_update.OnlineUpdateInfo(
        ok=True,
        status="update_available",
        current_version="1.0.0",
        version="9.9.9",
        channel="beta",
        asset_name=asset_name,
        asset_url=f"https://github.com/2275JiDanke/RamC/releases/download/v9.9.9/{asset_name}",
        asset_size=len(download_bytes),
        checksum_url="https://github.com/2275JiDanke/RamC/releases/download/v9.9.9/SHA256SUMS.txt",
        manifest_url=(
            "https://github.com/2275JiDanke/RamC/releases/download/v9.9.9/update-manifest.json"
            if manifest_bytes is not None
            else ""
        ),
    )
    return info


def test_online_update_verifies_signed_manifest(tmp_path, monkeypatch):
    exe_name = "RamC-9.9.9-Setup.exe"
    payload = b"installer-payload"
    manifest_path, trust_path, manifest_bytes = _signed_manifest(tmp_path, "9.9.9", payload)
    info = _prepare_env(
        tmp_path,
        monkeypatch,
        manifest_bytes,
        download_bytes=payload,
        trust_path=trust_path,
        asset_name=exe_name,
    )
    prepared = github_update.download_and_prepare(info, tmp_path / "out")
    assert prepared.ok, prepared.error
    assert prepared.manifest_status == "verified"
    assert prepared.signer_key_id
    assert Path(prepared.installer_path).is_file()


def test_online_update_rejects_manifest_mismatch_and_untrusted_key(tmp_path, monkeypatch):
    exe_name = "RamC-9.9.9-Setup.exe"
    payload = b"installer-payload"
    _, trust_path, manifest_bytes = _signed_manifest(tmp_path, "9.9.9", payload)

    tampered = b"tampered-payload"
    info = _prepare_env(
        tmp_path,
        monkeypatch,
        manifest_bytes,
        download_bytes=tampered,
        trust_path=trust_path,
        asset_name=exe_name,
    )
    prepared = github_update.download_and_prepare(info, tmp_path / "out_bad")
    assert not prepared.ok
    assert prepared.manifest_status == "invalid"
    assert "不一致" in prepared.error or "无效" in prepared.error

    empty_trust = tmp_path / "empty_trust.json"
    info2 = _prepare_env(
        tmp_path,
        monkeypatch,
        manifest_bytes,
        download_bytes=payload,
        trust_path=empty_trust,
        asset_name=exe_name,
    )
    prepared2 = github_update.download_and_prepare(info2, tmp_path / "out_untrusted")
    assert not prepared2.ok
    assert prepared2.manifest_status == "invalid"
    assert "信任表" in prepared2.error


def test_online_update_without_manifest_is_explicit_hash_only(tmp_path, monkeypatch):
    exe_name = "RamC-9.9.9-Setup.exe"
    payload = b"installer-payload"
    info = _prepare_env(
        tmp_path,
        monkeypatch,
        None,
        download_bytes=payload,
        trust_path=None,
        asset_name=exe_name,
    )
    prepared = github_update.download_and_prepare(info, tmp_path / "out_missing")
    assert prepared.ok
    assert prepared.manifest_status == "missing"
    assert "仅完成" in prepared.manifest_detail


def test_verify_release_manifest_rejects_unsigned(tmp_path):
    asset = tmp_path / "RamC-9.9.9.exe"
    asset.write_bytes(b"x" * 32)
    manifest = upd.build_manifest("9.9.9", upd.assets_from_paths([asset], ["exe"]))
    manifest_path = tmp_path / "unsigned.json"
    upd.write_manifest(manifest, manifest_path)
    ok, status, _key, error = github_update.verify_release_manifest(
        manifest_path, asset, expected_version="9.9.9", trust_path=tmp_path / "none.json"
    )
    assert not ok and status == "invalid" and "签名" in error


def test_make_update_manifest_builds_and_verifies(tmp_path, monkeypatch):
    release = _make_release(tmp_path)
    private, public = _rsa_keypair()
    private_path = tmp_path / "private.json"
    private_path.write_text(json.dumps(private), encoding="utf-8")
    trust_path = tmp_path / "trust.json"
    assert upd.trust_key(public, path=trust_path)[0]
    out = release / "update-manifest.json"
    saved = make_update_manifest.build_and_sign(release, "9.9.9", private_path, out, channel="beta")
    assert saved["version"] == "9.9.9" and len(saved["assets"]) == 4
    ok, detail = make_update_manifest.verify_release_manifest(
        release, "9.9.9", out, trust_path=trust_path
    )
    assert ok, detail
    assert (
        make_update_manifest.main(
            [
                "--release-dir",
                str(release),
                "--version",
                "9.9.9",
                "--verify",
                str(out),
                "--trust",
                str(trust_path),
            ]
        )
        == 0
    )
    # private key inside release directory is refused
    inside = release / "private.json"
    inside.write_text(json.dumps(private), encoding="utf-8")
    with pytest.raises(ValueError):
        make_update_manifest.build_and_sign(release, "9.9.9", inside, release / "x.json")


# ---------------------------------------------------------------------------
# AP141 / AP143: distribution and release trust gate
# ---------------------------------------------------------------------------
def test_verify_distribution_accepts_generated_manifests_and_detects_tamper(tmp_path):
    release = _make_release(tmp_path)
    packaging = tmp_path / "packaging"
    make_distribution.generate("9.9.9", release, make_distribution.DEFAULT_REPO, packaging)
    assert verify_distribution.verify("9.9.9", release, packaging) == []
    scoop = packaging / "scoop" / "ramc.json"
    data = json.loads(scoop.read_text(encoding="utf-8"))
    data["architecture"]["64bit"]["hash"] = "0" * 64
    scoop.write_text(json.dumps(data), encoding="utf-8")
    errors = verify_distribution.verify("9.9.9", release, packaging)
    assert any("hash" in item or "哈希" in item for item in errors)


def test_verify_release_trust_gate_unsigned_docs_snapshot_and_manifest(tmp_path, monkeypatch):
    release = _make_release(tmp_path)
    packaging = tmp_path / "packaging"
    make_distribution.generate("9.9.9", release, make_distribution.DEFAULT_REPO, packaging)
    docs = tmp_path / "docs"
    for rel in verify_release_trust.REQUIRED_ENGLISH_DOCS:
        path = docs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".md"):
            path.write_text(
                "# Document\n\nThis file exists to verify the English documentation set for RamC. "
                "It contains enough text to satisfy the minimum size check without sensitive data.\n",
                encoding="utf-8",
            )
    snapshot = tmp_path / "snapshot.png"
    snapshot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 5000)
    monkeypatch.setattr(
        trust_center,
        "detect_authenticode_signature",
        lambda path=None: ("not_signed", "0x800B0100"),
    )
    result = verify_release_trust.verify(
        release,
        "9.9.9",
        snapshot_path=snapshot,
        packaging_dir=packaging,
        docs_root=docs,
    )
    assert result["ok"], result["errors"]
    assert result["signature_status"] == "not_signed"
    assert result["manifest_status"] == "not_provided"

    # A sensitive development path in an English doc fails the gate.
    bad_doc = docs / "README.en.md"
    sample_path = "F:" + "\\" + "临时" + "文件" + "\\" + "RES_" + "cleaner"
    bad_doc.write_text(
        bad_doc.read_text(encoding="utf-8") + "\n" + sample_path + "\n", encoding="utf-8"
    )
    failed = verify_release_trust.verify(release, "9.9.9", packaging_dir=packaging, docs_root=docs)
    assert not failed["ok"]
    assert any("敏感" in item or "开发路径" in item for item in failed["errors"])


def test_repository_english_docs_exist_and_contain_no_development_paths():
    root = Path(__file__).resolve().parents[1]
    for rel in verify_release_trust.REQUIRED_ENGLISH_DOCS:
        path = root / rel
        assert path.is_file(), rel
        text = path.read_text(encoding="utf-8")
        assert len(text.strip()) >= 80
        assert not verify_release_trust._SENSITIVE_DOC_RE.search(text), rel
