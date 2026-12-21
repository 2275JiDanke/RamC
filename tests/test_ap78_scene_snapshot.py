"""AP78：统一问题现场快照（ZIP / JSON、外发脱敏与各现场区块）。"""

from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path
from typing import Any, List

from app.core import scene_snapshot
from app.core.config import Config
from app.core.scanner import AgentStatus, ProcessMatch
from app.core.scene_snapshot import (
    SNAPSHOT_KIND,
    SNAPSHOT_SCHEMA,
    SnapshotError,
    build_snapshot,
    collect_snapshot,
    default_name,
    sanitize_command_line,
    sanitize_text,
    snapshot_members,
)
from app.core.settle import SettleResult
from app.core.trend_store import TrendStore


class _FakeScanner:
    last_scan_ms = 42.5

    def __init__(self, config: Any) -> None:
        self.config = config

    def scan(self, rules: List[dict]) -> List[AgentStatus]:
        process = ProcessMatch(
            pid=1234,
            name="agent.exe",
            memory_mb=256.0,
            private_mb=128.0,
            cmdline=(
                'C:\\Users\\alice\\secret\\agent.exe --api-key supersecret '
                '--workdir "D:\\Projects\\private" --token=abc123 positional-secret'
            ),
            exe_path="C:\\Users\\alice\\secret\\agent.exe",
            match_reason="关键字 trae 命中 /home/alice/private",
            can_clean=False,
            keep_hint="正在生成 /var/private/output.txt",
        )
        return [
            AgentStatus(
                rule_id="r1",
                name="测试 Agent",
                vendor="Vendor",
                running=True,
                processes=[process],
                total_memory_mb=256.0,
                total_private_mb=128.0,
                cpu_percent=3.5,
            )
        ]


def _configure(config: Config) -> None:
    config.rules.clear()
    config.rules.append({"id": "r1", "name": "测试 Agent", "enabled": True})


def _all_snapshot_text(saved: Path) -> str:
    if saved.suffix.lower() == ".json":
        return saved.read_text(encoding="utf-8")
    with zipfile.ZipFile(saved) as bundle:
        return "\n".join(
            bundle.read(name).decode("utf-8", errors="replace")
            for name in bundle.namelist()
        )


def test_default_name_supports_zip_and_json() -> None:
    zip_name = default_name()
    json_name = default_name("json")
    assert zip_name.startswith("RamC-snapshot-") and zip_name.endswith(".zip")
    assert json_name.startswith("RamC-snapshot-") and json_name.endswith(".json")


def test_sanitize_text_and_command_line_remove_sensitive_values() -> None:
    home = str(Path.home())
    text = (
        f"用户目录 {home}\\AppData 与 D:\\Work\\project\\file.txt，"
        "UNC \\\\fileserver\\share\\x，邮箱 alice@example.com，"
        f"用户 {__import__('getpass').getuser()}，--password hunter2"
    )
    cleaned = sanitize_text(text)
    assert home not in cleaned
    assert "D:\\Work" not in cleaned
    assert "fileserver" not in cleaned
    assert "alice@example.com" not in cleaned
    assert "hunter2" not in cleaned
    assert "<PATH>" in cleaned

    cmd = sanitize_command_line(
        'C:\\Users\\alice\\agent.exe --api-key supersecret --flag '
        '--workdir="C:\\Users\\alice\\dir" positional-secret'
    )
    assert "alice" not in cmd
    assert "supersecret" not in cmd
    assert "positional-secret" not in cmd
    assert "C:\\" not in cmd
    assert "--api-key" in cmd
    assert "--flag" in cmd
    assert "--workdir=" in cmd and ("<PATH>" in cmd or "<ARG>" in cmd)


