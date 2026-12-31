"""重启 / 提权重启的参数保留：--data-dir 等必须带到新实例。"""

from __future__ import annotations

import subprocess
import sys

from app.core import elevate


def test_frozen_relaunch_keeps_data_dir_and_drops_one_shot_flags(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\RamC\RamC.exe")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            r"C:\Apps\RamC\RamC.exe",
            "--data-dir",
            r"D:\Portable Data",
            "--autostart",
            "--recover",
            "--theme",
            "dark",
        ],
    )
    exe, params = elevate.current_target()
    assert exe == r"C:\Apps\RamC\RamC.exe"
    assert params == subprocess.list2cmdline(["--data-dir", r"D:\Portable Data", "--theme", "dark"])
    assert "Portable Data" in params and "autostart" not in params and "recover" not in params


def test_source_relaunch_keeps_script_and_args(monkeypatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", str(sys.executable))
    monkeypatch.setattr(sys, "argv", ["main.py", "--data-dir", "D:/Portable Data", "--recover"])
    exe, params = elevate.current_target()
    assert exe.lower().endswith("python.exe") or exe.lower().endswith("pythonw.exe")
    assert "main.py" in params
    assert "Portable Data" in params
    assert "recover" not in params
