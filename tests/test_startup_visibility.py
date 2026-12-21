"""启动可见性：手动双击必须显示窗口，只有开机自启才允许隐藏到托盘。"""

from __future__ import annotations

from main import _wants_start_hidden


def test_manual_launch_is_always_visible() -> None:
    assert _wants_start_hidden(["main.py"], start_minimized=True, tray_visible=True) is False


def test_autostart_hides_only_when_enabled_and_tray_available() -> None:
    assert _wants_start_hidden(
        ["main.py", "--autostart"], start_minimized=True, tray_visible=True
    )
    assert not _wants_start_hidden(
        ["main.py", "--autostart"], start_minimized=False, tray_visible=True
    )
    assert not _wants_start_hidden(
        ["main.py", "--autostart"], start_minimized=True, tray_visible=False
    )


def test_autostart_flag_is_case_insensitive() -> None:
    assert _wants_start_hidden(
        ["main.py", "--AUTOSTART"], start_minimized=True, tray_visible=True
    )
