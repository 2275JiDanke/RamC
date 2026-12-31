"""命令行入口的用例：参数解析、表格排版、JSON 结构。

不真的扫描系统进程——扫描结果依赖当前机器，断言它等于给自己挖坑。
这里只验证「外部契约」：参数怎么解释、输出结构是否稳定、错误码是否可预期。
"""

from __future__ import annotations

import json

import pytest

from app.core import cli
from app.core.cli import _agent_dict, _width, parse_args, render_scan_table
from app.core.config import Config
from app.core.scanner import AgentStatus, ProcessMatch


def test_parse_version_and_help() -> None:
    assert parse_args(["app", "--version"])["command"] == "version"
    assert parse_args(["app", "-v"])["command"] == "version"
    assert parse_args(["app", "-h"])["command"] == "help"


def test_parse_no_args_means_gui() -> None:
    assert parse_args(["app"])["command"] == ""


def test_parse_autostart_is_gui_flag() -> None:
    parsed = parse_args(["app", "--autostart"])
    assert parsed["command"] == ""
    assert "autostart" in parsed["flags"]


def test_parse_scan_json() -> None:
    parsed = parse_args(["app", "--scan", "--json"])
    assert parsed["command"] == "scan"
    assert "json" in parsed["flags"]


def test_parse_trim_with_values() -> None:
    parsed = parse_args(["app", "--trim", "--apply", "--layer", "l1", "--pid", "12,34"])
    assert parsed["command"] == "trim"
    assert "apply" in parsed["flags"]
    assert parsed["values"]["layer"] == "l1"
    assert parsed["values"]["pid"] == "12,34"


def test_parse_equals_form() -> None:
    parsed = parse_args(["app", "--trim", "--agent=doubao,cursor"])
    assert parsed["values"]["agent"] == "doubao,cursor"


def test_parse_export_rules_without_path() -> None:
    parsed = parse_args(["app", "--export-rules"])
    assert parsed["command"] == "export_rules"
    assert "path" not in parsed["values"]


def test_parse_template_commands() -> None:
    exported = parse_args(["app", "--export-template", "team.json"])
    assert exported["command"] == "export_template"
    assert exported["values"]["path"] == "team.json"

    imported = parse_args(["app", "--import-template=team.json", "--dry-run"])
    assert imported["command"] == "import_template"
    assert imported["values"]["path"] == "team.json"
    assert "dry_run" in imported["flags"]


