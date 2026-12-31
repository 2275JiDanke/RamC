"""AP106（v0.69.0 审计 M-3 / M-4 / M-5）：快照导出、脱敏与启动早期读取加固。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from app.core import datadir, eco, safe_fs, scene_snapshot, single_instance
from app.core.config import Config
from app.core.eco import EcoEntry, EcoStore
from app.core.scene_snapshot import (
    SnapshotError,
    build_snapshot,
    collect_snapshot,
    default_name,
    sanitize_command_line,
)
from app.core.trend_store import TrendStore


def _junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        timeout=30,
    )
    if result.returncode != 0:
        pytest.skip(f"当前环境无法创建目录联接：{result.stderr!r}")


def _remove_junction(link: Path) -> None:
    if link.exists() or link.is_symlink():
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=30)


def _config(tmp_path: Path) -> Config:
    config = Config(str(tmp_path / "config.json"))
    config.rules.clear()
    config.rules.append({"id": "r1", "name": "测试 Agent", "enabled": True})
    return config


# ---------------------------------------------------------------------------
# M-4：命令行 tokenizer 脱敏
# ---------------------------------------------------------------------------
def test_sanitize_command_line_drops_short_option_inline_secrets() -> None:
    cases = [
        ("mysql -pMySecret", "MySecret"),
        ("curl -uuser:pass https://example.com", "user:pass"),
        ("java -Ddb.password=secret -jar app.jar", "db.password=secret"),
        (r"cmd -IC:\Users\alice\secret\file.txt", "alice"),
        ("tool -p separate-secret", "separate-secret"),
        ("tool --password hunter2", "hunter2"),
        ('tool --workdir "C:\\Users\\alice\\My Dir"', "alice"),
    ]
    for raw, secret in cases:
        cleaned = sanitize_command_line(raw)
        assert secret not in cleaned, (raw, cleaned)
        assert "secret" not in cleaned.lower() or secret == "separate-secret", (raw, cleaned)
        assert "alice" not in cleaned.lower(), (raw, cleaned)


def test_sanitize_command_line_keeps_only_switch_names() -> None:
    cleaned = sanitize_command_line(
        r"tool --help --flag -h -v -q --token=abc123 --api-key supersecret "
        r"--workdir=C:\Users\alice\dir positional"
    )
    assert "--help" in cleaned and "--flag" in cleaned
    assert "-h" in cleaned and "-v" in cleaned and "-q" in cleaned
    assert "--token=<ARG>" in cleaned
    assert "--api-key" in cleaned and "supersecret" not in cleaned
    assert "--workdir=<ARG>" in cleaned
    assert "abc123" not in cleaned and "alice" not in cleaned
    assert cleaned.endswith("<ARG>")


def test_sanitize_command_line_handles_quotes_and_option_clusters() -> None:
    cleaned = sanitize_command_line(r'tool -fsSL -o "C:\Users\alice\out.txt" -XPOST --data=token')
    assert "-fsSL" in cleaned
    assert "-o" in cleaned and "-X" in cleaned
    assert "alice" not in cleaned and "POST" not in cleaned
    assert "token" not in cleaned


# ---------------------------------------------------------------------------
# M-3：默认文件名随机、目标与祖先校验、提权 ACL、日志与只读趋势库
# ---------------------------------------------------------------------------
def test_default_snapshot_name_has_unpredictable_suffix() -> None:
    first = default_name("zip")
    second = default_name("zip")
    assert first != second
    assert re.match(r"^RamC-snapshot-\d{8}-\d{6}-[0-9a-f]{8}\.zip$", first)


def test_snapshot_rejects_unc_device_ads_targets(tmp_path: Path) -> None:
    config = _config(tmp_path)
    bad_targets = [
        Path(r"\\server\share\scene.zip"),
        Path("\\\\?\\" + str(tmp_path / "scene.zip")),
        tmp_path / "scene.zip:evil",
    ]
    for target in bad_targets:
        with pytest.raises(SnapshotError):
            build_snapshot(config, target, scan=False)


def test_snapshot_rejects_junction_ancestor_and_hardlink_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(scene_snapshot, "_is_elevated", lambda: False)
    config = _config(tmp_path)

    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linked"
    _junction(link, real)
    try:
        with pytest.raises(SnapshotError):
            build_snapshot(config, link / "scene.zip", scan=False)
        assert not any(real.iterdir())
    finally:
        _remove_junction(link)

    existing = tmp_path / "existing.bin"
    existing.write_bytes(b"original")
    target = tmp_path / "hardlink.zip"
    try:
        os.link(existing, target)
    except OSError:
        pytest.skip("当前文件系统不支持创建硬链接")
    try:
        with pytest.raises(SnapshotError) as info:
            build_snapshot(config, target, scan=False)
        assert "硬链接" in str(info.value)
        assert existing.read_bytes() == b"original"
    finally:
        if target.exists():
            target.unlink()


def test_snapshot_overwrites_existing_regular_target_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(scene_snapshot, "_is_elevated", lambda: False)
    config = _config(tmp_path)
    target = tmp_path / "scene.json"
    target.write_text("old", encoding="utf-8")
    saved = build_snapshot(config, target, scan=False)
    assert saved == target
    assert json.loads(target.read_text(encoding="utf-8"))["kind"] == "ramc_scene_snapshot"
    assert not list(tmp_path.glob(".scene.json.*.tmp"))


def test_snapshot_elevated_requires_admin_only_target_acl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        pytest.skip("Windows ACL 测试")
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(scene_snapshot, "_is_elevated", lambda: True)
    config = _config(tmp_path)

    allowed = ("S-1-5-32-544", True, [(0, 3, "S-1-5-32-544", 0x1F01FF)])
    monkeypatch.setattr(safe_fs, "query_windows_dacl", lambda _p: allowed)
    saved = build_snapshot(config, tmp_path / "admin_dir" / "scene.json", scan=False)
    assert saved.is_file()
    assert json.loads(saved.read_text(encoding="utf-8"))["kind"] == "ramc_scene_snapshot"

    # 普通用户拥有目录 / 普通用户可写 ACE 均拒绝，且不产生文件
    for fake in (
        (safe_fs.current_user_sid(), True, [(0, 3, safe_fs.current_user_sid(), 0x1F01FF)]),
        ("S-1-5-32-544", True, [(0, 3, "S-1-1-0", 0x00000002)]),
    ):
        monkeypatch.setattr(safe_fs, "query_windows_dacl", lambda _p, value=fake: value)
        target = tmp_path / "denied" / "scene.json"
        with pytest.raises(SnapshotError) as info:
            build_snapshot(config, target, scan=False)
        assert "提权实例拒绝" in str(info.value)
        assert not target.exists()


def test_snapshot_log_read_is_bounded_no_follow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    log = logs / "ramc.log"
    log.write_text(
        "OLD-MARKER\n" + "x" * 120 + "\nWARN tail C:\\Users\\alice\\x\n", encoding="utf-8"
    )
    monkeypatch.setattr(datadir, "log_dir", lambda: logs)
    monkeypatch.setattr(scene_snapshot, "MAX_LOG_READ_BYTES", 64)

    section = scene_snapshot._log_section(log_tail=5)
    assert section["available"] is True
    assert "OLD-MARKER" not in section["tail"]
    assert "WARN" in section["tail"]
    assert "alice" not in section["tail"]
    assert "<PATH>" in section["tail"]

    # 源文件超过上限直接拒绝，不整文件读入
    monkeypatch.setattr(scene_snapshot, "MAX_LOG_SOURCE_BYTES", 10)
    oversized = scene_snapshot._log_section(log_tail=5)
    assert oversized["available"] is False
    assert "过大" in oversized["error"]

    # 父目录是目录联接时 open_no_follow 拒绝
    real = tmp_path / "real_logs"
    real.mkdir()
    (real / "ramc.log").write_text("SAFE-LOG\n", encoding="utf-8")
    link = tmp_path / "linked_logs"
    _junction(link, real)
    try:
        monkeypatch.setattr(datadir, "log_dir", lambda: link)
        joined = scene_snapshot._log_section(log_tail=5)
        assert joined["available"] is False
    finally:
        _remove_junction(link)


def test_snapshot_trend_unc_path_is_rejected_without_touching_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    config = _config(tmp_path)
    config.trend_path = r"\\server\share\trend.db"
    snapshot = collect_snapshot(config, scan=False)
    assert snapshot["trend"]["available"] is False
    assert "不可读" in snapshot["trend"]["error"]


def test_snapshot_trend_read_only_does_not_modify_or_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    config = _config(tmp_path)
    db = tmp_path / "trend.db"
    store = TrendStore(str(db))
    try:
        now = int(time.time())
        assert store.write_bucket(now, 4000.0, 8000.0, 33.0, [("r1", "测试 Agent", 256.0, 128.0)])
        assert store.add_event(now, "cleanup", "r1", "freed", "释放 120 MB", 120.0)
    finally:
        store.close()
    before = hashlib.sha256(db.read_bytes()).hexdigest()

    config.trend_path = str(db)
    snapshot = collect_snapshot(config, scan=False)
    assert snapshot["trend"]["available"] is True
    assert snapshot["trend"]["stats"]["system_rows"] == 1
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert not list(tmp_path.glob("trend.db.bad-*"))

    # 损坏的 SQLite 文件：快照返回不可读且不隔离改名
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a sqlite database")
    bad_digest = hashlib.sha256(bad.read_bytes()).hexdigest()
    config.trend_path = str(bad)
    broken = collect_snapshot(config, scan=False)
    assert broken["trend"]["available"] is False
    assert "不可读" in broken["trend"]["error"]
    assert bad.exists()
    assert hashlib.sha256(bad.read_bytes()).hexdigest() == bad_digest
    assert not list(tmp_path.glob("bad.db.bad-*"))


# ---------------------------------------------------------------------------
# M-5：启动早期 token / eco 账本读取
# ---------------------------------------------------------------------------
def test_token_read_limits_size_and_rejects_unc_and_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    valid = single_instance._read_token_file
    token_path = tmp_path / "instance.token"
    token = "a" * 64
    token_path.write_text(token, encoding="ascii")
    assert valid(token_path) == token

    big = tmp_path / "big.token"
    big.write_bytes((b"a" * 64) + (b"x" * 10000))
    assert valid(big) is None
    assert valid(Path(r"\\server\share\instance.token")) is None

    real = tmp_path / "real_token_dir"
    real.mkdir()
    (real / "instance.token").write_text(token, encoding="ascii")
    link = tmp_path / "token_link"
    _junction(link, real)
    try:
        assert valid(link / "instance.token") is None
    finally:
        _remove_junction(link)


def test_instance_token_falls_back_without_writing_through_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real_token_dir"
    real.mkdir()
    link = tmp_path / "token_link"
    _junction(link, real)
    try:
        monkeypatch.setattr(single_instance, "_token_path", lambda: link / "instance.token")
        monkeypatch.setattr(single_instance, "_FALLBACK_TOKEN", None)
        token = single_instance.instance_token()
        assert single_instance._valid_token(token)
        assert not (real / "instance.token").exists()
    finally:
        _remove_junction(link)


def _seed_eco(store: EcoStore) -> None:
    store.save(
        [
            EcoEntry(
                pid=100,
                name="p100.exe",
                rule_id="chrome",
                create_time=1100.0,
                applied_ts=1.0,
                priority_changed=True,
                original_priority=eco.NORMAL_PRIORITY_CLASS,
            )
        ]
    )


def test_eco_load_elevated_does_not_touch_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    _seed_eco(store)
    monkeypatch.setattr(eco, "is_elevated", lambda: True)

    def _must_not_read(*_args: Any, **_kwargs: Any) -> bytes:
        raise AssertionError("提权实例不应读取 eco.json")

    monkeypatch.setattr(safe_fs, "read_bounded_no_follow", _must_not_read)
    assert store.load() == []


def test_eco_load_rejects_unc_ads_and_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    assert EcoStore(r"\\server\share\eco.json").load() == []
    assert EcoStore(str(tmp_path / "eco.json:ads")).load() == []

    real = tmp_path / "real_eco"
    real.mkdir()
    store = EcoStore(str(real / "eco.json"))
    _seed_eco(store)
    link = tmp_path / "eco_link"
    _junction(link, real)
    try:
        assert EcoStore(str(link / "eco.json")).load() == []
    finally:
        _remove_junction(link)


def test_elevated_restore_keeps_user_ledger_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    _seed_eco(store)
    before = store.path.read_bytes()
    monkeypatch.setattr(eco, "is_elevated", lambda: True)
    assert eco.restore_all(store).restored_count == 0
    assert eco.restore_by_pid(store, 100).restored_count == 0
    assert eco.restore_by_rule(store, "chrome").restored_count == 0
    assert store.path.read_bytes() == before

    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    assert [entry.pid for entry in store.load()] == [100]


def test_startup_paths_source_use_no_unbounded_reads() -> None:
    source = Path(scene_snapshot.__file__).read_text(encoding="utf-8")
    assert "readlines()" not in source
    assert "out.parent.mkdir" not in source
    token_source = Path(single_instance.__file__).read_text(encoding="utf-8")
    assert "path.read_bytes()" not in token_source
