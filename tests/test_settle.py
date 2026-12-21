"""清理后回读：报告值 vs 实测回落。

核心是口径：逐 Agent 取非负减量再求和，避免「一个退出、一个暴涨」互相抵消；
回读只作为附注挂在原记录上，绝不改写历史里的 `freed`。
"""

from __future__ import annotations

import json

from app.core.config import Config
from app.core.history_store import history_csv
from app.core.settle import SettleStore, measure


def test_measure_counts_drop_per_agent() -> None:
    result = measure(
        1000.0,
        {"doubao": 500.0, "cursor": 100.0},
        {"doubao": 200.0, "cursor": 100.0},
        {"doubao": "豆包"},
        freed_mb=400.0,
    )
    assert result.dropped_mb == 300
    assert result.rebound_mb == 100
    assert result.before_mb == 600 and result.after_mb == 300
    assert [row["id"] for row in result.agents] == ["doubao"]


def test_measure_ignores_growth_and_exit() -> None:
    """A 涨了、B 退出：A 的增长不能抵消 B 的回落，退出按 0 计。"""
    result = measure(
        1.0, {"a": 100.0, "b": 200.0}, {"a": 300.0}, freed_mb=150.0
    )
    assert result.dropped_mb == 200
    assert result.rebound_mb == 0
    assert result.summary.startswith("60 秒后实测回落 200 MB")


def test_summary_mentions_rebound_only_when_positive() -> None:
    quiet = measure(1.0, {"a": 200.0}, {"a": 100.0}, freed_mb=100.0)
    assert "回弹" not in quiet.summary
    lossy = measure(1.0, {"a": 200.0}, {"a": 180.0}, freed_mb=100.0)
    assert "回弹 80 MB" in lossy.summary


def test_store_roundtrip_and_dedupe(tmp_path) -> None:
    store = SettleStore(str(tmp_path / "settles.json"))
    first = measure(10.0, {"a": 100.0}, {"a": 40.0}, freed_mb=60.0)
    assert store.put(first)
    assert store.put(first), "同一时间戳重复写入应覆盖而不是追加"
    assert len(store.load()) == 1
    assert store.load()[0]["dropped_mb"] == 60


def test_store_tolerates_broken_file(tmp_path) -> None:
    path = tmp_path / "settles.json"
    path.write_text("{not json", encoding="utf-8")
    assert SettleStore(str(path)).load() == []


def test_store_keeps_latest_records(tmp_path) -> None:
    store = SettleStore(str(tmp_path / "settles.json"), max_records=3)
    for index in range(5):
        store.put(measure(float(index), {"a": 10.0}, {"a": 0.0}, freed_mb=10.0))
    rows = store.load()
    assert len(rows) == 3
    assert [float(row["ref_ts"]) for row in rows] == [2.0, 3.0, 4.0]


def test_config_history_attaches_settle(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.add_history({"ts": 1_700_000_000.5, "freed": 400.0, "scope": "一键优化"})
    result = measure(
        1_700_000_000.5, {"doubao": 500.0}, {"doubao": 200.0}, {"doubao": "豆包"}, 400.0
    )
    assert config.settle_store.put(result)
    record = config.history()[0]
    assert record["settle"]["dropped_mb"] == 300
    assert record["freed"] == 400, "原记录的报告值不允许被回读改写"


def test_history_csv_has_settle_column(tmp_path) -> None:
    record = {
        "ts": 1_700_000_000,
        "freed": 400.0,
        "settle": {"dropped_mb": 300.0, "freed_mb": 400.0, "rebound_mb": 100.0},
    }
    text = history_csv([record])
    header = text.splitlines()[0]
    assert "60 秒实测(MB)" in header
    assert "300.0" in text.splitlines()[1]

    plain = history_csv([{"ts": 1, "freed": 10.0}]).splitlines()
    assert plain[1].endswith(",,"), "没有回读结果时列留空，不写 0"


def test_settle_store_file_shape(tmp_path) -> None:
    store = SettleStore(str(tmp_path / "settles.json"))
    store.put(measure(5.0, {"a": 100.0}, {"a": 50.0}, freed_mb=50.0))
    payload = json.loads((tmp_path / "settles.json").read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["records"][0]["dropped_mb"] == 50
