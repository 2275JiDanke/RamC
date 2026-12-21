"""v0.57.0 / AP38：阶段 C2 磁盘空间清理测试。

覆盖：
  1. 白名单类别与环境目录解析；
  2. 年龄阈值筛选、类别过滤、保护目录跳过、截断提示、读取异常降级；
  3. 清理优先回收站、失败不擅自永久删除、显式回退永久删除、路径白名单与
     伪造路径 / 根目录 / 受保护目录拒绝；
  4. 大文件与重复文件只读分析（排序、分组、上限、不删除文件、不修改内容）；
  5. 磁盘清理页界面与主窗口懒加载。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt

import app.ui.disk_page as disk_page_module
from app.core import datadir
from app.core.disk_clean import (
    CATEGORIES,
    CATEGORY_KEYS,
    CATEGORY_LABELS,
    DiskCleanScanner,
    DiskItem,
    DuplicateGroup,
    DuplicateScan,
    LargeFile,
    LargeFileScan,
    default_category_roots,
    filter_cleanable_categories,
    guess_category_for_path,
)
from app.core.format import fmt_bytes
from app.ui.disk_page import DiskCleanConfirmDialog, DiskPage


def _touch(path: Path, content: bytes, mtime: Optional[float] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class FakeRecycle:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: List[Path] = []
        self.moved: List[Path] = []

    def __call__(self, path: Path) -> Tuple[bool, str]:
        self.calls.append(path)
        if not self.ok:
            return False, "回收站不可用"
        self.moved.append(path)
        path.unlink()
        return True, ""


# ----------------------------------------------------------------------
# 白名单与默认目录
# ----------------------------------------------------------------------
def test_whitelist_category_keys_and_labels():
    assert len(CATEGORY_KEYS) == len(set(CATEGORY_KEYS)) == len(CATEGORIES)
    assert CATEGORY_KEYS == (
        "user_temp",
        "browser_cache",
        "dev_cache",
        "crash_dumps",
        "windows_update",
        "windows_temp",
    )
    assert CATEGORY_LABELS["user_temp"] == "用户临时文件"
    assert filter_cleanable_categories(["dev_cache", "unknown", "user_temp"]) == [
        "user_temp",
        "dev_cache",
    ]
    # 未知类别被忽略，保持内置顺序
    assert filter_cleanable_categories(["nope"]) == []


def test_default_roots_follow_environment(tmp_path):
    local = tmp_path / "Local"
    roaming = tmp_path / "Roaming"
    system = tmp_path / "Windows"
    temp = local / "Temp"
    for path in (
        temp,
        local / "Google" / "Chrome" / "User Data" / "Default" / "Cache" / "Cache_Data",
        local / "Microsoft" / "Edge" / "User Data" / "Profile 1" / "Code Cache",
        local / "Mozilla" / "Firefox" / "Profiles" / "ab12.default" / "cache2",
        local / "pip" / "Cache",
        roaming / "npm-cache",
        local / "CrashDumps",
        system / "Minidump",
        system / "SoftwareDistribution" / "Download",
        system / "Temp",
    ):
        path.mkdir(parents=True, exist_ok=True)
    env = {
        "USERPROFILE": str(tmp_path / "User"),
        "LOCALAPPDATA": str(local),
        "APPDATA": str(roaming),
        "SYSTEMROOT": str(system),
        "TEMP": str(temp),
    }
    roots = default_category_roots(env)
    assert temp in roots["user_temp"]
    assert any("Chrome" in str(p) and p.name == "Cache_Data" for p in roots["browser_cache"])
    assert any("Code Cache" in str(p) for p in roots["browser_cache"])
    assert any(p.name == "cache2" for p in roots["browser_cache"])
    assert local / "pip" / "Cache" in roots["dev_cache"]
    assert roaming / "npm-cache" in roots["dev_cache"]
    assert local / "CrashDumps" in roots["crash_dumps"]
    assert system / "Minidump" in roots["crash_dumps"]
    assert system / "SoftwareDistribution" / "Download" in roots["windows_update"]
    assert system / "Temp" in roots["windows_temp"]
    # 不存在的目录直接省略；浏览器缓存不把书签 / 历史目录收进来
    flat = [str(p) for paths in roots.values() for p in paths]
    assert not any("Bookmarks" in text or "History" in text for text in flat)


# ----------------------------------------------------------------------
# 扫描
# ----------------------------------------------------------------------
def test_scan_filters_by_age_category_and_sorts_by_size(tmp_path):
    root = tmp_path / "user_temp"
    now = 1_700_000_000.0
    old = now - 10 * 86400
    recent = now - 2 * 86400
    a = _touch(root / "small.log", b"x" * 10, old)
    b = _touch(root / "big.tmp", b"x" * 500, old)
    c = _touch(root / "fresh.tmp", b"x" * 900, recent)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=7, categories=["user_temp"], now=now)
    paths = [Path(item.path) for item in scan.items]
    assert paths == [b, a]
    assert c not in paths
    assert all(item.category == "user_temp" for item in scan.items)
    assert scan.total_count == 2 and scan.total_bytes == 510
    assert scan.age_days == 7
    assert scan.categories[0].item_count == 2 and scan.categories[0].total_bytes == 510
    assert scan.truncated is False and scan.warnings == []

    # 年龄阈值放宽到 1 天后，两天前的文件也进入列表
    scan1 = scanner.scan(age_days=1, categories=["user_temp"], now=now)
    assert len(scan1.items) == 3
    # 未选中的类别不扫描
    scan_browser = scanner.scan(age_days=7, categories=["browser_cache"], now=now)
    assert scan_browser.items == []
    assert [c.key for c in scan_browser.categories] == ["browser_cache"]


def test_scan_skips_protected_tree_and_never_lists_root(tmp_path):
    root = tmp_path / "user_temp"
    now = 1_700_000_000.0
    old = now - 10 * 86400
    keep = root / "keep"
    _touch(root / "ok.tmp", b"ok", old)
    _touch(keep / "inside.tmp", b"secret", old)
    scanner = DiskCleanScanner(
        root_overrides={"user_temp": [root]},
        protected_roots=[keep],
    )
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=now)
    assert [Path(item.path).name for item in scan.items] == ["ok.tmp"]
    assert all(Path(item.path) != root for item in scan.items)


def test_scan_truncates_at_max_items(tmp_path):
    root = tmp_path / "user_temp"
    now = 1_700_000_000.0
    old = now - 10 * 86400
    for index in range(5):
        _touch(root / f"f{index}.tmp", b"x" * (index + 1), old)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=now, max_items=2)
    assert len(scan.items) == 2
    assert scan.truncated is True
    assert any("截断" in warning for warning in scan.warnings)


def test_scan_scandir_error_becomes_warning(tmp_path, monkeypatch):
    root = tmp_path / "user_temp"
    now = 1_700_000_000.0
    _touch(root / "ok.tmp", b"ok", now - 10 * 86400)
    real_scandir = os.scandir

    def flaky_scandir(path):
        if Path(path) == root:
            raise PermissionError("拒绝访问")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", flaky_scandir)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=now)
    assert scan.items == []
    assert any("拒绝访问" in warning for warning in scan.warnings)


def test_scan_skips_symlinked_file_or_dir(tmp_path):
    root = tmp_path / "user_temp"
    outside = tmp_path / "outside"
    now = 1_700_000_000.0
    old = now - 10 * 86400
    target = _touch(outside / "target.tmp", b"outside", old)
    _touch(root / "real.tmp", b"real", old)
    link = root / "link.tmp"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        return  # 当前账户没有创建符号链接的权限时跳过
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=now)
    names = {Path(item.path).name for item in scan.items}
    assert names == {"real.tmp"}


def test_guess_category_for_path(tmp_path):
    root = tmp_path / "user_temp"
    root.mkdir()
    nested = root / "a" / "b.tmp"
    nested.parent.mkdir()
    nested.write_bytes(b"x")
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    assert guess_category_for_path(nested, scanner) == "user_temp"
    assert guess_category_for_path(root, scanner) is None
    assert guess_category_for_path(tmp_path / "other.tmp", scanner) is None


# ----------------------------------------------------------------------
# 清理
# ----------------------------------------------------------------------
def _item_for(path: Path, category: str = "user_temp", size: Optional[int] = None) -> DiskItem:
    info = path.stat() if path.exists() else None
    return DiskItem(
        path=str(path),
        category=category,
        category_label=CATEGORY_LABELS.get(category, category),
        size=size if size is not None else (info.st_size if info else 1),
        mtime=info.st_mtime if info else 0.0,
        root=str(path.parent),
    )


def test_clean_prefers_recycle_bin(tmp_path):
    root = tmp_path / "user_temp"
    file = _touch(root / "old.tmp", b"12345")
    recycle = FakeRecycle(ok=True)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    summary = scanner.clean_items([_item_for(file)])
    assert summary.ok_count == 1 and summary.fail_count == 0
    assert summary.freed_bytes == 5
    assert summary.results[0].message == "已移入回收站"
    assert recycle.calls == [file]
    assert not file.exists()


def test_clean_recycle_failure_does_not_delete_by_default(tmp_path):
    root = tmp_path / "user_temp"
    file = _touch(root / "busy.tmp", b"busy")
    recycle = FakeRecycle(ok=False)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    summary = scanner.clean_items([_item_for(file)])
    assert summary.ok_count == 0 and summary.fail_count == 1
    assert "回收站失败" in summary.results[0].message
    assert file.exists()  # 没有擅自永久删除


def test_clean_recycle_failure_can_fallback_when_explicitly_allowed(tmp_path):
    root = tmp_path / "user_temp"
    file = _touch(root / "busy.tmp", b"busy")
    recycle = FakeRecycle(ok=False)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    summary = scanner.clean_items([_item_for(file)], allow_permanent_fallback=True)
    assert summary.ok_count == 1
    assert "永久删除" in summary.results[0].message
    assert not file.exists()


def test_clean_permanent_mode_deletes_valid_file(tmp_path):
    root = tmp_path / "user_temp"
    file = _touch(root / "gone.tmp", b"abc")
    recycle = FakeRecycle(ok=False)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    summary = scanner.clean_items([_item_for(file)], mode="permanent")
    assert summary.ok_count == 1 and summary.mode == "permanent"
    assert not file.exists()
    assert recycle.calls == []


def test_clean_rejects_forged_paths_and_roots(tmp_path):
    root = tmp_path / "user_temp"
    root.mkdir()
    outside = _touch(tmp_path / "outside.tmp", b"keep")
    inside = _touch(root / "inside.tmp", b"keep")
    recycle = FakeRecycle(ok=True)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)

    forged_outside = _item_for(outside)
    forged_root = DiskItem(
        path=str(root),
        category="user_temp",
        category_label="用户临时文件",
        size=1,
        mtime=0.0,
        root=str(root),
    )
    forged_category = _item_for(inside, "not_a_category")
    missing = DiskItem(
        path=str(root / "missing.tmp"),
        category="user_temp",
        category_label="用户临时文件",
        size=1,
        mtime=0.0,
        root=str(root),
    )
    summary = scanner.clean_items(
        [forged_outside, forged_root, forged_category, missing, _item_for(inside)]
    )
    assert summary.ok_count == 1 and summary.fail_count == 4
    assert outside.exists()
    assert root.exists()
    assert not inside.exists()
    assert "白名单" in summary.results[0].message
    assert "普通文件" in summary.results[1].message
    assert "未知类别" in summary.results[2].message
    assert "不存在" in summary.results[3].message
    assert summary.results[4].ok is True
    assert recycle.calls == [inside]


def test_clean_rejects_protected_tree(tmp_path):
    root = tmp_path / "user_temp"
    keep = root / "keep"
    file = _touch(keep / "inside.tmp", b"keep")
    recycle = FakeRecycle(ok=True)
    scanner = DiskCleanScanner(
        root_overrides={"user_temp": [root]},
        protected_roots=[keep],
        recycle_func=recycle,
    )
    summary = scanner.clean_items([_item_for(file)])
    assert summary.ok_count == 0
    assert "受保护" in summary.results[0].message
    assert file.exists() and recycle.calls == []


def test_clean_rejects_wrong_mode(tmp_path):
    scanner = DiskCleanScanner(root_overrides={"user_temp": [tmp_path]})
    try:
        scanner.clean_items([], mode="shred")
    except ValueError as exc:
        assert "不支持" in str(exc)
    else:
        raise AssertionError("非法清理方式应抛出 ValueError")


# ----------------------------------------------------------------------
# 只读分析：大文件 / 重复文件
# ----------------------------------------------------------------------
def test_large_file_analysis_readonly_and_sorted(tmp_path):
    root = tmp_path / "docs"
    small = _touch(root / "small.bin", b"x" * 10)
    mid = _touch(root / "mid.bin", b"x" * 5000)
    big = _touch(root / "big.bin", b"x" * 9000)
    scanner = DiskCleanScanner(analysis_roots=[root])
    result = scanner.analyze_large_files(min_mb=0, limit=2)
    assert [Path(f.path).name for f in result.files] == ["big.bin", "mid.bin"]
    assert result.total_large == 3
    assert result.total_bytes == 14000
    assert result.min_mb == 0
    assert result.truncated is False
    # 只读：文件都还在、内容没变
    for path, size in ((small, 10), (mid, 5000), (big, 9000)):
        assert path.exists() and path.stat().st_size == size


def test_large_file_analysis_truncates_by_max_files(tmp_path):
    root = tmp_path / "docs"
    for index in range(4):
        _touch(root / f"f{index}.bin", b"x" * (index + 1))
    scanner = DiskCleanScanner(analysis_roots=[root])
    result = scanner.analyze_large_files(min_mb=0, max_files=2)
    assert result.truncated is True
    assert any("上限" in w for w in result.warnings)


def test_duplicate_analysis_groups_only_identical_content(tmp_path):
    root = tmp_path / "docs"
    a = _touch(root / "a.txt", b"A" * 100)
    b = _touch(root / "b.txt", b"A" * 100)
    c = _touch(root / "c.txt", b"B" * 100)  # 同大小不同内容
    d = _touch(root / "d.txt", b"D" * 50)   # 不同大小
    e = _touch(root / "e.txt", b"D" * 50)
    scanner = DiskCleanScanner(analysis_roots=[root])
    result = scanner.analyze_duplicates(min_mb=0)
    groups = {tuple(Path(p).name for p in g.files): g for g in result.groups}
    assert set(groups) == {("a.txt", "b.txt"), ("d.txt", "e.txt")}
    assert groups[("a.txt", "b.txt")].wasted_bytes == 100
    assert result.total_groups == 2
    assert result.total_wasted_bytes == 150
    assert result.groups[0].wasted_bytes >= result.groups[-1].wasted_bytes
    assert result.hashed_files > 0
    # 只读：所有文件都保持原样
    for path in (a, b, c, d, e):
        assert path.exists()
    assert b.read_bytes() == b"A" * 100


def test_duplicate_analysis_limit_and_hash_cap(tmp_path):
    root = tmp_path / "docs"
    for index in range(4):
        _touch(root / f"g{index}.txt", b"Z" * 64)
    scanner = DiskCleanScanner(analysis_roots=[root])
    limited = scanner.analyze_duplicates(min_mb=0, limit=1)
    assert len(limited.groups) == 1
    assert limited.total_groups == 1
    capped = scanner.analyze_duplicates(min_mb=0, max_hashed=2)
    assert capped.hashed_files <= 2
    assert any("哈希" in warning for warning in capped.warnings)


def test_default_analysis_roots_only_use_selected_roots(tmp_path):
    a = tmp_path / "Downloads"
    b = tmp_path / "Documents"
    a.mkdir()
    b.mkdir()
    _touch(a / "x.bin", b"1")
    scanner = DiskCleanScanner(analysis_roots=[a, b, tmp_path / "missing"])
    assert scanner.default_analysis_roots() == [a, b]


def test_format_bytes_helper():
    assert fmt_bytes(0) == "0 B"
    assert fmt_bytes(512) == "512 B"
    assert fmt_bytes(1024) == "1.0 KB"
    assert fmt_bytes(1024 * 1024 * 1.5) == "1.5 MB"
    assert fmt_bytes(1024 ** 3 * 2) == "2.0 GB"
    assert fmt_bytes(-1) == "—"
    assert fmt_bytes("bad") == "—"


def test_datadir_disk_paths_exist_in_describe():
    rows = dict(datadir.describe())
    assert "启动项记录" in rows
    assert "清理历史" in rows


# ----------------------------------------------------------------------
# 磁盘清理页（Qt 界面）
# ----------------------------------------------------------------------
def _select_only(page: DiskPage, key: str = "user_temp") -> None:
    for name, box in page.category_checks.items():
        box.setChecked(name == key)


def test_disk_page_scan_render_and_selection(tmp_path, qapp):
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    _touch(root / "small.log", b"x" * 10, old)
    _touch(root / "big.tmp", b"x" * 500, old)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner=scanner)
    _select_only(page)
    page.refresh()

    assert page.tree.topLevelItemCount() == 2
    assert page.stat_space.value.text() == "510 B"
    assert page.stat_files.value.text() == "2"
    assert page.lbl_list_summary.text().startswith("共 2 项")
    assert page.stat_selected.value.text() == "0"
    assert page.btn_clean.isEnabled() is False
    # 默认按大小降序，最大文件在首行
    first = page.tree.topLevelItem(0)
    assert "big.tmp" in first.text(0)
    first.setCheckState(0, Qt.Checked)
    assert page.stat_selected.value.text() == "1"
    assert page.btn_clean.isEnabled() is True
    assert page.btn_clean.text() == "清理选中项（1）"
    # 取消勾选后按钮重新禁用
    first.setCheckState(0, Qt.Unchecked)
    assert page.btn_clean.isEnabled() is False
    # 全选 / 取消全选
    page._set_all_checked(True)
    assert len(page.selected_items()) == 2
    page._set_all_checked(False)
    assert page.selected_items() == []
    page.close()


def test_disk_page_empty_state(tmp_path, qapp):
    root = tmp_path / "user_temp"
    root.mkdir()
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner=scanner)
    _select_only(page)
    page.refresh()
    assert page.tree.topLevelItemCount() == 0
    assert page.view_stack.currentIndex() == 1
    assert page.btn_clean.isEnabled() is False
    page.close()


def test_disk_page_clean_cancel_and_success(tmp_path, qapp, monkeypatch):
    root = tmp_path / "user_temp"
    old = time.time() - 30 * 86400
    a = _touch(root / "a.tmp", b"A" * 10, old)
    b = _touch(root / "b.tmp", b"B" * 20, old)
    recycle = FakeRecycle(ok=True)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]}, recycle_func=recycle)
    page = DiskPage(scanner=scanner)
    _select_only(page)
    page.refresh()
    page._set_all_checked(True)

    # 取消确认：不调用清理、文件原样保留
    monkeypatch.setattr(page, "_ask_confirmation", lambda selected: None)
    page._clean_selected()
    assert recycle.calls == []
    assert a.exists() and b.exists()

    # 确认并允许回退（对话框默认不永久删除）：默认走回收站
    monkeypatch.setattr(page, "_ask_confirmation", lambda selected: False)
    page._clean_selected()
    assert len(recycle.calls) == 2
    assert not a.exists() and not b.exists()
    assert "已清理 2 项" in page.lbl_result.text()
    assert "30 B" in page.lbl_result.text()
    assert page.tree.topLevelItemCount() == 0
    page.close()


def test_disk_page_clean_no_selection_emits_status(tmp_path, qapp):
    root = tmp_path / "user_temp"
    _touch(root / "a.tmp", b"A", time.time() - 30 * 86400)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner=scanner)
    _select_only(page)
    page.refresh()
    messages: List[str] = []
    page.statusMessage.connect(messages.append)
    page._clean_selected()
    assert messages == ["请先勾选要清理的文件"]
    page.close()


def test_disk_confirm_dialog_default_no_permanent(qapp):
    dialog = DiskCleanConfirmDialog(
        count=3,
        total_bytes=2048,
        categories=["用户临时文件", "浏览器缓存"],
        age_days=7,
    )
    assert dialog.allow_permanent is False
    assert dialog.btn_confirm.objectName() == "Danger"
    assert dialog.btn_cancel.objectName() == "Ghost"
    dialog.chk_permanent.setChecked(True)
    assert dialog.allow_permanent is True
    dialog.close()


def test_disk_page_analysis_cards(tmp_path, qapp, monkeypatch):
    root = tmp_path / "docs"
    big = _touch(root / "movie.bin", b"B" * 60, time.time() - 3600)
    dup_a = _touch(root / "dup_a.bin", b"D" * 40, time.time() - 3600)
    dup_b = _touch(root / "dup_b.bin", b"D" * 40, time.time() - 3600)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [tmp_path / "user_temp"]})
    large = LargeFileScan(
        files=[LargeFile(str(big), 2048 * 1024 * 1024, time.time())],
        total_large=3,
        total_scanned=120,
        roots=[str(root)],
        min_mb=100,
    )
    dup = DuplicateScan(
        groups=[
            DuplicateGroup(
                size=1024 * 1024 * 5,
                files=[str(dup_a), str(dup_b)],
            )
        ],
        total_groups=1,
        total_wasted_bytes=1024 * 1024 * 5,
        total_scanned=120,
        hashed_files=2,
        roots=[str(root)],
        min_mb=1,
    )
    monkeypatch.setattr(scanner, "analyze_large_files", lambda: large)
    monkeypatch.setattr(scanner, "analyze_duplicates", lambda: dup)
    page = DiskPage(scanner=scanner)
    assert page.large_stack.currentIndex() == 0
    assert page.dup_stack.currentIndex() == 0
    page._analyze_large()
    page._analyze_duplicates()
    assert page.large_stack.currentIndex() == 1
    assert page.large_tree.topLevelItemCount() == 1
    assert "2.0 GB" in page.large_tree.topLevelItem(0).text(1)
    assert "共发现 3 个大文件" in page.lbl_large_summary.text()
    assert page.dup_stack.currentIndex() == 1
    assert page.dup_tree.topLevelItemCount() == 1
    assert "2 份" in page.dup_tree.topLevelItem(0).text(1)
    assert "5.0 MB" in page.dup_tree.topLevelItem(0).text(3)
    assert "理论可省 5.0 MB" in page.lbl_dup_summary.text()
    # 只读分析不改动任何文件
    for path in (big, dup_a, dup_b):
        assert path.exists()
    page.close()


def test_main_window_disk_page_lazy_and_nav(main_window, tmp_path, monkeypatch, qtbot):
    root = tmp_path / "user_temp"
    _touch(root / "lazy.tmp", b"lazy", time.time() - 30 * 86400)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    monkeypatch.setattr(disk_page_module, "DiskCleanScanner", lambda: scanner)
    assert main_window._disk_page is None
    main_window._switch_page(5, show=False)
    assert main_window._disk_page is not None
    assert main_window.nav_group.button(5).isChecked()
    qtbot.waitUntil(
        lambda: main_window.disk_page.tree.topLevelItemCount() >= 1, timeout=5000
    )
    paths = [
        main_window.disk_page.tree.topLevelItem(i).data(0, Qt.UserRole)
        for i in range(main_window.disk_page.tree.topLevelItemCount())
    ]
    assert any(str(path).endswith("lazy.tmp") for path in paths)
    ids = [main_window.nav_group.id(btn) for btn in main_window.nav_buttons]
    assert ids == [0, 1, 4, 5, 2, 3]
    # 按类别下拉与年龄下拉默认值
    assert main_window.disk_page.selected_age_days() == 0
    assert main_window.disk_page.selected_categories() == list(CATEGORY_KEYS)