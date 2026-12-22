"""AP73：全仓同类守卫与有界读取回归。

- PATH 裸 PowerShell / cmd / nvidia-smi 静态守卫；
- `QTimer.singleShot` 必须带上下文对象；
- `app/ui` 动态 QLabel 必须声明 `Qt.PlainText`；
- 生产代码不得直接 `json.loads(path.read_text())` / `json.load(handle)`；
- 安全敏感写入模块不得直接 `write_text` / `shutil.copy2` 跟随链接；
- 新增的有界 JSON 解析与拒绝预置链接写入的行为回归。
"""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
from typing import Iterable, List

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _iter_prod_py() -> Iterable[Path]:
    for base in ("app", "tools", "installer"):
        yield from sorted((ROOT / base).rglob("*.py"))
    yield ROOT / "main.py"


def _parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap73", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 静态守卫
# ---------------------------------------------------------------------------
def test_no_bare_powershell_or_known_tool_in_subprocess_calls():
    """禁止 PATH 搜索式裸调用 PowerShell / cmd / nvidia-smi。"""
    banned = {"powershell", "powershell.exe", "cmd", "cmd.exe", "nvidia-smi", "nvidia-smi.exe"}
    bad: List[str] = []
    subprocess_names = {"run", "Popen", "call", "check_call", "check_output", "system"}
    for path in _iter_prod_py():
        tree = _parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) not in subprocess_names:
                continue
            if not node.args:
                continue
            first = node.args[0]
            literal = ""
            if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
                head = first.elts[0]
                if isinstance(head, ast.Constant) and isinstance(head.value, str):
                    literal = head.value.strip().strip('"').lower()
            elif isinstance(first, ast.Constant) and isinstance(first.value, str):
                literal = first.value.strip().lower()
            if literal in banned or (
                literal.startswith(("powershell ", "cmd ", "nvidia-smi "))
            ):
                bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not bad, "发现裸工具名调用：" + ", ".join(bad)


def test_q_timer_single_shot_always_passes_context():
    bad: List[str] = []
    for path in _iter_prod_py():
        tree = _parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) != "singleShot":
                continue
            keywords = {kw.arg for kw in node.keywords}
            if len(node.args) < 3 and "context" not in keywords:
                bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not bad, "singleShot 缺少上下文对象：" + ", ".join(bad)


def test_dynamic_ui_labels_declare_plain_text():
    """app/ui 下动态 setText / 构造即动态的 self.QLabel 必须设为 PlainText。"""
    bad: List[str] = []
    for path in sorted((ROOT / "app" / "ui").rglob("*.py")):
        tree = _parse(path)
        labels = set()
        plain = set()
        dynamic_sets = set()
        dynamic_ctors = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if not (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        continue
                    if (
                        isinstance(node.value, ast.Call)
                        and _call_name(node.value) == "QLabel"
                    ):
                        labels.add(target.attr)
                        args = node.value.args
                        if args and not (
                            isinstance(args[0], ast.Constant)
                            and isinstance(args[0].value, str)
                        ):
                            dynamic_ctors.add(target.attr)
            if (
                isinstance(node, ast.Call)
                and _call_name(node) == "setTextFormat"
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Attribute)
                and isinstance(node.func.value.value, ast.Name)
                and node.func.value.value.id == "self"
                and node.args
                and "PlainText" in ast.unparse(node.args[0])
            ):
                plain.add(node.func.value.attr)
            if (
                isinstance(node, ast.Call)
                and _call_name(node) == "setText"
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Attribute)
                and isinstance(node.func.value.value, ast.Name)
                and node.func.value.value.id == "self"
                and node.args
                and not (
                    isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                )
            ):
                dynamic_sets.add(node.func.value.attr)
        missing = sorted(
            (dynamic_sets | dynamic_ctors) & labels - plain
        )
        if missing:
            bad.append(f"{path.relative_to(ROOT)}: {', '.join(missing)}")
    assert not bad, "动态 QLabel 未设置 PlainText：\n" + "\n".join(bad)


def test_production_json_file_reads_are_bounded():
    """禁止直接 json.loads(path.read_text()) / json.load(handle) 绕过 safe_json。"""
    bad: List[str] = []
    for path in _iter_prod_py():
        tree = _parse(path)
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) not in ("load", "loads"):
                continue
            func = node.func
            if not (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "json"
            ):
                continue
            segment = ast.get_source_segment(source, node) or ""
            if func.attr == "load" or any(
                token in segment
                for token in (".read_text(", ".read_bytes(", "open(")
            ):
                bad.append(f"{path.relative_to(ROOT)}:{node.lineno}: {segment[:60]}")
    assert not bad, "存在未走 safe_json 的直接文件 JSON 读取：\n" + "\n".join(bad)


def test_sensitive_write_modules_do_not_use_following_path_apis():
    """安装器 / 更新 / 备份 / 规则包 / 策略写入模块不得直接跟随路径写入或拷贝。"""
    sensitive = [
        "installer/setup_app.py",
        "app/core/update.py",
        "app/core/backup.py",
        "app/core/rule_pack.py",
        "app/core/policy.py",
    ]
    bad: List[str] = []
    for rel in sensitive:
        path = ROOT / rel
        tree = _parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in ("write_text", "write_bytes", "copy2", "copy"):
                bad.append(f"{rel}:{node.lineno}: {node.func.attr}")
    assert not bad, "敏感模块存在直接路径写入/拷贝：" + ", ".join(bad)


