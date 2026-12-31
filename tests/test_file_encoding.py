"""非 UTF-8 用户文件的容错：GBK / UTF-16 的 rules.json、模板、CSV、历史日志都不能崩溃。"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Config
from app.core.config.rules import DEFAULT_RULES
from app.core.history_store import HistoryStore
from app.core.ignore_template_io import load_entries
from app.core.rule_template_io import load_rules
from app.core.scan_diff import read_scan_csv


def test_gbk_rules_json_does_not_crash_config_startup(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    rules = tmp_path / "rules.json"
    rules.write_bytes('{"rules":[{"id":"x","name":"豆包"}]}'.encode("gbk"))

    cfg = Config(str(config_path))
    # 坏文件整份忽略，回落内置规则，程序照常启动
    assert len(cfg.rules) == len(DEFAULT_RULES)
    error = cfg.reload_rules_file()
    assert isinstance(error, str) and error


def test_gbk_rule_template_returns_error_instead_of_raising(tmp_path: Path) -> None:
    path = tmp_path / "tpl.json"
    path.write_bytes('{"rules":[{"name":"我的规则","process_names":["a.exe"]}]}'.encode("gbk"))
    rules, error = load_rules(path)
    assert rules == []
    assert "读取失败" in error


def test_gbk_ignore_template_returns_error_instead_of_raising(tmp_path: Path) -> None:
    path = tmp_path / "ignore.json"
    path.write_bytes('{"entries":["我的忽略.exe"]}'.encode("gbk"))
    entries, error = load_entries(path)
    assert entries == []
    assert "读取失败" in error


def test_gbk_scan_csv_returns_readable_error(tmp_path: Path) -> None:
    path = tmp_path / "scan.csv"
    text = "agent_id,agent_name,total_mb\nclaude-code,豆包助手,12.3\n"
    path.write_bytes(text.encode("gbk"))
    rows, error = read_scan_csv(path)
    assert rows == []
    assert "UTF-8" in error


def test_history_with_invalid_utf8_bytes_does_not_crash(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    path.write_bytes(b"\xff\xfe garbage bytes\n")
    store = HistoryStore(str(path))
    assert store.records() == []
    assert store.count() == 0
