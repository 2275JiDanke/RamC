"""AP105：磁盘根 / 回收站 / 遍历预算与启动项安全加固回归测试。

覆盖审计 M-1、M-2、L-6 与回收站 PARTIAL：
  - 环境变量 TEMP/TMP 指向 UNC / System32 / 系统或用户配置根时被拒绝；
  - roots_for / 目标校验拒绝系统子树、Program Files/ProgramData、盘符根与禁止子目录；
  - load_last_clean / save_last_clean 使用 safe_fs 单句柄有界读写，拒绝链接与非法路径；
  - _walk_files 流式 scandir、目录计入预算、单目录/深度/待处理队列/耗时硬上限；
  - 默认回收站先句柄校验并在持有句柄下改名到不可预测暂存名，失败回滚；
  - 启动目录使用 Known Folder，不信任 APPDATA/PROGRAMDATA；目录联接无法引导读写；
  - 启动项清单绑定文件名/大小/哈希，拒绝目录外、UNC、ADS、篡改内容与伪造记录。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, List, Optional, Tuple

import pytest

from app.core import disk_clean, startup_items
from app.core.disk_clean import DiskCleanScanner, DiskItem, DiskLastClean
from app.core.startup_items import (
    SOURCE_FOLDER_USER,
    StartupItem,
    StartupManager,
)


# ----------------------------------------------------------------------
# 辅助
# ----------------------------------------------------------------------
class _NoopRegistry:
    def enum_strings(self, *_args: Any) -> List[Tuple[str, str]]:
        return []

    def query_binary(self, *_args: Any) -> Optional[bytes]:
        return None

    def set_binary(self, *_args: Any) -> None:
        raise AssertionError("不应写注册表")

    def delete_value(self, *_args: Any) -> None:
        raise AssertionError("不应删注册表")


def _manager(tmp_path: Path) -> StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    return StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=_NoopRegistry(),
        task_provider=lambda: ([], None),
    )


def _item(manager: StartupManager, name: str) -> StartupItem:
    return StartupItem(
        id=f"{SOURCE_FOLDER_USER}:{name}",
        source=SOURCE_FOLDER_USER,
        source_label=startup_items.SOURCE_LABELS[SOURCE_FOLDER_USER],
        name=name,
        command="",
        location=str(manager.user_folder),
        enabled=True,
        can_toggle=True,
    )


def _touch(path: Path, content: bytes = b"x", mtime: Optional[float] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _item_for(path: Path) -> DiskItem:
    info = path.stat()
    return DiskItem(
        path=str(path),
        category="user_temp",
        category_label="用户临时文件",
        size=info.st_size,
        mtime=info.st_mtime,
        root=str(path.parent),
    )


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


# ----------------------------------------------------------------------
# 1. 磁盘根：环境变量与系统子树
# ----------------------------------------------------------------------
def test_temp_env_unc_system_and_ads_are_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    local = tmp_path / "Local"
    system = tmp_path / "Windows"
    (local / "Temp").mkdir(parents=True)
    (system / "Temp").mkdir(parents=True)
    base_env = {
        "USERPROFILE": str(tmp_path / "User"),
        "LOCALAPPDATA": str(local),
        "APPDATA": str(tmp_path / "Roaming"),
        "SYSTEMROOT": str(system),
    }
    # 合法的本地临时目录仍被接受
    ok = disk_clean.default_category_roots({**base_env, "TEMP": str(local / "Temp")})
    assert local / "Temp" in ok["user_temp"]

    # 伪造真实的 Windows/System32 / ProgramData / UNC / 相对路径 / ADS
    fake_sensitive = (
        Path(r"C:\Windows"),
        Path(r"C:\Program Files"),
        Path(r"C:\ProgramData"),
    )
    monkeypatch.setattr(disk_clean, "_windows_sensitive_roots", lambda: fake_sensitive)
    for bad in (
        r"\\192.0.2.1\share\tmp",
        r"C:\Windows\System32",
        r"C:\Windows\Temp",
        r"C:\ProgramData\Temp",
        r"C:\Program Files\Temp",
        "C:\\",
        "relative\\Temp",
        r"C:\Users\x\Temp:stream",
        r"\\?\C:\Windows\Temp",
    ):
        roots = disk_clean.default_category_roots({**base_env, "TEMP": bad})
        assert roots["user_temp"] == [], bad


def test_roots_for_rejects_system_subtrees_and_accepts_exact_system_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake_windows = tmp_path / "Windows"
    fake_program_files = tmp_path / "Program Files"
    fake_program_data = tmp_path / "ProgramData"
    (fake_windows / "System32").mkdir(parents=True)
    (fake_windows / "Temp").mkdir(parents=True)
    (fake_windows / "Minidump").mkdir(parents=True)
    (fake_windows / "SoftwareDistribution" / "Download").mkdir(parents=True)
    fake_program_files.mkdir()
    fake_program_data.mkdir()
    user_temp = tmp_path / "user_temp"
    user_temp.mkdir()
    monkeypatch.setattr(
        disk_clean,
        "_windows_sensitive_roots",
        lambda: (fake_windows, fake_program_files, fake_program_data),
    )
    env = {
        "USERPROFILE": str(tmp_path / "User"),
        "LOCALAPPDATA": str(tmp_path / "Local"),
        "APPDATA": str(tmp_path / "Roaming"),
        "SYSTEMROOT": str(fake_windows),
        "PROGRAMFILES": str(fake_program_files),
        "PROGRAMDATA": str(fake_program_data),
    }
    scanner = DiskCleanScanner(env=env)
    # 合法的用户临时根
    user_scanner = DiskCleanScanner(root_overrides={"user_temp": [user_temp]}, env=env)
    assert user_scanner.roots_for("user_temp") == [user_temp]
    # 任意系统子树 / Program Files / ProgramData / 盘符根全部拒绝
    for bad in (
        fake_windows,
        fake_windows / "System32",
        fake_program_files / "App",
        fake_program_data / "X",
        Path(tmp_path.anchor),
    ):
        s = DiskCleanScanner(root_overrides={"user_temp": [bad]}, env=env)
        assert s.roots_for("user_temp") == [], bad
    # 与系统类别对应的精确默认根仍被接受
    assert scanner.roots_for("windows_temp") == [fake_windows / "Temp"]
    assert scanner.roots_for("windows_update") == [
        fake_windows / "SoftwareDistribution" / "Download"
    ]
    assert scanner.roots_for("crash_dumps") == [fake_windows / "Minidump"]
    # windows_temp 白名单内的普通文件可校验通过
    target = _touch(fake_windows / "Temp" / "old.tmp", b"123", 1_700_000_000.0)
    item = DiskItem(
        str(target), "windows_temp", "系统临时文件", 3, 1_700_000_000.0, str(fake_windows / "Temp")
    )
    validated, reason = scanner._validate_clean_target(item)
    assert validated == target, reason


def test_forbidden_target_covers_subdirectories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "User"
    fake_windows = tmp_path / "Windows"
    protected = tmp_path / "protected"
    for path in (
        home / "Documents",
        home / "Desktop",
        fake_windows / "System32",
        protected / "deep",
    ):
        path.mkdir(parents=True)
    monkeypatch.setattr(disk_clean, "_windows_sensitive_roots", lambda: (fake_windows,))
    scanner = DiskCleanScanner(
        env={"USERPROFILE": str(home), "SYSTEMROOT": str(fake_windows)},
        protected_roots=[protected],
    )
    for target in (
        home / "Documents" / "x.tmp",
        home / "Desktop" / "nested" / "y.tmp",
        fake_windows / "System32" / "evil.tmp",
        protected / "deep" / "z.tmp",
    ):
        assert scanner._is_forbidden_target(target) is True, target


# ----------------------------------------------------------------------
# 2. load_last_clean / save_last_clean
# ----------------------------------------------------------------------
def test_last_clean_rejects_unc_ads_and_directory_targets(tmp_path: Path):
    record = DiskLastClean(timestamp=1_800_000_000.0, freed_bytes=1, ok_count=1)
    assert disk_clean.load_last_clean(Path(r"\\192.0.2.1\share\disk_state.json")) is None
    assert disk_clean.load_last_clean(tmp_path / "missing.json") is None
    directory = tmp_path / "dir.json"
    directory.mkdir()
    assert disk_clean.load_last_clean(directory) is None
    assert disk_clean.save_last_clean(record, directory) is False
    assert disk_clean.save_last_clean(record, Path(r"\\192.0.2.1\share\x.json")) is False
    assert disk_clean.save_last_clean(record, tmp_path / "state.json:ads") is False
    # 正常落盘与读取仍可用
    state = tmp_path / "state.json"
    assert disk_clean.save_last_clean(record, state) is True
    assert disk_clean.load_last_clean(state) == record


# ----------------------------------------------------------------------
# 3. _walk_files 流式遍历与预算
# ----------------------------------------------------------------------
def test_walk_files_streams_and_caps_directory_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "user_temp"
    for index in range(12):
        _touch(root / f"f{index}.tmp", b"x", 1_700_000_000.0)
    real_scandir = os.scandir
    consumed = {"count": 0}

    class CountingIterator:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def __iter__(self) -> "CountingIterator":
            return self

        def __next__(self) -> Any:
            item = next(self.inner)
            consumed["count"] += 1
            return item

    class StreamingScandir:
        def __init__(self, path: Any) -> None:
            self.cm = real_scandir(path)

        def __enter__(self) -> CountingIterator:
            return CountingIterator(iter(self.cm.__enter__()))

        def __exit__(self, *args: Any) -> Any:
            return self.cm.__exit__(*args)

    def fake_scandir(path: Any) -> Any:
        if Path(path) == root:
            return StreamingScandir(path)
        return real_scandir(path)

    monkeypatch.setattr(disk_clean.os, "scandir", fake_scandir)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    warnings: List[str] = []
    found, visited, truncated = scanner._walk_files(
        [root], warnings, 1000, max_dir_entries=3
    )
    assert truncated is True
    assert len(found) == 3
    # 流式读取到第 4 项就停，不会把 12 项整目录物化
    assert consumed["count"] == 4
    assert visited >= 1
    source = (Path(disk_clean.__file__)).read_text(encoding="utf-8")
    assert "list(iterator)" not in source


def test_walk_files_counts_dirs_and_enforces_depth_and_pending_budgets(tmp_path: Path):
    root = tmp_path / "user_temp"
    # 多级目录超过深度上限
    deep = root
    for index in range(8):
        deep = deep / f"d{index}"
    _touch(deep / "deep.tmp", b"x", 1_700_000_000.0)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    warnings: List[str] = []
    found, _visited, truncated = scanner._walk_files(
        [root], warnings, 1000, max_depth=3
    )
    assert truncated is True and found == []

    # 目录也计入 visited 预算
    wide = tmp_path / "wide"
    for index in range(20):
        (wide / f"d{index}").mkdir(parents=True)
    warnings2: List[str] = []
    found2, visited2, truncated2 = scanner._walk_files([wide], warnings2, 5)
    assert truncated2 is True
    assert visited2 <= 5
    assert found2 == []

    # 待处理目录栈上限
    warnings3: List[str] = []
    _found3, _visited3, truncated3 = scanner._walk_files(
        [wide], warnings3, 1000, max_pending_dirs=3
    )
    assert truncated3 is True


# ----------------------------------------------------------------------
# 4. 回收站句柄暂存改名（PARTIAL 加固）
# ----------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="回收站暂存改名仅 Windows")
def test_recycle_stages_unpredictable_name_and_rolls_back_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "user_temp"
    file_a = _touch(root / "a.tmp", b"old")
    seen: List[Path] = []

    def fake_ok(path: Path) -> Tuple[bool, str]:
        seen.append(path)
        assert path.name.startswith(".ramc-recycle-")
        assert path.name.endswith(".tmp")
        assert path != file_a
        assert path.parent == file_a.parent
        assert path.exists()
        path.unlink()
        return True, ""

    monkeypatch.setattr(disk_clean, "send_to_recycle_bin", fake_ok)
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    summary = scanner.clean_items([_item_for(file_a)])
    assert summary.ok_count == 1, summary.results[0].message
    assert len(seen) == 1 and not file_a.exists()

    # 回收站失败时必须改名回原位置，不能留下暂存名或丢文件
    file_b = _touch(root / "b.tmp", b"keep")
    failed_seen: List[Path] = []

    def fake_fail(path: Path) -> Tuple[bool, str]:
        failed_seen.append(path)
        return False, "回收站不可用"

    monkeypatch.setattr(disk_clean, "send_to_recycle_bin", fake_fail)
    scanner_b = DiskCleanScanner(root_overrides={"user_temp": [root]})
    summary_b = scanner_b.clean_items([_item_for(file_b)])
    assert summary_b.fail_count == 1
    assert file_b.exists() and file_b.read_bytes() == b"keep"
    assert len(failed_seen) == 1 and not failed_seen[0].exists()


# ----------------------------------------------------------------------
# 5. 启动项：Known Folder、目录联接、清单绑定
# ----------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Known Folder 仅 Windows")
def test_startup_dirs_use_known_folder_not_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APPDATA", r"\\192.0.2.1\share\Roaming")
    monkeypatch.setenv("PROGRAMDATA", r"\\192.0.2.1\share\ProgramData")
    user = startup_items.user_startup_dir()
    common = startup_items.common_startup_dir()
    assert user.is_absolute() and user.name == "Startup"
    assert common.is_absolute() and common.name == "Startup"
    assert "192.0.2.1" not in str(user) and "192.0.2.1" not in str(common)
    assert "Start Menu" in str(user) and "Start Menu" in str(common)


def test_disable_rejects_junction_disabled_dir(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut = _touch(manager.user_folder / "Link.lnk", b"payload")
    outside = tmp_path / "outside"
    outside.mkdir()
    _junction(manager.disabled_dir, outside)
    try:
        ok, message = manager.set_enabled(_item(manager, "Link.lnk"), False)
        assert ok is False
        assert shortcut.exists()
        assert list(outside.iterdir()) == []
    finally:
        _remove_junction(manager.disabled_dir)


def test_restore_rejects_junction_startup_folder(tmp_path: Path):
    manager = _manager(tmp_path)
    _touch(manager.user_folder / "J.lnk", b"payload")
    ok, message = manager.set_enabled(_item(manager, "J.lnk"), False)
    assert ok, message
    disabled = next(manager.disabled_dir.iterdir())
    outside = tmp_path / "outside_restore"
    outside.mkdir()
    manager.user_folder.rmdir()
    _junction(manager.user_folder, outside)
    try:
        ok, message = manager.set_enabled(_item(manager, "J.lnk"), True)
        assert ok is False
        assert disabled.exists()
        assert list(outside.iterdir()) == []
    finally:
        _remove_junction(manager.user_folder)
        manager.user_folder.mkdir(exist_ok=True)


def test_manifest_binds_name_size_hash_and_rejects_tampering(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut = _touch(manager.user_folder / "Bound.lnk", b"one")
    ok, message = manager.set_enabled(_item(manager, "Bound.lnk"), False)
    assert ok, message
    manifest = json.loads(manager.manifest_path.read_text(encoding="utf-8"))
    record = next(iter(manifest["disabled"].values()))
    assert record["name"] == "Bound.lnk"
    assert record["size"] == 3
    assert len(record["sha256"]) == 64
    disabled = next(manager.disabled_dir.iterdir())

    # 替换禁用区文件内容：哈希不符必须拒绝恢复
    disabled.write_bytes(b"two")
    ok, message = manager.set_enabled(_item(manager, "Bound.lnk"), True)
    assert ok is False and "拒绝恢复" in message
    assert not shortcut.exists()

    # 大小被篡改也拒绝
    manifest["disabled"] = {
        next(iter(manifest["disabled"])): {**record, "size": 999}
    }
    manager.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    ok, message = manager.set_enabled(_item(manager, "Bound.lnk"), True)
    assert ok is False and "拒绝恢复" in message


def test_manifest_rejects_unc_ads_relative_and_outside_moved_to(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut = _touch(manager.user_folder / "Path.lnk", b"data")
    ok, message = manager.set_enabled(_item(manager, "Path.lnk"), False)
    assert ok, message
    good = json.loads(manager.manifest_path.read_text(encoding="utf-8"))
    key = next(iter(good["disabled"]))
    outside = _touch(tmp_path / "outside.lnk", b"evil")
    for bad in (
        r"\\192.0.2.1\share\outside.lnk",
        str(outside),
        str(manager.disabled_dir / ".." / outside.name),
        str(manager.disabled_dir / "file.lnk:ads"),
        "relative.lnk",
        r"\\?\C:\Windows\outside.lnk",
    ):
        tampered = json.loads(json.dumps(good))
        tampered["disabled"][key]["moved_to"] = bad
        manager.manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
        ok, message = manager.set_enabled(_item(manager, "Path.lnk"), True)
        assert ok is False and "拒绝恢复" in message, bad
        assert outside.exists() and not shortcut.exists()


def test_scan_ignores_forged_manifest_original_outside_folder(tmp_path: Path):
    manager = _manager(tmp_path)
    outside = _touch(tmp_path / "evil.lnk", b"evil")
    disabled = _touch(manager.disabled_dir / "hash__evil.lnk", b"evil")
    manifest = {
        "version": 1,
        "disabled": {
            startup_items._path_key(outside): {
                "original": str(outside),
                "moved_to": str(disabled),
                "ts": 1.0,
            },
            "C:\\Windows\\System32\\evil.lnk": {
                "original": r"\\192.0.2.1\share\evil.lnk",
                "moved_to": str(disabled),
                "ts": 1.0,
            },
        },
    }
    manager.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    scan = manager.scan(include_tasks=False)
    assert all(item.name != "evil.lnk" for item in scan.items)
    # 非法原始路径应产生记录忽略/读取警告，而不是访问 UNC
    assert any("非法" in warning for warning in scan.warnings)


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL 属主语义")
def test_elevated_scanner_accepts_administrators_owned_user_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """提权实例创建的临时目录属主是 BUILTIN\\Administrators，不应因此被误跳过。"""
    from app.core import safe_fs

    scanner = DiskCleanScanner(root_overrides={"user_temp": [tmp_path]})
    monkeypatch.setattr(
        safe_fs, "query_windows_dacl", lambda _path: ("S-1-5-32-544", True, [])
    )
    monkeypatch.setattr(safe_fs, "current_user_sid", lambda: "S-1-5-21-1-1001")
    monkeypatch.setattr(DiskCleanScanner, "_is_elevated", lambda self: True)
    assert scanner._root_owned_by_current_user(tmp_path) is True

    monkeypatch.setattr(DiskCleanScanner, "_is_elevated", lambda self: False)
    assert scanner._root_owned_by_current_user(tmp_path) is False