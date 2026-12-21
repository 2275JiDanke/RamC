"""扫描对比：两份 CSV 的差值。

对比的价值在于回答「变化」，所以重点是：
  1. 双语表头能读回来（导出时列名带「（规则 id）」，不能指望原样匹配）；
  2. 没出现的 Agent 按 0 处理，新增与退出要能分开标注；
  3. 合计只在每个 Agent 上算一次，不能把每行的合计重复累加。
"""

from __future__ import annotations

import csv

from app.core.scan_diff import (
    AgentDiff,
    agent_totals,
    diff_scans,
    diff_totals,
    read_scan_csv,
    summarize,
)

HEADER = [
    "agent_id（规则 id）",
    "agent_name（名称）",
    "process_count（进程数）",
    "total_mb（合计 MB）",
    "private_mb（私有 MB）",
]


def _write(path, rows) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for row in rows:
            writer.writerow(row)


def test_read_accepts_bilingual_header(tmp_path) -> None:
    path = tmp_path / "scan.csv"
    _write(path, [["doubao", "豆包", 3, 900, 600], ["doubao", "豆包", 3, 900, 600]])
    rows, error = read_scan_csv(path)
    assert error == ""
    assert len(rows) == 2
    assert rows[0]["agent_name"] == "豆包"


def test_read_rejects_foreign_csv(tmp_path) -> None:
    path = tmp_path / "other.csv"
    path.write_text("name,value\nfoo,1\n", encoding="utf-8")
    rows, error = read_scan_csv(path)
    assert rows == []
    assert "表头不像扫描导出" in error


def test_agent_totals_counts_each_agent_once(tmp_path) -> None:
    path = tmp_path / "scan.csv"
    _write(path, [["doubao", "豆包", 3, 900, 600], ["ide", "IDE", 2, 500, 300]])
    totals = agent_totals(read_scan_csv(path)[0])
    assert totals["doubao"].total_mb == 900
    assert totals["doubao"].processes == 3
    assert len(totals) == 2


def test_diff_marks_new_and_gone(tmp_path) -> None:
    before = tmp_path / "before.csv"
    after = tmp_path / "after.csv"
    _write(before, [["ide", "IDE", 2, 500, 300], ["old", "旧工具", 1, 80, 40]])
    _write(after, [["ide", "IDE", 3, 1200, 800], ["new", "新工具", 1, 64, 32]])
    diffs, error = diff_scans(before, after)
    assert error == ""
    by_id = {item.agent_id: item for item in diffs}
    assert by_id["ide"].delta_mb == 700
    assert by_id["ide"].delta_processes == 1
    assert by_id["old"].is_gone
    assert by_id["new"].is_new
    # 增长最多的排最前
    assert diffs[0].agent_id == "ide"


def test_summarize_respects_threshold() -> None:
    diffs = [
        AgentDiff("a", "A", 100, 300, 60, 200, 1, 2),
        AgentDiff("b", "B", 200, 210, 150, 160, 2, 2),
    ]
    full = summarize(diffs)
    assert full["grew"] == 2
    assert full["delta_mb"] == 210
    only_big = summarize(diffs, 100)
    assert only_big["grew"] == 1
    assert only_big["delta_mb"] == 200


def test_diff_scans_reports_bad_file(tmp_path) -> None:
    good = tmp_path / "good.csv"
    _write(good, [["ide", "IDE", 1, 100, 60]])
    missing = tmp_path / "missing.csv"
    diffs, error = diff_scans(good, missing)
    assert diffs == []
    assert "missing.csv" in error


def test_diff_totals_keeps_zero_when_absent() -> None:
    diffs = diff_totals({}, {})
    assert diffs == []
