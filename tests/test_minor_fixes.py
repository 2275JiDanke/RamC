"""轻微问题与一致性审查项 L1–L8 的回归测试。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QInputDialog, QMessageBox

from app.core import memory
from app.core.config.rules_store import ALERT_MB_MAX
from app.core.scanner import AgentStatus


# ---------------------------------------------------------------------------
# L1：__all__ 不再引用未导入名
# ---------------------------------------------------------------------------
def test_components_all_names_importable():
    import app.ui.components as components

    missing = [name for name in components.__all__ if not hasattr(components, name)]
    assert missing == []


# ---------------------------------------------------------------------------
# L2：alert_mb 上限统一
# ---------------------------------------------------------------------------
def test_alert_limit_bound_is_shared_across_ui(main_window, monkeypatch):
    assert ALERT_MB_MAX == 32768
    from app.ui.rule_dialog import RuleDialog

    assert RuleDialog().spin_limit.maximum() == ALERT_MB_MAX

    page = main_window.settings_page
    page._load_rules()
    seen: list[tuple[int, int]] = []

    def fake_get_int(*args):
        seen.append((args[-3], args[-2]))
        return 0, False

    monkeypatch.setattr(QInputDialog, "getInt", fake_get_int)
    page._on_rule_cell_double_clicked(0, 6)
    assert seen and seen[-1][1] == ALERT_MB_MAX

    dashboard = main_window.dashboard
    monkeypatch.setattr(
        QInputDialog, "getInt", lambda *args: (seen.append((args[-3], args[-2])), (0, False))[1]
    )
    status = AgentStatus(rule_id="doubao", name="豆包", running=True, total_memory_mb=100.0)
    dashboard._edit_agent_limit(status)
    assert seen[-1][1] == ALERT_MB_MAX


# ---------------------------------------------------------------------------
# L3 / L8：帮助页文案、顺序与边距
# ---------------------------------------------------------------------------
def test_help_html_has_no_markdown_backticks_and_matches_ui_definitions(config):
    from app.ui import tokens as tk
    from app.ui.dashboard import SORT_ITEMS
    from app.ui.help import build_help_html
    from app.ui.settings import RUN_SECTION_ORDER

    html = build_help_html(tk.Tokens(config), "9.9.9")
    assert "`" not in html
    assert "回弹 = 报告 − 实测" in html
    assert "六项" not in html and "七项" in html
    assert " / ".join(label for label, _key in SORT_ITEMS) in html
    assert "、".join(RUN_SECTION_ORDER) in html
    assert "监控与告警、清理策略、定时清理、扫描性能与备份" not in html


def test_help_page_margins_do_not_jump_on_theme_apply(config):
    from app.ui import tokens as tk
    from app.ui.help import HelpPage

    token = tk.Tokens(config)
    page = HelpPage(token)
    before = page.layout().contentsMargins()
    page.apply_theme()
    after = page.layout().contentsMargins()
    assert (before.left(), before.top(), before.right(), before.bottom()) == (
        after.left(),
        after.top(),
        after.right(),
        after.bottom(),
    )
    assert before.left() == token.sp(26) and before.top() == token.sp(16)


# ---------------------------------------------------------------------------
# L4：GetSystemFileCacheSize 失败时不调用 Set
# ---------------------------------------------------------------------------
def test_file_cache_cleanup_aborts_when_get_fails(monkeypatch):
    calls: list[str] = []

    class FakeKernel32:
        def GetSystemFileCacheSize(self, *_args):
            calls.append("get")
            return 0

        def SetSystemFileCacheSize(self, *_args):
            calls.append("set")
            return 1

    monkeypatch.setattr(memory, "IS_WINDOWS", True)
    monkeypatch.setattr(memory, "kernel32", FakeKernel32())
    ok, msg = memory.clean_system_file_cache()
    assert ok is False
    assert "GetSystemFileCacheSize" in msg
    assert calls == ["get"], "Get 失败后绝不能调用 SetSystemFileCacheSize"


# ---------------------------------------------------------------------------
# L5：自检脚本走正常退出路径
# ---------------------------------------------------------------------------
def test_selftest_uses_clean_quit_path():
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "selftest.py"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    assert "RuntimeError" not in output, output


# ---------------------------------------------------------------------------
# L6：导出 rules.json 覆盖前确认并备份
# ---------------------------------------------------------------------------
def test_export_rules_confirms_and_backs_up_existing_file(main_window, tmp_path, monkeypatch):
    page = main_window.settings_page
    target = tmp_path / "rules.json"
    target.write_text("ORIGINAL-CUSTOM-OVERRIDE", encoding="utf-8")
    main_window.config.rules_path = target
    messages: list[str] = []
    page.statusMessage.connect(messages.append)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page._export_rules()
    assert target.read_text(encoding="utf-8") == "ORIGINAL-CUSTOM-OVERRIDE"
    assert not target.with_name("rules.json.bak").exists()
    assert "取消" in messages[-1]

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page._export_rules()
    backup = target.with_name("rules.json.bak")
    assert backup.read_text(encoding="utf-8") == "ORIGINAL-CUSTOM-OVERRIDE"
    data = json.loads(target.read_text(encoding="utf-8"))
    assert isinstance(data.get("rules"), list) and data["rules"]
    assert "已导出" in messages[-1]


def test_export_rules_aborts_when_backup_fails(main_window, tmp_path, monkeypatch):
    page = main_window.settings_page
    target = tmp_path / "rules.json"
    target.write_text("ORIGINAL", encoding="utf-8")
    main_window.config.rules_path = target
    messages: list[str] = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(shutil, "copy2", lambda *_a, **_k: (_ for _ in ()).throw(OSError("denied")))
    page._export_rules()
    assert target.read_text(encoding="utf-8") == "ORIGINAL"
    assert "备份" in messages[-1] and "失败" in messages[-1]


# ---------------------------------------------------------------------------
# L7：拖放结果绝不再是 MoveAction（避免 Qt startDrag 的 clearOrRemove 删行）
# ---------------------------------------------------------------------------
def test_rule_drop_reports_copy_action_and_keeps_rows(main_window):
    page = main_window.settings_page
    page._load_rules()
    table = page.rules_table
    before = [rule["id"] for rule in main_window.config.rules]
    rows_before = table.rowCount()

    table.selectRow(1)
    mime = table.model().mimeData(
        [table.model().index(1, col) for col in range(table.columnCount())]
    )
    rect = table.visualRect(table.model().index(0, 0))
    event = QDropEvent(
        QPointF(rect.center()), Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    table.dropEvent(event)

    assert event.isAccepted()
    assert event.dropAction() == Qt.CopyAction, "返回 MoveAction 会让 startDrag 删掉选中行"
    assert table.rowCount() == rows_before
    after = [rule["id"] for rule in main_window.config.rules]
    assert after[0] == before[1] and after[1] == before[0] and len(after) == len(before)

    # 原地放下：不搬行也不接受（不能是 MoveAction）
    table.selectRow(0)
    mime2 = table.model().mimeData(
        [table.model().index(0, col) for col in range(table.columnCount())]
    )
    rect0 = table.visualRect(table.model().index(0, 0))
    noop = QDropEvent(
        QPointF(rect0.left() + 2, rect0.top() + 2),
        Qt.CopyAction | Qt.MoveAction,
        mime2,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    table.dropEvent(noop)
    assert not noop.isAccepted()
    assert table.rowCount() == rows_before
