from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from app.core.backup import (
    BackupError,
    create_backup,
    inspect_backup,
    restore_backup,
)


def _write(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_backup_roundtrip_keeps_config_and_rules(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.json", {"theme": "dark", "interval": 5})
    rules = _write(
        tmp_path / "rules.json",
        {"rules": [{"id": "doubao", "name": "豆包", "process_names": ["Doubao.exe"]}]},
    )
    archive = tmp_path / "backup.zip"

    info = create_backup(config, rules, archive, "0.8.3", 5)
    assert archive.is_file()
    assert info.app_version == "0.8.3"
    assert info.config_version == 5
    assert info.rules_count == 1
    assert info.has_rules
    assert inspect_backup(archive).rules_count == 1

    _write(config, {"theme": "light"})
    restored, backup_dir = restore_backup(archive, config, rules, stamp="test")
    assert restored.rules_count == 1
    assert json.loads(config.read_text(encoding="utf-8"))["theme"] == "dark"
    assert json.loads(rules.read_text(encoding="utf-8"))["rules"][0]["name"] == "豆包"
    assert (backup_dir / "config.json").is_file()
    assert (backup_dir / "rules.json").is_file()
    assert json.loads((backup_dir / "config.json").read_text(encoding="utf-8"))["theme"] == "light"
    assert not archive.with_name(archive.name + ".tmp").exists()


def test_backup_accepts_legacy_list_rules_format(tmp_path: Path) -> None:
    """v0.42.0 及之前的测试/手写备份是裸数组，仍要能备份和恢复。"""
    config = _write(tmp_path / "config.json", {"theme": "dark"})
    rules = _write(tmp_path / "rules.json", [{"id": "old", "name": "旧格式"}])
    archive = tmp_path / "backup.zip"
    info = create_backup(config, rules, archive, "0.43.0", 10)
    assert info.rules_count == 1
    assert inspect_backup(archive).rules_count == 1


def test_backup_rejects_rules_with_bad_shape_with_backup_error(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.json", {"theme": "dark"})
    rules = _write(tmp_path / "rules.json", {"not_rules": []})
    with pytest.raises(BackupError, match="结构不正确"):
        create_backup(config, rules, tmp_path / "out.zip", "0.43.0", 10)


def test_inspect_backup_wraps_corrupted_manifest_fields(tmp_path: Path) -> None:
    for manifest in (
        {"format": "x", "rules_count": 0},
        {"format": 1, "rules_count": 0, "created_at": "x"},
        {"format": 1, "rules_count": "bad", "created_at": 0},
    ):
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("backup.json", json.dumps(manifest))
            handle.writestr("config.json", "{}")
        with pytest.raises(BackupError):
            inspect_backup(archive)


def test_inspect_backup_rejects_broken_rules_payload(tmp_path: Path) -> None:
    archive = tmp_path / "bad-rules.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("backup.json", json.dumps({"format": 1, "rules_count": 1}))
        handle.writestr("config.json", "{}")
        handle.writestr("rules.json", json.dumps({"rules": "not-a-list"}))
    with pytest.raises(BackupError, match="rules.json 结构不正确"):
        inspect_backup(archive)


def test_backup_rejects_binary_rules_file_as_backup_error(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.json", {"theme": "dark"})
    rules = tmp_path / "rules.json"
    rules.write_bytes(b"\xff\xfe{\x00}\x00")
    with pytest.raises(BackupError, match="读取 rules.json 失败"):
        create_backup(config, rules, tmp_path / "out.zip", "0.43.0", 10)


def test_restore_write_failure_rolls_back_config(tmp_path: Path) -> None:
    """config 写成功、rules 写失败时，要把 config 回滚成恢复前内容并抛 BackupError。"""
    config = _write(tmp_path / "config.json", {"theme": "old"})
    rules = tmp_path / "rules.json"
    archive = tmp_path / "backup.zip"
    # 先用无 rules 的备份做不出来（需要 rules 写入），先建临时 rules 文件再删
    src_rules = _write(tmp_path / "src-rules.json", {"rules": [{"id": "a"}]})
    create_backup(config, src_rules, archive, "0.43.0", 10)
    src_rules.unlink()
    # 把目标 rules 路径做成目录：os.replace 文件到目录会抛 OSError
    rules.mkdir()
    try:
        with pytest.raises(BackupError, match="写入恢复文件失败"):
            restore_backup(archive, config, rules, stamp="rollback")
        assert json.loads(config.read_text(encoding="utf-8"))["theme"] == "old"
        assert (tmp_path / "restore-before-rollback" / "config.json").is_file()
    finally:
        rules.rmdir()


def test_backup_without_rules_moves_stale_local_rules(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.json", {"theme": "dark"})
    rules = tmp_path / "rules.json"
    archive = tmp_path / "backup.zip"
    create_backup(config, rules, archive, "0.8.3", 5)

    _write(rules, [{"name": "旧覆盖"}])
    _info, backup_dir = restore_backup(archive, config, rules, stamp="test")

    assert not rules.exists(), "备份无规则时，本地旧覆盖必须移走，否则会改回新配置"
    assert (backup_dir / "rules.json").is_file()


def test_backup_rejects_bad_archives(tmp_path: Path) -> None:
    rules = tmp_path / "rules.json"

    text = tmp_path / "not-a-zip.zip"
    text.write_text("hello", encoding="utf-8")
    with pytest.raises(BackupError):
        inspect_backup(text)

    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("config.json", "{}")
    with pytest.raises(BackupError, match="结构不完整"):
        inspect_backup(empty)

    newer = tmp_path / "newer.zip"
    with zipfile.ZipFile(newer, "w") as archive:
        archive.writestr("backup.json", json.dumps({"format": 99}))
        archive.writestr("config.json", "{}")
    with pytest.raises(BackupError, match="更新版本"):
        inspect_backup(newer)

    with pytest.raises(BackupError, match="找不到配置文件"):
        create_backup(tmp_path / "missing.json", rules, tmp_path / "out.zip", "0.8.3", 5)


def test_backup_rejects_non_object_config(tmp_path: Path) -> None:
    config = _write(tmp_path / "config.json", [1, 2, 3])
    with pytest.raises(BackupError, match="不是 JSON 对象"):
        create_backup(config, tmp_path / "rules.json", tmp_path / "out.zip", "0.8.3", 5)
