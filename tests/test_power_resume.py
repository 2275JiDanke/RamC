"""睡眠/待机恢复自愈：电源事件、单实例消息分流、主动退出标记与唤醒守护联动。"""

from __future__ import annotations

import sys
from typing import List, Tuple

from app.core import datadir, watchdog
from app.core.cli import handle, parse_args
from app.session import begin, clear_user_quit, end, mark_user_quit, session_path, user_quit_marked
from app.ui.main_window import (
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMRESUMESUSPEND,
    PBT_APMSUSPEND,
)
from app.ui.tray_controller import TrayController
from main import _instance_message, _wants_start_hidden


# ----------------------------------------------------------------------
# 启动参数与单实例消息
# ----------------------------------------------------------------------
def test_recover_flag_is_always_hidden_when_tray_available() -> None:
    assert _wants_start_hidden(["main.py"], start_minimized=True, tray_visible=True) is False
    # 守护拉起的实例即使用户没勾「开机自启时隐藏」也要隐藏：用户根本没点它
    assert _wants_start_hidden(
        ["main.py", "--recover"], start_minimized=False, tray_visible=True
    )
    assert _wants_start_hidden(
        ["main.py", "--RECOVER"], start_minimized=False, tray_visible=True
    )
    # 托盘不可用时仍显示窗口，否则程序完全「看不见」
    assert _wants_start_hidden(
        ["main.py", "--recover"], start_minimized=True, tray_visible=False
    ) is False


def test_instance_message_maps_intent() -> None:
    assert _instance_message(["main.py", "--recover"], False, True) == b"resume"
    assert _instance_message(["main.py", "--recover"], False, False) == b"resume"
    assert _instance_message(["main.py", "--autostart"], True, True) == b"autostart"
    assert _instance_message(["main.py", "--autostart"], False, True) == b"activate"
    assert _instance_message(["main.py"], True, True) == b"activate"


def test_cli_accepts_recover_flag_without_command() -> None:
    parsed = parse_args(["main.py", "--recover"])
    assert parsed["command"] == ""
    assert "recover" in parsed["flags"]
    assert handle(["main.py", "--recover"]) is None, "--recover 不是 CLI 命令，要落到界面启动"


