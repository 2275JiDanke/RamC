"""v0.56.0 / AP37：阶段 C1 启动项管理测试。

覆盖：
  1. 注册表 Run（HKCU / HKLM / WOW6432Node）扫描、StartupApproved 禁用状态解析、
     本程序自启项只读、禁用/恢复只动 StartupApproved 不删 Run 值；
  2. 启动文件夹扫描、禁用移动到禁用区、清单记录、恢复移回原处、路径校验、
     清单写盘失败回滚；
  3. 登录任务 JSON 解析、只读展示、不可切换；
  4. 启动项页渲染、筛选、禁用/恢复按钮、全部恢复、空态与警告；
  5. 主窗口懒加载与启动项导航。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.core import datadir
from app.core.autostart import APPROVED_KEY, RUN_KEY, VALUE_NAME
from app.core.startup_items import (
    APPROVED_RUN32_KEY,
    DISABLED_BYTES,
    SOURCE_FOLDER_COMMON,
    SOURCE_FOLDER_USER,
    SOURCE_RUN_HKCU,
    SOURCE_RUN_HKLM,
    SOURCE_RUN_HKLM32,
    SOURCE_TASK,
    WOW6432_RUN_KEY,
    RegistryBackend,
    StartupItem,
    StartupManager,
    parse_logon_tasks_json,
    summarize,
)
from app.ui.startup_page import filter_items


class FakeRegistry(RegistryBackend):
    def __init__(self) -> None:
        self.values: Dict[Tuple[str, str], Dict[str, str]] = {}
        self.binary: Dict[Tuple[str, str, str], bytes] = {}
        self.writes: List[Tuple[str, str, str, bytes]] = []
        self.deletes: List[Tuple[str, str, str]] = []
        self.fail_set = False

    def add_run(self, root: str, key: str, name: str, command: str) -> None:
        self.values.setdefault((root, key), {})[name] = command

    def disable_mark(self, root: str, key: str, name: str) -> None:
        self.binary[(root, key, name)] = DISABLED_BYTES

    def enum_strings(self, root: str, subkey: str) -> List[Tuple[str, str]]:
        return list(self.values.get((root, subkey), {}).items())

    def query_binary(self, root: str, subkey: str, name: str) -> Optional[bytes]:
        return self.binary.get((root, subkey, name))

    def set_binary(self, root: str, subkey: str, name: str, data: bytes) -> None:
        if self.fail_set:
            raise PermissionError("拒绝访问")
        self.writes.append((root, subkey, name, data))
        self.binary[(root, subkey, name)] = data

    def delete_value(self, root: str, subkey: str, name: str) -> None:
        self.deletes.append((root, subkey, name))
        self.binary.pop((root, subkey, name), None)


def _manager(
    tmp_path: Path,
    registry: Optional[FakeRegistry] = None,
    tasks: Optional[List[Dict[str, str]]] = None,
) -> StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    captured: List[Dict[str, str]] = list(tasks or [])

    def provider() -> Tuple[List[Dict[str, str]], Optional[str]]:
        return captured, None

    return StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=registry or FakeRegistry(),
        task_provider=provider,
    )


# ----------------------------------------------------------------------
# 注册表 Run
# ----------------------------------------------------------------------
def test_scan_run_sources_and_disabled_marks(tmp_path):
    reg = FakeRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", '"C:\\A\\alpha.exe" --boot')
    reg.add_run("HKCU", RUN_KEY, VALUE_NAME, '"C:\\RES\\RamC.exe" --autostart')
    reg.add_run("HKLM", RUN_KEY, "MachineApp", "C:\\M\\machine.exe")
    reg.add_run("HKLM", WOW6432_RUN_KEY, "OldApp", "C:\\O\\old.exe")
    reg.disable_mark("HKCU", APPROVED_KEY, "Alpha")
    reg.disable_mark("HKLM", APPROVED_RUN32_KEY, "OldApp")

    scan = _manager(tmp_path, reg).scan(include_tasks=False)
    by_id = {item.id: item for item in scan.items}

    assert scan.warnings == []
    alpha = by_id[f"run:{SOURCE_RUN_HKCU}:Alpha"]
    assert alpha.enabled is False and alpha.can_toggle is True
    assert alpha.source == SOURCE_RUN_HKCU
    assert alpha.location.startswith("HKCU\\")
    assert alpha.command.endswith("--boot")

    own = by_id[f"run:{SOURCE_RUN_HKCU}:{VALUE_NAME}"]
    assert own.can_toggle is False
    assert "设置 → 运行" in own.note

    machine = by_id[f"run:{SOURCE_RUN_HKLM}:MachineApp"]
    assert machine.enabled is True and machine.source == SOURCE_RUN_HKLM
    old = by_id[f"run:{SOURCE_RUN_HKLM32}:OldApp"]
    assert old.enabled is False and old.source == SOURCE_RUN_HKLM32
    counts = summarize(scan.items)
    assert counts["total"] == 4 and counts["disabled"] == 2 and counts["readonly"] == 1


def test_toggle_run_only_writes_startup_approved(tmp_path):
    reg = FakeRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", '"C:\\A\\alpha.exe"')
    manager = _manager(tmp_path, reg)
    item = manager.scan(include_tasks=False).items[0]

    ok, message = manager.set_enabled(item, False)
    assert ok and "禁用" in message
    assert reg.values[("HKCU", RUN_KEY)]["Alpha"] == '"C:\\A\\alpha.exe"'
    assert reg.writes[-1][:3] == ("HKCU", APPROVED_KEY, "Alpha")
    assert reg.writes[-1][3] == DISABLED_BYTES
    rescan = manager.scan(include_tasks=False).items[0]
    assert rescan.enabled is False

    ok, message = manager.set_enabled(rescan, True)
    assert ok and "恢复" in message
    assert ("HKCU", APPROVED_KEY, "Alpha") in reg.deletes
    assert reg.values[("HKCU", RUN_KEY)]["Alpha"] == '"C:\\A\\alpha.exe"'
    assert manager.scan(include_tasks=False).items[0].enabled is True


def test_toggle_run_permission_error_is_reported(tmp_path):
    reg = FakeRegistry()
    reg.add_run("HKLM", RUN_KEY, "MachineApp", "C:\\M\\machine.exe")
    manager = _manager(tmp_path, reg)
    item = manager.scan(include_tasks=False).items[0]
    reg.fail_set = True
    ok, message = manager.set_enabled(item, False)
    assert ok is False and "拒绝访问" in message


def test_registry_enum_error_becomes_warning(tmp_path):
    class BrokenRegistry(FakeRegistry):
        def enum_strings(self, root: str, subkey: str) -> List[Tuple[str, str]]:
            if root == "HKLM":
                raise OSError("读取被拒绝")
            return super().enum_strings(root, subkey)

    reg = BrokenRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", "C:\\a.exe")
    scan = _manager(tmp_path, reg).scan(include_tasks=False)
    assert len(scan.items) == 1
    assert any("读取被拒绝" in warning for warning in scan.warnings)


# ----------------------------------------------------------------------
# 启动文件夹
# ----------------------------------------------------------------------
def test_folder_disable_restore_roundtrip(tmp_path):
    manager = _manager(tmp_path)
    shortcut = manager.user_folder / "Demo.lnk"
    shortcut.write_text("shortcut-bytes", encoding="utf-8")
    common_file = manager.common_folder / "AllUsers.bat"
    common_file.write_text("echo 1", encoding="utf-8")

    scan = manager.scan(include_tasks=False)
    ids = {item.id for item in scan.items}
    assert f"{SOURCE_FOLDER_USER}:Demo.lnk" in ids
    assert f"{SOURCE_FOLDER_COMMON}:AllUsers.bat" in ids

    item = next(i for i in scan.items if i.name == "Demo.lnk")
    ok, message = manager.set_enabled(item, False)
    assert ok and "禁用" in message
    assert not shortcut.exists()
    moved = list(manager.disabled_dir.iterdir())
    assert len(moved) == 1 and moved[0].read_text(encoding="utf-8") == "shortcut-bytes"
    manifest = json.loads(manager.manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["disabled"]) == 1
    assert Path(next(iter(manifest["disabled"].values()))["original"]) == shortcut

    rescan = manager.scan(include_tasks=False)
    disabled_rows = [i for i in rescan.items if i.name == "Demo.lnk"]
    assert len(disabled_rows) == 1 and disabled_rows[0].enabled is False
    assert "禁用区" in disabled_rows[0].note

    ok, message = manager.set_enabled(disabled_rows[0], True)
    assert ok and "恢复" in message
    assert shortcut.read_text(encoding="utf-8") == "shortcut-bytes"
    assert not list(manager.disabled_dir.iterdir())
    assert any(i.name == "Demo.lnk" and i.enabled for i in manager.scan(include_tasks=False).items)


def test_folder_disable_rejects_forged_path(tmp_path):
    manager = _manager(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    forged = StartupItem(
        id="folder_user:outside.txt",
        source=SOURCE_FOLDER_USER,
        source_label="启动文件夹（当前用户）",
        name="outside.txt",
        command=str(outside),
        location=str(tmp_path),
        enabled=True,
        can_toggle=True,
    )
    ok, message = manager.set_enabled(forged, False)
    assert ok is False and "校验失败" in message
    assert outside.exists()


def test_folder_disable_rolls_back_when_manifest_write_fails(tmp_path):
    manager = _manager(tmp_path)
    shortcut = manager.user_folder / "Rollback.lnk"
    shortcut.write_text("x", encoding="utf-8")
    item = next(i for i in manager.scan(include_tasks=False).items if i.name == "Rollback.lnk")

    def boom(_entries):
        raise OSError("磁盘只读")

    manager._save_manifest = boom  # type: ignore[method-assign]
    ok, message = manager.set_enabled(item, False)
    assert ok is False and "磁盘只读" in message
    assert shortcut.read_text(encoding="utf-8") == "x"
    assert not manager.disabled_dir.exists() or not list(manager.disabled_dir.iterdir())


def test_folder_restore_refuses_overwrite(tmp_path):
    manager = _manager(tmp_path)
    shortcut = manager.user_folder / "Over.lnk"
    shortcut.write_text("one", encoding="utf-8")
    item = next(i for i in manager.scan(include_tasks=False).items if i.name == "Over.lnk")
    assert manager.set_enabled(item, False)[0]
    shortcut.write_text("new-file", encoding="utf-8")
    stale = manager.scan(include_tasks=False)
    assert any("已过期" in warning for warning in stale.warnings)
    from dataclasses import replace

    disabled = replace(item, enabled=False)
    ok, message = manager.set_enabled(disabled, True)
    assert ok is False and "已存在" in message
    assert shortcut.read_text(encoding="utf-8") == "new-file"


def test_folder_manifest_bad_json_is_tolerated(tmp_path):
    manager = _manager(tmp_path)
    manager.manifest_path.write_text("{not json", encoding="utf-8")
    (manager.user_folder / "A.lnk").write_text("a", encoding="utf-8")
    scan = manager.scan(include_tasks=False)
    assert len(scan.items) == 1 and scan.items[0].enabled is True


def test_restore_all_restores_registry_and_folder(tmp_path):
    reg = FakeRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", "C:\\a.exe")
    reg.disable_mark("HKCU", APPROVED_KEY, "Alpha")
    manager = _manager(tmp_path, reg)
    shortcut = manager.user_folder / "Demo.lnk"
    shortcut.write_text("x", encoding="utf-8")
    folder_item = next(i for i in manager.scan(include_tasks=False).items if i.name == "Demo.lnk")
    assert manager.set_enabled(folder_item, False)[0]

    items = manager.scan(include_tasks=False).items
    ok_count, fail_count, messages = manager.restore_all(items)
    assert ok_count == 2 and fail_count == 0
    assert shortcut.exists()
    assert all(item.enabled for item in manager.scan(include_tasks=False).items)
    assert any("恢复" in m for m in messages)
    # 没有可恢复项时给出提示
    ok_count, fail_count, messages = manager.restore_all(manager.scan(include_tasks=False).items)
    assert (ok_count, fail_count) == (0, 0)
    assert messages == ["没有可恢复的启动项"]


# ----------------------------------------------------------------------
# 登录任务
# ----------------------------------------------------------------------
def test_parse_logon_tasks_json_variants():
    assert parse_logon_tasks_json("") == []
    assert parse_logon_tasks_json("not json") == []
    one = parse_logon_tasks_json('{"name":"TaskA","path":"\\\\","state":"Ready","actions":"a.exe"}')
    assert one == [{"name": "TaskA", "path": "\\", "state": "Ready", "actions": "a.exe"}]
    rows = parse_logon_tasks_json(
        '[{"name":"A","path":"\\\\","state":"Disabled","actions":""},{"name":"  "},{"x":1}]'
    )
    assert len(rows) == 1 and rows[0]["state"] == "Disabled"


def test_logon_tasks_are_readonly(tmp_path):
    manager = _manager(
        tmp_path,
        tasks=[
            {
                "name": "Updater",
                "path": "\\Vendor\\",
                "state": "Ready",
                "actions": "updater.exe /logon",
            },
            {"name": "Old", "path": "\\Vendor\\", "state": "Disabled", "actions": ""},
        ],
    )
    scan = manager.scan()
    tasks = [i for i in scan.items if i.source == SOURCE_TASK]
    assert len(tasks) == 2
    ready = next(i for i in tasks if i.name == "Updater")
    assert ready.enabled is True and ready.can_toggle is False
    assert ready.location == "\\Vendor\\Updater"
    assert "只读" in ready.note
    old = next(i for i in tasks if i.name == "Old")
    assert old.enabled is False
    ok, message = manager.set_enabled(ready, False)
    assert ok is False and "只读" in message


def test_task_provider_error_becomes_warning(tmp_path):
    manager = _manager(tmp_path, registry=FakeRegistry())

    def bad_provider():
        raise RuntimeError("powershell 不在")

    manager.task_provider = bad_provider
    scan = manager.scan()
    assert scan.items == []
    assert any("powershell 不在" in warning for warning in scan.warnings)


def test_filter_items_by_source():
    items = [
        StartupItem("run:hkcu:A", SOURCE_RUN_HKCU, "注册表", "A", "cmd", "loc", True, True),
        StartupItem(
            "folder_user:B.lnk", SOURCE_FOLDER_USER, "文件夹", "B.lnk", "cmd", "loc", True, True
        ),
        StartupItem("task:C", SOURCE_TASK, "登录任务", "C", "cmd", "loc", True, False),
    ]
    assert [i.name for i in filter_items(items, 0)] == ["A", "B.lnk", "C"]
    assert [i.name for i in filter_items(items, 1)] == ["A"]
    assert [i.name for i in filter_items(items, 2)] == ["B.lnk"]
    assert [i.name for i in filter_items(items, 3)] == ["C"]
    assert len(filter_items(items, 99)) == 3


def test_datadir_startup_paths():
    rows = dict(datadir.describe())
    assert rows["启动项记录"].endswith("startup.json")
    assert datadir.startup_disabled_dir().name == "startup_disabled"


# ----------------------------------------------------------------------
# 界面
# ----------------------------------------------------------------------
def test_startup_page_render_filter_and_toggle(tmp_path):
    from app.ui.startup_page import StartupPage

    reg = FakeRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", "C:\\a.exe")
    manager = _manager(
        tmp_path,
        reg,
        tasks=[{"name": "TaskA", "path": "\\", "state": "Ready", "actions": "task.exe"}],
    )
    (manager.user_folder / "FolderItem.lnk").write_text("x", encoding="utf-8")

    page = StartupPage(manager)
    page.refresh()
    assert page.tree.topLevelItemCount() == 3
    assert page.stat_total.value.text() == "3"
    assert page.btn_restore_all.isEnabled() is False

    page.seg_filter.setCurrentIndex(3, animate=False)
    page._on_filter_changed(3)
    assert page.tree.topLevelItemCount() == 1
    assert page.tree.topLevelItem(0).text(0) == "TaskA"
    assert page.tree.itemWidget(page.tree.topLevelItem(0), 5) is not None

    page._on_filter_changed(0)
    # 找到 Alpha 的禁用按钮
    item = next(i for i in page.visible_items() if i.name == "Alpha")
    page._toggle(item)
    assert page.tree.topLevelItemCount() == 3
    alpha_row = next(
        page.tree.topLevelItem(i)
        for i in range(page.tree.topLevelItemCount())
        if page.tree.topLevelItem(i).text(0) == "Alpha"
    )
    assert alpha_row.text(2) == "已禁用"
    assert page.btn_restore_all.isEnabled() is True

    page._restore_all()
    assert all(i.enabled for i in page._scan.items)
    assert page.btn_restore_all.isEnabled() is False


def test_startup_page_empty_and_warnings(tmp_path):
    from app.ui.startup_page import StartupPage

    manager = _manager(tmp_path)
    manager.task_provider = lambda: ([], "读取登录任务超时")
    page = StartupPage(manager)
    page.refresh()
    assert page.view_stack.currentIndex() == 1
    assert page.lbl_warnings.isVisible() is False or "超时" in page.lbl_warnings.text()
    assert "超时" in page.lbl_warnings.text()


def test_startup_page_real_event_loop_refresh_and_click(tmp_path, qtbot):
    """真实事件循环下反复重建行内按钮并点击：确认没有悬空 itemWidget 崩溃。"""
    from PySide6.QtWidgets import QPushButton

    from app.ui.startup_page import StartupPage

    reg = FakeRegistry()
    reg.add_run("HKCU", RUN_KEY, "LoopApp", "C:\\loop.exe")
    manager = _manager(tmp_path, reg)
    (manager.user_folder / "Loop.lnk").write_text("x", encoding="utf-8")
    page = StartupPage(manager)
    qtbot.addWidget(page)
    page.show()
    page.refresh()
    qtbot.wait(30)
    for _ in range(3):
        page.refresh()
        qtbot.wait(20)
        row = page.tree.topLevelItem(0)
        holder = page.tree.itemWidget(row, 5)
        assert holder is not None
        button = holder.findChild(QPushButton)
        assert button is not None
        button.click()
        qtbot.wait(20)
    assert page.tree.topLevelItemCount() == 2
    page.close()


def test_main_window_startup_page_lazy_and_nav(main_window, tmp_path, monkeypatch, qtbot):
    import app.ui.startup_page as startup_page_module

    manager = _manager(tmp_path)
    (manager.user_folder / "LazyItem.lnk").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        startup_page_module,
        "StartupManager",
        lambda: manager,
    )
    assert main_window._startup_page is None
    main_window._switch_page(4, show=False)
    assert main_window._startup_page is not None
    assert main_window.nav_group.button(4).isChecked()
    qtbot.waitUntil(lambda: main_window.startup_page.tree.topLevelItemCount() == 1, timeout=5000)
    ids = [main_window.nav_group.id(btn) for btn in main_window.nav_buttons]
    assert ids == [0, 1, 4, 5, 2, 3]
