"""AP43 / v0.62.0：磁盘清理可用性、运行页分区与界面裁剪/换页性能回归。"""

from __future__ import annotations

import time
from pathlib import Path

from app.core.disk_clean import CATEGORY_KEYS, DiskCleanScanner


def _write(path: Path, size: int, age_days: float = 30) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    ts = time.time() - age_days * 86400
    import os

    os.utime(path, (ts, ts))
    return path


def test_disk_scan_defaults_to_all_ages_and_fair_category_budget(tmp_path):
    temp = tmp_path / "temp"
    browser = tmp_path / "browser"
    _write(temp / "fresh.tmp", 2048, age_days=0.01)
    _write(temp / "old.tmp", 1024, age_days=30)
    _write(browser / "cache.bin", 4096, age_days=0.01)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [temp], "browser_cache": [browser]})
    scan = scanner.scan(categories=["user_temp", "browser_cache"], max_items=10)
    assert scan.age_days == 0
    counts = {c.key: c.item_count for c in scan.categories}
    assert counts["user_temp"] == 2
    assert counts["browser_cache"] == 1
    assert scan.total_bytes == 2048 + 1024 + 4096


def test_disk_page_async_scan_refreshes_in_background(tmp_path, qtbot):
    from app.ui.disk_page import DiskPage

    temp = tmp_path / "temp"
    _write(temp / "a.tmp", 512)
    page = DiskPage(scanner=DiskCleanScanner(root_overrides={"user_temp": [temp]}))
    qtbot.addWidget(page)
    for key, box in page.category_checks.items():
        box.setChecked(key == "user_temp")
    page.refresh_async()
    assert page.btn_scan.isEnabled() is False
    qtbot.waitUntil(lambda: page.tree.topLevelItemCount() == 1, timeout=5000)
    assert page.btn_scan.isEnabled() is True
    assert page.lbl_scan_note.text() == "扫描为只读；勾选并确认后才会处理文件"


def test_startup_page_async_refresh(tmp_path, qtbot, monkeypatch):
    from app.core import startup_items
    from app.ui.startup_page import StartupPage

    def scan(self, include_tasks: bool = True):
        item = startup_items.StartupItem(
            id="HKCU_Run:Lazy",
            name="Lazy",
            source="run_hkcu",
            source_label="HKCU Run",
            command="lazy.exe",
            location="HKCU\\Run",
            enabled=True,
            can_toggle=True,
        )
        return startup_items.StartupScan(items=[item], warnings=[])

    monkeypatch.setattr(startup_items.StartupManager, "scan", scan)
    page = StartupPage()
    qtbot.addWidget(page)
    page.refresh_async()
    qtbot.waitUntil(lambda: page.tree.topLevelItemCount() == 1, timeout=5000)
    assert page.btn_refresh.isEnabled() is True


def test_startup_action_row_has_enough_height(tmp_path):
    from app.core.startup_items import StartupItem, StartupManager, StartupScan
    from app.ui.startup_page import StartupPage

    manager = StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "disabled",
        user_folder=tmp_path / "user",
        common_folder=tmp_path / "common",
    )
    item = StartupItem(
        id="HKCU_Run:Alpha",
        name="Alpha",
        source="run_hkcu",
        source_label="HKCU Run",
        command="alpha.exe",
        location="HKCU\\Run",
        enabled=True,
        can_toggle=True,
    )
    manager.scan = lambda include_tasks=True: StartupScan(items=[item], warnings=[])  # type: ignore[method-assign]
    page = StartupPage(manager)
    page.refresh()
    row = page.tree.topLevelItem(0)
    assert row is not None
    assert page.tree.columnWidth(5) >= 96
    assert row.sizeHint(5).height() >= 34
    widget = page.tree.itemWidget(row, 5)
    assert widget is not None
    assert widget.minimumWidth() >= 90


def test_dashboard_checkbox_column_wide_enough(config, qtbot):
    from app.ui import tokens as tk
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    tk.set_current(tk.Tokens(config))
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        assert window.dashboard.tree.columnWidth(0) >= 56
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_settings_runtime_page_split_into_four_tabs(config, qtbot):
    from app.ui.settings import RUN_TAB_GROUPS, SettingsPage

    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert page.seg_runtime.count() == 4
    assert page._runtime_stack.count() == 4
    assert [name for name, _ in RUN_TAB_GROUPS] == ["基本", "告警", "清理", "维护"]
    for index in range(4):
        page.seg_runtime.setCurrentIndex(index, animate=False)
        page._switch_runtime_tab(index)
        page._switch_section(1)
        assert page._runtime_stack.currentIndex() == index
        assert page.body is page._runtime_bodies[page._runtime_tabs[index]]
    # 10 个运行子卡片全部保留，没有因为分区丢卡片
    built = sum(len(names) for _, names in RUN_TAB_GROUPS)
    assert built == 11
    titles = []
    for body in page._runtime_bodies.values():
        content = body.parentWidget()
        for label in content.findChildren(type(page.lbl_policy_state)):
            if label.objectName() == "CardTitle" and label.text() not in titles:
                titles.append(label.text())
    for expected in ("监控与告警", "定时清理", "备份", "自检", "诊断包", "软件更新", "关于与信任"):
        assert any(expected in title for title in titles), (expected, titles)


def test_switch_page_does_not_attach_heavy_opacity_effect(config, qtbot):
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        window._switch_page(0, show=False)
        assert window.stack.currentWidget().graphicsEffect() is None
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_category_keys_unchanged():
    assert CATEGORY_KEYS == (
        "user_temp",
        "browser_cache",
        "dev_cache",
        "crash_dumps",
        "windows_update",
        "windows_temp",
    )