def test_collect_snapshot_without_scan_has_all_sections(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    snapshot = collect_snapshot(
        config, scan=False, note="CPU 飙高，路径 C:\\Users\\alice\\secret 与 /home/alice/x"
    )
    assert snapshot["schema"] == SNAPSHOT_SCHEMA
    assert snapshot["kind"] == SNAPSHOT_KIND
    assert snapshot["app"]["name"]
    assert snapshot["self"]["available"] is True
    assert snapshot["scan"]["performed"] is False
    assert snapshot["scan"]["processes"] == []
    assert snapshot["rules"]["total"] == 1
    assert snapshot["rules"]["hit_count"] == 0
    assert snapshot["trend"]["available"] is False
    assert snapshot["history"]["available"] is True
    assert snapshot["readback"]["available"] is True
    assert snapshot["logs"]["available"] is False
    note = snapshot["note"]
    assert "alice" not in note
    assert "C:\\" not in note
    assert "/home" not in note
    assert "<PATH>" in note


def test_build_snapshot_zip_contains_redacted_scene(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "ramc.log").write_text(
        "WARN 读取 C:\\Users\\alice\\secret\\x.log 失败，token=topsecret123\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.core.scanner.AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    config.add_history(
        {
            "ts": 1_700_000_000.0,
            "scope": "一键优化",
            "freed": 321.5,
            "agents": [{"id": "r1", "name": "测试 Agent", "mb": 120.0}],
            "note": "C:\\Users\\alice\\history.txt",
        }
    )
    config.settle_store.put(
        SettleResult(1_700_000_000.0, 321.5, 500.0, 220.0, 280.0, 41.5)
    )

    saved = build_snapshot(
        config,
        tmp_path / "scene.zip",
        scan=True,
        note="卡顿，日志在 D:\\Users\\alice\\logs",
    )
    members = snapshot_members(saved)
    assert "snapshot.json" in members
    assert "scan.csv" in members
    assert "logs/ramc.log" in members
    assert "README.txt" in members
    dumped = _all_snapshot_text(saved)
    assert "alice" not in dumped
    assert "supersecret" not in dumped
    assert "abc123" not in dumped
    assert "positional-secret" not in dumped
    assert "topsecret123" not in dumped
    assert "C:\\Users" not in dumped
    assert "D:\\Projects" not in dumped
    assert "fileserver" not in dumped
    assert str(tmp_path) not in dumped

    with zipfile.ZipFile(saved) as bundle:
        payload = json.loads(bundle.read("snapshot.json").decode("utf-8"))
    assert payload["scan"]["ok"] is True
    assert payload["scan"]["duration_ms"] == 42.5
    assert payload["scan"]["processes"][0]["process_name"] == "agent.exe"
    assert payload["scan"]["processes"][0]["cmdline"].startswith("<PATH>")
    assert payload["rules"]["hit_count"] == 1
    assert payload["rules"]["hits"][0]["rule_id"] == "r1"
    assert payload["rules"]["hits"][0]["process_count"] == 1
    assert payload["history"]["recent"][0]["freed"] == 321.5
    assert payload["readback"]["count"] == 1
    assert payload["logs"]["available"] is True
    assert "WARN" in payload["logs"]["tail"] and "<PATH>" in payload["logs"]["tail"]


def test_build_snapshot_json_is_standalone_and_redacted(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr("app.core.scanner.AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    saved = build_snapshot(config, tmp_path / "scene.json", scan=True, note="用户备注")
    assert saved.suffix == ".json"
    payload = json.loads(saved.read_text(encoding="utf-8"))
    assert payload["kind"] == SNAPSHOT_KIND
    assert payload["note"] == "用户备注"
    assert payload["scan"]["ok"] is True
    raw = saved.read_text(encoding="utf-8")
    assert "alice" not in raw
    assert "supersecret" not in raw
    assert "C:\\" not in raw


def test_build_snapshot_includes_trend_when_store_exists(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    db = tmp_path / "trend.db"
    now = int(time.time())
    store = TrendStore(str(db))
    try:
        assert store.write_bucket(now, 4000.0, 8000.0, 33.0, [("r1", "测试 Agent", 256.0, 128.0)])
        assert store.add_event(now, "cleanup", "r1", "freed", "释放 120 MB", 120.0)
    finally:
        store.close()
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    config.trend_path = str(db)
    snapshot = collect_snapshot(config, scan=False)
    trend = snapshot["trend"]
    assert trend["available"] is True
    assert trend["stats"]["system_rows"] == 1
    assert trend["recent_events"][0]["kind"] == "cleanup"
    assert trend["recent_agents"][0]["rule_id"] == "r1"


def test_scan_failure_degrades_without_path_leak(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")

    class _BoomScanner:
        last_scan_ms = 0.0

        def __init__(self, config: Any) -> None:
            pass

        def scan(self, rules: List[dict]) -> List[AgentStatus]:
            raise RuntimeError("扫描失败 C:\\Users\\alice\\secret\\x.exe /home/alice/y")

    monkeypatch.setattr("app.core.scanner.AgentScanner", _BoomScanner)
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    snapshot = collect_snapshot(config, scan=True)
    assert snapshot["scan"]["ok"] is False
    error = snapshot["scan"]["error"]
    assert "alice" not in error
    assert "C:\\" not in error
    assert "<PATH>" in error


def test_cli_snapshot_args_and_json(tmp_path, monkeypatch, capsys) -> None:
    from app.core.cli import parse_args, run_snapshot

    parsed = parse_args(
        ["RamC.exe", "--snapshot", "D:/x.json", "--snapshot-note", "卡顿 token=abc", "--json"]
    )
    assert parsed["command"] == "snapshot"
    assert parsed["values"]["path"] == "D:/x.json"
    assert parsed["values"]["note"] == "卡顿 token=abc"
    assert "json" in parsed["flags"]

    plain = parse_args(["RamC.exe", "--snapshot"])
    assert plain["command"] == "snapshot"
    assert "path" not in plain["values"]

    note_only = parse_args(["RamC.exe", "--snapshot-note=备注"])
    assert note_only["command"] == "snapshot"
    assert note_only["values"]["note"] == "备注"

    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr("app.core.scanner.AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    out = tmp_path / "cli.json"
    code = run_snapshot(config, str(out), note="路径 C:\\Users\\alice\\x token=abc", json_out=True)
    assert code == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["command"] == "snapshot"
    assert payload["error"] == ""
    assert Path(payload["path"]) == out
    assert payload["members"] == [out.name]
    raw = out.read_text(encoding="utf-8")
    assert "alice" not in raw and "token=abc" not in raw


def test_settings_snapshot_button_collects_note_and_exports(
    main_window, tmp_path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr("app.core.scanner.AgentScanner", _FakeScanner)
    page = main_window.settings_page
    assert "问题现场快照" in page.btn_snapshot.text()
    out = tmp_path / "from_ui.json"
    monkeypatch.setattr(
        QInputDialog,
        "getMultiLineText",
        lambda *args, **kwargs: ("界面卡顿，文件在 /home/alice/x 与 C:\\Users\\alice\\y", True),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(out), ""),
    )
    infos: List[Any] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: infos.append(args))
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError(str(args))),
    )
    page._export_snapshot()
    assert out.is_file()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["kind"] == SNAPSHOT_KIND
    assert payload["scan"]["ok"] is True
    assert "alice" not in payload["note"] and "<PATH>" in payload["note"]
    assert infos and "问题现场快照已生成" in str(infos[0])


def test_target_directory_and_bad_target(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scene_snapshot.datadir, "log_dir", lambda: tmp_path / "logs")
    monkeypatch.setattr(scene_snapshot.datadir, "local_root", lambda: tmp_path / "data")
    config = Config(str(tmp_path / "config.json"))
    _configure(config)
    out_dir = tmp_path / "out"
    saved = build_snapshot(config, out_dir, scan=False)
    assert saved.parent == out_dir
    assert saved.name.startswith("RamC-snapshot-")
    assert saved.suffix == ".zip"

    bad = tmp_path / "as-directory.json"
    bad.mkdir()
    try:
        build_snapshot(config, bad, scan=False)
    except SnapshotError:
        pass
    else:  # pragma: no cover - 期望写盘失败被包装
        raise AssertionError("expected SnapshotError when target path is a directory with .json suffix")