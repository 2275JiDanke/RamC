"""AP117：启动任务错峰队列、首屏延后加载与后台定时器收敛回归。"""

from __future__ import annotations

import subprocess
import sys

import pytest

from app.ui.main_window import (
    STARTUP_LLM_DELAY_MS,
    STARTUP_NOTICE_DELAY_MS,
    STARTUP_POLICY_DELAY_MS,
    STARTUP_TREND_DELAY_MS,
    STARTUP_UPDATE_DELAY_MS,
    STARTUP_WELCOME_DELAY_MS,
)
from app.ui.startup_tasks import StartupTaskQueue


def test_startup_task_queue_orders_and_deduplicates_by_clock(qapp) -> None:
    queue = StartupTaskQueue()
    now = [10.0]
    queue.set_clock(lambda: now[0])
    calls: list[str] = []

    assert queue.schedule("a", 100, lambda: calls.append("a"))
    assert not queue.schedule("a", 10, lambda: calls.append("dup"))
    assert queue.schedule("b", 50, lambda: calls.append("b"))
    assert queue.pending_names() == ["b", "a"]
    assert queue.pending_delay_ms("b") == pytest.approx(50.0)
    assert queue.run_due() == 0

    now[0] = 10.06
    assert queue.run_due() == 1
    assert calls == ["b"]

    now[0] = 10.1
    assert queue.run_due() == 1
    assert calls == ["b", "a"]
    assert queue.pending_names() == []
    queue.stop()


def test_startup_task_queue_isolates_callback_errors(qapp) -> None:
    queue = StartupTaskQueue()
    now = [0.0]
    queue.set_clock(lambda: now[0])
    calls: list[str] = []

    def boom() -> None:
        raise RuntimeError("boom")

    queue.schedule("bad", 0, boom)
    queue.schedule("good", 1, lambda: calls.append("good"))
    now[0] = 0.01
    assert queue.run_due() == 2
    assert calls == ["good"]
    queue.stop()


def test_startup_task_queue_stop_drops_pending_tasks(qapp) -> None:
    queue = StartupTaskQueue()
    now = [0.0]
    queue.set_clock(lambda: now[0])
    calls: list[str] = []
    queue.schedule("x", 0, lambda: calls.append("x"))
    queue.stop()
    now[0] = 1.0
    assert queue.run_due() == 0
    assert queue.pending_names() == []
    assert not queue.schedule("y", 0, lambda: calls.append("y"))


def test_mainwindow_staggers_startup_tasks_and_avoids_duplicates(main_window) -> None:
    window = main_window
    window._startup_tasks.clear()
    window.config.set("monitor.ignore_scope_notice", True, autosave=False)
    window.config.set("monitor.ignore_scope_toast_shown", False, autosave=False)
    window.config.set("meta.welcome_notice_dismissed", False, autosave=False)
    window.config.set("update.feed_dir", "test-feed", autosave=False)
    window.config.set("update.auto_update", True, autosave=False)

    window._schedule_startup_tasks()
    names = window._startup_tasks.pending_names()
    assert names == [
        "policy_check",
        "trend_refresh",
        "llm_refresh",
        "ignore_notice",
        "welcome_dialog",
        "update_check",
    ]
    delays = {name: window._startup_tasks.pending_delay_ms(name) for name in names}
    assert delays["policy_check"] == pytest.approx(STARTUP_POLICY_DELAY_MS, abs=80)
    assert delays["trend_refresh"] == pytest.approx(STARTUP_TREND_DELAY_MS, abs=80)
    assert delays["llm_refresh"] == pytest.approx(STARTUP_LLM_DELAY_MS, abs=80)
    assert delays["ignore_notice"] == pytest.approx(STARTUP_NOTICE_DELAY_MS, abs=80)
    assert delays["welcome_dialog"] == pytest.approx(STARTUP_WELCOME_DELAY_MS, abs=80)
    assert delays["update_check"] == pytest.approx(STARTUP_UPDATE_DELAY_MS, abs=80)
    assert window._update_check_scheduled is True
    assert window._welcome_dialog_scheduled is True

    window._schedule_startup_tasks()
    assert window._startup_tasks.pending_names() == names
    window._startup_tasks.clear()


def test_first_frame_does_not_block_on_trend_store_query(main_window, monkeypatch) -> None:
    window = main_window
    assert window.trend_store is not None
    assert window.dashboard._defer_initial_trend_refresh is True
    assert window._trend_initial_refresh_done is False

    calls: list[str] = []
    original = window.dashboard.refresh_trends_now

    def spy() -> None:
        calls.append("refresh")
        original()

    monkeypatch.setattr(window.dashboard, "refresh_trends_now", spy)
    window._refresh_dashboard_trends_if_visible()
    assert calls == [], "窗口不可见时不应查询趋势库"

    window.show()
    window._startup_tasks.clear()
    window._refresh_dashboard_trends_if_visible()
    assert calls == ["refresh"]
    assert window._trend_initial_refresh_done is True
    assert window.dashboard._defer_initial_trend_refresh is False


def test_periodic_timers_deferred_until_after_startup(main_window) -> None:
    window = main_window
    assert not window._policy_timer.isActive()
    assert not window._llm_timer.isActive()
    assert "periodic_timers" in window._startup_tasks.pending_names()
    window._start_periodic_timers()
    assert window._policy_timer.isActive()
    assert window._llm_timer.isActive()


def test_trim_defers_while_scan_is_busy(main_window, monkeypatch) -> None:
    window = main_window
    window.hide()
    window._trim_timer.stop()
    window._trim_retry_timer.stop()
    calls: list[int] = []
    monkeypatch.setattr(
        "app.ui.main_window.trim_own_working_set",
        lambda: calls.append(1) or (True, "OK"),
    )
    monkeypatch.setattr(window.scan_service, "_busy", True)
    window._trim_self_now()
    assert calls == []
    assert window._trim_retry_timer.isActive()

    window._trim_retry_timer.stop()
    monkeypatch.setattr(window.scan_service, "_busy", False)
    window._trim_self_now()
    assert calls == [1]


def test_non_first_screen_pages_are_imported_lazily() -> None:
    code = (
        "import sys; import app.ui.main_window; "
        "mods = ('app.ui.settings', 'app.ui.disk_page', 'app.ui.help', "
        "'app.ui.history', 'app.ui.startup_page', 'app.ui.notifications_dialog'); "
        "print([m for m in mods if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "[]"
