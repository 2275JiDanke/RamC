"""规则排序：列表顺序就是匹配优先级，move_rule 只做相邻交换。"""

from __future__ import annotations

from app.core.config import Config


def test_move_up_and_down_persists(tmp_path) -> None:
    path = str(tmp_path / "config.json")
    config = Config(path)
    ids = [rule["id"] for rule in config.rules]
    second = ids[1]

    assert config.move_rule(second, -1)
    assert [rule["id"] for rule in config.rules][:2] == [second, ids[0]]

    reloaded = Config(path)
    assert [rule["id"] for rule in reloaded.rules][:2] == [second, ids[0]]

    assert reloaded.move_rule(second, 1)
    assert [rule["id"] for rule in reloaded.rules][:2] == [ids[0], second]


def test_move_at_edges_is_noop(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    ids = [rule["id"] for rule in config.rules]

    assert config.move_rule(ids[0], -1) is False
    assert config.move_rule(ids[-1], 1) is False
    assert [rule["id"] for rule in config.rules] == ids


def test_move_unknown_or_zero_delta_is_noop(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    ids = [rule["id"] for rule in config.rules]

    assert config.move_rule("no-such-rule", -1) is False
    assert config.move_rule(ids[1], 0) is False
    assert [rule["id"] for rule in config.rules] == ids


def test_reorder_rules_persists(tmp_path) -> None:
    path = str(tmp_path / "config.json")
    config = Config(path)
    ids = [rule["id"] for rule in config.rules]
    target = list(reversed(ids))

    assert config.reorder_rules(target)
    assert [rule["id"] for rule in config.rules] == target
    assert [rule["id"] for rule in Config(path).rules] == target


def test_reorder_rules_rejects_incomplete_or_unknown(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    ids = [rule["id"] for rule in config.rules]

    assert config.reorder_rules(ids[:-1]) is False
    assert config.reorder_rules(ids + ["extra"]) is False
    assert config.reorder_rules(ids[:-1] + [ids[0]]) is False
    assert [rule["id"] for rule in config.rules] == ids


def test_reorder_same_order_keeps_file_untouched(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.save()
    ids = [rule["id"] for rule in config.rules]
    before = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert config.reorder_rules(ids)
    assert (tmp_path / "config.json").read_text(encoding="utf-8") == before


def test_enabled_rules_follow_new_order(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    ids = [rule["id"] for rule in config.rules]
    config.move_rule(ids[-1], -1)

    enabled = [rule["id"] for rule in config.enabled_rules()]
    assert enabled[-2:] == [ids[-1], ids[-2]]
