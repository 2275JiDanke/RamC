"""AP85 磁盘体验测试：默认值与文档统一、上次清理/可回收预估、只读分析展示、可选提醒不自动删。"""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path
from typing import List

import pytest
from PySide6.QtCore import Qt

from app.core import datadir
from app.core.disk_clean import (
    AGE_CHOICES,
    DEFAULT_AGE_DAYS,
    DEFAULT_REMINDER_DAYS,
    REMINDER_DAY_CHOICES,
    DiskCleanScanner,
    DiskItem,
    DiskLastClean,
    DiskScan,
    DuplicateGroup,
    DuplicateScan,
    LargeFile,
    LargeFileScan,
    estimate_reclaim,
    load_last_clean,
    reminder_status,
    save_last_clean,
)
from app.ui.disk_page import DiskPage


def _touch(path: Path, data: bytes, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class _FakeRecycle:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: List[Path] = []

    def __call__(self, path: Path):
        self.calls.append(path)
        if self.ok:
            with contextlib.suppress(OSError):
                path.unlink()
            return True, "moved"
        return False, "recycle unavailable"


def test_ap85_reclaim_estimate_is_read_only_and_tracks_selection():
    items = [
        DiskItem("C:/tmp/a.tmp", "user_temp", "用户临时文件", 100, 1.0, "C:/tmp"),
        DiskItem("C:/tmp/b.tmp", "user_temp", "用户临时文件", 250, 1.0, "C:/tmp"),
    ]
    scan = DiskScan(items=items, truncated=True)
    full = estimate_reclaim(scan)
    assert (full.item_count, full.total_bytes) == (2, 350)
    assert full.selected_count == 0 and full.selected_bytes == 0
    assert full.truncated is True and full.recycle_pending is True
    partial = estimate_reclaim(scan, [items[1]])
    assert (partial.selected_count, partial.selected_bytes) == (1, 250)
    permanent = estimate_reclaim(scan, mode="permanent")
    assert permanent.recycle_pending is False


def test_ap85_reminder_status_only_reminds_and_resets_on_clean():
    now = 1_800_000_000.0
    off = reminder_status(False, 30, now, last_reminder_ts=0.0)
    assert off.due is False and off.next_due_ts == 0.0
    first = reminder_status(True, 30, now)
    assert first.due is True and first.next_due_ts == now
    recent = reminder_status(True, 30, now, last_reminder_ts=now - 86400)
    assert recent.due is False and recent.next_due_ts == now - 86400 + 30 * 86400
    due = reminder_status(True, 30, now, last_reminder_ts=now - 31 * 86400)
    assert due.due is True
    cleaned = reminder_status(
        True, 30, now, last_reminder_ts=now - 60 * 86400, last_clean_ts=now - 86400
    )
    assert cleaned.due is False
    assert cleaned.anchor_ts == now - 86400
    # 非法间隔回退到合法区间；NaN 时间戳被忽略
    weird = reminder_status(True, 0, now, last_reminder_ts=float("nan"))
    assert weird.interval_days == 1 and weird.due is True


def test_ap85_last_clean_roundtrip_and_damage_guards(tmp_path):
    state = tmp_path / "disk_state.json"
    record = DiskLastClean(timestamp=1_800_000_000.0, freed_bytes=4096, ok_count=3, fail_count=1)
    assert save_last_clean(record, state) is True
    loaded = load_last_clean(state)
    assert loaded == record
    # 损坏 / 越界 / 超大 JSON 静默降级
    state.write_text("{bad json", encoding="utf-8")
    assert load_last_clean(state) is None
    state.write_text(
        json.dumps({"last_clean": {"timestamp": -1, "freed_bytes": 1}}), encoding="utf-8"
    )
    assert load_last_clean(state) is None
    state.write_text(
        json.dumps({"last_clean": {"timestamp": 1, "freed_bytes": -5}}), encoding="utf-8"
    )
    assert load_last_clean(state) is None
    state.write_text(" " * (70 * 1024), encoding="utf-8")
    assert load_last_clean(state) is None
    assert load_last_clean(tmp_path / "missing.json") is None
    # 非法记录拒绝落盘
    assert save_last_clean(DiskLastClean(timestamp=0.0), state) is False
    assert save_last_clean(DiskLastClean(timestamp=float("nan")), state) is False


def test_ap85_last_clean_rejects_symlink_target(tmp_path):
    target = tmp_path / "real.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "disk_state.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("当前环境不允许创建符号链接")
    record = DiskLastClean(timestamp=1_800_000_000.0, freed_bytes=1, ok_count=1, fail_count=0)
    assert save_last_clean(record, link) is False
    assert target.read_text(encoding="utf-8") == "{}"


def test_ap85_datadir_includes_disk_state_path():
    rows = dict(datadir.describe())
    assert rows["磁盘清理记录"] == str(datadir.disk_state_path())
    assert datadir.disk_state_path().name == "disk_state.json"


def test_ap85_config_defaults_for_disk_reminder(config):
    assert config.get("cleanup.disk_reminder_enabled") is False
    assert config.get("cleanup.disk_reminder_days") == DEFAULT_REMINDER_DAYS == 30
    assert config.get("meta.disk_last_reminder_ts") == 0.0
    config.set("cleanup.disk_reminder_days", 999)
    assert config.get("cleanup.disk_reminder_days") == 365
    config.set("cleanup.disk_reminder_days", 0)
    assert config.get("cleanup.disk_reminder_days") == 1


def test_ap85_disk_page_shows_reclaim_estimate_and_selection(tmp_path, qapp):
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    _touch(root / "a.tmp", b"A" * 100, old)
    _touch(root / "b.tmp", b"B" * 300, old)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner=scanner)
    assert page.lbl_reclaim.text() == "可回收预估：尚未扫描"
    assert page.lbl_last_clean.text() == "上次清理：尚无记录"
    assert page.lbl_reclaim.textFormat() == Qt.TextFormat.PlainText
    for key, box in page.category_checks.items():
        box.setChecked(key == "user_temp")
    page.refresh()
    assert "可回收预估：400 B（2 项）" in page.lbl_reclaim.text()
    assert "清空回收站前不会真正腾出磁盘空间" in page.lbl_reclaim.text()
    page._set_all_checked(True)
    assert "已勾选预计释放 400 B" in page.lbl_reclaim.text()
    page._set_all_checked(False)
    assert "已勾选预计释放" not in page.lbl_reclaim.text()
    page.close()


