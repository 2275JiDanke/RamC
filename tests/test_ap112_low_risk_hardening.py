"""AP112：三项低风险观察项加固回归。"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import adaptive, datadir, diagnostic, safe_fs


def _norm(path: object) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        timeout=30,
    )
    if result.returncode != 0:
        pytest.skip(f"当前环境无法创建目录联接：{result.stderr!r}")


def _remove_junction(link: Path) -> None:
    if link.exists() or link.is_symlink():
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=30)


# ---------------------------------------------------------------------------
# 1. diagnostic._tail_log：有界尾部读取，不跟随链接 / 重解析点
# ---------------------------------------------------------------------------
def test_diagnostic_tail_log_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "ramc.log").write_text(
        "OLD-MARKER\n" + "x" * 200 + "\nWARN tail C:\\Users\\alice\\x\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(datadir, "log_dir", lambda: logs)
    monkeypatch.setattr(diagnostic, "MAX_LOG_TAIL_BYTES", 64)

    tail = diagnostic._tail_log(5)
    assert "OLD-MARKER" not in tail
    assert "WARN tail" in tail


def test_diagnostic_tail_log_rejects_oversized_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "ramc.log").write_text("0123456789" * 4, encoding="utf-8")
    monkeypatch.setattr(datadir, "log_dir", lambda: logs)
    monkeypatch.setattr(diagnostic, "MAX_LOG_SOURCE_BYTES", 10)

    tail = diagnostic._tail_log(5)
    assert "读取日志失败" in tail and "过大" in tail


def test_diagnostic_tail_log_rejects_junction_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real_logs"
    real.mkdir()
    (real / "ramc.log").write_text("SAFE-LOG\n", encoding="utf-8")
    link = tmp_path / "linked_logs"
    _junction(link, real)
    try:
        monkeypatch.setattr(datadir, "log_dir", lambda: link)
        tail = diagnostic._tail_log(5)
        assert "读取日志失败" in tail
        assert "SAFE-LOG" not in tail
    finally:
        _remove_junction(link)


def test_diagnostic_tail_log_missing_and_limit_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(datadir, "log_dir", lambda: tmp_path / "missing")
    assert diagnostic._tail_log(5) == "（没有日志文件）"
    assert diagnostic._tail_log(0) == ""


# ---------------------------------------------------------------------------
# 2. adaptive：系统盘推导不再读取可伪造的 SYSTEMDRIVE
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("c", "C"),
        ("d:", "D"),
        ("E:\\", "E"),
        ("f:/", "F"),
        ("", ""),
        ("C:relative", ""),
        (r"C:\Windows\System32", ""),
        (r"\\server\share", ""),
        ("CC:", ""),
    ],
)
def test_windows_drive_letter_validation(raw: str, expected: str) -> None:
    assert adaptive._windows_drive_letter(raw) == expected


def test_windows_drive_letter_ignores_systemdrive_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SYSTEMDRIVE", "Z:")
    monkeypatch.setattr(
        adaptive.winpath, "system_directory", lambda: Path(r"D:\Windows\System32")
    )
    assert adaptive._windows_drive_letter(None) == "D"
    monkeypatch.setattr(adaptive.winpath, "system_directory", lambda: None)
    assert adaptive._windows_drive_letter(None) == "C"


def test_windows_disk_detection_rejects_non_drive_argument() -> None:
    assert adaptive._detect_disk_type_windows(r"C:\Windows\System32") == adaptive.DISK_UNKNOWN
    assert adaptive._detect_disk_type_windows(r"\\server\share") == adaptive.DISK_UNKNOWN


# ---------------------------------------------------------------------------
# 3. safe_fs.open_no_follow：Windows CreateFileW 无跟随打开
# ---------------------------------------------------------------------------
def test_open_no_follow_exclusive_create_and_read_write(tmp_path: Path) -> None:
    token = tmp_path / "token.bin"
    create_flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOINHERIT", 0)
    )
    fd = safe_fs.open_no_follow(token, create_flags, 0o600)
    try:
        os.write(fd, b"abc")
    finally:
        os.close(fd)
    assert token.read_bytes() == b"abc"

    with pytest.raises(OSError):
        safe_fs.open_no_follow(token, create_flags, 0o600)

    fd = safe_fs.open_no_follow(token, os.O_RDONLY)
    try:
        assert os.read(fd, 10) == b"abc"
    finally:
        os.close(fd)

    target = tmp_path / "data.bin"
    fd = safe_fs.open_no_follow(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, b"xyz")
    finally:
        os.close(fd)
    assert target.read_bytes() == b"xyz"


def test_open_no_follow_rejects_directory_target(tmp_path: Path) -> None:
    with pytest.raises(safe_fs.SafePathError):
        safe_fs.open_no_follow(tmp_path, os.O_RDONLY)


def test_open_no_follow_rejects_junction_after_lstat_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模拟 lstat 预检通过后目标被替换为目录联接：句柄级校验仍须失败关闭。"""
    if os.name != "nt":
        pytest.skip("Windows 目录联接测试")
    real = tmp_path / "real"
    real.mkdir()
    (real / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")
    link = tmp_path / "link"
    _junction(link, real)
    original_lstat = os.lstat

    def fake_lstat(candidate: object) -> Any:
        if _norm(candidate) == _norm(link):
            return SimpleNamespace(
                st_mode=stat.S_IFREG | 0o644,
                st_file_attributes=0,
                st_size=0,
            )
        return original_lstat(candidate)

    monkeypatch.setattr(safe_fs.os, "lstat", fake_lstat)
    try:
        with pytest.raises((safe_fs.SafePathError, OSError)):
            safe_fs.open_no_follow(link, os.O_RDONLY)
    finally:
        _remove_junction(link)