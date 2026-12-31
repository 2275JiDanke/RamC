"""AP95（v0.68.0）可访问发布：更新通道 / 自动检查 / 发布材料测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import cli, update_channel  # noqa: E402
from app.core import update as upd  # noqa: E402
from tools import release_sbom  # noqa: E402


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


def _make_feed(
    tmp_path: Path,
    *,
    version: str = "9.9.9",
    channel: str = "stable",
    signed: bool = True,
    trusted: bool = True,
    tamper_notes: bool = False,
    corrupt_asset: bool = False,
) -> dict:
    feed = tmp_path / "feed"
    feed.mkdir(parents=True)
    artifact = feed / f"RamC-{version}.exe"
    artifact.write_bytes(b"MZ-AP95-TEST-" + version.encode("ascii"))
    manifest = upd.build_manifest(
        version,
        upd.assets_from_paths([artifact], ["exe"]),
        channel=channel,
        notes="AP95 测试更新",
    )
    if signed:
        private, public = _rsa_keypair()
        document = upd.sign_manifest(manifest, private)
        (feed / "manifest.json").write_text(json.dumps(document), encoding="utf-8")
        trust_path = tmp_path / "trust.json"
        if trusted:
            key_id, error = upd.trust_key(public, "test", path=trust_path)
            assert not error and key_id == document["signature"]["key_id"]
        else:
            trust_path.write_text('{"keys": []}', encoding="utf-8")
    else:
        (feed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        trust_path = tmp_path / "trust.json"
        trust_path.write_text('{"keys": []}', encoding="utf-8")
    if tamper_notes:
        doc = json.loads((feed / "manifest.json").read_text(encoding="utf-8"))
        doc["notes"] = "被篡改"
        (feed / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    if corrupt_asset:
        data = bytearray(artifact.read_bytes())
        data[-1] ^= 0xFF
        artifact.write_bytes(bytes(data))
    return {
        "feed": feed,
        "artifact": artifact,
        "trust": trust_path,
        "manifest_path": feed / "manifest.json",
    }


def _stage_dir(tmp_path: Path) -> Path:
    target = tmp_path / "installed" / "RamC.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"OLD-EXE")
    return target


def test_unsigned_manifest_never_installable(tmp_path: Path) -> None:
    case = _make_feed(tmp_path, signed=False)
    result = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert result.status == "invalid_signature"
    assert not result.can_install
    assert any(item["status"] == "unsigned" for item in result.rejections)
    target = _stage_dir(tmp_path)
    staged, error = update_channel.stage_from_result(
        result, target, updates_dir=tmp_path / "updates"
    )
    assert staged is None and error
    assert target.read_bytes() == b"OLD-EXE"
    assert not (tmp_path / "updates").exists()


def test_tampered_manifest_rejected(tmp_path: Path) -> None:
    case = _make_feed(tmp_path, tamper_notes=True)
    result = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert result.status == "invalid_signature"
    assert not result.can_install
    assert update_channel.stage_from_result(result, _stage_dir(tmp_path))[0] is None


def test_untrusted_signer_rejected(tmp_path: Path) -> None:
    case = _make_feed(tmp_path, trusted=False)
    result = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert result.status == "untrusted_signer"
    assert not result.can_install
    assert any(item["status"] == "untrusted_signer" for item in result.rejections)
    assert result.preview is None
    assert update_channel.stage_from_result(result, _stage_dir(tmp_path))[0] is None


def test_asset_hash_mismatch_rejected(tmp_path: Path) -> None:
    case = _make_feed(tmp_path, corrupt_asset=True)
    result = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert result.status == "asset_invalid"
    assert not result.can_install
    assert result.asset_check is None or not result.asset_check.ok
    staged, _error = update_channel.stage_from_result(result, _stage_dir(tmp_path))
    assert staged is None


def test_valid_signed_feed_discovered_and_explicit_stage(tmp_path: Path) -> None:
    case = _make_feed(tmp_path)
    result = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert result.ok and result.status == "update_available"
    assert result.can_install
    assert result.preview is not None and result.preview.version == "9.9.9"
    assert result.preview.signature_status == "valid_trusted"
    assert result.asset_path == str(case["artifact"])

    target = _stage_dir(tmp_path)
    updates_dir = tmp_path / "updates"
    staged, error = update_channel.stage_from_result(result, target, updates_dir=updates_dir)
    assert staged is not None, error
    # 暂存仍不替换目标 exe，必须再由用户显式 apply
    assert target.read_bytes() == b"OLD-EXE"
    assert Path(staged.new_file).read_bytes() == case["artifact"].read_bytes()
    assert Path(staged.script_path).is_file()


def test_channel_matrix(tmp_path: Path) -> None:
    stable = _make_feed(tmp_path / "stable", channel="stable")
    beta = _make_feed(tmp_path / "beta", channel="beta")

    stable_result = update_channel.check_feed(stable["feed"], "stable", trust_path=stable["trust"])
    assert stable_result.can_install

    stable_in_beta = update_channel.check_feed(stable["feed"], "beta", trust_path=stable["trust"])
    assert stable_in_beta.can_install

    beta_in_stable = update_channel.check_feed(beta["feed"], "stable", trust_path=beta["trust"])
    assert beta_in_stable.status == "channel_mismatch"
    assert not beta_in_stable.can_install

    beta_result = update_channel.check_feed(beta["feed"], "beta", trust_path=beta["trust"])
    assert beta_result.can_install


def test_feed_errors_and_not_newer(tmp_path: Path) -> None:
    case = _make_feed(tmp_path, version="0.0.1")
    not_newer = update_channel.check_feed(case["feed"], "stable", trust_path=case["trust"])
    assert not_newer.status == "up_to_date"
    assert not_newer.ok and not not_newer.can_install

    missing = update_channel.check_feed(tmp_path / "missing-dir", "stable")
    assert missing.status == "no_feed" and not missing.ok

    empty = tmp_path / "empty-feed"
    empty.mkdir()
    no_manifest = update_channel.check_feed(empty, "stable")
    assert no_manifest.status == "no_feed" and not no_manifest.ok

    bad_channel = update_channel.check_feed(case["feed"], "nightly", trust_path=case["trust"])
    assert bad_channel.status == "invalid_channel" and not bad_channel.ok


def test_rollback_from_backup(tmp_path: Path) -> None:
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"NEW-EXE")
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "RamC.exe.20261220.bak"
    backup.write_bytes(b"OLD-EXE")
    used, error = update_channel.rollback_from_backup(target, backup_dir)
    assert not error and used == backup
    assert target.read_bytes() == b"OLD-EXE"


def test_update_settings_defaults_and_auto_flag(config) -> None:
    assert config.get("update.channel") == "stable"
    assert config.get("update.auto_update") is False
    assert config.get("update.feed_dir") == ""
    assert update_channel.auto_check_enabled(config) is False

    assert config.set("update.channel", "beta")
    assert config.get("update.channel") == "beta"
    assert config.set("update.feed_dir", r"D:\updates")
    assert config.set("update.auto_update", True)
    assert update_channel.auto_check_enabled(config) is True


def test_cli_check_update_json_readonly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    case = _make_feed(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    code = cli.handle(
        [
            "RamC",
            "--data-dir",
            str(data_dir),
            "--check-update",
            str(case["feed"]),
            "--update-channel",
            "stable",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "update_available"
    assert payload["can_install"] is True
    assert payload["manifest_version"] == "9.9.9"
    assert payload["signature_status"] == "valid_trusted"
    assert payload["checked"] == 1
    assert payload["rejections"] == []
    # 只读检查不产生暂存目录、不写入任何安装文件
    assert not (data_dir / "updates").exists()


def test_cli_check_update_unsigned_returns_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    case = _make_feed(tmp_path, signed=False)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    code = cli.handle(["RamC", "--check-update", str(case["feed"]), "--json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "invalid_signature"
    assert payload["can_install"] is False
    assert payload["rejections"][0]["status"] == "unsigned"


def test_settings_update_card_manual_check(config, qtbot, tmp_path: Path, monkeypatch) -> None:
    from app.ui.settings import SettingsPage

    case = _make_feed(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert page.sw_update_auto.isChecked() is False
    assert page.seg_update_channel.count() == 2

    result = page.check_update_now()
    assert result.can_install
    assert "9.9.9" in page.lbl_update_state.text()
    assert "不会自动安装" in page.lbl_update_state.text()
    assert not (tmp_path / "updates").exists()

    # 切到测试通道也能识别 stable，且状态刷新为未检查
    page.seg_update_channel.setCurrentIndex(1, animate=False)
    page.seg_update_channel.changed.emit(1)
    assert config.get("update.channel") == "beta"
    assert page._last_update_result is None


def test_auto_check_only_notifies_and_never_installs(config, tmp_path: Path, monkeypatch) -> None:
    from app.ui.main_window import MainWindow

    case = _make_feed(tmp_path / "ap95")
    assert config.set("update.feed_dir", str(case["feed"]))
    assert config.set("update.auto_update", True)
    assert config.set("update.channel", "stable")
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])

    messages = []
    notifications = []
    fake = SimpleNamespace(
        _quitting=False,
        config=config,
        _update_checked=False,
        _last_update_result=None,
        _last_update_notified="",
        status_strip=SimpleNamespace(show_message=lambda text, ms=0: messages.append((text, ms))),
        _notify=lambda *args, **kwargs: notifications.append(args),
    )

    def _forbid(*_args, **_kwargs):
        raise AssertionError("自动检查绝不应暂存或安装更新")

    monkeypatch.setattr(update_channel, "stage_from_result", _forbid)
    monkeypatch.setattr(upd, "stage_update", _forbid)
    monkeypatch.setattr(upd, "launch_apply", _forbid)

    MainWindow._auto_check_update(fake)  # type: ignore[arg-type]
    assert fake._update_checked is True
    assert fake._last_update_result is not None and fake._last_update_result.can_install
    assert messages and "9.9.9" in messages[0][0] and "不会自动安装" in messages[0][0]
    assert notifications and "发现可用更新" in notifications[0][1]
    # 同一候选不重复提示
    MainWindow._auto_check_update(fake)  # type: ignore[arg-type]
    assert len(messages) == 1 and len(notifications) == 1


def test_release_docs_privacy_and_sbom() -> None:
    privacy = (ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    notes = (ROOT / "docs" / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    for expected in (
        "不会在后台静默下载更新",
        "不上传遥测",
        "config.json",
        "history.jsonl",
        "SBOM.md",
        "本地签名更新源",
    ):
        assert expected in privacy
    for expected in (
        "beta0.1.0",
        "NotSigned",
        "--check-update",
        "SBOM",
        "PRIVACY.md",
        "CHANGELOG.md",
    ):
        assert expected in notes

    assert release_sbom.main(["--check"]) == 0
    sbom = json.loads((ROOT / "docs" / "SBOM.json").read_text(encoding="utf-8"))
    assert sbom["bomFormat"] == "CycloneDX" and sbom["specVersion"] == "1.5"
    names = {item["name"].lower(): item for item in sbom["components"]}
    assert {"psutil", "pyside6_essentials", "pyinstaller"} <= set(names)
    for item in sbom["components"]:
        purl = item["purl"]
        if purl.startswith("pkg:generic/ramc-binary/"):
            assert item["type"] in {"application", "library"}
        else:
            assert purl.startswith("pkg:pypi/")
        digest = item["hashes"][0]["content"]
        assert len(digest) == 64 and digest == digest.lower()
        int(digest, 16)
    # SBOM 版本与锁定文件一致
    assert names["psutil"]["version"] == "7.2.2"
    assert names["pyside6_essentials"]["version"] == "6.12.1"
