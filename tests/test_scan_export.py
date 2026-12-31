"""扫描结果 CSV 导出：行结构、未运行 Agent、Excel 兼容性。

CSV 的价值全在「拿去二次处理」，所以这里重点验三件事：
  1. 一行一个进程，展开和未展开的 Agent 都能导出；
  2. 未运行的 Agent 也留一行（否则「谁没开」在表里看不出来）；
  3. 文件是 UTF-8 带 BOM，Excel 双击打开中文不乱码。
"""

from __future__ import annotations

import csv

from app.core.scan_export import (
    COLUMNS,
    default_path,
    rows_from_statuses,
    write_csv,
)
from app.core.scanner import AgentStatus, ProcessMatch


def _status(rule_id: str, name: str, procs: list[ProcessMatch]) -> AgentStatus:
    total = round(sum(p.memory_mb for p in procs), 1)
    private = round(sum(p.private_mb for p in procs), 1)
    return AgentStatus(
        rule_id=rule_id,
        name=name,
        running=bool(procs),
        processes=procs,
        total_memory_mb=total,
        total_private_mb=private,
        cpu_percent=sum(p.cpu_percent for p in procs),
    )


def test_rows_expand_processes_and_keep_idle_agents() -> None:
    statuses = [
        _status(
            "doubao",
            "豆包",
            [
                ProcessMatch(
                    pid=100,
                    name="Doubao.exe",
                    memory_mb=512.5,
                    private_mb=300.0,
                    cpu_percent=1.5,
                    cmdline="doubao.exe --flag",
                    can_clean=True,
                    match_reason="进程名 doubao.exe",
                ),
                ProcessMatch(
                    pid=101,
                    name="file_utils_host.exe",
                    memory_mb=64.0,
                    private_mb=20.0,
                    can_clean=False,
                    keep_hint="WebView 宿主",
                    match_reason="父进程 Doubao.exe",
                ),
            ],
        ),
        _status("cursor", "Cursor", []),
    ]
    rows = rows_from_statuses(statuses)
    assert len(rows) == 3  # 两个进程 + 一个未运行 Agent
    assert rows[0]["agent_id"] == "doubao" and rows[0]["pid"] == 100
    assert rows[0]["total_mb"] == "576.5"
    assert rows[1]["can_clean"] == "否" and rows[1]["keep_hint"] == "WebView 宿主"
    assert rows[2]["agent_id"] == "cursor"
    assert rows[2]["running"] == "否" and rows[2]["pid"] == ""


def test_write_csv_is_excel_friendly(tmp_path) -> None:
    rows = rows_from_statuses(
        [
            _status(
                "doubao",
                "豆包",
                [ProcessMatch(pid=1, name="Doubao.exe", memory_mb=10.0, private_mb=5.0)],
            )
        ]
    )
    target = tmp_path / "scan.csv"
    saved, error = write_csv(rows, target)
    assert error == "" and saved == target

    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # Excel 认这个 BOM

    with target.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames is not None
        assert len(reader.fieldnames) == len(COLUMNS)
        assert reader.fieldnames[0].startswith("agent_id（")
        records = list(reader)
    assert len(records) == 1
    assert records[0]["agent_name（Agent）"] == "豆包"
    assert records[0]["pid（PID）"] == "1"


def test_write_csv_without_cn_headers(tmp_path) -> None:
    target = tmp_path / "raw.csv"
    write_csv([], target, with_header_cn=False)
    first_line = target.read_text(encoding="utf-8-sig").splitlines()[0]
    assert first_line == ",".join(COLUMNS)


def test_default_path_uses_stamp() -> None:
    folder = default_path()
    assert folder.name.startswith("scan-") and folder.suffix == ".csv"
