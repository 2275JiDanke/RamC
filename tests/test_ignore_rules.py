"""忽略规则：三种范围的解析、规范化与匹配边界。"""

from __future__ import annotations

from app.core.ignore_rules import (
    KIND_CMDLINE,
    KIND_NAME,
    KIND_PATH,
    IgnoreRule,
    make_entry,
    normalize_entries,
    parse_entries,
)


def test_normalize_backward_compatible_bare_names():
    assert normalize_entries([" Foo.EXE ", "foo.exe", "", "bar.exe"]) == [
        "name:foo.exe",
        "name:bar.exe",
    ]


def test_path_entry_normalizes_case_and_slashes():
    entry = make_entry(KIND_PATH, r" C:\Apps\Python\python.exe ")
    assert entry == r"path:c:\apps\python\python.exe"
    rule = parse_entries([entry])[0]
    assert rule.matches("python.exe", r"c:\apps\python\python.exe", "")
    assert not rule.matches("python.exe", r"d:\apps\python\python.exe", "")


def test_name_and_cmdline_scope():
    name_rule = IgnoreRule(KIND_NAME, "python.exe")
    assert name_rule.matches("python.exe", r"c:\a\python.exe", "")
    assert not name_rule.matches("python3.exe", r"c:\a\python.exe", "")

    cmd_rule = IgnoreRule(KIND_CMDLINE, "my-agent serve")
    assert cmd_rule.matches("python.exe", r"c:\a\python.exe", "python MY-AGENT SERVE --port")
    assert not cmd_rule.matches("python.exe", r"c:\a\python.exe", "python train.py")


def test_parse_ignores_empty_and_preserves_order():
    rules = parse_entries(["", "name:A.exe", "path:C:\\B\\b.exe", "cmdline:serve"])
    assert [rule.kind for rule in rules] == [KIND_NAME, KIND_PATH, KIND_CMDLINE]
