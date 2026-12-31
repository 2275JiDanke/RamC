"""v0.68.0 / AP84：启动项影响评估测试（只读、可解释、不自动改系统）。"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.core import i18n
from app.core.autostart import APPROVED_KEY, RUN_KEY, VALUE_NAME
from app.core.startup_impact import (
    MEMORY_HIGH_MB,
    REASON_ALREADY_DISABLED,
    REASON_HIGH_MEMORY,
    REASON_LOW_IMPACT,
    REASON_NO_SAMPLE,
    REASON_NOT_RUNNING,
    REASON_PROTECTED,
    REASON_READONLY_TASK,
    REASON_SLOW_STARTUP,
    REASON_SYSTEM_COMPONENT,
    REASON_SYSTEM_SOURCE,
    REASON_UNSUPPORTED_COMMAND,
    RECOMMEND_DISABLE,
    RECOMMEND_KEEP,
    STARTUP_SLOW_MS,
    ProcessSample,
    StartupImpact,
    collect_startup_impact,
    extract_executable,
)
from app.core.startup_items import (
    DISABLED_BYTES,
    SOURCE_FOLDER_COMMON,
    SOURCE_RUN_HKCU,
    SOURCE_RUN_HKLM,
    SOURCE_TASK,
    RegistryBackend,
    StartupItem,
    StartupManager,
    StartupScan,
)


class RecordingRegistry(RegistryBackend):
    def __init__(self) -> None:
        self.values: Dict[Tuple[str, str], Dict[str, str]] = {}
        self.binary: Dict[Tuple[str, str, str], bytes] = {}
        self.writes: List[Tuple[str, str, str, bytes]] = []
        self.deletes: List[Tuple[str, str, str]] = []

    def add_run(self, root: str, key: str, name: str, command: str) -> None:
        self.values.setdefault((root, key), {})[name] = command

    def disable_mark(self, root: str, key: str, name: str) -> None:
        self.binary[(root, key, name)] = DISABLED_BYTES

    def enum_strings(self, root: str, subkey: str) -> List[Tuple[str, str]]:
        return list(self.values.get((root, subkey), {}).items())

    def query_binary(self, root: str, subkey: str, name: str) -> Optional[bytes]:
        return self.binary.get((root, subkey, name))

    def set_binary(self, root: str, subkey: str, name: str, data: bytes) -> None:
        self.writes.append((root, subkey, name, data))
        self.binary[(root, subkey, name)] = data

    def delete_value(self, root: str, subkey: str, name: str) -> None:
        self.deletes.append((root, subkey, name))
        self.binary.pop((root, subkey, name), None)


def _user_item(
    name: str,
    command: str,
    *,
    enabled: bool = True,
    can_toggle: bool = True,
    source: str = SOURCE_RUN_HKCU,
) -> StartupItem:
    return StartupItem(
        id=f"run:{source}:{name}",
        source=source,
        source_label="注册表",
        name=name,
        command=command,
        location="HKCU\\Run",
        enabled=enabled,
        can_toggle=can_toggle,
    )


def _manager(
    tmp_path: Path,
    registry: Optional[RecordingRegistry] = None,
    *,
    tasks: Optional[List[Dict[str, str]]] = None,
    process_provider=None,
    boot_time_provider=None,
    startup_time_provider=None,
) -> StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    task_rows = list(tasks or [])

    def provider() -> Tuple[List[Dict[str, str]], Optional[str]]:
        return task_rows, None

    return StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=registry or RecordingRegistry(),
        task_provider=provider,
        process_provider=process_provider,
        boot_time_provider=boot_time_provider,
        startup_time_provider=startup_time_provider,
    )


# ----------------------------------------------------------------------
# 静态路径提取与采样
# ----------------------------------------------------------------------
def test_extract_executable_quoted_unquoted_and_env(monkeypatch):
    assert (
        extract_executable('"C:\\Program Files\\A B\\app.exe" --tray')
        == "C:\\Program Files\\A B\\app.exe"
    )
    assert (
        extract_executable("C:\\Program Files\\A B\\app.exe --tray")
        == "C:\\Program Files\\A B\\app.exe"
    )
    monkeypatch.setenv("RAMC_AP84_APP", r"C:\Apps\Demo\demo.exe")
    assert extract_executable("%RAMC_AP84_APP% -x") == r"C:\Apps\Demo\demo.exe"
    assert extract_executable("") == ""
    assert extract_executable("cmd /c start demo.exe") == "cmd"


def test_memory_matching_sums_exact_process_and_ignores_same_leaf_elsewhere():
    item = _user_item("Alpha", '"C:\\Apps\\Alpha\\alpha.exe" --tray')
    samples = [
        ProcessSample(100, "alpha.exe", r"C:\Apps\Alpha\alpha.exe", 170.5, 1000.0),
        ProcessSample(101, "alpha.exe", r"C:\Apps\Alpha\alpha.exe", 40.0, 1010.0),
        # 同名但路径不同，不能把其他程序内存算到该启动项上。
        ProcessSample(200, "alpha.exe", r"D:\Other\alpha.exe", 999.0, 900.0),
        ProcessSample(300, "beta.exe", r"C:\Apps\Beta\beta.exe", 20.0, 980.0),
    ]
    result = collect_startup_impact(
        [item],
        process_provider=lambda: samples,
        boot_time_provider=lambda: 950.0,
    )[item.id]
    assert result.memory_mb == 210.5
    assert result.pids == (100, 101)
    assert result.boot_delay_s == 50.0
    assert result.recommendation == RECOMMEND_DISABLE
    assert result.reason_code == REASON_HIGH_MEMORY
    assert result.recommended_disable is True


def test_low_memory_and_boot_delay_are_samples_not_fake_startup_duration():
    item = _user_item("Beta", r"C:\\Apps\\Beta\\beta.exe")
    samples = [ProcessSample(7, "beta.exe", r"C:\Apps\Beta\beta.exe", 42.0, 2000.0)]
    result = collect_startup_impact(
        [item],
        process_provider=lambda: samples,
        boot_time_provider=lambda: 1000.0,
    )[item.id]
    assert result.memory_mb == 42.0
    assert result.startup_ms is None
    assert result.boot_delay_s == 1000.0
    assert result.recommendation == RECOMMEND_KEEP
    assert result.reason_code == REASON_LOW_IMPACT


def test_bare_filename_matches_when_process_exe_is_unreadable():
    item = _user_item("Bare", "bare.exe /silent")
    samples = [ProcessSample(9, "BARE.EXE", "", 120.5, 100.0)]
    result = collect_startup_impact(
        [item], process_provider=lambda: samples, boot_time_provider=lambda: 50.0
    )[item.id]
    assert result.memory_mb == 120.5
    assert result.pids == (9,)
    assert result.reason_code == REASON_HIGH_MEMORY


def test_thresholds_boundary_for_memory_and_startup_time():
    samples = [
        ProcessSample(1, "a.exe", r"C:\A\a.exe", MEMORY_HIGH_MB, 100.0),
        ProcessSample(2, "b.exe", r"C:\B\b.exe", MEMORY_HIGH_MB - 0.1, 100.0),
    ]
    items = [
        _user_item("A", r"C:\A\a.exe"),
        _user_item("B", r"C:\B\b.exe"),
        _user_item("Slow", r"C:\S\slow.exe"),
        _user_item("Fast", r"C:\F\fast.exe"),
    ]

    def startup_ms(item: StartupItem) -> Optional[float]:
        if item.name == "Slow":
            return STARTUP_SLOW_MS
        if item.name == "Fast":
            return STARTUP_SLOW_MS - 1.0
        return None

    impacts = collect_startup_impact(
        items,
        process_provider=lambda: samples,
        boot_time_provider=lambda: 0.0,
        startup_time_provider=startup_ms,
    )
    assert impacts[items[0].id].reason_code == REASON_HIGH_MEMORY
    assert impacts[items[0].id].recommendation == RECOMMEND_DISABLE
    assert impacts[items[1].id].reason_code == REASON_LOW_IMPACT
    assert impacts[items[1].id].recommendation == RECOMMEND_KEEP
    assert impacts[items[2].id].reason_code == REASON_SLOW_STARTUP
    assert impacts[items[2].id].recommendation == RECOMMEND_DISABLE
    assert impacts[items[3].id].startup_ms == STARTUP_SLOW_MS - 1.0
    assert impacts[items[3].id].reason_code == REASON_LOW_IMPACT


def test_bad_or_failing_startup_time_provider_degrades_to_unknown():
    item = _user_item("Demo", r"C:\D\demo.exe")
    for bad in (float("nan"), float("inf"), -5.0, None):
        result = collect_startup_impact(
            [item],
            process_provider=lambda: [],
            startup_time_provider=lambda _item, value=bad: value,
        )[item.id]
        assert result.startup_ms is None
        assert result.reason_code == REASON_NOT_RUNNING
        assert result.recommendation == RECOMMEND_KEEP

    def boom(_item):
        raise RuntimeError("事件日志不可用")

    result = collect_startup_impact(
        [item], process_provider=lambda: [], startup_time_provider=boom
    )[item.id]
    assert result.startup_ms is None
    assert result.reason_code == REASON_NOT_RUNNING
    assert result.recommendation == RECOMMEND_KEEP


# ----------------------------------------------------------------------
# 建议保留 / 禁用的规则
# ----------------------------------------------------------------------
def test_system_task_protected_disabled_and_security_components_are_kept():
    items = [
        _user_item("Machine", r"C:\M\m.exe", source=SOURCE_RUN_HKLM),
        _user_item("Common", r"C:\C\c.exe", source=SOURCE_FOLDER_COMMON),
        StartupItem(
            "task:T",
            SOURCE_TASK,
            "登录任务",
            "T",
            "task.exe",
            "\\",
            True,
            False,
        ),
        StartupItem(
            "run:run_hkcu:RamC",
            SOURCE_RUN_HKCU,
            "注册表",
            VALUE_NAME,
            r"C:\RES\RamC.exe",
            "HKCU\\Run",
            True,
            False,
        ),
        _user_item("Off", r"C:\O\off.exe", enabled=False),
        _user_item("SecurityHealth", r"C:\Windows\SecurityHealth.exe"),
    ]
    samples = [
        ProcessSample(1, "m.exe", r"C:\M\m.exe", 500.0, 100.0),
        ProcessSample(2, "c.exe", r"C:\C\c.exe", 500.0, 100.0),
        ProcessSample(3, "off.exe", r"C:\O\off.exe", 500.0, 100.0),
        ProcessSample(4, "SecurityHealth.exe", r"C:\Windows\SecurityHealth.exe", 500.0, 100.0),
        ProcessSample(5, "task.exe", r"C:\T\task.exe", 500.0, 100.0),
    ]
    impacts = collect_startup_impact(
        items, process_provider=lambda: samples, boot_time_provider=lambda: 0.0
    )
    expected = {
        "Machine": REASON_SYSTEM_SOURCE,
        "Common": REASON_SYSTEM_SOURCE,
        "T": REASON_READONLY_TASK,
        VALUE_NAME: REASON_PROTECTED,
        "Off": REASON_ALREADY_DISABLED,
        "SecurityHealth": REASON_SYSTEM_COMPONENT,
    }
    for item in items:
        impact = impacts[item.id]
        assert impact.recommendation == RECOMMEND_KEEP
        assert impact.reason_code == expected[item.name]


def test_shortcuts_scripts_not_running_and_provider_errors():
    items = [
        _user_item("Link", r"C:\Start\Link.lnk"),
        _user_item("Batch", r"C:\Start\run.bat"),
        _user_item("Script", r"C:\Start\run.cmd"),
        _user_item("Quiet", r"C:\Quiet\quiet.exe"),
        _user_item("Broken", r"C:\Broken\broken.exe"),
    ]
    samples = [ProcessSample(1, "other.exe", r"C:\Other\other.exe", 10.0, 1.0)]
    impacts = collect_startup_impact(items, process_provider=lambda: samples)
    assert impacts[items[0].id].reason_code == REASON_UNSUPPORTED_COMMAND
    assert impacts[items[1].id].reason_code == REASON_UNSUPPORTED_COMMAND
    assert impacts[items[2].id].reason_code == REASON_UNSUPPORTED_COMMAND
    assert impacts[items[3].id].reason_code == REASON_NOT_RUNNING

    # 进程采样整体失败：按未采样保留，不抛出，也不误标建议禁用。
    broken = collect_startup_impact(
        [items[4]],
        process_provider=lambda: (_ for _ in ()).throw(RuntimeError("psutil 不可用")),
    )[items[4].id]
    assert broken.recommendation == RECOMMEND_KEEP
    assert broken.reason_code == REASON_NO_SAMPLE
    assert broken.memory_mb is None


# ----------------------------------------------------------------------
# 管理器接入与只读边界
# ----------------------------------------------------------------------
def test_manager_scan_attaches_impacts_and_never_writes_system(tmp_path):
    reg = RecordingRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", r'"C:\Apps\Alpha\alpha.exe" --tray')
    reg.add_run("HKCU", RUN_KEY, VALUE_NAME, r'"C:\RES\RamC.exe" --autostart')
    reg.add_run("HKLM", RUN_KEY, "Machine", r"C:\M\machine.exe")
    reg.disable_mark("HKCU", APPROVED_KEY, "Off")
    reg.add_run("HKCU", RUN_KEY, "Off", r"C:\O\off.exe")

    samples = [
        ProcessSample(11, "alpha.exe", r"C:\Apps\Alpha\alpha.exe", 256.0, 1000.0),
        ProcessSample(12, "machine.exe", r"C:\M\machine.exe", 400.0, 1000.0),
    ]
    manager = _manager(
        tmp_path,
        reg,
        tasks=[{"name": "TaskA", "path": "\\", "state": "Ready", "actions": "task.exe"}],
        process_provider=lambda: samples,
        boot_time_provider=lambda: 950.0,
    )
    folder_file = manager.user_folder / "FolderApp.lnk"
    folder_file.write_text("shortcut", encoding="utf-8")

    scan = manager.scan()
    assert scan.warnings == []
    assert len(scan.impacts) == len(scan.items) == 6
    by_name = {item.name: scan.impacts[item.id] for item in scan.items}
    assert by_name["Alpha"].recommendation == RECOMMEND_DISABLE
    assert by_name["Alpha"].reason_code == REASON_HIGH_MEMORY
    assert by_name["Alpha"].memory_mb == 256.0
    assert by_name["Machine"].reason_code == REASON_SYSTEM_SOURCE
    assert by_name[VALUE_NAME].reason_code == REASON_PROTECTED
    assert by_name["Off"].reason_code == REASON_ALREADY_DISABLED
    assert by_name["TaskA"].reason_code == REASON_READONLY_TASK
    assert by_name["FolderApp.lnk"].reason_code == REASON_UNSUPPORTED_COMMAND

    # 扫描与影响评估全程只读：不写注册表、不移动文件、不建清单 / 禁用区。
    assert reg.writes == []
    assert reg.deletes == []
    assert all(item.enabled for item in scan.items if item.name != "Off")
    assert folder_file.exists()
    assert not (tmp_path / "startup.json").exists()
    assert not (tmp_path / "startup_disabled").exists()
    assert not any(item.enabled is False and item.name == "Alpha" for item in scan.items)

    # 用户显式禁用仍走原有安全写路径（只写 StartupApproved，不删 Run 值）。
    alpha = next(item for item in scan.items if item.name == "Alpha")
    ok, _message = manager.set_enabled(alpha, False)
    assert ok is True
    assert len(reg.writes) == 1 and reg.writes[0][0] == "HKCU"
    assert reg.writes[0][1] == APPROVED_KEY
    assert reg.deletes == []
    assert reg.values[("HKCU", RUN_KEY)].get("Alpha") is not None


def test_manager_scan_without_tasks_and_tolerates_provider_errors(tmp_path):
    reg = RecordingRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", r"C:\A\alpha.exe")

    def bad_processes():
        raise OSError("无法枚举进程")

    def bad_boot():
        raise RuntimeError("无法读取开机时间")

    def bad_startup(_item):
        raise RuntimeError("无法读取启动耗时")

    manager = _manager(
        tmp_path,
        reg,
        process_provider=bad_processes,
        boot_time_provider=bad_boot,
        startup_time_provider=bad_startup,
    )
    scan = manager.scan(include_tasks=False)
    assert len(scan.items) == 1
    impact = scan.impacts[scan.items[0].id]
    assert impact.recommendation == RECOMMEND_KEEP
    assert impact.reason_code == REASON_NO_SAMPLE
    assert impact.memory_mb is None and impact.startup_ms is None
    assert reg.writes == [] and reg.deletes == []


def test_legacy_startup_item_and_scan_constructors_stay_compatible():
    legacy = StartupItem(
        "run:hkcu:Legacy",
        SOURCE_RUN_HKCU,
        "注册表",
        "Legacy",
        "cmd",
        "loc",
        True,
        True,
    )
    scan = StartupScan(items=[legacy], warnings=[])
    assert scan.impacts == {}
    assert legacy.note == ""
    empty = StartupScan([], [])
    assert empty.items == [] and empty.impacts == {}


# ----------------------------------------------------------------------
# 界面与四语
# ----------------------------------------------------------------------
class _ImpactStubManager:
    def __init__(self, scan: StartupScan) -> None:
        self._scan = scan
        self.toggle_calls: List[Tuple[str, bool]] = []

    def scan(self, include_tasks: bool = True) -> StartupScan:
        return self._scan

    def set_enabled(self, item: StartupItem, enabled: bool) -> Tuple[bool, str]:
        self.toggle_calls.append((item.id, enabled))
        return True, "已更新"

    def restore_all(self, items: List[StartupItem]) -> Tuple[int, int, List[str]]:
        return 0, 0, ["没有可恢复的启动项"]


def _impact_scan() -> StartupScan:
    alpha = StartupItem(
        "run:hkcu:Alpha",
        SOURCE_RUN_HKCU,
        "注册表 Run（当前用户）",
        "Alpha",
        r'"C:\Apps\Alpha\alpha.exe"',
        "HKCU\\Run",
        True,
        True,
    )
    machine = StartupItem(
        "run:hklm:Machine",
        SOURCE_RUN_HKLM,
        "注册表 Run（本机 64 位）",
        "Machine",
        r"C:\M\machine.exe",
        "HKLM\\Run",
        True,
        True,
    )
    task = StartupItem(
        "task:T",
        SOURCE_TASK,
        "登录任务（任务计划程序）",
        "TaskA",
        "task.exe",
        "\\",
        True,
        False,
    )
    impacts = {
        alpha.id: StartupImpact(
            alpha.id,
            RECOMMEND_DISABLE,
            REASON_HIGH_MEMORY,
            memory_mb=210.5,
            boot_delay_s=50.0,
            pids=(100, 101),
        ),
        machine.id: StartupImpact(
            machine.id,
            RECOMMEND_KEEP,
            REASON_SYSTEM_SOURCE,
            memory_mb=88.0,
            pids=(200,),
        ),
        task.id: StartupImpact(task.id, RECOMMEND_KEEP, REASON_READONLY_TASK),
    }
    return StartupScan([alpha, machine, task], [], impacts)


def test_startup_page_shows_impact_summary_rows_and_tooltips(qtbot):
    from PySide6.QtCore import Qt

    from app.ui.startup_page import StartupPage

    manager = _ImpactStubManager(_impact_scan())
    page = StartupPage(manager)  # type: ignore[arg-type]
    qtbot.addWidget(page)
    page.refresh()

    assert page.lbl_impact_summary.textFormat() == Qt.PlainText
    summary = page.lbl_impact_summary.text()
    assert "影响评估：建议禁用 1 项、建议保留 2 项" in summary
    assert "已采样 2 项内存数据，合计内存占位 298.5 MB" in summary
    assert page.tree.columnCount() == 6
    assert page.tree.topLevelItemCount() == 3

    alpha_row = page.tree.topLevelItem(0)
    assert alpha_row.text(4).startswith("建议禁用：当前内存占位偏高")
    assert "内存占位 210.5 MB" in alpha_row.text(4)
    alpha_tip = alpha_row.toolTip(4)
    assert "相关进程 PID：100, 101" in alpha_tip
    assert "评估只读：不会自动修改启动项" in alpha_tip

    machine_row = page.tree.topLevelItem(1)
    assert machine_row.text(4).startswith("建议保留：系统级 / 所有用户启动项")
    assert "内存占位 88 MB" in machine_row.text(4)
    task_row = page.tree.topLevelItem(2)
    assert task_row.text(4).startswith("建议保留：登录任务为只读展示")

    # 仅展示建议，不自动调用禁用。
    assert manager.toggle_calls == []
    assert page.btn_restore_all.isEnabled() is False


def test_startup_page_without_impacts_and_english_translations(qtbot):
    from app.ui.startup_page import StartupPage

    item = StartupItem(
        "run:hkcu:X",
        SOURCE_RUN_HKCU,
        "注册表 Run（当前用户）",
        "X",
        "x.exe",
        "HKCU\\Run",
        True,
        True,
        note="原始说明",
    )
    stub = _ImpactStubManager(StartupScan([item], []))
    page = StartupPage(stub)  # type: ignore[arg-type]
    qtbot.addWidget(page)
    page.refresh()
    assert page.lbl_impact_summary.text() == "影响评估：本次未采集到评估数据"
    assert page.tree.topLevelItem(0).text(4) == "原始说明"

    prev = i18n.current_locale()
    i18n.set_language("en")
    try:
        eng_scan = _impact_scan()
        eng_page = StartupPage(_ImpactStubManager(eng_scan))  # type: ignore[arg-type]
        qtbot.addWidget(eng_page)
        eng_page.refresh()
        assert eng_page.lbl_impact_summary.text().startswith("Impact assessment:")
        assert "Recommend disabling" in eng_page.tree.topLevelItem(0).text(4)
        assert "Memory footprint" in eng_page.tree.topLevelItem(0).text(4)
        assert "Recommend keeping" in eng_page.tree.topLevelItem(1).text(4)
        assert "评估只读" not in eng_page.tree.topLevelItem(0).toolTip(4)
    finally:
        i18n.set_language(prev)


def test_startup_page_real_manager_does_not_auto_disable(tmp_path, qtbot):
    from app.ui.startup_page import StartupPage

    reg = RecordingRegistry()
    reg.add_run("HKCU", RUN_KEY, "Alpha", r'"C:\Apps\Alpha\alpha.exe"')
    manager = _manager(
        tmp_path,
        reg,
        process_provider=lambda: [
            ProcessSample(1, "alpha.exe", r"C:\Apps\Alpha\alpha.exe", 300.0, 100.0)
        ],
        boot_time_provider=lambda: 50.0,
    )
    page = StartupPage(manager)
    qtbot.addWidget(page)
    page.refresh()
    assert page.tree.topLevelItemCount() == 1
    row = page.tree.topLevelItem(0)
    assert row.text(4).startswith("建议禁用：")
    assert row.text(2) == "已启用"
    assert "1 项内存数据" in page.lbl_impact_summary.text()
    assert reg.writes == [] and reg.deletes == []
    assert manager.scan().items[0].enabled is True


def test_ap84_i18n_catalog_row_count_and_four_locales():
    from app.core.i18n_catalog_ui_y import ROW_COUNT, ROWS

    assert ROW_COUNT == len(ROWS) == 25
    for row in ROWS:
        assert len(row) == 4
        assert all(part.strip() for part in row)
        assert len({part for part in row}) >= 1
    # 抽查关键模板在四种语言下均可渲染且包含替换值。
    original = i18n.current_locale()
    try:
        for locale_code, needle in (
            ("zh-CN", "影响评估：建议禁用 1 项"),
            ("zh-TW", "影響評估：建議停用 1 項"),
            ("en", "Impact assessment: 1 recommended for disabling"),
            ("ja", "影響評価：無効化を推奨 1 件"),
        ):
            i18n.set_language(locale_code)
            text = i18n.tr(
                "影响评估：建议禁用 {disable} 项、建议保留 {keep} 项；"
                "已采样 {sampled} 项内存数据，合计内存占位 {memory} MB",
                disable=1,
                keep=2,
                sampled=1,
                memory="120",
            )
            assert needle in text
    finally:
        i18n.set_language(original)