def test_ap85_disk_page_clean_persists_last_release(tmp_path, qapp, monkeypatch):
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    a = _touch(root / "a.tmp", b"A" * 10, old)
    b = _touch(root / "b.tmp", b"B" * 20, old)
    state = tmp_path / "disk_state.json"
    recycle = _FakeRecycle(ok=True)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    page = DiskPage(scanner=scanner, state_path=state, now_func=lambda: 1_800_000_000.0)
    for key, box in page.category_checks.items():
        box.setChecked(key == "user_temp")
    page.refresh()
    page._set_all_checked(True)
    monkeypatch.setattr(page, "_ask_confirmation", lambda selected: False)
    page._clean_selected()
    assert not a.exists() and not b.exists()
    assert state.is_file()
    loaded = load_last_clean(state)
    assert loaded is not None
    assert (loaded.freed_bytes, loaded.ok_count, loaded.fail_count) == (30, 2, 0)
    assert "上次清理：" in page.lbl_last_clean.text()
    assert "30 B" in page.lbl_last_clean.text()
    page.close()

    # 重启后（重新构造页面）仍能看到上次释放记录
    page2 = DiskPage(
        scanner=DiskCleanScanner(root_overrides={"user_temp": [root]}),
        state_path=state,
    )
    assert "30 B" in page2.lbl_last_clean.text()
    assert "2 项" in page2.lbl_last_clean.text()
    page2.close()


