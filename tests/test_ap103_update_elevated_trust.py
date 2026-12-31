"""AP103（P0，H-2）：提权更新 / 回滚 / 信任根边界重构回归测试。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import (  # noqa: E402
    cli_update,
    datadir,
    i18n,
    policy,
    update_channel,
)
from app.core import update as upd  # noqa: E402

TRUSTED_PS = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
ADMIN_SID = "S-1-5-32-544"
USERS_SID = "S-1-5-32-545"
SYSTEM_SID = "S-1-5-18"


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


def _fake_security(_path: Path) -> Tuple[str, list[Tuple[int, str, int]]]:
    return (
        ADMIN_SID,
        [
            (0, ADMIN_SID, 0x1F01FF),
            (0, SYSTEM_SID, 0x1F01FF),
            (0, USERS_SID, 0x1200A9),
        ],
    )


def _machine_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    program_data = tmp_path / "ProgramData"
    app_dir = program_data / "RamC"
    app_dir.mkdir(parents=True)
    monkeypatch.setattr(datadir, "machine_program_data_root", lambda: program_data)
    monkeypatch.setattr(policy, "_query_security", _fake_security)
    monkeypatch.setattr(upd, "is_elevated", lambda: True)
    monkeypatch.setattr(upd, "_harden_machine_update_file", lambda *_a, **_k: None)
    monkeypatch.setattr(upd, "trusted_powershell_path", lambda: Path(TRUSTED_PS))

    upgrades_root = app_dir / "updates"
    feed = upgrades_root / "feed"
    feed.mkdir(parents=True)
    artifact = feed / "RamC-9.9.9.exe"
    artifact.write_bytes(b"MZ-AP103-" + b"x" * 64)
    manifest = upd.build_manifest(
        "9.9.9",
        upd.assets_from_paths([artifact], ["exe"]),
        channel="stable",
        notes="AP103 提权更新测试",
    )
    private, public = _rsa_keypair()
    signed = upd.sign_manifest(manifest, private)
    manifest_path = feed / "manifest.json"
    upd.write_manifest(signed, manifest_path)
    key_id, error = upd.trust_key(public, "ap103")
    assert not error and key_id == signed["signature"]["key_id"]

    target_dir = tmp_path / "Program Files" / "RamC"
    target_dir.mkdir(parents=True)
    target = target_dir / "RamC.exe"
    target.write_bytes(b"OLD-EXE")
    return {
        "program_data": program_data,
        "app_dir": app_dir,
        "updates_root": upgrades_root,
        "feed": feed,
        "artifact": artifact,
        "manifest": manifest_path,
        "target": target,
        "key_id": key_id,
        "public": public,
        "private": private,
        "signed": signed,
    }


def _preview(case: Dict[str, Any]) -> upd.UpdatePreview:
    preview = upd.load_manifest(case["manifest"])
    assert preview.ok and preview.can_apply and preview.is_newer
    return preview


def _stage(case: Dict[str, Any]) -> upd.StagedUpdate:
    preview = _preview(case)
    staged, error = upd.stage_update(preview, case["artifact"], case["target"])
    assert staged is not None, error
    return staged


def _write_backup_with_meta(case: Dict[str, Any], content: bytes) -> Tuple[Path, Path]:
    backups = case["updates_root"] / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / "RamC.exe.20261221-000000.bak"
    backup.write_bytes(content)
    meta = {
        "schema": upd.BACKUP_META_SCHEMA,
        "schema_version": 1,
        "version": "0.69.0",
        "channel": "stable",
        "signer_key_id": case["key_id"],
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": len(content),
        "target": str(case["target"]),
        "created_at": "2026-12-21T00:00:00+00:00",
    }
    meta_path = upd._backup_meta_path(backup)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup, meta_path


def test_elevated_trust_root_and_machine_stage_apply_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    assert upd.trusted_keys_path() == case["app_dir"] / "update_trust.json"
    result = update_channel.check_feed(str(case["feed"]), "stable")
    assert result.ok and result.can_install and result.preview is not None
    assert result.preview.signature_status == "valid_trusted"

    staged, error = update_channel.stage_from_result(result, case["target"])
    assert staged is not None, error
    assert Path(staged.stage_dir).parent == case["updates_root"]
    assert Path(staged.new_file).read_bytes() == case["artifact"].read_bytes()
    meta = json.loads(Path(staged.meta_path).read_text(encoding="utf-8"))
    assert meta["manifest_asset_name"] == case["artifact"].name
    assert meta["asset_name"] == case["target"].name

    loaded = upd.load_staged_update(case["target"])
    assert loaded is not None
    assert loaded.version == "9.9.9"
    assert loaded.channel == "stable"
    assert loaded.signer_key_id == case["key_id"]
    assert loaded.sha256 == upd.sha256_file(case["artifact"])
    assert loaded.stage_dir == staged.stage_dir

    captured: Dict[str, Any] = {}

    def _fake_popen(args, **kwargs):
        captured["args"] = list(args)
        captured["kwargs"] = kwargs
        return SimpleNamespace(pid=2468)

    monkeypatch.setattr(upd.subprocess, "Popen", _fake_popen)
    pid, error = upd.launch_apply(loaded, wait_pid=123, restart_args="--recover")
    assert pid == 2468 and not error
    args = captured["args"]
    assert args[0] == TRUSTED_PS
    script_arg = args[args.index("-File") + 1]
    assert script_arg != staged.script_path
    assert Path(script_arg).read_bytes() == upd._apply_script_bytes()
    assert "-Version" in args and "-SignerKeyId" in args and "-ExpectedNewSha256" in args
    assert args[args.index("-ExpectedNewSha256") + 1] == loaded.sha256


def test_elevated_stage_rejects_tampered_stage_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    staged = _stage(case)
    Path(staged.script_path).write_text("Write-Host 'pwned'", encoding="utf-8")
    assert upd.load_staged_update(case["target"]) is None

    called = {"popen": 0}

    def _fake_popen(*_a, **_k):
        called["popen"] += 1
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(upd.subprocess, "Popen", _fake_popen)
    pid, error = upd.launch_apply(staged, wait_pid=1)
    assert pid is None and "重新验签" in error
    assert called["popen"] == 0
    assert case["target"].read_bytes() == b"OLD-EXE"


def test_elevated_stage_rejects_tampered_staged_exe_same_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    staged = _stage(case)
    new_file = Path(staged.new_file)
    data = bytearray(new_file.read_bytes())
    data[-1] ^= 0xFF
    new_file.write_bytes(bytes(data))
    assert upd.load_staged_update(case["target"]) is None

    called = {"popen": 0}

    def _fake_popen(*_a, **_k):
        called["popen"] += 1
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(upd.subprocess, "Popen", _fake_popen)
    pid, error = upd.launch_apply(staged, wait_pid=1)
    assert pid is None and error
    assert called["popen"] == 0


def test_elevated_stage_rejects_tampered_stage_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    staged = _stage(case)
    meta_path = Path(staged.meta_path)
    original = json.loads(meta_path.read_text(encoding="utf-8"))
    for mutate in (
        {"version": "9.9.10"},
        {"channel": "beta"},
        {"signer_key_id": "f" * 64},
        {"sha256": "0" * 64},
    ):
        doc = dict(original)
        doc.update(mutate)
        meta_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        assert upd.load_staged_update(case["target"]) is None

    # 仅改展示字段 staged_at 不影响安全校验结果，确认框展示的版本/指纹/哈希来自重算
    display_only = dict(original)
    display_only["staged_at"] = "1999-01-01T00:00:00+00:00"
    meta_path.write_text(json.dumps(display_only, ensure_ascii=False), encoding="utf-8")
    loaded = upd.load_staged_update(case["target"])
    assert loaded is not None
    assert loaded.version == "9.9.9"
    assert loaded.signer_key_id == case["key_id"]
    assert loaded.sha256 == upd.sha256_file(case["artifact"])


def test_elevated_rejects_user_writable_trust_feed_stage_and_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    user_dir = tmp_path / "user-writable"
    user_dir.mkdir()
    user_trust = user_dir / "update_trust.json"
    user_feed = user_dir / "feed"
    user_feed.mkdir()
    upd.write_manifest(
        json.loads(case["manifest"].read_text(encoding="utf-8")), user_feed / "manifest.json"
    )
    (user_feed / case["artifact"].name).write_bytes(case["artifact"].read_bytes())

    key_id, error = upd.trust_key(case["public"], "user", path=user_trust)
    assert not key_id and "提权实例拒绝使用用户可写" in error
    assert not user_trust.exists()

    bad_preview = upd.load_manifest(case["manifest"], trust_path=user_trust)
    assert not bad_preview.ok and "提权实例拒绝使用用户可写" in bad_preview.error

    bad_manifest = upd.load_manifest(user_feed / "manifest.json")
    assert not bad_manifest.ok and "提权实例拒绝使用用户可写" in bad_manifest.error

    feed_result = update_channel.check_feed(str(user_feed), "stable")
    assert feed_result.status == "invalid_feed" and not feed_result.can_install
    assert "提权实例拒绝使用用户可写" in feed_result.error

    preview = _preview(case)
    user_updates = user_dir / "updates"
    staged, stage_error = upd.stage_update(
        preview, case["artifact"], case["target"], updates_dir=user_updates
    )
    assert staged is None and "提权实例拒绝使用用户可写" in stage_error
    assert not user_updates.exists()

    assert upd.load_staged_update(case["target"], user_updates) is None

    user_backup = user_dir / "RamC.exe.20261221-000000.bak"
    user_backup.write_bytes(b"EVIL")
    used, rollback_error = upd.rollback_update(case["target"], backup_file=user_backup)
    assert used is None and "提权实例拒绝使用用户可写" in rollback_error
    used2, rollback_error2 = upd.rollback_update(case["target"], backup_dir=user_dir)
    assert used2 is None and "提权实例拒绝使用用户可写" in rollback_error2
    assert case["target"].read_bytes() == b"OLD-EXE"


def test_elevated_rollback_validates_backup_metadata_and_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    backup, _meta = _write_backup_with_meta(case, b"PREVIOUS-EXE")
    case["target"].write_bytes(b"CURRENT-EXE")
    backups = case["updates_root"] / "backups"
    assert upd.latest_backup(backups, case["target"].name) == backup

    used, error = upd.rollback_update(case["target"], backup_dir=backups)
    assert used == backup and not error
    assert case["target"].read_bytes() == b"PREVIOUS-EXE"

    # 备份内容被同长度篡改：完整哈希校验失败，目标保持不变
    case["target"].write_bytes(b"CURRENT-EXE")
    backup.write_bytes(b"TAMPERED-EXE")
    used2, error2 = upd.rollback_update(case["target"], backup_file=backup)
    assert used2 is None and "SHA-256" in error2
    assert case["target"].read_bytes() == b"CURRENT-EXE"

    # 元数据来源目标不匹配也拒绝
    backup.write_bytes(b"PREVIOUS-EXE")
    meta_path = upd._backup_meta_path(backup)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["target"] = str(tmp_path / "Other.exe")
    meta["sha256"] = hashlib.sha256(b"PREVIOUS-EXE").hexdigest()
    meta["size"] = len(b"PREVIOUS-EXE")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    used3, error3 = upd.rollback_update(case["target"], backup_file=backup)
    assert used3 is None and "来源目标" in error3
    assert case["target"].read_bytes() == b"CURRENT-EXE"


def test_elevated_rejects_legacy_backup_without_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    backups = case["updates_root"] / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    legacy = backups / "RamC.exe.20261220-000000.bak"
    legacy.write_bytes(b"OLD-NO-META")
    case["target"].write_bytes(b"CURRENT-EXE")
    assert upd.latest_backup(backups, case["target"].name) is None
    used, error = upd.rollback_update(case["target"], backup_dir=backups)
    assert used is None
    used2, error2 = upd.rollback_update(case["target"], backup_file=legacy)
    assert used2 is None and "备份缺少元数据" in error2
    assert case["target"].read_bytes() == b"CURRENT-EXE"


def test_cli_rejects_unc_relative_non_exe_and_ads_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    bad_targets = [
        r"\\server\share\RamC.exe",
        r"relative\RamC.exe",
        r"C:\tmp\RamC.exe:ads",
        str(tmp_path / "note.txt"),
    ]
    for bad in bad_targets:
        code = cli_update.run_stage_update(
            str(case["manifest"]), str(case["artifact"]), bad, json_out=True
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 2 and not payload["ok"]
        assert "本地绝对路径" in payload["error"]

    for bad_manifest in ("relative.json", r"\\server\share\m.json", r"C:\m.json:ads"):
        code = cli_update.run_verify_update(bad_manifest, "", json_out=True)
        payload = json.loads(capsys.readouterr().out)
        assert code == 2 and not payload["ok"]
        assert "本地绝对路径" in payload["error"]

    code = cli_update.run_rollback_update("relative.bak", str(case["target"]), json_out=True)
    payload = json.loads(capsys.readouterr().out)
    assert code == 2 and "本地绝对路径" in payload["error"]
    assert not (case["updates_root"] / "pending-9.9.9").exists()


def test_elevated_settings_disables_user_update_actions(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _machine_env(tmp_path, monkeypatch)
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    assert config.set("update.feed_dir", str(case["feed"]))
    monkeypatch.setattr(upd, "default_target_exe", lambda: case["target"])
    page = SettingsPage(config)
    qtbot.addWidget(page)
    try:
        assert page._update_updates_root() == case["updates_root"]
        assert page.btn_update_stage.isEnabled() is False
        assert page.btn_update_apply.isEnabled() is False
        assert page.btn_update_rollback.isEnabled() is False
        assert "提权实例" in page.lbl_update_action.text()
        info: list[tuple[str, str]] = []
        monkeypatch.setattr(page, "_show_update_info", lambda t, b: info.append((t, b)))
        monkeypatch.setattr(
            page, "_confirm_update_action", lambda *_a, **_k: pytest.fail("提权实例不应弹确认框")
        )
        page._on_update_stage_clicked()
        page._on_update_apply_clicked()
        page._on_update_rollback_clicked()
        assert len(info) == 3 and all("提权实例" in body for _t, body in info)
    finally:
        i18n.set_language("zh-CN")


def test_non_elevated_settings_does_not_confirm_tampered_stage(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    monkeypatch.setattr(upd, "is_elevated", lambda: False)
    feed = tmp_path / "feed"
    feed.mkdir()
    artifact = feed / "RamC-9.9.9.exe"
    artifact.write_bytes(b"MZ-AP103-USER-" + b"x" * 48)
    manifest = upd.build_manifest(
        "9.9.9", upd.assets_from_paths([artifact], ["exe"]), channel="stable"
    )
    private, public = _rsa_keypair()
    signed = upd.sign_manifest(manifest, private)
    manifest_path = feed / "manifest.json"
    upd.write_manifest(signed, manifest_path)
    trust = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, "ap103", path=trust)
    assert not error and key_id == signed["signature"]["key_id"]
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD-EXE")
    preview = upd.load_manifest(manifest_path, trust_path=trust)
    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(preview, artifact, target, updates_dir=updates_dir)
    assert staged is not None, error
    # 暂存 exe 被替换后，UI 不应再将伪造元数据展示到确认框或启动更新
    Path(staged.new_file).write_bytes(b"MZ-AP103-USER-" + b"y" * 48)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: trust)
    monkeypatch.setattr(upd, "default_target_exe", lambda: target)
    assert config.set("update.feed_dir", str(feed))
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page._update_updates_dir_override = updates_dir
    info: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(page, "_show_update_info", lambda t, b: info.append((t, b)))
    monkeypatch.setattr(page, "_show_update_warning", lambda t, b: warnings.append((t, b)))
    monkeypatch.setattr(
        page, "_confirm_update_action", lambda *_a, **_k: pytest.fail("不应确认篡改暂存")
    )
    page._refresh_update_actions()
    assert page.btn_update_apply.isEnabled() is False
    page._on_update_apply_clicked()
    assert info and "没有找到可用" in info[-1][1]
    assert "9.9.9" not in info[-1][1]
