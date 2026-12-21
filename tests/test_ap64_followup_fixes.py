"""AP64：运行期语言切换、动态外部文本纯文本加固与后台扫描线程收尾回归。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import List

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from app.core import i18n
from app.core.config import Config
from app.core.disk_clean import DiskCleanScanner, DiskScan
from app.core.format import fmt_bytes, fmt_mb
from app.core.llm import GpuInfo, LlmSnapshot, LoadedModel, ProviderState
from app.core.scanner import AgentScanner, ProcessMatch
from app.core.startup_items import StartupManager, StartupScan
from app.ui.async_bridge import emit_if_alive
from app.ui.disk_page import DiskPage
from app.ui.i18n_ui import translate_widget_tree
from app.ui.settings import SettingsPage
from app.ui.startup_page import StartupPage
from app.ui.tray_controller import TrayController


@pytest.fixture(autouse=True)
def _restore_i18n():
    i18n.reset()
    yield
    i18n.reset()


# ----------------------------------------------------------------------
# 1. 运行期语言切换：动态文案保护 + 各页面重译 + 托盘重译
# ----------------------------------------------------------------------
def test_dynamic_label_and_button_are_not_rolled_back(qapp):
    i18n.set_language("zh-CN")
    root = QWidget()
    label = QLabel("尚未扫描", root)
    button = QPushButton("清理选中项", root)
    translate_widget_tree(root)

    i18n.set_language("en")
    translate_widget_tree(root)
    assert label.text() == i18n.tr("尚未扫描")
    assert button.text() == i18n.translate_button_text("清理选中项")

    # 业务代码动态更新后，再次切换语言不能用旧的静态原文覆盖动态文案
    label.setText("共 5 项 · 合计 1.2 GB")
    button.setText("清理选中项（2）")
    i18n.set_language("ja")
    translate_widget_tree(root)
    assert label.text() == "共 5 项 · 合计 1.2 GB"
    assert button.text() == "清理选中项（2）"


def test_disk_page_retranslate_dynamic_keeps_selection_and_updates_text(
    tmp_path: Path, qtbot
):
    root = tmp_path / "user_temp"
    root.mkdir()
    file = root / "old.tmp"
    file.write_bytes(b"x" * 10)
    old = time.time() - 30 * 86400
    import os

    os.utime(file, (old, old))
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner=scanner)
    qtbot.addWidget(page)
    for key, check in page.category_checks.items():
        check.setChecked(key == "user_temp")
    page.refresh()
    assert page.tree.topLevelItemCount() == 1
    expected_zh = page.lbl_list_summary.text()
    assert expected_zh.startswith("共 1 项")
    row = page.tree.topLevelItem(0)
    row.setCheckState(0, Qt.Checked)
    assert page.stat_selected.value.text() == "1"

    i18n.set_language("en")
    translate_widget_tree(page)
    page.retranslate_dynamic()
    expected_en = i18n.tr(
        "共 {n} 项 · 合计 {size}",
        n=1,
        size=fmt_bytes(page._scan.total_bytes),
    )
    assert page.lbl_list_summary.text() == expected_en
    assert page.lbl_scan_chip.text() == i18n.tr("共 {n} 项", n=1)
    assert page.btn_clean.text() == i18n.tr("清理选中项（{n}）", n=1)
    # 重译/重绘不能把用户已勾选的行变成视觉未勾选
    assert page.tree.topLevelItem(0).checkState(0) == Qt.Checked
    assert page.stat_selected.value.text() == "1"

    i18n.set_language("ja")
    translate_widget_tree(page)
    page.retranslate_dynamic()
    assert page.lbl_list_summary.text() == i18n.tr(
        "共 {n} 项 · 合计 {size}",
        n=1,
        size=fmt_bytes(page._scan.total_bytes),
    )


def test_startup_page_retranslate_dynamic_updates_hint_and_rows(qtbot):
    class _EmptyManager(StartupManager):
        def scan(self, include_tasks: bool = True) -> StartupScan:
            return StartupScan(items=[], warnings=[])

    page = StartupPage(manager=_EmptyManager())
    qtbot.addWidget(page)
    page._on_scan_done(StartupScan(items=[], warnings=[]))
    i18n.set_language("en")
    translate_widget_tree(page)
    page.retranslate_dynamic()
    assert page.summary_hint.text() == i18n.tr(
        "扫描范围：HKCU / HKLM Run（含 32 位）、当前用户与所有用户启动文件夹、登录任务；"
        "本程序自启项请在「设置 → 运行」中管理"
    )
    assert page.lbl_list_count.text() == i18n.tr("{n} 项", n=0)


def test_settings_page_retranslate_dynamic_refreshes_state_labels(qtbot, tmp_path):
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    i18n.set_language("en")
    translate_widget_tree(page)
    page.refresh_language_labels()
    page.retranslate_dynamic()
    assert page.lbl_section_hint.text() == i18n.tr("主题、语言、字体与动效实时生效")
    assert page.lbl_eco_status.text() == i18n.tr("尚未作用于任何进程")
    assert page.lbl_policy_state.text() == i18n.tr(
        "· 未配置企业策略：当前完全按本机 config.json 运行"
    )
    assert page.lbl_schedule_task.text() == page._task_hint_text


def test_tray_controller_builds_fully_translated_menu_in_english(
    config: Config,
):
    import re

    i18n.set_language("en")
    controller = TrayController(config)
    assert controller._menu is not None
    texts = [
        action.text()
        for action in controller._menu.actions()
        if not action.isSeparator()
    ]
    assert texts
    assert not any(re.search(r"[\u4e00-\u9fff]", text) for text in texts), texts
    assert controller.act_pause is not None
    assert controller.act_pause.text() == i18n.translate_button_text("暂停监控 1 小时(&P)")


def test_tray_controller_retranslate_refreshes_static_and_dynamic_actions(
    config: Config,
):
    controller = TrayController(config)
    i18n.set_language("en")
    controller.retranslate()
    assert controller.act_auto is not None
    assert controller.act_auto.text() == i18n.translate_button_text("自动扫描(&A)")
    assert controller.act_summary.text() == i18n.tr("尚未扫描")

    controller.set_scan_summary(2, 5, 2048.0, processes=3, reclaim_mb=1024.0)
    controller.set_paused(True, 42)
    i18n.set_language("ja")
    controller.retranslate()
    assert controller.act_pause is not None
    assert controller.act_pause.text() == i18n.tr(
        "已暂停监控（剩 {mins} 分钟）· 点击恢复(&P)", mins=42
    )
    assert controller.act_summary.text().startswith(
        i18n.tr(
            "{running} 个 Agent · 占用 {memory}",
            running=2,
            memory=fmt_mb(2048.0),
        )
    )


# ----------------------------------------------------------------------
# 2. 动态外部文本 PlainText 加固
# ----------------------------------------------------------------------
def test_alert_popup_renders_rule_name_as_plain_text(qtbot):
    from app.ui.components.alert import AlertPopup

    popup = AlertPopup("r1", "<b>Evil</b>", 2048.0, reason="idle")
    qtbot.addWidget(popup)
    matched: List[QLabel] = [
        label
        for label in popup.findChildren(QLabel)
        if "<b>Evil</b>" in label.text()
    ]
    assert matched
    assert all(label.textFormat() == Qt.PlainText for label in matched)


def test_llm_card_dynamic_service_strings_are_plain_text(qtbot):
    from app.ui.components.llm_card import LlmCard

    card = LlmCard()
    qtbot.addWidget(card)
    snapshot = LlmSnapshot(
        enabled=True,
        providers=[
            ProviderState(
                "ollama",
                "Ollama",
                port=11434,
                reachable=True,
                models=[
                    LoadedModel(
                        "ollama",
                        "<b>model</b>",
                        display_name="<b>model</b>",
                        size_bytes=1024,
                        detail="<i>detail</i>",
                    )
                ],
            )
        ],
        gpu=GpuInfo("", 0, 0),
        scanned_ts=100.0,
    )
    card.set_snapshot(snapshot)
    matched = [
        label
        for label in card.findChildren(QLabel)
        if "<b>model</b>" in label.text() or "<i>detail</i>" in label.text()
    ]
    assert matched
    assert all(label.textFormat() == Qt.PlainText for label in matched)
    card.set_message("<b>boom</b>", warn=True)
    assert card.lbl_message.textFormat() == Qt.PlainText


def test_dashboard_unmatched_process_uses_plain_text_labels(config: Config, qtbot):
    from app.ui.dashboard import DashboardPage

    dashboard = DashboardPage(config, AgentScanner(config))
    qtbot.addWidget(dashboard)
    dashboard.set_unmatched(
        [
            ProcessMatch(
                pid=1234,
                name="<b>evil.exe</b>",
                memory_mb=120.0,
                private_mb=60.0,
                cmdline="<img src=x> --flag",
            )
        ]
    )
    matched = [
        label
        for label in dashboard.findChildren(QLabel)
        if "<b>evil.exe</b>" in label.text() or "<img src=x>" in label.text()
    ]
    assert matched
    assert all(label.textFormat() == Qt.PlainText for label in matched)


# ----------------------------------------------------------------------
# 3. 后台扫描线程生命周期收尾
# ----------------------------------------------------------------------
def test_emit_if_alive_ignores_deleted_bridge(qapp):
    from shiboken6 import delete

    class _Bridge(QObject):
        done = Signal(object)

    bridge = _Bridge()
    delete(bridge)
    assert emit_if_alive(bridge, "done", {"ok": True}) is False


def test_disk_page_background_scan_finishes_without_error_after_destroy(qapp):
    started = threading.Event()
    release = threading.Event()
    errors: List[BaseException] = []

    class _BlockingScanner:
        def scan(self, **_kwargs):
            started.set()
            release.wait(5)
            return DiskScan(age_days=7)

    page = DiskPage(scanner=_BlockingScanner())  # type: ignore[arg-type]
    old_hook = threading.excepthook
    threading.excepthook = lambda args: errors.append(args.exc_value)
    try:
        page.refresh_async()
        assert started.wait(2)
        from shiboken6 import delete

        delete(page)
        release.set()
        deadline = time.time() + 3
        while time.time() < deadline and any(
            t.name == "res-disk-scan" and t.is_alive() for t in threading.enumerate()
        ):
            time.sleep(0.02)
        assert not any(
            t.name == "res-disk-scan" and t.is_alive() for t in threading.enumerate()
        )
        assert errors == []
    finally:
        threading.excepthook = old_hook
        release.set()


def test_startup_page_background_scan_finishes_without_error_after_destroy(qapp):
    started = threading.Event()
    release = threading.Event()
    errors: List[BaseException] = []

    class _BlockingManager:
        def scan(self, include_tasks: bool = True):
            started.set()
            release.wait(5)
            return StartupScan(items=[], warnings=[])

    page = StartupPage(manager=_BlockingManager())  # type: ignore[arg-type]
    old_hook = threading.excepthook
    threading.excepthook = lambda args: errors.append(args.exc_value)
    try:
        page.refresh_async()
        assert started.wait(2)
        from shiboken6 import delete

        delete(page)
        release.set()
        deadline = time.time() + 3
        while time.time() < deadline and any(
            t.name == "res-startup-scan" and t.is_alive() for t in threading.enumerate()
        ):
            time.sleep(0.02)
        assert not any(
            t.name == "res-startup-scan" and t.is_alive() for t in threading.enumerate()
        )
        assert errors == []
    finally:
        threading.excepthook = old_hook
        release.set()