def test_ap85_disk_page_failed_clean_still_reports_but_does_not_anchor_reminder(
    tmp_path, qapp, monkeypatch
):
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    a = _touch(root / "a.tmp", b"A" * 10, old)
    state = tmp_path / "disk_state.json"
    recycle = _FakeRecycle(ok=False)
    config = __import__("app.core.config", fromlist=["Config"]).Config(
        str(tmp_path / "config.json")
    )
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    page = DiskPage(
        scanner=scanner,
        config=config,
        state_path=state,
        now_func=lambda: 1_800_000_000.0,
    )
    for key, box in page.category_checks.items():
        box.setChecked(key == "user_temp")
    page.refresh()
    page._set_all_checked(True)
    monkeypatch.setattr(page, "_ask_confirmation", lambda selected: False)
    page._clean_selected()
    assert a.exists()
    assert "失败 1 项" in page.lbl_last_clean.text()
    loaded = load_last_clean(state)
    assert loaded is not None and loaded.fail_count == 1 and loaded.ok_count == 0
    # 开启提醒后，失败尝试不重置提醒周期：仍视为已到期
    page.chk_remind.setChecked(True)
    assert "到期" in page.lbl_reminder_status.text()
    page.close()


def test_ap85_disk_page_reminder_controls_persist_without_deleting(tmp_path, qapp):
    from app.core.config import Config

    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    victim = _touch(root / "stay.tmp", b"KEEP", old)
    config = Config(str(tmp_path / "config.json"))
    page = DiskPage(
        scanner=DiskCleanScanner(root_overrides={"user_temp": [root]}),
        config=config,
        state_path=tmp_path / "disk_state.json",
        now_func=lambda: 1_800_000_000.0,
    )
    assert page.chk_remind.isChecked() is False
    assert page.cmb_remind_days.count() == len(REMINDER_DAY_CHOICES) == 4
    assert "只提醒" in page.lbl_reminder_status.text()
    page.chk_remind.setChecked(True)
    assert config.get("cleanup.disk_reminder_enabled") is True
    assert "到期" in page.lbl_reminder_status.text()
    idx = page.cmb_remind_days.findData(14)
    page.cmb_remind_days.setCurrentIndex(idx)
    assert config.get("cleanup.disk_reminder_days") == 14
    # 提醒只改设置与提示，不删任何文件
    assert victim.exists() and victim.read_bytes() == b"KEEP"
    page.close()

    page2 = DiskPage(
        scanner=DiskCleanScanner(root_overrides={"user_temp": [root]}),
        config=config,
        state_path=tmp_path / "disk_state.json",
    )
    assert page2.chk_remind.isChecked() is True
    assert page2.cmb_remind_days.currentData() == 14
    page2.close()


def test_ap85_large_and_duplicate_summary_include_totals(tmp_path, qapp, monkeypatch):
    root = tmp_path / "docs"
    big = _touch(root / "movie.bin", b"B" * 60, time.time() - 3600)
    dup_a = _touch(root / "dup_a.bin", b"D" * 40, time.time() - 3600)
    dup_b = _touch(root / "dup_b.bin", b"D" * 40, time.time() - 3600)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [tmp_path / "user_temp"]})
    large = LargeFileScan(
        files=[LargeFile(str(big), 2 * 1024**3, time.time())],
        total_large=3,
        total_scanned=120,
        roots=[str(root)],
        min_mb=100,
    )
    dup = DuplicateScan(
        groups=[DuplicateGroup(size=5 * 1024 * 1024, files=[str(dup_a), str(dup_b)])],
        total_groups=1,
        total_wasted_bytes=5 * 1024 * 1024,
        total_scanned=120,
        hashed_files=2,
        roots=[str(root)],
        min_mb=1,
    )
    monkeypatch.setattr(scanner, "analyze_large_files", lambda: large)
    monkeypatch.setattr(scanner, "analyze_duplicates", lambda: dup)
    page = DiskPage(scanner=scanner)
    page._analyze_large()
    page._analyze_duplicates()
    assert "共发现 3 个大文件" in page.lbl_large_summary.text()
    assert "合计 2.0 GB" in page.lbl_large_summary.text()
    assert "涉及 2 个文件" in page.lbl_dup_summary.text()
    assert "理论可省 5.0 MB" in page.lbl_dup_summary.text()
    assert page.large_tree.topLevelItemCount() == 1
    assert page.dup_tree.topLevelItemCount() == 1
    for path in (big, dup_a, dup_b):
        assert path.exists()
    page.close()


