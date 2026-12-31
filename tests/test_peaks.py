"""会话峰值持久化的用例。

原则只有一条：只认真见过的数据。文件坏了当空、值不合理丢弃、
过期条目过期就算——绝不能让界面显示一个凭空的「峰值」。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from app.core import peaks


def test_roundtrip_keeps_values(tmp_path):
    target = tmp_path / "peaks.json"
    saved = peaks.save(
        str(target),
        {"doubao": (1247.2, 1_700_000_000), "cursor": (0.0, 1_700_000_000)},
        now=1_700_000_000,
    )

    assert saved == str(target)
    data = json.loads(Path(target).read_text(encoding="utf-8"))
    assert data["peaks"]["doubao"]["mb"] == 1247.2
    assert "cursor" not in data["peaks"], "0 MB 不是峰值，不该写进去"

    loaded = peaks.load(str(target), now=1_700_000_100)
    assert loaded["doubao"][0] == 1247.2
    assert loaded["doubao"][1] == 1_700_000_000

    # 再次保存不能把 ts 刷成「现在」，否则 14 天 TTL 永远不会生效
    peaks.save(str(target), loaded, now=1_800_000_000)
    again = json.loads(Path(target).read_text(encoding="utf-8"))
    assert again["peaks"]["doubao"]["ts"] == 1_700_000_000


def test_missing_file_is_empty(tmp_path):
    assert peaks.load(str(tmp_path / "nope.json")) == {}
    data, error = peaks.load_with_error(str(tmp_path / "nope.json"))
    assert data == {} and error is None, "文件不存在是正常首启，不该报警"


def test_broken_file_is_ignored(tmp_path):
    target = tmp_path / "peaks.json"
    target.write_text("{not json", encoding="utf-8")
    data, error = peaks.load_with_error(str(target))
    assert data == {}
    assert error and "读取失败" in error, "坏文件要能报告给界面，而不是只写日志"

    target.write_text(json.dumps({"peaks": ["wrong"]}), encoding="utf-8")
    assert peaks.load(str(target)) == {}


def test_stale_and_invalid_entries_are_dropped(tmp_path):
    target = tmp_path / "peaks.json"
    now = time.time()
    target.write_text(
        json.dumps(
            {
                "peaks": {
                    "fresh": {"mb": 900, "ts": now - 3600},
                    "stale": {"mb": 5000, "ts": now - peaks.MAX_AGE_DAYS * 86400 - 60},
                    "zero": {"mb": 0, "ts": now},
                    "bad": {"mb": "很多", "ts": now},
                    "nested": 3,
                }
            }
        ),
        encoding="utf-8",
    )

    loaded = peaks.load(str(target), now=now)

    assert set(loaded) == {"fresh"}, "过期、零值、脏数据都不能留下"


def test_save_without_peaks_writes_nothing(tmp_path):
    target = tmp_path / "peaks.json"
    assert peaks.save(str(target), {}) is None
    assert not target.exists()
