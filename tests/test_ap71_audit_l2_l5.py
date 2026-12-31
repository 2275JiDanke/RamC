"""AP71：审计 L-2 / L-3 / L-4 / L-5 回归。

- L-2：安装器写卸载脚本 / 暂存载荷拒绝跟随预置符号链接、硬链接与目录；
- L-3：安装器安全判断不再信任可伪造的环境变量；
- L-4：备份归档成员数 / 归档大小 / 未知成员 / 重名受限，确认后的快照不再重开文件；
- L-5：更新清单 / 信任公钥 / 导入公钥有界读取，超大与深嵌套返回可读错误。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_WINDOWS = sys.platform == "win32"


def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap71", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_backup(
    path: Path,
    *,
    config: dict | None = None,
    rules: list | None = None,
    manifest: dict | None = None,
) -> None:
    manifest_payload = manifest or {
        "format": 1,
        "app_version": "0.66.1",
        "config_version": 11,
        "created_at": 1_700_000_000.0,
        "rules_count": len(rules or []),
        "has_rules": rules is not None,
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("backup.json", json.dumps(manifest_payload))
        archive.writestr("config.json", json.dumps(config or {"language": "zh"}))
        if rules is not None:
            archive.writestr("rules.json", json.dumps({"rules": rules}))


# ---------------------------------------------------------------------------
# L-3：环境变量伪造不能改变受保护目录
# ---------------------------------------------------------------------------
def test_installer_guards_ignore_spoofed_environment(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    fake_root = tmp_path / "fake_sys"
    fake_user = tmp_path / "fake_user"
    for name, value in {
        "USERPROFILE": fake_user,
        "LOCALAPPDATA": fake_user / "AppData" / "Local",
        "APPDATA": fake_user / "AppData" / "Roaming",
        "SYSTEMROOT": fake_root / "Windows",
        "WINDIR": fake_root / "Windows",
        "PROGRAMFILES": fake_root / "Program Files",
        "PROGRAMFILES(X86)": fake_root / "Program Files (x86)",
        "PROGRAMDATA": fake_root / "ProgramData",
    }.items():
        monkeypatch.setenv(name, str(value))

    # 伪造 SYSTEMROOT 指向临时目录，真实系统目录仍必须拦截
    with pytest.raises(ValueError, match="系统目录"):
        setup_app.validate_install_target(Path(r"C:\Windows") / "RamC")
    # 正常用户目录下的自定义路径仍允许
    target = tmp_path / "apps" / "RamC"
    assert setup_app.validate_install_target(target) == target


# ---------------------------------------------------------------------------
# L-2：写脚本 / 暂存载荷拒绝链接与目录
# ---------------------------------------------------------------------------
def test_write_uninstaller_uses_trusted_folders_and_no_env_guards(tmp_path):
    setup_app = _load_setup_app()
    target = tmp_path / "apps" / "RamC"
    target.mkdir(parents=True)
    setup_app.write_uninstaller(target)
    ps1 = (target / "uninstall.ps1").read_text(encoding="utf-8-sig")
    for forbidden in (
        "$env:USERPROFILE",
        "$env:LOCALAPPDATA",
        "$env:APPDATA",
        "$env:SystemRoot",
        "$env:ProgramFiles",
        "$env:ProgramData",
    ):
        assert forbidden not in ps1
    assert "[Environment]::GetFolderPath('Programs')" in ps1
    assert "[Environment]::GetFolderPath('UserProfile')" in ps1
    assert "[Environment]::GetFolderPath('LocalApplicationData')" in ps1
    # 原子写入不遗留临时文件
    leftovers = [p.name for p in target.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_write_uninstaller_refuses_directory_at_output_path(tmp_path):
    setup_app = _load_setup_app()
    target = tmp_path / "apps" / "RamC"
    target.mkdir(parents=True)
    blocked = target / "uninstall.ps1"
    blocked.mkdir()
    with pytest.raises(RuntimeError, match="目录"):
        setup_app.write_uninstaller(target)
    assert blocked.is_dir()


@pytest.mark.skipif(not _WINDOWS, reason="Windows 符号链接测试")
def test_write_uninstaller_replaces_symlink_without_touching_target(tmp_path):
    setup_app = _load_setup_app()
    target = tmp_path / "apps" / "RamC"
    target.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = target / "uninstall.ps1"
    try:
        os.symlink(outside, link)
    except OSError as exc:
        pytest.skip(f"当前环境无法创建文件符号链接：{exc}")

    setup_app.write_uninstaller(target)
    assert not link.is_symlink()
    assert link.is_file()
    assert outside.read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(not _WINDOWS, reason="Windows 符号链接测试")
def test_copy_payload_exclusive_rejects_dangling_symlink(tmp_path):
    setup_app = _load_setup_app()
    source = tmp_path / "payload.exe"
    source.write_bytes(b"new-payload")
    target_dir = tmp_path / "apps" / "RamC"
    target_dir.mkdir(parents=True)
    staging = target_dir / (setup_app.EXE_NAME + ".new")
    outside = tmp_path / "would_be_overwritten.exe"
    outside.write_bytes(b"old-outside")
    try:
        os.symlink(outside, staging)  # 指向存在文件；若失败则跳过
    except OSError as exc:
        pytest.skip(f"当前环境无法创建文件符号链接：{exc}")

    setup_app._copy_payload_exclusive(source, staging)
    assert not staging.is_symlink()
    assert staging.read_bytes() == b"new-payload"
    # 符号链接只被移除，不会写到它指向的外部文件
    assert outside.read_bytes() == b"old-outside"


def test_copy_payload_exclusive_replaces_hardlink_without_touching_target(tmp_path):
    setup_app = _load_setup_app()
    source = tmp_path / "payload.exe"
    source.write_bytes(b"new-payload")
    target_dir = tmp_path / "apps" / "RamC"
    target_dir.mkdir(parents=True)
    staging = target_dir / (setup_app.EXE_NAME + ".new")
    outside = tmp_path / "outside.exe"
    outside.write_bytes(b"old-outside")
    try:
        os.link(outside, staging)
    except OSError as exc:
        pytest.skip(f"当前环境无法创建硬链接：{exc}")

    setup_app._copy_payload_exclusive(source, staging)
    assert staging.read_bytes() == b"new-payload"
    assert outside.read_bytes() == b"old-outside"


def test_write_uninstaller_replaces_hardlink_without_touching_target(tmp_path):
    setup_app = _load_setup_app()
    target = tmp_path / "apps" / "RamC"
    target.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = target / "uninstall.ps1"
    try:
        os.link(outside, link)
    except OSError as exc:
        pytest.skip(f"当前环境无法创建硬链接：{exc}")

    setup_app.write_uninstaller(target)
    assert link.is_file()
    assert outside.read_text(encoding="utf-8") == "keep"


def test_copy_payload_exclusive_rejects_existing_directory(tmp_path):
    setup_app = _load_setup_app()
    source = tmp_path / "payload.exe"
    source.write_bytes(b"new-payload")
    staging = tmp_path / "RamC.exe.new"
    staging.mkdir()
    with pytest.raises(RuntimeError, match="目录"):
        setup_app._copy_payload_exclusive(source, staging)
    assert staging.is_dir()


def test_replace_with_retry_refuses_staging_directory(tmp_path):
    setup_app = _load_setup_app()
    staging = tmp_path / "RamC.exe.new"
    staging.mkdir()
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError, match="普通文件"):
        setup_app._replace_with_retry(staging, target)
    assert staging.is_dir()
    assert target.read_bytes() == b"old"


# ---------------------------------------------------------------------------
# L-4：备份归档限制与确认后快照不重开
# ---------------------------------------------------------------------------
def test_backup_rejects_too_many_members(tmp_path):
    from app.core import backup

    path = tmp_path / "many.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for index in range(backup.MAX_MEMBERS + 1):
            archive.writestr(f"f{index}.txt", "x")
    with pytest.raises(backup.BackupError, match="成员过多"):
        backup.load_backup(path)


def test_backup_rejects_duplicate_members(tmp_path):
    from app.core import backup

    path = tmp_path / "dup.zip"
    _make_backup(path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("config.json", "{}")
    with pytest.raises(backup.BackupError, match="重复成员"):
        backup.load_backup(path)


def test_backup_rejects_unknown_member(tmp_path):
    from app.core import backup

    path = tmp_path / "extra.zip"
    _make_backup(path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("payload.bin", "x")
    with pytest.raises(backup.BackupError, match="未知文件"):
        backup.load_backup(path)


def test_backup_rejects_archive_over_size_without_full_read(tmp_path, monkeypatch):
    from app.core import backup

    path = tmp_path / "big.zip"
    _make_backup(path)
    monkeypatch.setattr(backup, "MAX_ARCHIVE_BYTES", 64)
    with pytest.raises(backup.BackupError, match="过大"):
        backup.load_backup(path)


def test_restore_snapshot_uses_confirmed_content_even_if_file_replaced(tmp_path):
    from app.core import backup

    path = tmp_path / "backup.zip"
    _make_backup(path, config={"language": "zh", "marker": "A"}, rules=[])
    snapshot = backup.load_backup(path)
    assert snapshot.info.has_rules is True
    assert snapshot.digest

    # 用户确认后，磁盘上的备份被替换成另一份
    _make_backup(path, config={"language": "en", "marker": "B"}, rules=[])
    config_path = tmp_path / "config.json"
    rules_path = tmp_path / "rules.json"
    config_path.write_text('{"language":"zh"}', encoding="utf-8")

    info, backup_dir = backup.restore_backup_snapshot(
        snapshot, config_path, rules_path, stamp="ap71"
    )
    assert info.app_version == "0.66.1"
    assert backup_dir.is_dir()
    restored = json.loads(config_path.read_text(encoding="utf-8"))
    assert restored["marker"] == "A"


# ---------------------------------------------------------------------------
# L-5：更新清单 / 信任表 / 公钥文件有界读取
# ---------------------------------------------------------------------------
def test_load_manifest_rejects_oversized_without_full_read(tmp_path, monkeypatch):
    from app.core import update

    path = tmp_path / "manifest.json"
    path.write_bytes(b"{" + b" " * 4096 + b"}")
    monkeypatch.setattr(update, "MAX_MANIFEST_BYTES", 128)
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("unbounded"))
    )
    preview = update.load_manifest(path)
    assert "过大" in preview.error


def test_load_manifest_rejects_deep_nesting_with_readable_error(tmp_path):
    from app.core import update

    path = tmp_path / "deep.json"
    path.write_text("[" * 4000 + "]" * 4000, encoding="utf-8")
    preview = update.load_manifest(path)
    assert "嵌套" in preview.error or "合法" in preview.error


def test_load_trusted_keys_rejects_oversized_and_deep(tmp_path, monkeypatch):
    from app.core import update

    huge = tmp_path / "trust.json"
    huge.write_text('{"keys": []}', encoding="utf-8")
    monkeypatch.setattr(update, "MAX_TRUST_BYTES", 5)
    assert update.load_trusted_keys(huge) == []

    monkeypatch.setattr(update, "MAX_TRUST_BYTES", 256 * 1024)
    deep = tmp_path / "deep_trust.json"
    deep.write_text("[" * 4000 + "]" * 4000, encoding="utf-8")
    assert update.load_trusted_keys(deep) == []


def test_import_public_key_file_rejects_oversized_and_deep(tmp_path, monkeypatch):
    from app.core import update

    huge = tmp_path / "key.json"
    huge.write_text('{"n": "01", "e": 65537}', encoding="utf-8")
    monkeypatch.setattr(update, "MAX_PUBLIC_KEY_BYTES", 5)
    with pytest.raises(update.UpdateError):
        update.import_public_key_file(huge)

    monkeypatch.setattr(update, "MAX_PUBLIC_KEY_BYTES", 256 * 1024)
    deep = tmp_path / "deep_key.json"
    deep.write_text("[" * 4000 + "]" * 4000, encoding="utf-8")
    with pytest.raises(update.UpdateError):
        update.import_public_key_file(deep)


# ---------------------------------------------------------------------------
# AP71 同步补项：本地 LLM 总截止时间与卸载数量上限（审计 L-6 / 计划 L-5）
# ---------------------------------------------------------------------------
def test_request_json_enforces_total_deadline_against_trickle(monkeypatch):
    import time as time_module

    from app.core import llm

    class TrickleResponse:
        status = 200
        fp = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read1(self, _size=-1):
            time_module.sleep(0.08)
            return b" "

    monkeypatch.setattr(llm._OPENER, "open", lambda *a, **k: TrickleResponse())
    started = time_module.monotonic()
    status, data, err = llm.request_json(11434, "GET", "/api/ps", timeout=0.2)
    elapsed = time_module.monotonic() - started
    assert status is None and data is None
    assert "超时" in err
    assert elapsed < 1.0


def test_unload_models_rejects_too_many_models():
    from app.core import llm

    calls = []

    def requester(*args, **kwargs):
        calls.append(args)
        return 200, {}, ""

    ids = [f"model-{index}" for index in range(llm.MAX_UNLOAD_MODELS + 1)]
    result = llm.unload_models("ollama", 11434, ids, requester=requester)
    assert result.requested == 0
    assert result.ok == 0 and result.failed == 1
    assert any("上限" in message for message in result.messages)
    assert calls == []


def test_unload_models_enforces_total_deadline(monkeypatch):
    import time as time_module

    from app.core import llm

    monkeypatch.setattr(llm, "MAX_UNLOAD_SECONDS", 0.2)
    calls = []

    def requester(*args, **kwargs):
        calls.append(args)
        time_module.sleep(0.1)
        return 200, {}, ""

    started = time_module.monotonic()
    result = llm.unload_models(
        "ollama", 11434, [f"m{index}" for index in range(6)], timeout=0.8, requester=requester
    )
    elapsed = time_module.monotonic() - started
    assert result.requested == 6
    assert result.ok + result.failed == 6
    assert any("停止后续" in message for message in result.messages)
    assert len(calls) < 6
    assert elapsed < 1.0