def test_ap85_main_window_reminder_notifies_once_and_never_cleans(
    main_window, tmp_path, monkeypatch
):
    window = main_window
    monkeypatch.setattr(window.tray_controller, "notify", lambda *_a, **_k: None)
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    victim = _touch(root / "keep.tmp", b"KEEP", old)
    window.config.set("cleanup.disk_reminder_enabled", False)
    before = len(window.notification_store.items)
    assert window._maybe_disk_reminder(now=time.time() + 400 * 86400) is False
    assert len(window.notification_store.items) == before

    window.config.set("cleanup.disk_reminder_enabled", True)
    window.config.set("cleanup.disk_reminder_days", 7)
    window.config.set("meta.disk_last_reminder_ts", 0.0)
    window._disk_reminder_next_check = 0.0
    now = time.time() + 400 * 86400
    assert window._maybe_disk_reminder(now=now) is True
    assert len(window.notification_store.items) == before + 1
    assert victim.exists() and victim.read_bytes() == b"KEEP"
    first_ts = float(window.config.get("meta.disk_last_reminder_ts"))
    assert first_ts == now
    # 冷却期（60 秒检查节流）内不重复检查
    assert window._maybe_disk_reminder(now=now) is False
    window._disk_reminder_next_check = 0.0
    assert window._maybe_disk_reminder(now=now + 2 * 86400) is False
    assert len(window.notification_store.items) == before + 1
    window._disk_reminder_next_check = 0.0
    assert window._maybe_disk_reminder(now=now + 8 * 86400) is True
    assert victim.exists()


def test_ap85_i18n_catalog_z_and_ui_coverage():
    from app.core.i18n_catalog_ui import UI_CATALOG
    from app.core.i18n_catalog_ui_z import ROW_COUNT, ROWS

    assert ROW_COUNT == len(ROWS) == 20
    for row in ROWS:
        assert len(row) == 4 and all(part.strip() for part in row)
    required = [
        "{n} 类白名单",
        "计划提醒：定期提醒我检查磁盘清理",
        "计划提醒未开启（只提醒，不自动删除任何文件）",
        "可回收预估：尚未扫描",
        "上次清理：尚无记录",
        "该检查磁盘清理了",
        "已到磁盘清理提醒间隔；打开「磁盘清理」页扫描并按需手动勾选清理。只提醒，不会自动删除任何文件。",
    ]
    for key in required:
        assert key in UI_CATALOG
        assert UI_CATALOG[key]["en"] and UI_CATALOG[key]["ja"] and UI_CATALOG[key]["zh-TW"]


def test_ap85_defaults_and_docs_are_unified():
    readme = Path("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| 磁盘清理 |"))
    assert "0 天 = 全部" in row
    assert "默认 0 天即全部" in row
    assert "默认 7 天" not in row
    assert "清理扫描不扫描文档 / 桌面 / 下载目录" in row
    assert "只读分析会统计这些用户目录" in row
    assert "只提醒" in row
    help_zh = Path("app/ui/help.py").read_text(encoding="utf-8")
    assert "年龄阈值默认「全部」即 0 天" in help_zh
    assert "只读分析会统计下载" in help_zh
    assert "计划提醒仅发应用内通知" in help_zh
    assert DEFAULT_AGE_DAYS == 0 and 0 in AGE_CHOICES
    assert REMINDER_DAY_CHOICES == (7, 14, 30, 90)


def test_ap85_whitelist_and_path_validation_regression(tmp_path):
    from app.core.disk_clean import CATEGORY_KEYS

    assert CATEGORY_KEYS == (
        "user_temp",
        "browser_cache",
        "dev_cache",
        "crash_dumps",
        "windows_update",
        "windows_temp",
    )
    root = tmp_path / "user_temp"
    outside = _touch(tmp_path / "outside.txt", b"secret")
    root.mkdir(parents=True, exist_ok=True)
    recycle = _FakeRecycle(ok=True)
    scanner = DiskCleanScanner(
        root_overrides={"user_temp": [root]},
        protected_roots=[tmp_path / "protected"],
        recycle_func=recycle,
    )
    forged = DiskItem(str(outside), "user_temp", "用户临时文件", 6, time.time(), str(root))
    summary = scanner.clean_items([forged], mode="recycle")
    assert summary.ok_count == 0 and summary.fail_count == 1
    assert recycle.calls == []
    assert outside.exists() and outside.read_bytes() == b"secret"
