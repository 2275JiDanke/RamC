"""v0.63.2 / AP47：清理页 / 说明页 Aui clean 重建、零版本记录与英文补全回归测试。"""

from __future__ import annotations

import re

import pytest
from PySide6.QtWidgets import (
    QAbstractButton,
    QGroupBox,
    QLabel,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from app.core import i18n
from app.core.startup_items import StartupItem, StartupScan
from app.ui import tokens as tk
from app.ui.accessibility import apply_ui_support
from app.ui.i18n_ui import translate_widget_tree

_CJK = re.compile(r"[\u4e00-\u9fff]")


@pytest.fixture(autouse=True)
def _restore_language():
    yield
    i18n.set_language("zh-CN")


class _StubStartup:
    def scan(self, include_tasks: bool = True) -> StartupScan:
        return StartupScan(
            items=[
                StartupItem(
                    id="run:on",
                    source="run_hkcu",
                    source_label="注册表 Run（当前用户）",
                    name="EnabledApp",
                    command="enabled.exe --tray",
                    location="HKCU\\Run",
                    enabled=True,
                    can_toggle=True,
                ),
                StartupItem(
                    id="task:ro",
                    source="task",
                    source_label="登录任务（任务计划程序）",
                    name="ReadonlyTask",
                    command="job.exe",
                    location="\\",
                    enabled=True,
                    can_toggle=False,
                    note="状态：Ready · 任务计划程序只读",
                ),
            ],
            warnings=[],
        )


def _texts(root: QWidget):
    out = []
    for widget in [root] + root.findChildren(QWidget):
        if isinstance(widget, (QLabel, QAbstractButton)):
            out.append(widget.text())
        elif isinstance(widget, QGroupBox):
            out.append(widget.title())
        elif isinstance(widget, QTreeWidget):
            header = widget.headerItem()
            if header is not None:
                out.extend(header.text(i) for i in range(widget.columnCount()))
    return [t for t in out if t and _CJK.search(t)]


def test_help_removes_version_history_and_has_full_english_manual():
    from app.ui.help import build_help_html
    from app.ui.help_i18n import build_help_html_en

    token = tk.current()
    zh = build_help_html(token, "0.63.1")
    assert "版本记录" not in zh
    assert "0.63.1" not in zh
    assert "回弹 = 报告 − 实测" in zh

    en = build_help_html_en(token)
    assert not _CJK.search(en)
    assert "Quick start" in en
    assert "0.63.1" not in en
    assert "版本记录" not in en


def test_help_page_browser_fills_viewport_and_live_pill_retranslates(qtbot, config):
    from app.ui.components.glass import ConsoleHeader, LivePill
    from app.ui.help import HelpPage

    page = HelpPage(tk.current())
    qtbot.addWidget(page)
    page.resize(1280, 860)
    page.show()
    qtbot.wait(60)
    assert page.browser.height() > 420, f"帮助正文高度过小：{page.browser.height()}"

    header = ConsoleHeader(
        "磁盘清理", "只读扫描", status_text="只读扫描 · 可恢复", status_tone="paused"
    )
    qtbot.addWidget(header)
    assert isinstance(header.status_pill, LivePill)
    i18n.set_language("en")
    assert translate_widget_tree(header) > 0
    assert header.title.text() == "Disk Cleanup"
    assert header.status_pill._text == "Read-only scan · Recoverable"
    assert header.status_pill.width() > 100


def test_disk_page_aui_clean_structure(qtbot, config):
    from app.ui.components import ConsoleHeader
    from app.ui.disk_page import DiskPage

    page = DiskPage(config)
    qtbot.addWidget(page)
    assert isinstance(page.header, ConsoleHeader)
    assert page.header.title.text() == "磁盘清理"
    assert page.header.status_pill.isVisibleTo(page)
    assert page.lbl_scan_chip.height() == page.lbl_scan_chip.minimumHeight() == 24
    assert page.lbl_scan_chip.text() == "尚未扫描"
    assert page.lbl_category_count.height() == 24
    assert page.btn_clean.objectName() == "Danger"
    assert page.btn_clean.maximumHeight() == 32
    assert page.tree.columnCount() == 5

    page.apply_theme()
    assert page.lbl_scan_chip.height() == 24
    assert page.btn_clean.maximumHeight() == 32


def test_english_pages_have_no_cjk(qtbot, config):
    from app.ui.disk_page import DiskPage
    from app.ui.help import HelpPage
    from app.ui.history import HistoryPage
    from app.ui.startup_page import StartupPage

    config.set("ui.language", "en")
    i18n.set_language("en")
    tk.set_current(tk.Tokens(config))

    pages = [
        HelpPage(tk.current()),
        DiskPage(config),
        HistoryPage(config),
        StartupPage(_StubStartup()),
    ]
    for page in pages:
        qtbot.addWidget(page)
        apply_ui_support(page)
        assert _texts(page) == [], f"{type(page).__name__} 仍残留中文：{_texts(page)[:3]}"


def test_translate_tree_headers_items_and_tabs(qtbot):
    tab = QTabWidget()
    qtbot.addWidget(tab)
    tab.addTab(QWidget(), "磁盘清理")
    tree = QTreeWidget()
    tree.setColumnCount(2)
    tree.setHeaderLabels(["类别", "状态"])
    row = QTreeWidgetItem(["已启用", "值"])
    row.setToolTip(0, "该项会随系统登录自动启动")
    tree.addTopLevelItem(row)
    tab.addTab(tree, "启动项")

    i18n.set_language("en")
    assert translate_widget_tree(tab) > 0
    assert tab.tabText(0) == "Disk Cleanup"
    assert tree.headerItem().text(0) == "Category"
    assert row.text(0) == "Enabled"
    assert row.toolTip(0) == "Starts automatically at sign-in"


def test_catalog_f_shard_is_complete_and_unique():
    from app.core.i18n_catalog import CATALOG
    from app.core.i18n_catalog_ui_f import ROWS

    seen = set()
    for row in ROWS:
        assert len(row) == 4
        assert all(isinstance(v, str) and v.strip() for v in row)
        assert row[0] not in seen, f"新旧分片重复键：{row[0]}"
        seen.add(row[0])
        assert not _CJK.search(row[2]), f"英文译文仍含中文：{row[0]} -> {row[2]}"
        assert row[0] in CATALOG

    assert CATALOG["清理总览"]["en"] == "Cleanup overview"
    assert CATALOG["统计范围：全部记录 · {count} 次"]["en"].startswith("Scope: all records")