def test_cli_template_export_import_roundtrip(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.add_rule(
        {
            "id": "custom_local",
            "name": "本地 Agent",
            "process_names": ["local-agent.exe"],
            "cmdline_keywords": ["--serve"],
            "builtin": False,
        }
    )
    template = tmp_path / "team.json"
    assert cli.run_export_template(config, str(template)) == 0
    payload = json.loads(template.read_text(encoding="utf-8"))
    assert payload["schema"] == "ramc/rules-template"
    assert [rule["name"] for rule in payload["rules"]] == ["本地 Agent"]
    assert "id" not in payload["rules"][0]

    target = Config(str(tmp_path / "target.json"))
    before = len(target.rules)
    assert cli.run_import_template(target, str(template), dry_run=True) == 0
    assert len(target.rules) == before
    assert cli.run_import_template(target, str(template)) == 0
    assert len(target.rules) == before + 1
    assert cli.run_import_template(target, str(template)) == 0
    assert len(target.rules) == before + 1
    assert "已导入 1 条规则" in capsys.readouterr().out


def test_cli_template_export_without_custom_rules_is_noop(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert cli.run_export_template(config, str(tmp_path / "none.json")) == 0
    assert not (tmp_path / "none.json").exists()
    assert "没有自定义规则" in capsys.readouterr().out


def test_parse_ignore_commands() -> None:
    exported = parse_args(["app", "--export-ignore", "team-ignore.json"])
    assert exported["command"] == "export_ignore"
    assert exported["values"]["path"] == "team-ignore.json"

    imported = parse_args(["app", "--import-ignore=team-ignore.json", "--dry-run"])
    assert imported["command"] == "import_ignore"
    assert imported["values"]["path"] == "team-ignore.json"
    assert "dry_run" in imported["flags"]

    assert parse_args(["app", "--paths"])["command"] == "paths"


def test_cli_ignore_export_import_roundtrip(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.set("monitor.unmatched_ignore", ["name:node.exe", r"path:c:\apps\python.exe"])

    template = tmp_path / "ignore.json"
    assert cli.run_export_ignore(config, str(template)) == 0
    payload = json.loads(template.read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert "ignore-template" in payload["schema"]

    target = Config(str(tmp_path / "target.json"))
    assert cli.run_import_ignore(target, str(template), dry_run=True) == 0
    assert target.get("monitor.unmatched_ignore", []) == []
    assert cli.run_import_ignore(target, str(template)) == 0
    assert target.get("monitor.unmatched_ignore") == [
        "name:node.exe",
        r"path:c:\apps\python.exe",
    ]

    # 重复导入不增长
    assert cli.run_import_ignore(target, str(template)) == 0
    assert len(target.get("monitor.unmatched_ignore")) == 2
    assert "没有新增条目" in capsys.readouterr().out


def test_cli_ignore_export_without_entries_is_noop(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    target = tmp_path / "none.json"
    assert cli.run_export_ignore(config, str(target)) == 0
    assert not target.exists()
    assert "没有忽略任何进程" in capsys.readouterr().out


def test_cli_ignore_import_rejects_bad_file(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert cli.run_import_ignore(config, str(bad)) == 1
    assert "无法导入" in capsys.readouterr().out


def test_cli_ignore_import_reports_and_skips_stale_paths(tmp_path, capsys) -> None:
    """跨机器模板里的 path: 条目要明确告知，--skip-stale 时直接丢掉。"""
    template = tmp_path / "team.json"
    template.write_text(
        json.dumps(
            {
                "schema": "ramc/ignore-template",
                "entries": [
                    "name:node.exe",
                    r"path:D:\not-here\python.exe",
                    "cmdline:my-agent serve",
                ],
            }
        ),
        encoding="utf-8",
    )

    config = Config(str(tmp_path / "config.json"))
    assert cli.run_import_ignore(config, str(template)) == 0
    out = capsys.readouterr().out
    assert "1 条路径级条目在本机找不到文件" in out
    assert r"d:\not-here\python.exe" in out  # 路径已 normcase
    assert len(config.get("monitor.unmatched_ignore")) == 3

    skipped = Config(str(tmp_path / "skip.json"))
    assert cli.run_import_ignore(skipped, str(template), skip_stale=True) == 0
    assert skipped.get("monitor.unmatched_ignore") == [
        "name:node.exe",
        "cmdline:my-agent serve",
    ]
    assert "已按 --skip-stale 跳过 1 条" in capsys.readouterr().out


def test_cli_ignore_import_json_exposes_stale(tmp_path, monkeypatch) -> None:
    emitted = {}
    monkeypatch.setattr(cli, "_emit_json", lambda payload: emitted.update(payload))
    template = tmp_path / "team.json"
    template.write_text(json.dumps(["name:node.exe", r"path:D:\gone\x.exe"]), encoding="utf-8")
    config = Config(str(tmp_path / "config.json"))
    assert cli.run_import_ignore(config, str(template), dry_run=True, json_out=True) == 0
    assert emitted["stale"] == [r"d:\gone\x.exe"]
    assert emitted["stale_skipped"] is False


def test_export_scan_parses_both_forms() -> None:
    assert parse_args(["app", "--export-scan"])["command"] == "export_scan"
    parsed = parse_args(["app", "--export-scan=D:\\scan.csv"])
    assert parsed["command"] == "export_scan"
    assert parsed["values"]["path"] == "D:\\scan.csv"


def test_export_scan_writes_csv(tmp_path, monkeypatch) -> None:
    """CLI 导出走真实扫描器接口，但用假数据验证落盘与摘要。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    class _FakeScanner:
        last_scan_ms = 12.5

        def __init__(self, config) -> None:  # noqa: ANN001
            self.config = config

        def scan(self, rules):  # noqa: ANN001, ANN201
            return [
                AgentStatus(
                    rule_id="doubao",
                    name="豆包",
                    running=True,
                    processes=[
                        ProcessMatch(pid=9, name="Doubao.exe", memory_mb=100.0, private_mb=60.0)
                    ],
                    total_memory_mb=100.0,
                    total_private_mb=60.0,
                )
            ]

    monkeypatch.setattr(cli, "AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    target = tmp_path / "scan.csv"
    assert cli.run_export_scan(config, str(target)) == 0
    text = target.read_text(encoding="utf-8-sig")
    assert "豆包" in text and "Doubao.exe" in text


def test_compare_scan_parses_two_paths() -> None:
    parsed = parse_args(["app", "--compare-scan", "a.csv", "b.csv", "--min-delta", "50"])
    assert parsed["command"] == "compare_scan"
    assert parsed["values"]["before"] == "a.csv"
    assert parsed["values"]["after"] == "b.csv"
    assert parsed["values"]["min_delta"] == "50"

    with pytest.raises(ValueError):
        parse_args(["app", "--compare-scan", "a.csv"])


def test_cli_compare_scan_text_and_json(tmp_path, capsys) -> None:
    from app.core.scan_export import rows_from_statuses, write_csv
    from app.core.scanner import AgentStatus, ProcessMatch

    def dump(path, rule_id: str, name: str, mb: float) -> None:  # noqa: ANN001
        status = AgentStatus(
            rule_id=rule_id,
            name=name,
            running=True,
            processes=[ProcessMatch(pid=1, name=f"{rule_id}.exe", memory_mb=mb, private_mb=mb)],
            total_memory_mb=mb,
            total_private_mb=mb,
        )
        idle = AgentStatus(
            rule_id="idle",
            name="没变化的",
            running=True,
            processes=[ProcessMatch(pid=2, name="idle.exe", memory_mb=64.0, private_mb=32.0)],
            total_memory_mb=64.0,
            total_private_mb=32.0,
        )
        write_csv(rows_from_statuses([status, idle]), path)

    before = tmp_path / "before.csv"
    after = tmp_path / "after.csv"
    dump(before, "ide", "IDE", 500.0)
    dump(after, "ide", "IDE", 1200.0)

    assert cli.run_compare_scan(str(before), str(after)) == 0
    out = capsys.readouterr().out
    assert "IDE" in out and "+700.0 MB" in out
    assert "没变化的" not in out, "0 MB 的行应被默认滤掉"

    assert cli.run_compare_scan(str(before), str(after), json_out=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["delta_mb"] == 700
    assert payload["agents"][0]["id"] == "ide"


def test_cli_compare_scan_rejects_bad_input(tmp_path, capsys) -> None:
    assert cli.run_compare_scan("", "") == 2
    assert "用法" in capsys.readouterr().out
    assert cli.run_compare_scan(str(tmp_path / "none.csv"), str(tmp_path / "none2.csv")) == 1
    assert "无法对比" in capsys.readouterr().out


def test_parse_unknown_flag_raises() -> None:
    with pytest.raises(ValueError):
        parse_args(["app", "--nope"])


def test_parse_missing_value_raises() -> None:
    with pytest.raises(ValueError):
        parse_args(["app", "--trim", "--layer"])


def _fake_status(running: bool = True, total: float = 480.0) -> AgentStatus:
    status = AgentStatus(rule_id="doubao", name="豆包", vendor="ByteDance", running=running)
    if running:
        status.processes = [
            ProcessMatch(pid=101, name="Doubao.exe", memory_mb=300.0, private_mb=200.0),
            ProcessMatch(pid=102, name="helper.exe", memory_mb=180.0, private_mb=90.0),
        ]
        status.total_memory_mb = total
        status.total_private_mb = 290.0
    return status


def test_agent_dict_is_json_serializable() -> None:
    payload = {"agents": [_agent_dict(_fake_status())]}
    text = json.dumps(payload, ensure_ascii=False)
    assert "doubao" in text
    assert payload["agents"][0]["process_count"] == 2
    assert payload["agents"][0]["processes"][0]["pid"] == 101


def test_render_table_only_lists_running_agents() -> None:
    payload = {
        "scan_ms": 12.0,
        "agents": [_agent_dict(_fake_status()), _agent_dict(_fake_status(False))],
    }
    text = render_scan_table(payload)
    assert "豆包(doubao)" in text
    assert "运行中 1 个 Agent" in text
    assert "未运行：豆包" in text
    # 未运行的 Agent 不应出现在表格主体里（只在「未运行」那行出现一次）
    assert text.count("豆包") == 2


def test_render_table_columns_aligned() -> None:
    payload = {"scan_ms": 1.0, "agents": [_agent_dict(_fake_status())]}
    lines = [line for line in render_scan_table(payload).splitlines() if line][:3]
    widths = {_width(line) for line in lines}
    assert len(widths) == 1, f"列宽不一致：{[_width(line) for line in lines]}"


def test_render_table_includes_top_timing_stages() -> None:
    payload = {
        "scan_ms": 12.0,
        "agents": [_agent_dict(_fake_status())],
        "scan_timings": {
            "stages": {
                "enumerate": 2.0,
                "cmdline": 6.0,
                "match": 1.0,
                "memory": 2.0,
            }
        },
    }
    text = render_scan_table(payload)
    assert "耗时构成" in text
    assert "命令行 6.0 ms" in text, "表格要直接点出最贵的一段"


def test_width_counts_cjk_as_two() -> None:
    assert _width("ab") == 2
    assert _width("豆包") == 4


def test_build_plan_matches_agent_by_rule_id(monkeypatch, tmp_path) -> None:
    """--agent 必须按 id 匹配。

    曾经拿「显示名」去减 id：豆包 id=doubao、name=豆包，于是明明扫到了，
    却同时打印「指定 Agent：豆包」和「未匹配到：doubao」。
    """

    class _FakeScanner:
        def __init__(self, config) -> None:  # noqa: ANN001 - 模拟签名
            self.config = config

        def scan(self, rules):  # noqa: ANN001, ANN201
            return [_fake_status()]

    monkeypatch.setattr(cli, "AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    pids, options, notes = cli.build_cleanup_plan(config, {"agent": "doubao"})
    assert pids == [101, 102]
    assert options["process_working_set"] is True
    assert any("豆包" in note for note in notes)
    assert not any("未匹配到" in note for note in notes)


def test_build_plan_reports_unknown_agent(monkeypatch, tmp_path) -> None:
    class _FakeScanner:
        def __init__(self, config) -> None:  # noqa: ANN001
            self.config = config

        def scan(self, rules):  # noqa: ANN001, ANN201
            return [_fake_status()]

    monkeypatch.setattr(cli, "AgentScanner", _FakeScanner)
    config = Config(str(tmp_path / "config.json"))
    _pids, _options, notes = cli.build_cleanup_plan(config, {"agent": "nope"})
    assert any("未匹配到：nope" in note for note in notes)


def test_build_plan_rejects_bad_layer(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    with pytest.raises(ValueError):
        cli.build_cleanup_plan(config, {"layer": "l3"})


def test_sample_ms_override_is_clamped(tmp_path) -> None:
    """--sample-ms 是调参入口：越界夹取，非整数报错，默认跟随配置。"""
    config = Config(str(tmp_path / "config.json"))
    _pids, options, notes = cli.build_cleanup_plan(config, {"layer": "l1", "sample_ms": "900"})
    assert options["cost_sample_ms"] == 900
    assert any("900 ms" in note for note in notes)

    _pids, options, _notes = cli.build_cleanup_plan(config, {"layer": "l1", "sample_ms": "9999"})
    assert options["cost_sample_ms"] == 3000

    with pytest.raises(ValueError):
        cli.build_cleanup_plan(config, {"layer": "l1", "sample_ms": "abc"})


def test_parse_sample_ms_both_forms() -> None:
    assert parse_args(["app", "--trim", "--sample-ms", "500"])["values"]["sample_ms"] == "500"
    assert parse_args(["app", "--trim", "--sample-ms=500"])["values"]["sample_ms"] == "500"


def test_parse_export_history_with_and_without_path() -> None:
    parsed = parse_args(["app", "--export-history"])
    assert parsed["command"] == "export_history" and "path" not in parsed["values"]
    parsed = parse_args(["app", "--export-history", "D:\\out.csv"])
    assert parsed["values"]["path"] == "D:\\out.csv"


def test_export_history_writes_csv(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.add_history({"ts": 1_700_000_000, "scope": "选中清理", "freed": 42})
    target = tmp_path / "hist.csv"

    assert cli.run_export_history(config, str(target)) == 0
    text = target.read_text(encoding="utf-8-sig")
    assert "选中清理" in text and "42" in text


def test_export_history_without_records_is_noop(tmp_path, capsys) -> None:
    config = Config(str(tmp_path / "config.json"))
    target = tmp_path / "empty.csv"

    assert cli.run_export_history(config, str(target)) == 0
    assert not target.exists(), "没记录时不该写一个只有表头的文件"


def test_trim_json_dry_run_is_machine_readable(monkeypatch) -> None:
    """--trim --json 不清理，但要把计划和层级如实交出来。"""
    emitted = {}
    monkeypatch.setattr(
        cli,
        "build_cleanup_plan",
        lambda *a, **k: ([11, 22], {"system_cache_enabled": True}, ["层级：L2 系统缓存"]),
    )
    monkeypatch.setattr(cli, "_emit_json", lambda payload: emitted.update(payload))

    code = cli.run_trim(Config.__new__(Config), {"layer": "l2"}, apply=False, json_out=True)

    assert code == 0
    assert emitted["command"] == "trim"
    assert emitted["applied"] is False
    assert emitted["layer"] == "l2"
    assert emitted["pids"] == [11, 22]
    assert emitted["system_cache"] is True


def test_trim_json_apply_reports_cache_and_errors(monkeypatch) -> None:
    """真正的 L2 验证要看 system_actions / cache_freed_mb，而不是靠人读文字。"""
    from app.core.memory import CleanupResult

    emitted = {}
    result = CleanupResult(success=True, freed_mb=123.4, cache_freed_mb=100.0, reclaimed_mb=23.4)
    result.cleaned_processes = 2
    result.system_actions = ["Standby 列表"]
    result.errors = []
    result.duration_ms = 12.5

    monkeypatch.setattr(
        cli, "build_cleanup_plan", lambda *a, **k: ([11], {"system_cache_enabled": True}, [])
    )
    monkeypatch.setattr("app.core.memory.cleanup", lambda *a, **k: result)
    monkeypatch.setattr(cli, "_emit_json", lambda payload: emitted.update(payload))

    code = cli.run_trim(Config.__new__(Config), {"layer": "l2"}, apply=True, json_out=True)

    assert code == 0
    assert emitted["applied"] is True
    assert emitted["cache_freed_mb"] == 100.0
    assert emitted["system_actions"] == ["Standby 列表"]
