"""v0.36.0 / AP16-A：懒加载与「收进托盘后减驻留」的回归用例。

守四件事：
  1. 启动时不再把记录页/设置页/帮助页建出来（这是本轮省下 10 MB 的来源）；
  2. 切到哪一页才建哪一页，且补齐懒加载期间攒下的状态（扫描耗时）；
  3. `ui.trim_on_hide` 默认开，关掉之后 hide 不再排修剪；
  4. 不可见时 `_trim_self_now()` 真的调了 `trim_own_working_set()`，可见时反过来不调。
"""

from __future__ import annotations

from unittest.mock import patch

from app.core.memory import own_memory_counters


def test_pages_are_not_built_at_startup(main_window):
    assert main_window._history_page is None
    assert main_window._settings_page is None
    assert main_window._help_page is None
    assert main_window._startup_page is None
    assert main_window._disk_page is None
    # 占位容器仍然让 stack 保持六个索引，快捷键与侧栏按钮的下标都不用改
    assert main_window.stack.count() == 6


def test_property_builds_page_on_first_access(main_window):
    assert main_window._settings_page is None
    page = main_window.settings_page
    assert main_window._settings_page is page
    # 再访问不会重复构造
    assert main_window.settings_page is page


def test_switch_page_builds_only_the_target_page(main_window):
    main_window._switch_page(3, show=False)
    assert main_window._help_page is not None
    assert main_window._settings_page is None
    assert main_window._history_page is None


def test_deferred_scan_timings_are_applied_when_settings_page_builds(main_window):
    from app.core.scanner import ScanTimings

    timings = (
        ScanTimings(
            enum_ms=1.0,
            cmdline_ms=2.0,
            match_ms=3.0,
            memory_ms=4.0,
            parent_ms=5.0,
            unmatched_ms=6.0,
            total_ms=21.0,
        )
        if _timings_support_kwargs()
        else ScanTimings()
    )
    main_window._on_scan_timings(timings)
    assert main_window._settings_page is None  # 没被顺手建出来
    assert main_window._pending_scan_timings is not None
    main_window._switch_page(2, show=False)
    assert main_window._pending_scan_timings is None  # 建页时补上并清空


def _timings_support_kwargs() -> bool:
    from app.core.scanner import ScanTimings

    return "enum_ms" in getattr(ScanTimings, "__annotations__", {})


def test_trim_on_hide_toggle_defaults_to_true(config):
    assert config.get("ui.trim_on_hide", True) is True


def test_hide_schedules_trim_and_showing_stops_timer(main_window):
    with patch("app.ui.main_window.trim_own_working_set", return_value=(True, "OK")) as trim:
        main_window.hide()
        main_window._trim_self_now()
        assert trim.called
        assert not main_window._trim_timer.isActive()  # 可见/退出时会停掉周期补刀
        main_window.show()
        assert not main_window._trim_timer.isActive()


def test_trim_disabled_by_config(main_window):
    main_window.config.set("ui.trim_on_hide", False)
    with patch("app.ui.main_window.trim_own_working_set") as trim:
        main_window._schedule_self_trim()
        assert not trim.called
        assert not main_window._trim_timer.isActive()


def test_trim_skips_when_window_visible(main_window):
    main_window.show()
    with patch("app.ui.main_window.trim_own_working_set") as trim:
        main_window._trim_self_now()
        assert not trim.called


def test_own_memory_counters_shape():
    counters = own_memory_counters()
    if counters is None:  # 非 Windows 或读数失败
        return
    private, ws, private_ws = counters
    assert private > 0 and ws > 0 and private_ws > 0
    assert private_ws <= ws  # 私有工作集是工作集的子集
