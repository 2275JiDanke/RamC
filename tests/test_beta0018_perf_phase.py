"""beta0.0.18 / Phase P：文件与界面流畅性专项回归测试。

覆盖：
- HoverGuard Hide 只清理被隐藏子树；失焦/弹窗仍整窗清理；过滤器可安全摘挂。
- 主题应用/设置页安装期间摘挂应用级过滤器后仍恢复生效。
- 设置分区切换走 400ms 合并写盘，内存立即生效、磁盘延迟落盘。
- 设置页延迟分片按单个卡片构建，完整完成后规则表与页签齐全。
- 磁盘扫描禁止路径预计算保持原有安全边界（系统白名单、用户目录、程序目录）。
- 诊断脱敏 token / 平台摘要缓存不改变脱敏结果。
- perf_probe 可运行并产出关键指标。
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QComboBox, QPushButton, QWidget

from app.core import diagnostic, disk_clean
from app.core.config import Config
from app.ui import hover_guard, wheel_guard
from app.ui.settings_meta import RUN_TAB_GROUPS


def _open_settings(window, qtbot):
    window._switch_page(2)
    qtbot.waitUntil(lambda: window.settings_page is not None, timeout=5000)
    page = window.settings_page
    if getattr(page, "_deferred_sections_pending", False):
        page.finish_deferred_now()
    return page


def test_hover_guard_hide_only_cleans_hidden_subtree(qt_application):
    host = QWidget()
    child = QPushButton("child", host)
    sibling = QPushButton("sibling", host)
    host.show()
    child.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
    sibling.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)

    guard = hover_guard.HoverGuard(qt_application)
    qt_application.installEventFilter(guard)
    try:
        QCoreApplication.sendEvent(child, QEvent(QEvent.Type.Hide))
        assert guard._pending_all is False
        assert guard._pending_roots == [child]
        guard._flush_pending()
        assert not child.testAttribute(Qt.WidgetAttribute.WA_UnderMouse)
        # 未被隐藏的兄弟控件不进入本次清理路径（仍保留自己的状态等待真实 Leave）
        assert sibling.testAttribute(Qt.WidgetAttribute.WA_UnderMouse)

        QCoreApplication.sendEvent(qt_application, QEvent(QEvent.Type.ApplicationDeactivate))
        assert guard._pending_all is True
        guard._flush_pending()
        assert not sibling.testAttribute(Qt.WidgetAttribute.WA_UnderMouse)
    finally:
        qt_application.removeEventFilter(guard)
        host.close()
        host.deleteLater()


def test_theme_apply_restores_application_filters(main_window, qt_application):
    hover = hover_guard.ensure_installed(qt_application)
    wheel = wheel_guard.ensure_installed(qt_application)
    assert hover is not None and wheel is not None

    main_window._apply_theme()

    assert hover_guard._FILTER is hover
    assert wheel_guard._FILTER is wheel
    # 摘挂摘除后再装上，父对象仍是应用，过滤器确实处于安装状态（可收到事件）
    assert hover.parent() is qt_application
    assert wheel.parent() is qt_application
    combo = QComboBox(main_window)
    combo.addItems(["a", "b"])
    combo.show()
    qt_application.processEvents()
    event = QWheelEvent(
        combo.rect().center().toPointF(),
        combo.rect().center().toPointF(),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    assert wheel.eventFilter(combo, event) is True
    combo.close()


def test_settings_section_switch_uses_debounced_save(main_window, qtbot):
    page = _open_settings(main_window, qtbot)
    page._flush_save()
    page._switch_section(0)
    page._flush_save()
    disk_before = main_window.config.path.read_text(encoding="utf-8")

    page._switch_section(1)
    assert page.config.get("ui.settings_section") == 1
    # 内存立即生效，但磁盘不立刻写：等 400ms 合并窗口或退出兜底
    assert main_window.config.path.read_text(encoding="utf-8") == disk_before
    assert page._save_timer.isActive()
    page._flush_save()
    payload = json.loads(main_window.config.path.read_text(encoding="utf-8"))
    assert payload.get("ui", {}).get("settings_section") == 1


def test_deferred_settings_builds_per_section_and_completes(main_window, qtbot):
    page = _open_settings(main_window, qtbot)
    assert not page._deferred_sections_pending
    assert page._deferred_steps == []
    # 每个运行分区模块一个分片 + 规则表一个分片，而不是整页签一组
    expected_sections = sum(len(sections) for _tab, sections in RUN_TAB_GROUPS)
    assert expected_sections >= 5
    assert page.pages.count() >= 3
    assert page._runtime_stack.count() == len(RUN_TAB_GROUPS)
    assert page.rules_table.rowCount() == len(
        [rule for rule in page.config.rules if isinstance(rule, dict)]
    )
    assert page.rules_table.rowCount() > 0


def test_pending_settings_build_is_ignored_and_cancelled_on_quit(main_window):
    main_window._build_settings_page_deferred()
    page = main_window._pending_settings_page
    assert page is not None
    main_window._quitting = True
    page.buildFinished.emit()
    assert main_window._settings_page is None
    main_window._cancel_pending_settings_build()
    assert main_window._pending_settings_page is None


def test_disk_scanner_precomputed_forbidden_boundaries(tmp_path, monkeypatch):
    home = tmp_path / "Users" / "alice"
    windows = tmp_path / "Windows"
    program_files = tmp_path / "Program Files"
    protected = tmp_path / "ProtectedData"
    env = {
        "USERPROFILE": str(home),
        "HOME": str(home),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "SYSTEMROOT": str(windows),
        "WINDIR": str(windows),
        "PROGRAMFILES": str(program_files),
        "PROGRAMDATA": str(tmp_path / "ProgramData"),
    }
    monkeypatch.setattr(disk_clean, "_windows_sensitive_roots", lambda: [windows])
    scanner = disk_clean.DiskCleanScanner(env=env, home=home, protected_roots=[protected])

    temp_root = windows / "Temp"
    allowed_file = temp_root / "sub" / "cache.tmp"
    assert scanner._is_forbidden_target(allowed_file, temp_root) is False
    # 系统目录里只有白名单类别根可清理，其余系统文件与越界父目录都拒绝
    assert scanner._is_forbidden_target(windows / "System32" / "kernel32.dll") is True
    assert scanner._is_forbidden_target(windows / "System32" / "x.dll", temp_root) is True
    assert scanner._is_forbidden_target(temp_root / "a.tmp", windows) is True
    # 根目录本身、用户目录及其常见子目录、受保护目录、程序目录全部拒绝
    assert scanner._is_forbidden_target(temp_root, temp_root) is True
    assert scanner._is_forbidden_target(home) is True
    assert scanner._is_forbidden_target(home / "Documents" / "a.txt") is True
    assert scanner._is_forbidden_target(protected / "x" / "db.bin") is True
    assert scanner._is_forbidden_target(program_files / "App" / "cache.bin") is True
    # 普通工作目录里的文件不在禁止集合中
    work_root = tmp_path / "Work"
    assert scanner._is_forbidden_target(work_root / "cache.bin", work_root) is False


def test_diagnostic_caches_tokens_and_keeps_redaction(tmp_path):
    diagnostic._sensitive_tokens.cache_clear()
    diagnostic._platform_summary.cache_clear()
    first = diagnostic._sensitive_tokens()
    assert diagnostic._sensitive_tokens() is first
    assert diagnostic._platform_summary() is diagnostic._platform_summary()

    config = Config(str(tmp_path / "config.json"))
    home = str(Path.home())
    config.data["ignored_paths"] = [str(Path.home() / "secret" / "agent.exe")]
    saved = diagnostic.build_pack(config, tmp_path / "diag.zip", scan=False)
    with zipfile.ZipFile(saved) as bundle:
        payload = json.loads(bundle.read("config.json").decode("utf-8"))
    dumped = json.dumps(payload, ensure_ascii=False)
    assert home not in dumped
    assert "<HOME>" in dumped


def test_perf_probe_reports_key_metrics():
    from tools import perf_probe

    metrics = perf_probe.collect_probe(rounds=1)
    for key in (
        "mainwindow_build_ms",
        "window_show_first_frame_ms",
        "settings_first_complete_ms",
        "settings_open_max_lag_ms",
        "settings_section_switch_cycle_ms",
        "settings_runtime_tab_cycle_ms",
        "settings_scroll_max_ms",
        "theme_apply_ms",
        "rules_load_ms",
        "diagnostic_export_ms",
        "disk_scan_800_files_ms",
        "mcp_get_status_ms",
    ):
        assert key in metrics
        assert metrics[key] > 0
    assert metrics["mcp_ok"] == 1
    assert metrics["settings_scroll_max_ms"] < 32.0
    assert metrics["disk_scan_800_files_ms"] < 600.0
    assert metrics["diagnostic_export_ms"] < 300.0
