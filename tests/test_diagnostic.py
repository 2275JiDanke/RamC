"""diagnostic 诊断包：成员齐全、脱敏生效、CLI 能出包。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from app import session
from app.core.cli import parse_args, run_diag_pack
from app.core.config import Config
from app.core.diagnostic import (
    build_pack,
    default_name,
    pack_members,
    redact,
)
from app.core.settle import SettleResult


def test_default_name_is_timestamped_zip() -> None:
    name = default_name()
    assert name.startswith("RamC-diag-")
    assert name.endswith(".zip")


def test_redact_replaces_home_and_user() -> None:
    home = str(Path.home())
    text = f"日志在 {home}\\AppData 里"
    out = redact(text)
    assert "<HOME>" in out
    assert home not in out


def test_build_pack_without_scan_has_core_members(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.data["agent_rules"] = []
    saved = build_pack(config, tmp_path / "diag.zip", scan=False)
    members = pack_members(saved)

    assert "summary.txt" in members
    assert "config.json" in members
    assert "README.txt" in members
    assert "scan.csv" not in members  # 明确不扫时不造假数据


def test_build_pack_includes_session_and_last_crash(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    session.begin("0.25.2", pid=7)
    assert session.take_stale() is not None

    try:
        saved = build_pack(config, tmp_path / "diag.zip", scan=False)
        members = pack_members(saved)
        assert "session.json" in members
        assert "last_crash.json" in members
    finally:
        session.end()


def test_build_pack_redacts_config(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    # 模拟一条带本机路径的规则，确认包里的 config.json 看不到原文
    config.data["ignored_paths"] = [str(Path.home() / "secret" / "agent.exe")]
    saved = build_pack(config, tmp_path / "diag.zip", scan=False)

    with zipfile.ZipFile(saved) as bundle:
        payload = json.loads(bundle.read("config.json").decode("utf-8"))
    dumped = json.dumps(payload, ensure_ascii=False)
    assert str(Path.home()) not in dumped
    assert "<HOME>" in dumped


def test_build_pack_includes_history_and_settles(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.add_history({"ts": 1_700_000_000.0, "freed": 321.0, "scope": "一键优化"})
    config.settle_store.put(SettleResult(1_700_000_000.0, 321.0, 500.0, 220.0, 280.0, 0.0))
    saved = build_pack(config, tmp_path / "diag.zip", scan=False)
    members = pack_members(saved)

    assert "history.csv" in members
    assert "settles.json" in members


def test_target_directory_gets_default_name(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    out_dir = tmp_path / "out"
    saved = build_pack(config, out_dir, scan=False)
    assert saved.parent == out_dir
    assert saved.name.startswith("RamC-diag-")
    assert saved.suffix == ".zip"


def test_parse_args_accepts_diag_pack_path() -> None:
    parsed = parse_args(["RamC.exe", "--diag-pack", "D:/x.zip", "--json"])
    assert parsed["command"] == "diag_pack"
    assert parsed["values"]["path"] == "D:/x.zip"
    assert "json" in parsed["flags"]

    plain = parse_args(["RamC.exe", "--diag-pack"])
    assert plain["command"] == "diag_pack"
    assert "path" not in plain["values"]


def test_cli_diag_pack_json(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    code = run_diag_pack(config, str(tmp_path / "cli.zip"), json_out=True)
    assert code == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["command"] == "diag_pack"
    assert payload["error"] == ""
    assert Path(payload["path"]).exists()
    assert "summary.txt" in payload["members"]