# ---------------------------------------------------------------------------
# 行为回归
# ---------------------------------------------------------------------------
def test_parse_json_text_bounds_size_and_depth():
    from app.core.safe_json import parse_json_text

    value, error = parse_json_text('{"a": 1}', max_bytes=64, max_depth=4)
    assert error == "" and value == {"a": 1}

    value, error = parse_json_text('{"a": "0123456789"}', max_bytes=8)
    assert value is None and "过大" in error

    deep = "[" * 40 + "]" * 40
    value, error = parse_json_text(deep, max_bytes=4096, max_depth=8)
    assert value is None and "嵌套" in error


def test_session_rejects_oversized_marker_as_corrupt(tmp_path, monkeypatch):
    from app import session

    marker = tmp_path / "session.json"
    marker.write_text(" " * (64 * 1024 + 1), encoding="utf-8")
    monkeypatch.setattr(session, "session_path", lambda: marker)
    info = session.read_stale()
    assert info is not None and info.get("corrupt") is True


def test_startup_logon_json_rejects_oversized_and_deep_payloads():
    from app.core.startup_items import parse_logon_tasks_json

    assert parse_logon_tasks_json("[" + " " * (2 * 1024 * 1024) + "]") == []
    deep = "[" * 20_000 + "]" * 20_000
    assert parse_logon_tasks_json(deep) == []
    rows = parse_logon_tasks_json('[{"name": "One", "path": "\\\\", "state": "Ready"}]')
    assert rows == [
        {"name": "One", "path": "\\", "state": "Ready", "actions": ""}
    ]


def test_history_store_skips_overlong_and_deep_lines(tmp_path):
    from app.core.history_store import HistoryStore

    path = tmp_path / "history.jsonl"
    valid = {"ts": "2026-12-20 10:00:00", "freed_mb": 12.5}
    deep = "[" * 20_000 + "]" * 20_000
    overlong = "x" * (64 * 1024 + 100)
    path.write_text(
        "\n".join([overlong, deep, json.dumps(valid)]) + "\n", encoding="utf-8"
    )
    store = HistoryStore(str(path))
    records = store.records()
    assert len(records) == 1 and records[0]["freed_mb"] == 12.5


def test_config_store_rejects_deep_and_oversized_files(tmp_path):
    from app.core.config import store

    deep = tmp_path / "deep.json"
    node: dict = {}
    cursor = node
    for _ in range(20):
        child: dict = {}
        cursor["child"] = child
        cursor = child
    deep.write_text(json.dumps(node), encoding="utf-8")
    data, error = store.load(deep)
    assert data is None and isinstance(error, ValueError) and "嵌套" in str(error)

    huge = tmp_path / "huge.json"
    huge.write_text(" " * (4 * 1024 * 1024 + 1), encoding="utf-8")
    data, error = store.load(huge)
    assert data is None and isinstance(error, ValueError) and "过大" in str(error)


def test_toast_labels_render_dynamic_text_as_plain_text(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget

    from app.ui.components.toast import Toast

    host = QWidget()
    qtbot.addWidget(host)
    toast = Toast(host)
    assert toast._text.textFormat() == Qt.PlainText
    assert toast._eyebrow.textFormat() == Qt.PlainText
    toast._set_front("<b>hello</b> & <i>x</i>", "info")
    assert toast._text.text() == "<b>hello</b> & <i>x</i>"


def test_update_staging_text_refuses_preplaced_target(tmp_path):
    from app.core import update

    target = tmp_path / "apply_update.ps1"
    target.write_text("ORIGINAL", encoding="utf-8")
    with pytest.raises(FileExistsError):
        update._write_new_staging_text(target, "NEW", "utf-8")
    assert target.read_text(encoding="utf-8") == "ORIGINAL"


def test_installer_write_log_refuses_reparse_path(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    target = tmp_path / "setup.log"
    target.write_text("ORIGINAL", encoding="utf-8-sig")
    monkeypatch.setattr(setup_app, "_has_reparse_component", lambda _p: True)
    setup_app._write_log(str(target), "SHOULD NOT WRITE")
    assert target.read_text(encoding="utf-8-sig") == "ORIGINAL"


def test_installer_entry_logs_unexpected_crash(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    log = tmp_path / "setup.log"

    def boom(_argv):
        raise RuntimeError("boom")

    monkeypatch.setattr(setup_app, "main", boom)
    with pytest.raises(RuntimeError):
        setup_app._entry(["--silent", "--log", str(log)])
    text = log.read_text(encoding="utf-8-sig")
    assert text.startswith("CRASH ")
    assert "RuntimeError: boom" in text


def test_installer_entry_falls_back_when_log_path_refused(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    log = tmp_path / "blocked" / "setup.log"
    monkeypatch.setattr(setup_app, "_known_folder_path", lambda _csidl: tmp_path)
    monkeypatch.setattr(setup_app, "_write_log", lambda _path, _message: None)

    def boom(_argv):
        raise ValueError("bad")

    monkeypatch.setattr(setup_app, "main", boom)
    with pytest.raises(ValueError):
        setup_app._entry(["--silent", "--log", str(log)])
    fallback = tmp_path / "RamC" / "setup-crash.log"
    text = fallback.read_text(encoding="utf-8-sig")
    assert text.startswith("CRASH ")
    assert "ValueError: bad" in text