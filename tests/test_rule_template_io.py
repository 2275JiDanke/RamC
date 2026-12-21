"""规则模板文件：只带匹配条件、导入不覆盖内置、重复条件要跳过。"""

from __future__ import annotations

import json

from app.core.rule_template_io import export_rules, load_rules, prepare_import


def test_export_and_load_round_trip_without_ids(tmp_path):
    rule = {
        "id": "custom_1",
        "name": "My Agent",
        "vendor": "Me",
        "process_names": ["MyAgent.EXE"],
        "cmdline_keywords": ["my-agent serve"],
        "include_children": False,
        "builtin": False,
    }
    target, error = export_rules([rule], tmp_path / "tpl.json")
    assert error == ""
    assert target is not None
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["schema"] == "ramc/rules-template"
    assert "id" not in payload["rules"][0]
    assert "builtin" not in payload["rules"][0]
    assert payload["rules"][0]["process_names"] == ["myagent.exe"]

    loaded, error = load_rules(target)
    assert error == ""
    assert loaded[0]["name"] == "My Agent"
    assert loaded[0]["include_children"] is False


def test_import_deduplicates_by_match_signature(tmp_path):
    existing = [
        {"id": "custom_old", "name": "Old", "process_names": ["agent.exe"]},
    ]
    imported = [
        {"name": "Same", "process_names": ["AGENT.EXE"]},
        {"name": "New", "cmdline_keywords": ["new-agent"]},
        {"name": "No Match", "process_names": []},
    ]
    fresh, skipped = prepare_import(existing, imported)
    assert skipped == 2, "重复条件与无匹配条件的条目都应跳过"
    assert len(fresh) == 1
    assert fresh[0]["name"] == "New"
    assert fresh[0]["id"].startswith("custom_tpl_")
    assert fresh[0]["builtin"] is False


def test_load_rejects_template_without_match_conditions(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"rules": [{"name": "空规则", "process_names": []}]}),
        encoding="utf-8",
    )
    loaded, error = load_rules(path)
    assert loaded == []
    assert "没有可导入" in error


def test_load_accepts_bare_rule_list(tmp_path):
    path = tmp_path / "list.json"
    path.write_text(
        json.dumps([{"name": "Agent", "process_names": ["agent.exe"]}]),
        encoding="utf-8",
    )
    loaded, error = load_rules(path)
    assert error == ""
    assert len(loaded) == 1
