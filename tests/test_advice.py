"""清理建议：只依据带 60 秒回读的记录，样本不足不下结论。"""

from __future__ import annotations

from app.core.advice import LEVEL_HOT, LEVEL_WARM, build_advice, summary_text


def _record(ts: float, mb: float, freed: float, dropped: float, rule_id: str = "doubao") -> dict:
    return {
        "ts": ts,
        "freed": freed,
        "agents": [{"id": rule_id, "name": "豆包", "mb": mb, "procs": 1}],
        "settle": {
            "ref_ts": ts,
            "freed_mb": freed,
            "dropped_mb": dropped,
            "rebound_mb": max(0.0, freed - dropped),
            "agents": [{"id": rule_id, "name": "豆包", "dropped_mb": dropped}],
        },
    }


def test_hot_when_drop_rate_is_low() -> None:
    records = [_record(1, 400, 400, 100), _record(2, 400, 400, 60)]
    items = build_advice(records)
    assert len(items) == 1
    item = items[0]
    assert item.level == LEVEL_HOT
    assert item.cleanups == 2
    assert item.cleaned_mb == 800.0
    assert item.drop_pct == 20.0
    assert "20%" in item.text and "清了也白清" in item.text


def test_warm_between_thresholds() -> None:
    records = [_record(1, 400, 400, 240), _record(2, 400, 400, 240)]
    items = build_advice(records)
    assert [item.level for item in items] == [LEVEL_WARM]
    assert items[0].drop_pct == 60.0


def test_good_agent_is_not_reported() -> None:
    records = [_record(1, 400, 400, 360), _record(2, 400, 400, 380)]
    assert build_advice(records) == []


def test_needs_enough_samples() -> None:
    assert build_advice([_record(1, 800, 800, 100)]) == []
    items = build_advice([_record(1, 800, 800, 100)], min_samples=1)
    assert len(items) == 1


def test_needs_enough_cleaned_mb() -> None:
    records = [_record(1, 100, 100, 10), _record(2, 100, 100, 10)]
    assert build_advice(records) == []
    assert len(build_advice(records, min_cleaned_mb=150)) == 1


def test_records_without_settle_are_ignored() -> None:
    records = [{"ts": 1, "freed": 900, "agents": [{"id": "doubao", "name": "豆包", "mb": 900}]}]
    assert build_advice(records, min_samples=1) == []


def test_zero_freed_settle_is_ignored() -> None:
    record = _record(1, 900, 0, 0)
    assert build_advice([record, record], min_samples=1) == []


def test_sorted_by_wasted_mb() -> None:
    records = [
        _record(1, 500, 500, 100, "a"),
        _record(2, 500, 500, 100, "a"),
        _record(3, 900, 900, 600, "b"),
        _record(4, 900, 900, 600, "b"),
    ]
    items = build_advice(records)
    assert [item.rule_id for item in items] == ["a", "b"]


def test_summary_text_limits_lines() -> None:
    records = []
    for index, key in enumerate(("a", "b", "c")):
        records.extend([_record(index * 2 + 1, 500, 500, 100, key),
                        _record(index * 2 + 2, 500, 500, 120, key)])
    items = build_advice(records)
    text = summary_text(items, limit=2)
    assert len(text.splitlines()) == 2
    assert "「豆包」" in text
