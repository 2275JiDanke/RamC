"""忽略名单模板的读写与合并规则。

重点不是「能写文件」，而是三个容易出事的边界：
  1. 路径级条目在导出后要规范化，否则同一路径大小写不同会被当成两条；
  2. 导入必须按「范围 + 值」去重，重复导入不能把名单翻倍；
  3. 100 条上限到了要明确报告丢弃数量，不能静默截断。
"""

from __future__ import annotations

import json

from app.core.ignore_rules import MAX_IGNORE_ENTRIES
from app.core.ignore_template_io import (
    SCHEMA,
    audit_entries,
    drop_stale_entries,
    export_entries,
    load_entries,
    merge_entries,
)


def test_export_and_load_roundtrip(tmp_path) -> None:
    target = tmp_path / "ignore.json"
    saved, error = export_entries(
        ["node.exe", r"C:\Apps\Python.exe", "cmdline:my-agent serve"], target
    )
    assert error == ""
    assert saved == target
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["schema"] == SCHEMA
    assert payload["count"] == 3
    # 裸进程名要补 name: 前缀，路径要 normcase
    assert payload["entries"][0] == "name:node.exe"
    assert payload["entries"][1] == r"path:c:\apps\python.exe"

    loaded, error = load_entries(target)
    assert error == ""
    assert loaded == payload["entries"]


def test_load_accepts_plain_list_and_rejects_garbage(tmp_path) -> None:
    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps(["Foo.exe", " bar.exe "]), encoding="utf-8")
    entries, error = load_entries(plain)
    assert error == "" and entries == ["name:foo.exe", "name:bar.exe"]

    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    entries, error = load_entries(broken)
    assert entries == [] and "读取失败" in error

    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"entries": []}), encoding="utf-8")
    entries, error = load_entries(wrong)
    assert entries == [] and "没有可导入" in error


def test_merge_dedupes_and_reports_counts() -> None:
    existing = ["name:node.exe", "path:c:\\apps\\python.exe"]
    merged, added, skipped, overflow = merge_entries(
        existing, ["NODE.EXE", r"C:\Apps\Python.exe", "cmdline:serve"]
    )
    assert merged == existing + ["cmdline:serve"]
    assert (added, skipped, overflow) == (1, 2, 0)


def test_merge_respects_limit_and_counts_overflow() -> None:
    existing = [f"name:host{i}.exe" for i in range(MAX_IGNORE_ENTRIES)]
    merged, added, skipped, overflow = merge_entries(existing, ["name:new.exe"])
    assert len(merged) == MAX_IGNORE_ENTRIES
    assert added == 0
    assert overflow == 1
    assert skipped == 0


def test_export_normalizes_before_writing(tmp_path) -> None:
    """导出的是「会被真正用到的规范条目」，不是原始输入。"""
    target = tmp_path / "ignore.json"
    export_entries(["Node.exe", "node.exe", ""], target)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["entries"] == ["name:node.exe"]
    assert payload["count"] == 1


def test_audit_separates_missing_paths_from_names() -> None:
    """跨机器导入时只有 path: 条目会失效，name/cmdline 不该被牵连。"""
    entries = [
        "name:node.exe",
        "cmdline:my-agent serve",
        r"path:c:\apps\python.exe",
        r"path:c:\gone\tool.exe",
    ]
    audit = audit_entries(
        entries, exists=lambda value: value.endswith(r"python.exe")
    )
    assert audit.total == 4
    assert (audit.names, audit.cmdlines, audit.paths) == (1, 1, 2)
    assert audit.stale_count == 1
    assert audit.missing == (r"path:c:\gone\tool.exe",)
    assert audit.usable_count == 3
    assert "1 条路径级条目在本机找不到文件" in audit.summary()


def test_audit_dedupes_before_counting() -> None:
    """同一路径大小写不同只算一条，否则摘要里的失效数会翻倍。"""
    audit = audit_entries(
        [r"path:C:\Apps\Python.exe", r"path:c:\apps\python.exe"], exists=lambda _p: False
    )
    assert audit.total == 1
    assert audit.stale_count == 1


def test_drop_stale_entries_keeps_everything_else() -> None:
    entries = [
        "name:node.exe",
        r"path:c:\apps\python.exe",
        "cmdline:serve",
    ]
    audit = audit_entries(entries, exists=lambda _value: False)
    kept = drop_stale_entries(entries, audit)
    assert kept == ["name:node.exe", "cmdline:serve"]
