"""v0.68.0 发布前深度自扫回归：更新通道边界、状态文案与回滚容错。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import i18n, update_channel  # noqa: E402
from app.core import update as upd  # noqa: E402
from app.ui import settings_update  # noqa: E402


def test_rejected_status_uses_unknown_version_without_blank_gap() -> None:
    i18n.set_language("zh-CN")
    try:
        result = update_channel.UpdateFeedResult(
            ok=False, status="invalid_signature", error="验签失败"
        )
        text = settings_update.format_update_status(result)
        assert "未知版本" in text
        assert "候选更新  " not in text
        assert "  验签" not in text
    finally:
        i18n.set_language("zh-CN")


def test_update_available_without_install_shows_matching_rejection_detail() -> None:
    i18n.set_language("zh-CN")
    try:
        preview = upd.UpdatePreview(version="9.9.9", channel="stable")
        result = update_channel.UpdateFeedResult(
            ok=True,
            status="update_available",
            channel="stable",
            error="资产校验失败",
            preview=preview,
            rejections=[
                {
                    "manifest": "manifest.json",
                    "status": "asset_invalid",
                    "detail": "资产 SHA-256 不一致（文件损坏或被替换）",
                }
            ],
        )
        # can_install 为 False（asset_check 为空），必须显示具体拒绝原因而不是空泛错误
        assert result.can_install is False
        text = settings_update.format_update_status(result)
        assert "9.9.9" in text
        assert "资产 SHA-256 不一致" in text
    finally:
        i18n.set_language("zh-CN")


@pytest.mark.parametrize(
    "raw",
    [
        r"\\server\share\updates",
        "//server/share/updates",
        "relative-updates",
    ],
)
def test_check_feed_rejects_non_local_or_relative_paths(tmp_path: Path, raw: str) -> None:
    result = update_channel.check_feed(raw, "stable", trust_path=tmp_path / "trust.json")
    assert result.status == "invalid_feed"
    assert not result.ok and not result.can_install
    assert "本地绝对路径" in result.error


def test_check_feed_bounds_directory_entries(tmp_path: Path) -> None:
    feed = tmp_path / "many"
    feed.mkdir()
    for index in range(update_channel.MAX_FEED_ENTRIES + 1):
        (feed / f"f{index:04d}.txt").write_text("x", encoding="utf-8")
    result = update_channel.check_feed(feed, "stable")
    assert result.status == "invalid_feed"
    assert "条目过多" in result.error
    assert result.checked == 0


def test_latest_backup_skips_shadowing_directory(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    valid = backups / "RamC.exe.20261220-010101.bak"
    valid.write_bytes(b"OLD-EXE")
    os.utime(valid, (1_700_000_000, 1_700_000_000))
    shadow = backups / "RamC.exe.20261221-010101.bak"
    shadow.mkdir()  # 同名目录不应挡住真正可用的备份文件
    found = upd.latest_backup(backups, "RamC.exe")
    assert found == valid

    target = tmp_path / "RamC.exe"
    target.write_bytes(b"NEW-EXE")
    used, error = upd.rollback_update(target, backup_dir=backups)
    assert not error and used == valid
    assert target.read_bytes() == b"OLD-EXE"


def test_scheduled_update_check_resets_guard() -> None:
    from app.ui.main_window import MainWindow

    calls = []
    fake = SimpleNamespace(_update_check_scheduled=True, _auto_check_update=lambda: calls.append(1))
    MainWindow._run_scheduled_update_check(fake)  # type: ignore[arg-type]
    assert fake._update_check_scheduled is False
    assert calls == [1]
