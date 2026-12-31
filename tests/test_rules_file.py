"""rules.json 外置规则的用例。

重点不是「能读」，而是两条容易被忽略的契约：
  1. 坏文件不能让程序起不来；
  2. rules.json 不能悄悄写进 config.json —— 否则用户删掉文件也回不去。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import Config, rules_store
from app.core.config.rules import DEFAULT_RULES


def _write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _rules_by_id(config: Config) -> dict:
    return {rule["id"]: rule for rule in config.rules}


def test_rules_path_follows_config_dir(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.rules_path == tmp_path / "rules.json"


def test_missing_file_changes_nothing(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert len(config.rules) == len(DEFAULT_RULES)
    assert _rules_by_id(config)["doubao"]["enabled"] is True


def test_override_existing_rule(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    _write(
        config.rules_path,
        {"rules": [{"id": "doubao", "enabled": False, "include_children": False}]},
    )
    config = Config(str(tmp_path / "config.json"))
    doubao = _rules_by_id(config)["doubao"]
    assert doubao["enabled"] is False
    assert doubao["include_children"] is False
    # 没被改的字段保持内置值
    assert doubao["process_names"] == ["doubao.exe"]


def test_new_rule_appended_as_custom(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    _write(
        config.rules_path,
        {"rules": [{"id": "my-agent", "name": "自建", "process_names": ["my.exe"]}]},
    )
    config = Config(str(tmp_path / "config.json"))
    custom = _rules_by_id(config)["my-agent"]
    assert custom["builtin"] is False
    assert len(config.rules) == len(DEFAULT_RULES) + 1


def test_broken_file_is_ignored(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.rules_path.write_text("{not json", encoding="utf-8")
    reloaded = Config(str(tmp_path / "config.json"))
    assert len(reloaded.rules) == len(DEFAULT_RULES)


def test_wrong_shape_is_ignored(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    _write(config.rules_path, {"rules": {"id": "doubao"}})
    assert len(Config(str(tmp_path / "config.json")).rules) == len(DEFAULT_RULES)


def test_rule_without_id_is_skipped(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    _write(config.rules_path, {"rules": [{"name": "没有 id"}, {"id": "x-agent"}]})
    ids = _rules_by_id(Config(str(tmp_path / "config.json")))
    assert "x-agent" in ids
    assert not any(rule.get("name") == "没有 id" for rule in ids.values())


def test_file_overrides_are_not_saved_into_config(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    Config(str(config_path)).save()
    _write(
        tmp_path / "rules.json",
        {
            "rules": [
                {"id": "doubao", "enabled": False},
                {"id": "ephemeral", "name": "临时", "process_names": ["tmp.exe"]},
            ]
        },
    )
    config = Config(str(config_path))
    assert _rules_by_id(config)["doubao"]["enabled"] is False
    assert "ephemeral" in _rules_by_id(config)

    config.save()
    on_disk = json.loads(config_path.read_text(encoding="utf-8"))["agents"]["rules"]
    disk_ids = {rule["id"] for rule in on_disk}
    assert "ephemeral" not in disk_ids
    assert next(rule for rule in on_disk if rule["id"] == "doubao")["enabled"] is True
    # 内存里仍然是覆盖后的状态（保存不应该把当前生效值改回去）
    assert _rules_by_id(config)["doubao"]["enabled"] is False


def test_deleting_file_reverts(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    Config(str(config_path)).save()
    rules_file = tmp_path / "rules.json"
    _write(rules_file, {"rules": [{"id": "doubao", "enabled": False}]})
    assert _rules_by_id(Config(str(config_path)))["doubao"]["enabled"] is False
    rules_file.unlink()
    assert _rules_by_id(Config(str(config_path)))["doubao"]["enabled"] is True


def test_export_writes_all_rules(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    target = tmp_path / "exported.json"
    assert config.export_rules(str(target)) == target
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert len(payload["rules"]) == len(config.rules)
    assert payload["rules"][0]["id"]


def test_rules_file_can_override_alert_mb(tmp_path: Path) -> None:
    """rules.json 覆盖层要认单 Agent 限值；导出再重载不能把它丢掉。"""
    config = Config(str(tmp_path / "config.json"))
    _write(
        config.rules_path,
        {"rules": [{"id": "doubao", "alert_mb": 2048}, {"id": "cursor", "alert_mb": -5}]},
    )
    reloaded = Config(str(tmp_path / "config.json"))
    by_id = _rules_by_id(reloaded)
    assert by_id["doubao"]["alert_mb"] == 2048
    assert by_id["cursor"]["alert_mb"] == 0, "负数钳到 0（跟随默认）"


def test_rules_file_alert_mb_invalid_is_ignored(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    _write(config.rules_path, {"rules": [{"id": "doubao", "alert_mb": "not-a-number"}]})
    assert _rules_by_id(Config(str(tmp_path / "config.json")))["doubao"].get("alert_mb", 0) == 0


def test_export_rules_then_reload_keeps_alert_mb(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    rule_id = config.rules[0]["id"]
    assert config.update_rule(rule_id, {"alert_mb": 1500})
    exported = config.export_rules()
    assert exported is not None
    data = json.loads(Path(exported).read_text(encoding="utf-8"))
    saved = next(rule for rule in data["rules"] if rule["id"] == rule_id)
    assert saved["alert_mb"] == 1500
    # 模拟用户把导出的 rules.json 当覆盖层放回去重载
    _write(config.rules_path, {"rules": [{"id": rule_id, "alert_mb": 1500}]})
    assert _rules_by_id(Config(str(tmp_path / "config.json")))[rule_id]["alert_mb"] == 1500


def test_export_target_dir_is_created(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    target = tmp_path / "nested" / "rules.json"
    assert config.export_rules(str(target)) == target
    assert target.exists()


def test_string_keywords_are_normalized(tmp_path: Path) -> None:
    """单个字符串写成 "only.exe" 也要当列表用——手写 JSON 时很容易漏方括号。"""
    rules_file = tmp_path / "rules.json"
    _write(rules_file, {"rules": [{"id": "x", "process_names": "only.exe"}]})
    rules, error = rules_store.load(rules_file)
    assert error == ""
    assert rules[0]["process_names"] == ["only.exe"]


def test_reload_keeps_unsaved_config_changes(tmp_path: Path) -> None:
    """点「重载 rules.json」不能回滚别的分组里的未落盘改动。

    旧实现 `self.data = self._load()` 会整份重读 config.json：设置页数值框有
    400 ms 合并写盘窗口，用户在这个窗口里点重载，刚调的扫描间隔就没了。
    """
    config_path = tmp_path / "config.json"
    Config(str(config_path)).save()
    config = Config(str(config_path))

    config.set("monitor.scan_interval_sec", 33, autosave=False)  # 尚未落盘
    _write(tmp_path / "rules.json", {"rules": [{"id": "doubao", "include_children": False}]})

    assert config.reload_rules_file() == ""
    assert config.get("monitor.scan_interval_sec") == 33, "重载规则不该动别的分组"
    assert _rules_by_id(config)["doubao"]["include_children"] is False


def test_reload_reports_broken_file(tmp_path: Path) -> None:
    """坏文件被整份忽略时必须回报错误，否则界面会显示「已重载 N 条规则」。"""
    config = Config(str(tmp_path / "config.json"))
    config.rules_path.write_text("{ 坏掉的 JSON", encoding="utf-8")
    error = config.reload_rules_file()
    assert error, "坏文件应返回错误说明"
    assert len(config.rules) == len(DEFAULT_RULES)
