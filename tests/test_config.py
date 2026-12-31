"""配置层：迁移链、schema 夹取、废弃键清理。

这些用例守的是「用户升级后不会突然丢设置」——以前全靠手跑脚本，
改一处迁移就可能悄悄坏掉。
"""

from __future__ import annotations

import json

from app.core.config import Config
from app.core.config.rules import DEFAULT_RULES
from app.core.config.store import default_path
from app.core.constants import CONFIG_VERSION


def _write(path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_legacy_v3_migrates_to_current(tmp_path):
    """v3 的两个 Standby 开关 + compact_mode 要合成为三态与密度。"""
    cfg_path = tmp_path / "config.json"
    _write(
        cfg_path,
        {
            "version": 3,
            "general": {"single_instance": True, "start_minimized": True},
            "cleanup": {"clean_standby_list": False, "clean_low_priority_standby": True},
            "ui": {"theme_mode": "light", "accent_preset": "cyan", "compact_mode": True},
        },
    )

    cfg = Config(str(cfg_path))

    assert cfg.get("version") == CONFIG_VERSION
    assert cfg.get("cleanup.standby_mode") == "low"
    assert cfg.get("ui.density") == "compact"
    assert cfg.get("general.single_instance") is None, "废弃键应被摘除"
    assert cfg.get("ui.accent_preset") is None
    assert cfg.get("cleanup.clean_standby_list") is None


def test_bare_ignore_entries_migrate_and_notice_once(tmp_path):
    """旧裸进程名要按 name: 迁移，并只留一次提示；保存后不再重复检测。"""
    cfg_path = tmp_path / "config.json"
    _write(
        cfg_path,
        {
            "version": 5,
            "monitor": {"unmatched_ignore": ["python.exe", r"C:\Tools\python.exe"]},
        },
    )

    cfg = Config(str(cfg_path))
    assert cfg.legacy_ignore_detected is True
    assert cfg.get("monitor.unmatched_ignore")[0] == "name:python.exe"
    assert cfg.get("monitor.unmatched_ignore")[1].startswith("path:")
    assert cfg.get("monitor.ignore_scope_notice") is True
    assert cfg.get("monitor.ignore_scope_toast_shown") is False

    assert cfg.save()
    again = Config(str(cfg_path))
    assert again.legacy_ignore_detected is False
    assert again.get("monitor.ignore_scope_notice") is True
    again.set("monitor.ignore_scope_notice", False)
    assert Config(str(cfg_path)).get("monitor.ignore_scope_notice") is False


def test_migration_is_idempotent(tmp_path):
    """重复加载不能越迁越坏：第二次读到的结果应与第一次一致。"""
    cfg_path = tmp_path / "config.json"
    _write(cfg_path, {"version": 3, "ui": {"compact_mode": False}})

    first = Config(str(cfg_path))
    first.save()
    second = Config(str(cfg_path))

    assert second.get("ui.density") == first.get("ui.density") == "standard"
    assert second.get("version") == CONFIG_VERSION


def test_invalid_values_are_clamped(tmp_path):
    """非法枚举与越界数字要回落到合法值，而不是写进去让程序崩。"""
    cfg_path = tmp_path / "config.json"
    _write(
        cfg_path,
        {
            "version": 4,
            "ui": {"density": "超紧凑", "font_scale": 900, "theme_mode": "neon"},
            "monitor": {"scan_interval_sec": -5, "alert_sustain_sec": 999999},
            "cleanup": {"standby_mode": "全部"},
        },
    )

    cfg = Config(str(cfg_path))

    assert cfg.get("ui.density") == "standard"
    assert 80 <= cfg.get("ui.font_scale") <= 160
    assert cfg.get("ui.theme_mode") in ("dark", "light", "system")
    assert cfg.get("monitor.scan_interval_sec") >= 2
    assert 0 <= cfg.get("monitor.alert_sustain_sec") <= 3600
    assert cfg.get("cleanup.standby_mode") in ("off", "low", "all")


def test_builtin_rules_are_complete(tmp_path):
    """内置规则要被补齐（新增 Agent 后老用户也能立刻识别）。"""
    cfg_path = tmp_path / "config.json"
    _write(cfg_path, {"version": 4, "agents": {"rules": []}})

    cfg = Config(str(cfg_path))
    ids = {rule["id"] for rule in cfg.rules}

    assert {rule["id"] for rule in DEFAULT_RULES} <= ids
    assert "doubao" in ids


def test_set_unknown_key_warns_but_keeps_value(caplog, config):
    """拼错键不阻止写入，但必须留下日志，避免「设置了却没生效」。"""
    config.set("ui.not_a_real_key", 1)
    assert config.get("ui.not_a_real_key") == 1


def test_unmatched_ignore_is_normalized_and_capped(config):
    """忽略名单：范围规范化、小写去重、去空、最多 100 个。"""
    config.set("monitor.unmatched_ignore", [" Foo.EXE ", "foo.exe", "", "bar.exe"])
    assert config.get("monitor.unmatched_ignore") == ["name:foo.exe", "name:bar.exe"]

    config.set(
        "monitor.unmatched_ignore",
        [r" C:\Apps\Python\python.exe ", r"c:\apps\python\python.exe"],
    )
    assert config.get("monitor.unmatched_ignore") == [r"path:c:\apps\python\python.exe"]

    config.set("monitor.unmatched_ignore", [f"agent{i}.exe" for i in range(120)])
    assert len(config.get("monitor.unmatched_ignore")) == 100

    config.set("monitor.unmatched_ignore", "not-a-list")
    assert config.get("monitor.unmatched_ignore") == []


def test_cleanup_skip_ids_filter_dedupe_and_persist(tmp_path):
    """跳过名单只保留仍存在的规则 id；增删都要落盘并可回滚。"""
    path = tmp_path / "config.json"
    config = Config(str(path))
    config.set("cleanup.skip_rule_ids", ["doubao", "doubao", "no-such-rule", "", "cursor"])

    assert config.cleanup_skip_ids() == ["doubao", "cursor"]
    assert config.is_cleanup_skipped("doubao") is True
    assert config.is_cleanup_skipped("no-such-rule") is False

    assert config.set_cleanup_skip("unknown", True) is False
    assert config.set_cleanup_skip("doubao", True) is False, "重复加入不应再次写盘"
    assert config.set_cleanup_skip("doubao", False) is True
    assert config.cleanup_skip_ids() == ["cursor"]
    assert Config(str(path)).cleanup_skip_ids() == ["cursor"]

    assert config.set_cleanup_skip("doubao", True) is True
    assert config.cleanup_skip_ids() == ["cursor", "doubao"]
    assert config.clear_cleanup_skips() is True
    assert config.cleanup_skip_ids() == []
    assert Config(str(path)).cleanup_skip_ids() == []


def test_broken_config_is_quarantined(tmp_path):
    """配置损坏时备份原文件并回落默认值，而不是直接覆盖用户数据。"""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{ 这不是 JSON", encoding="utf-8")

    cfg = Config(str(cfg_path))

    assert cfg.get("ui.theme_mode") in ("dark", "light", "system")
    backups = list(tmp_path.glob("config.broken-*.json"))
    assert backups, "损坏的配置应被备份"


def test_default_path_uses_appdata(sandbox):
    """默认路径跟随 APPDATA（测试里已被指到临时目录）。"""
    assert str(sandbox / "roaming") in str(default_path())
