"""CLI 跳过名单：参数解析、往返、未知 id、JSON 结构。

命令行走的是 Config 的 `cleanup.skip_rule_ids`，和界面点「一键优化跳过」同一份
数据；这里验证外部契约（退出码 / 输出 / 落盘），不碰真实扫描。
"""

from __future__ import annotations

import json

from app.core import cli
from app.core.cli import parse_args
from app.core.config import Config


def _run(argv, config: Config, capsys) -> tuple[int, str]:
    code = cli.handle(["app", *argv], config=config)
    return int(code or 0), capsys.readouterr().out


def test_parse_cleanup_skip_commands() -> None:
    assert parse_args(["app", "--cleanup-skips"])["command"] == "cleanup_skips"
    assert parse_args(["app", "--clear-cleanup-skips"])["command"] == "clear_cleanup_skips"

    parsed = parse_args(["app", "--skip-agent", "doubao"])
    assert parsed["command"] == "skip_agent"
    assert parsed["values"]["rule_id"] == "doubao"

    parsed = parse_args(["app", "--unskip-agent=cursor"])
    assert parsed["command"] == "unskip_agent"
    assert parsed["values"]["rule_id"] == "cursor"


def test_list_skips_starts_empty(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    code, out = _run(["--cleanup-skips"], config, capsys)
    assert code == 0
    assert "为空" in out


def test_skip_then_list_then_unskip_roundtrip(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))

    code, out = _run(["--skip-agent", "doubao"], config, capsys)
    assert code == 0
    assert "已加入" in out
    assert config.cleanup_skip_ids() == ["doubao"]

    code, out = _run(["--cleanup-skips"], config, capsys)
    assert code == 0
    assert "doubao" in out

    # 幂等：再加一次不报错，也不重复写入
    code, out = _run(["--skip-agent", "doubao"], config, capsys)
    assert code == 0
    assert "已在跳过名单" in out
    assert config.cleanup_skip_ids() == ["doubao"]

    code, out = _run(["--unskip-agent", "doubao"], config, capsys)
    assert code == 0
    assert "已移出" in out
    assert config.cleanup_skip_ids() == []


def test_unknown_rule_id_fails_loudly(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    code, out = _run(["--skip-agent", "not-a-rule"], config, capsys)
    assert code == 1
    assert "规则不存在" in out
    assert config.cleanup_skip_ids() == []


def test_clear_reports_count_and_persists(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.set_cleanup_skip("doubao", True)
    assert config.set_cleanup_skip("cursor", True)

    code, out = _run(["--clear-cleanup-skips"], config, capsys)
    assert code == 0
    assert "2 个" in out
    assert config.cleanup_skip_ids() == []

    # 再清一次：幂等，退出码仍是 0
    code, out = _run(["--clear-cleanup-skips"], config, capsys)
    assert code == 0
    assert "本来就是空的" in out


def test_json_payload_is_stable(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.set_cleanup_skip("doubao", True)

    code, out = _run(["--cleanup-skips", "--json"], config, capsys)
    assert code == 0
    payload = json.loads(out)
    assert payload["command"] == "cleanup_skips"
    assert payload["count"] == 1
    assert payload["skips"][0]["id"] == "doubao"
    assert set(payload["skips"][0]) == {"id", "name", "enabled"}
    assert payload["error"] == ""

    code, out = _run(["--unskip-agent", "doubao", "--json"], config, capsys)
    payload = json.loads(out)
    assert payload["changed"] is True
    assert payload["count"] == 0
    assert payload["rule_id"] == "doubao"


def test_json_error_shape_for_unknown_rule(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    code, out = _run(["--unskip-agent", "nope", "--json"], config, capsys)
    assert code == 1
    payload = json.loads(out)
    assert payload["changed"] is False
    assert "规则不存在" in payload["error"]