# ----------------------------------------------------------------------
# 主动退出标记
# ----------------------------------------------------------------------
def test_quit_flag_lifecycle(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("RAMC_DATA_DIR", raising=False)
    datadir.clear_override()

    clear_user_quit()
    begin("0.39.0", pid=1)
    assert not user_quit_marked()

    mark_user_quit("exit")
    assert user_quit_marked()

    # end() 接在 aboutToQuit 上，晚于 _quit() 执行：它不能把标记删了
    end()
    assert not session_path().exists()
    assert user_quit_marked(), "end() 删掉退出标记会让唤醒守护误判为异常退出"

    clear_user_quit()
    assert not user_quit_marked()


def test_window_quit_writes_user_quit_marker(main_window) -> None:
    clear_user_quit()
    main_window._quit("pytest")
    assert user_quit_marked() is True
    clear_user_quit()


# ----------------------------------------------------------------------
# 电源广播 / 恢复复核
# ----------------------------------------------------------------------
def test_power_broadcast_records_suspend_and_debounces_resume(main_window, qtbot, monkeypatch) -> None:
    window = main_window
    calls: List[str] = []
    monkeypatch.setattr(window.tray_controller, "reassert", lambda: calls.append("tray") or False)
    monkeypatch.setattr(window, "_schedule_self_trim", lambda: calls.append("trim"))
    monkeypatch.setattr(window, "refresh", lambda *a, **k: calls.append("scan"))

    window._on_power_broadcast(PBT_APMSUSPEND, 0)
    assert window._suspend_at is not None

    # 两条恢复消息成对到达：只应触发一轮复核
    window._on_power_broadcast(PBT_APMRESUMEAUTOMATIC, 0)
    assert window._resume_debounce is True
    window._on_power_broadcast(PBT_APMRESUMESUSPEND, 0)
    assert window._resume_debounce is True

    qtbot.waitUntil(lambda: "tray" in calls, timeout=3000)
    assert calls.count("tray") == 1
    assert "trim" in calls or "scan" in calls
    assert window._suspend_at is None
    assert window._resume_debounce is False


def test_system_resume_handles_second_instance_request(main_window, monkeypatch) -> None:
    window = main_window
    events: List[Tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_on_system_resume", lambda source="power": events.append(("resume", source))
    )
    monkeypatch.setattr(window, "show_and_activate", lambda: events.append(("show", "")))

    window.on_instance_message(b"resume")
    window.on_instance_message(b"autostart")      # 开机自启重复实例：不打扰
    assert events == [("resume", "second-instance")]

    window.on_instance_message(b"activate")
    window.on_instance_message(b"")               # 未知/空消息不再默认唤出
    window.on_instance_message(b"evil\nlog line")
    assert events == [("resume", "second-instance"), ("show", "")]


def test_taskbar_recreated_schedules_single_reassert(main_window, qtbot, monkeypatch) -> None:
    window = main_window
    calls: List[str] = []
    monkeypatch.setattr(window.tray_controller, "reassert", lambda: calls.append("tray") or False)

    window._on_taskbar_recreated()
    window._on_taskbar_recreated()   # 去抖：广播可能连发
    assert window._taskbar_recreate_pending is True
    qtbot.waitUntil(lambda: calls == ["tray"], timeout=3000)
    assert window._taskbar_recreate_pending is False


def test_tray_reassert_without_tray_is_noop(config) -> None:
    controller = TrayController(config)
    # 离屏平台没有真实托盘：不能抛异常，也不能假装成功
    assert controller.tray is None
    assert controller.reassert() is False


def test_tray_ensure_visible_respects_switch(config) -> None:
    config.set("general.show_tray_icon", False)
    controller = TrayController(config)
    assert controller.ensure_visible() is False
    if controller.tray is not None:
        controller.hide()


# ----------------------------------------------------------------------
# 唤醒守护与设置开关联动
# ----------------------------------------------------------------------
def test_settings_startup_toggle_syncs_watchdog(monkeypatch) -> None:
    from app.ui import settings as settings_module

    seen: List[bool] = []

    def fake_sync(enabled: bool) -> str:
        seen.append(enabled)
        return "已登记唤醒守护任务" if enabled else ""

    monkeypatch.setattr(settings_module, "_set_run_at_startup", lambda enabled: "已启用")
    monkeypatch.setattr(settings_module.watchdog, "sync", fake_sync)
    emitted: List[str] = []
    fake_page = type(
        "_Page",
        (),
        {
            "statusMessage": type("_Sig", (), {"emit": staticmethod(emitted.append)})(),
            "_refresh_startup_state": lambda self: None,
        },
    )()
    settings_module.SettingsPage._on_startup_toggle(fake_page, True)
    settings_module.SettingsPage._on_startup_toggle(fake_page, False)
    assert seen == [True, False]
    assert emitted[0] == "已启用；已登记唤醒守护任务"
    assert emitted[1] == "已启用"


def test_watchdog_task_name_is_stable() -> None:
    """任务名是用户会在任务计划程序里看到 / 手动删除的标识，不能随便改。"""
    assert watchdog.TASK_NAME == "RamC WakeGuard"
    assert watchdog.RECOVER_FLAG == "--recover"


def test_register_restart_is_noop_for_source_runs() -> None:
    from app.core import autostart

    assert not getattr(sys, "frozen", False)
    assert autostart.register_restart() is False


def test_register_restart_allows_all_restart_scenarios(monkeypatch) -> None:
    """四个 RESTART_NO_* 都是禁用位：传给系统的 flags 必须是 0（全部允许）。"""
    import ctypes
    from types import SimpleNamespace

    from app.core import autostart

    seen: list[tuple[str, int]] = []

    def fake_register(args, flags):
        seen.append((args, flags))
        return 0

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(RegisterApplicationRestart=fake_register))
    )
    assert autostart.register_restart() is True
    assert seen == [("--recover", 0)]