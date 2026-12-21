"""AP58：审计报告 P1 第 13 项回归测试（配置 / 备份健壮性）。

- schema._coerce_number：NaN / Infinity / 超大数回落默认值；
- migrations._sync_builtin_rules：agents 非 dict / rules 非 list 时不再崩溃；
- backup._summary：捕获 OverflowError、拒绝非有限与超出 localtime 范围的 created_at；
- backup.restore_backup：遗留裸数组 rules.json 恢复后封装为 {"rules": [...]}。
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from app.core import backup
from app.core.config import Config, migrations
from app.core.config.rules import DEFAULT_RULES
from app.core.config.schema import DEFAULTS, coerce_value
from app.core.constants import CONFIG_VERSION


# ---------------------------------------------------------------------------
# schema.py（F-3d4964d028）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [float("nan"), float("inf"), float("-inf"), "nan", "Infinity", 10**400, None],
)
def test_coerce_number_non_finite_or_huge_falls_back_to_default(bad: object) -> None:
    default = DEFAULTS["cleanup"]["cost_sample_ms"]
    assert coerce_value("cleanup.cost_sample_ms", bad, default) == default
    # 正常数值与越界夹取不受影响
    assert coerce_value("cleanup.cost_sample_ms", "600", default) == 600
    assert coerce_value("cleanup.cost_sample_ms", -1, default) == 0


# ---------------------------------------------------------------------------
# migrations.py（F-dc49b4132b）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_agents", ["oops", [], None, 123])
def test_sync_builtin_rules_resets_non_dict_agents(bad_agents: object) -> None:
    data = {"agents": bad_agents}
    changed = migrations._sync_builtin_rules(data)
    assert changed is True
    assert isinstance(data["agents"], dict)
    assert isinstance(data["agents"]["rules"], list)
    ids = {rule["id"] for rule in data["agents"]["rules"]}
    assert {rule["id"] for rule in DEFAULT_RULES} <= ids


def test_config_loader_survives_non_dict_agents(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"version": CONFIG_VERSION, "agents": "bad"}), encoding="utf-8"
    )
    cfg = Config(str(cfg_path))
    assert isinstance(cfg.get("agents.rules"), list)
    assert {r["id"] for r in cfg.get("agents.rules")} >= {r["id"] for r in DEFAULT_RULES}


# ---------------------------------------------------------------------------
# backup.py（F-321f0590d2 / F-24a0787411）
# ---------------------------------------------------------------------------
def _write_archive(path: Path, manifest: dict, rules: object = None) -> None:
    with zipfile.ZipFile(path, "w") as handle:
        # allow_nan=True 保留 Inf/NaN 字面量，模拟恶意/损坏清单
        handle.writestr("backup.json", json.dumps(manifest, allow_nan=True))
        handle.writestr("config.json", "{}")
        if rules is not None:
            handle.writestr("rules.json", json.dumps(rules))


@pytest.mark.parametrize(
    "manifest",
    [
        {"format": 1, "rules_count": 0, "created_at": float("inf")},
        {"format": 1, "rules_count": 0, "created_at": float("nan")},
        {"format": 1, "rules_count": 0, "created_at": 1e300},
        {"format": 1, "rules_count": 0, "created_at": 10**400},
        {"format": 1, "rules_count": 0, "config_version": 1e400},
        {"format": 1, "rules_count": -1, "created_at": 0},
    ],
)
def test_inspect_backup_rejects_non_finite_or_out_of_range_manifest(
    tmp_path: Path, manifest: dict
) -> None:
    archive = tmp_path / "bad.zip"
    _write_archive(archive, manifest)
    with pytest.raises(backup.BackupError):
        backup.inspect_backup(archive)


def test_created_text_survives_invalid_timestamp() -> None:
    info = backup.BackupInfo("1.0", 1, float("inf"), 0, False)
    assert info.created_text() == "时间未知"


def test_restore_legacy_bare_array_rules_writes_object_format(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    rules = tmp_path / "rules.json"
    config.write_text(json.dumps({"theme": "light"}), encoding="utf-8")
    rules.write_text(json.dumps([{"id": "old", "name": "旧格式"}]), encoding="utf-8")
    archive = tmp_path / "legacy.zip"
    backup.create_backup(config, rules, archive, "0.43.0", 10)

    rules.write_text(json.dumps({"rules": [{"id": "new"}]}), encoding="utf-8")
    info, _backup_dir = backup.restore_backup(archive, config, rules, stamp="legacy")
    assert info.rules_count == 1

    restored = json.loads(rules.read_text(encoding="utf-8"))
    assert isinstance(restored, dict)
    assert restored == {"rules": [{"id": "old", "name": "旧格式"}]}


def test_restore_legacy_bare_array_archive_built_by_old_version(tmp_path: Path) -> None:
    # 直接构造历史备份（旧版本打包的裸数组），不依赖 create_backup 的当前行为
    config = tmp_path / "config.json"
    rules = tmp_path / "rules.json"
    archive = tmp_path / "old-backup.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr(
            "backup.json",
            json.dumps(
                {
                    "format": 1,
                    "app_version": "0.42.0",
                    "config_version": 10,
                    "created_at": 1700000000,
                    "rules_count": 2,
                    "has_rules": True,
                }
            ),
        )
        handle.writestr("config.json", json.dumps({"theme": "dark"}))
        handle.writestr("rules.json", json.dumps([{"id": "a"}, {"id": "b"}]))

    info, _backup_dir = backup.restore_backup(archive, config, rules, stamp="old")
    assert info.rules_count == 2
    restored = json.loads(rules.read_text(encoding="utf-8"))
    assert restored == {"rules": [{"id": "a"}, {"id": "b"}]}