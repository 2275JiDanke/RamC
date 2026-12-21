"""会话标记：正常退出清理、异常残留可读、损坏标记不阻断启动。"""

from __future__ import annotations

from app.core import datadir
from app.session import (
    begin,
    crash_path,
    describe,
    end,
    read_stale,
    session_path,
    take_stale,
)


def test_session_lifecycle(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("RAMC_DATA_DIR", raising=False)
    datadir.clear_override()

    assert read_stale() is None
    begin("0.25.2", pid=42)

    info = read_stale()
    assert info is not None
    assert info["version"] == "0.25.2"
    assert info["pid"] == 42
    assert info["started_at"]
    assert "PID 42" in describe(info)

    stale = take_stale()
    assert stale is not None
    assert crash_path().exists()

    end()
    assert not session_path().exists()
    assert not crash_path().exists()


def test_corrupt_session_marker_is_treated_as_crash(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("RAMC_DATA_DIR", raising=False)
    datadir.clear_override()

    session_path().parent.mkdir(parents=True, exist_ok=True)
    session_path().write_text("{not json", encoding="utf-8")

    info = read_stale()
    assert info is not None
    assert info["corrupt"] is True
    assert info["started_at"]
