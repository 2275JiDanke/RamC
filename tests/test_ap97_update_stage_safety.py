"""AP97（P0）：更新安装闭环与暂存 / 回滚加固回归测试。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import i18n  # noqa: E402
from app.core import update as upd  # noqa: E402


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


def _make_case(tmp_path: Path, *, version: str = "9.9.9", channel: str = "stable") -> dict:
    feed = tmp_path / "feed"
    feed.mkdir()
    artifact = feed / f"RamC-{version}.exe"
    artifact.write_bytes(b"MZ-AP97-" + version.encode("ascii") + b"-" + b"x" * 48)
    manifest = upd.build_manifest(
        version,
        upd.assets_from_paths([artifact], ["exe"]),
        channel=channel,
        notes="AP97 测试更新",
    )
    private, public = _rsa_keypair()
    signed = upd.sign_manifest(manifest, private)
    manifest_path = feed / "manifest.json"
    manifest_path.write_text(json.dumps(signed), encoding="utf-8")
    trust = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, "ap97", path=trust)
    assert not error and key_id == signed["signature"]["key_id"]

    installed = tmp_path / "installed"
    installed.mkdir()
    target = installed / "RamC.exe"
    target.write_bytes(b"OLD-EXE")
    return {
        "feed": feed,
        "artifact": artifact,
        "manifest": manifest_path,
        "trust": trust,
        "target": target,
        "key_id": key_id,
        "sha256": upd.sha256_file(artifact),
    }


def _preview(case: dict) -> upd.UpdatePreview:
    preview = upd.load_manifest(case["manifest"], trust_path=case["trust"])
    assert preview.ok and preview.can_apply and preview.is_newer
    return preview


def test_stage_writes_meta_and_loader_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _make_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is not None, error
    assert case["target"].read_bytes() == b"OLD-EXE"
    meta_path = Path(staged.meta_path)
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["schema"] == "ramc/update-stage"
    assert meta["version"] == "9.9.9" and meta["channel"] == "stable"
    assert meta["signer_key_id"] == case["key_id"]
    assert meta["sha256"] == case["sha256"]
    assert meta["staged_at"]

    loaded = upd.load_staged_update(case["target"], updates_dir)
    assert loaded is not None
    assert loaded.version == "9.9.9"
    assert loaded.channel == "stable"
    assert loaded.signer_key_id == case["key_id"]
    assert loaded.sha256 == case["sha256"]
    assert Path(loaded.new_file).read_bytes() == case["artifact"].read_bytes()
    assert Path(loaded.script_path).is_file()
    # 目标路径不匹配时不能误把别的程序的暂存更新暴露给当前程序
    other = tmp_path / "installed" / "Other.exe"
    other.write_bytes(b"OTHER")
    assert upd.load_staged_update(other, updates_dir) is None


def test_stage_rejects_updates_root_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _make_case(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("KEEP", encoding="utf-8")
    updates_dir = tmp_path / "updates"
    real = upd._is_link_or_reparse

    def fake_intercept(path: Path) -> bool:
        if Path(path) == updates_dir:
            return True
        return real(path)

    monkeypatch.setattr(upd, "_is_link_or_reparse", fake_intercept)
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "链接或重解析点" in error
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "KEEP"
    assert not updates_dir.exists()


def test_stage_rejects_stage_path_file_and_keeps_content(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    stage_path = updates_dir / "pending-9.9.9"
    stage_path.write_bytes(b"DO-NOT-DELETE")
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "不是普通目录" in error
    assert stage_path.read_bytes() == b"DO-NOT-DELETE"


def test_stage_rejects_real_symlink_stage_dir_when_supported(tmp_path: Path) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("KEEP", encoding="utf-8")
    stage_dir = updates_dir / "pending-9.9.9"
    try:
        os.symlink(outside, stage_dir, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"当前环境无法创建目录符号链接：{exc}")
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "链接或重解析点" in error
    assert sentinel.read_text(encoding="utf-8") == "KEEP"


def test_stage_rejects_stage_dir_reparse_without_deleting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    stage_dir = updates_dir / "pending-9.9.9"
    stage_dir.mkdir(parents=True)
    sentinel = stage_dir / "keep.txt"
    sentinel.write_text("KEEP", encoding="utf-8")
    real = upd._is_link_or_reparse

    def fake_intercept(path: Path) -> bool:
        if Path(path) == stage_dir:
            return True
        return real(path)

    monkeypatch.setattr(upd, "_is_link_or_reparse", fake_intercept)
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "暂存目录是链接或重解析点" in error
    assert sentinel.read_text(encoding="utf-8") == "KEEP"


def test_stage_rejects_nested_link_in_existing_stage_and_keeps_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    stage_dir = updates_dir / "pending-9.9.9"
    stage_dir.mkdir(parents=True)
    keep_root = stage_dir / "keep.txt"
    keep_root.write_text("ROOT", encoding="utf-8")
    nested = stage_dir / "nested"
    nested.mkdir()
    keep_nested = nested / "inside.txt"
    keep_nested.write_text("NESTED", encoding="utf-8")
    real = upd._is_link_or_reparse

    def fake_intercept(path: Path) -> bool:
        if Path(path) == nested:
            return True
        return real(path)

    monkeypatch.setattr(upd, "_is_link_or_reparse", fake_intercept)
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "包含链接或重解析点" in error
    assert keep_root.read_text(encoding="utf-8") == "ROOT"
    assert keep_nested.read_text(encoding="utf-8") == "NESTED"


def test_stage_cleanup_failure_is_explicit_and_keeps_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    stage_dir = updates_dir / "pending-9.9.9"
    stage_dir.mkdir(parents=True)
    sentinel = stage_dir / "keep.txt"
    sentinel.write_text("KEEP", encoding="utf-8")
    monkeypatch.setattr(
        upd, "_remove_stage_tree", lambda *_a, **_k: "删除已有暂存目录失败：模拟拒绝"
    )
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "删除已有暂存目录失败" in error
    assert sentinel.read_text(encoding="utf-8") == "KEEP"


def test_stage_rejects_backup_dir_reparse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _make_case(tmp_path)
    updates_dir = tmp_path / "updates"
    backups = updates_dir / "backups"
    real = upd._is_link_or_reparse

    def fake_intercept(path: Path) -> bool:
        if Path(path) == backups:
            return True
        return real(path)

    monkeypatch.setattr(upd, "_is_link_or_reparse", fake_intercept)
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is None and "备份目录是链接或重解析点" in error
    assert not (updates_dir / "pending-9.9.9").exists()


def test_replace_file_atomic_rejects_linked_source_and_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.bak"
    source.write_bytes(b"NEW")
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    real = upd._is_link_or_reparse
    monkeypatch.setattr(
        upd,
        "_is_link_or_reparse",
        lambda path: Path(path) == source or real(path),
    )
    with pytest.raises(OSError, match="源文件是链接或重解析点"):
        upd._replace_file_atomic(source, target)
    assert target.read_bytes() == b"OLD"

    monkeypatch.setattr(
        upd,
        "_is_link_or_reparse",
        lambda path: Path(path) == target or real(path),
    )
    with pytest.raises(OSError, match="目标文件是链接或重解析点"):
        upd._replace_file_atomic(source, target)
    assert target.read_bytes() == b"OLD"


def test_rollback_rejects_linked_backup_and_latest_backup_skips_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"NEW")
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    old_backup = backup_dir / "RamC.exe.20261220-000000.bak"
    old_backup.write_bytes(b"OLDER")
    new_backup = backup_dir / "RamC.exe.20261221-000000.bak"
    new_backup.write_bytes(b"NEWER")
    os.utime(old_backup, (1000, 1000))
    os.utime(new_backup, (2000, 2000))
    real = upd._is_link_or_reparse
    monkeypatch.setattr(
        upd,
        "_is_link_or_reparse",
        lambda path: Path(path) == new_backup or real(path),
    )
    assert upd.latest_backup(backup_dir, target.name) == old_backup

    used, error = upd.rollback_update(target, backup_file=new_backup, backup_dir=backup_dir)
    assert used is None and "备份文件是链接或重解析点" in error
    assert target.read_bytes() == b"NEW"

    used2, error2 = upd.rollback_update(target, backup_dir=backup_dir)
    assert used2 == old_backup and not error2
    assert target.read_bytes() == b"OLDER"


def test_load_staged_update_fails_closed_on_corrupt_or_missing_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _make_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(
        _preview(case), case["artifact"], case["target"], updates_dir=updates_dir
    )
    assert staged is not None, error
    assert upd.load_staged_update(case["target"], updates_dir) is not None
    Path(staged.meta_path).write_text("{broken", encoding="utf-8")
    assert upd.load_staged_update(case["target"], updates_dir) is None
    Path(staged.meta_path).unlink()
    assert upd.load_staged_update(case["target"], updates_dir) is None


def _prepare_page(config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    case = _make_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    monkeypatch.setattr(upd, "default_target_exe", lambda: case["target"])
    assert config.set("update.feed_dir", str(case["feed"]))
    assert config.set("update.channel", "stable")
    page = SettingsPage(config)
    page._update_updates_dir_override = tmp_path / "updates"
    return case, page


def test_settings_stage_cancel_no_write_then_confirm(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case, page = _prepare_page(config, tmp_path, monkeypatch)
    qtbot.addWidget(page)
    info: List[Tuple[str, str]] = []
    warnings: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_show_update_info", lambda t, b: info.append((t, b)))
    monkeypatch.setattr(page, "_show_update_warning", lambda t, b: warnings.append((t, b)))

    result = page.check_update_now()
    assert result.can_install
    assert page.btn_update_stage.isEnabled() is True
    assert page.btn_update_apply.isEnabled() is False
    assert page.btn_update_rollback.isEnabled() is False

    calls: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: calls.append((t, b)) or False)
    page.btn_update_stage.click()
    assert calls and "确认暂存更新" in calls[0][0]
    body = calls[0][1]
    assert "9.9.9" in body and case["key_id"] in body and case["sha256"] in body
    assert "不会自动安装" in body and str(case["target"]) in body
    assert not (tmp_path / "updates").exists()
    assert case["target"].read_bytes() == b"OLD-EXE"
    assert warnings == [] and info == []

    monkeypatch.setattr(
        page, "_confirm_update_action", lambda t, b: calls.append((t, b)) or True
    )
    page.btn_update_stage.click()
    assert (tmp_path / "updates" / "pending-9.9.9" / "stage_meta.json").is_file()
    assert case["target"].read_bytes() == b"OLD-EXE"
    assert page.btn_update_apply.isEnabled() is True
    assert "已暂存更新" in page.lbl_update_action.text()
    assert "9.9.9" in page.lbl_update_action.text()
    assert upd.load_staged_update(case["target"], tmp_path / "updates") is not None


def test_settings_apply_confirm_cancel_and_guard(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case, page = _prepare_page(config, tmp_path, monkeypatch)
    qtbot.addWidget(page)
    warnings: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_show_update_warning", lambda t, b: warnings.append((t, b)))
    monkeypatch.setattr(page, "_show_update_info", lambda t, b: None)
    assert page.check_update_now().can_install
    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: True)
    page.btn_update_stage.click()
    assert page.btn_update_apply.isEnabled() is True

    launched: List[Any] = []

    def fake_launch(staged, *, wait_pid, restart_args=""):
        launched.append((staged, wait_pid, restart_args))
        return 4321, ""

    monkeypatch.setattr(upd, "launch_apply", fake_launch)
    calls: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: calls.append((t, b)) or False)
    page.btn_update_apply.click()
    assert calls and "确认应用暂存更新" in calls[0][0]
    body = calls[0][1]
    assert "9.9.9" in body and case["sha256"] in body and str(case["target"]) in body
    assert "60 秒" in body and "不会静默重启" in body
    assert launched == []

    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: True)
    page.btn_update_apply.click()
    assert len(launched) == 1
    staged, wait_pid, restart_args = launched[0]
    assert Path(staged.target) == case["target"]
    assert wait_pid == os.getpid() and restart_args == ""
    assert "4321" in page.lbl_update_action.text()

    # 目标路径不一致时即使 loader 被伪造也必须拒绝启动脚本
    other = tmp_path / "installed" / "Other.exe"
    other.write_bytes(b"OTHER")
    fake_staged = SimpleNamespace(
        target=str(other),
        version="9.9.9",
        channel="stable",
        signer_key_id=case["key_id"],
        sha256=case["sha256"],
    )
    monkeypatch.setattr(upd, "load_staged_update", lambda *_a, **_k: fake_staged)
    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: True)
    page._on_update_apply_clicked()
    assert len(launched) == 1
    assert warnings and "路径不一致" in warnings[-1][1]
    assert "路径不一致" in page.lbl_update_action.text()


def test_settings_rollback_cancel_then_confirm(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case, page = _prepare_page(config, tmp_path, monkeypatch)
    qtbot.addWidget(page)
    monkeypatch.setattr(page, "_show_update_warning", lambda t, b: None)
    monkeypatch.setattr(page, "_show_update_info", lambda t, b: None)
    backup_dir = tmp_path / "updates" / "backups"
    backup_dir.mkdir(parents=True)
    backup = backup_dir / "RamC.exe.20261220-120000.bak"
    backup.write_bytes(b"PREVIOUS-EXE")
    case["target"].write_bytes(b"CURRENT-EXE")
    page._refresh_update_actions()
    assert page.btn_update_rollback.isEnabled() is True

    calls: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: calls.append((t, b)) or False)
    page.btn_update_rollback.click()
    assert calls and "确认回滚上次备份" in calls[0][0]
    assert str(backup) in calls[0][1] and str(case["target"]) in calls[0][1]
    assert case["target"].read_bytes() == b"CURRENT-EXE"

    monkeypatch.setattr(page, "_confirm_update_action", lambda t, b: True)
    page.btn_update_rollback.click()
    assert case["target"].read_bytes() == b"PREVIOUS-EXE"
    assert backup.read_bytes() == b"PREVIOUS-EXE"
    assert "已回滚" in page.lbl_update_action.text()


def test_settings_source_mode_offers_guidance_without_writing(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case, page = _prepare_page(config, tmp_path, monkeypatch)
    qtbot.addWidget(page)
    monkeypatch.setattr(upd, "default_target_exe", lambda: None)
    info: List[Tuple[str, str]] = []
    monkeypatch.setattr(page, "_show_update_info", lambda t, b: info.append((t, b)))
    assert page.check_update_now().can_install
    assert page.btn_update_stage.isEnabled() is True
    assert page.btn_update_apply.isEnabled() is False
    assert page.btn_update_rollback.isEnabled() is False
    page.btn_update_stage.click()
    assert info and "源码运行" in info[-1][1]
    assert "源码运行" in page.lbl_update_action.text()
    assert not (tmp_path / "updates").exists()


def test_ap97_action_texts_localized_in_four_languages() -> None:
    try:
        for locale, expected in (
            ("zh-CN", "暂存更新…"),
            ("zh-TW", "暫存更新…"),
            ("en", "Stage update…"),
            ("ja", "更新をステージング…"),
        ):
            i18n.set_language(locale)
            assert i18n.tr("暂存更新…") == expected
            text = i18n.tr(
                "已暂存更新 v{version}：{stage_dir}；尚未替换当前程序，点击「应用暂存更新…」后再退出当前程序完成替换",
                version="9.9.9",
                stage_dir="X",
            )
            assert "9.9.9" in text and "X" in text
            if locale == "en":
                assert "Staged update" in text
            if locale == "ja":
                assert "ステージング" in text
    finally:
        i18n.set_language("zh-CN")