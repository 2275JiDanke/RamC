"""AP62：外部审计 P2 第四批（app/ui 与扫描对比剩余低风险项）回归测试。"""

from __future__ import annotations

import pytest

from app.core import rule_pack as rp
from app.core import scan_diff
from app.core.scan_export import rows_from_statuses, write_csv
from app.core.scanner import AgentStatus, ProcessMatch
from app.ui.rule_pack_dialog import RulePackPreviewDialog
from app.ui.rule_wizard import RuleWizardDialog
from app.ui.scan_compare_dialog import ScanCompareDialog


# ---------------------------------------------------------------------------
# 1. 开机延迟：不重复请求扫描 / 关闭自动扫描时不扫描
# ---------------------------------------------------------------------------
@pytest.fixture
def boot_window(qtbot, config):
    from app.ui.main_window import MainWindow

    windows = []

    def _make(delay: int = 30):
        window = MainWindow(config, boot_delay_s=delay)
        qtbot.addWidget(window)
        windows.append(window)
        return window

    yield _make
    for window in windows:
        window._quitting = True
        window._boot_timer.stop()
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


def test_boot_delay_end_requests_only_one_scan(boot_window, monkeypatch) -> None:
    window = boot_window(30)
    calls: list[int] = []
    monkeypatch.setattr(window.scan_service, "request_scan", lambda: calls.append(1))
    window._finish_boot_delay()
    assert window._boot_done is True
    assert window.scan_service.is_running is True
    assert len(calls) == 1

    # 用户在第 1 步回退再前进也不会排第二次补扫
    window2 = boot_window(30)
    calls2: list[int] = []
    monkeypatch.setattr(window2.scan_service, "request_scan", lambda: calls2.append(1))
    window2._manual_refresh()
    assert window2._boot_done is True
    assert len(calls2) == 1


def test_boot_delay_end_respects_auto_scan_off(boot_window, monkeypatch) -> None:
    window = boot_window(30)
    window.config.set("monitor.auto_scan", False, autosave=False)
    calls: list[int] = []
    messages: list[str] = []
    monkeypatch.setattr(window.scan_service, "request_scan", lambda: calls.append(1))
    monkeypatch.setattr(
        window.status_strip,
        "show_message",
        lambda text, timeout=4000: messages.append(str(text)),
    )
    window._finish_boot_delay()
    assert calls == []
    assert window.scan_service.is_running is False
    assert messages and "未开始扫描" in messages[-1]


# ---------------------------------------------------------------------------
# 2. 定时清理：实际目标过滤 / 空清理不记账 / 空闲不沿用按点时段
# ---------------------------------------------------------------------------
def _quiet_status(processes: list[ProcessMatch]) -> AgentStatus:
    return AgentStatus(
        rule_id="agent",
        name="Agent",
        running=True,
        processes=processes,
        total_memory_mb=sum(p.memory_mb for p in processes),
        total_private_mb=sum(p.private_mb for p in processes),
        cpu_percent=0.0,
        idle_sec=999.0,
    )


def test_schedule_pids_applies_real_cleanup_filters(main_window) -> None:
    window = main_window
    status = _quiet_status(
        [
            ProcessMatch(pid=100, name="good.exe", memory_mb=500.0, private_mb=300.0),
            ProcessMatch(pid=101, name="small.exe", memory_mb=10.0, private_mb=5.0),
            ProcessMatch(pid=102, name="lsass.exe", memory_mb=1500.0, private_mb=900.0),
            ProcessMatch(
                pid=103,
                name="unclean.exe",
                memory_mb=1500.0,
                private_mb=900.0,
                can_clean=False,
            ),
        ]
    )
    window.statuses = [status]
    window._presence_now = None
    window.config.set("cleanup.protected_process_names", [], autosave=False)
    window.config.set("cleanup.min_process_memory_mb", 50, autosave=False)
    window.config.set("cleanup.process_working_set", True, autosave=False)
    assert window._schedule_pids() == [100]

    # 阈值提高后全部小于阈值：必须视为没有目标
    window.config.set("cleanup.min_process_memory_mb", 600, autosave=False)
    assert window._schedule_pids() == []

    # 关闭工作集清理：即使进程本来可清也没有 L1 目标
    window.config.set("cleanup.min_process_memory_mb", 50, autosave=False)
    window.config.set("cleanup.process_working_set", False, autosave=False)
    assert window._schedule_pids() == []


def test_schedule_due_with_filtered_empty_targets_does_not_mark_run(
    main_window, monkeypatch
) -> None:
    window = main_window
    window.statuses = [
        _quiet_status(
            [ProcessMatch(pid=101, name="small.exe", memory_mb=10.0, private_mb=5.0)]
        )
    ]
    window._presence_now = None
    window.config.set("cleanup.min_process_memory_mb", 50, autosave=False)
    window.config.set("cleanup.process_working_set", True, autosave=False)
    window.config.set("cleanup.system_cache_enabled", False, autosave=False)
    window.config.set("meta.schedule_last_ts", 0, autosave=False)
    monkeypatch.setattr(window, "_is_admin", False)
    marks: list = []
    runs: list = []
    monkeypatch.setattr(
        window.schedule_controller,
        "mark_run",
        lambda *a, **k: marks.append((a, k)),
    )
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda *a, **k: runs.append((a, k)) or True,
    )
    window._on_schedule_due("time")
    assert marks == []
    assert runs == []
    assert float(window.config.get("meta.schedule_last_ts", 0) or 0) == 0.0


def test_schedule_due_marks_only_after_successful_submit(
    main_window, monkeypatch
) -> None:
    window = main_window
    window.statuses = [
        _quiet_status(
            [ProcessMatch(pid=100, name="good.exe", memory_mb=500.0, private_mb=300.0)]
        )
    ]
    window._presence_now = None
    window.config.set("cleanup.system_cache_enabled", False, autosave=False)
    events: list[str] = []
    monkeypatch.setattr(window, "_is_admin", False)
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda *a, **k: events.append("run") or False,
    )
    monkeypatch.setattr(
        window.schedule_controller,
        "mark_run",
        lambda *a, **k: events.append("mark"),
    )
    window._on_schedule_due("time")
    assert events == ["run"]


def test_schedule_due_records_order_and_slot_by_trigger(
    main_window, monkeypatch
) -> None:
    window = main_window
    window.statuses = [
        _quiet_status(
            [ProcessMatch(pid=100, name="good.exe", memory_mb=500.0, private_mb=300.0)]
        )
    ]
    window._presence_now = None
    window.config.set("cleanup.system_cache_enabled", False, autosave=False)
    events: list[str] = []
    real_mark = window.schedule_controller.mark_run

    def wrapped_mark(*args, **kwargs):
        events.append("mark")
        return real_mark(*args, **kwargs)

    monkeypatch.setattr(window.schedule_controller, "mark_run", wrapped_mark)
    monkeypatch.setattr(
        window,
        "_run_cleanup",
        lambda *a, **k: events.append("run") or True,
    )

    window.config.set("meta.schedule_last_slot", "2026-12-18 09:00", autosave=False)
    window._on_schedule_due("idle")
    assert events == ["run", "mark"]
    assert window._schedule_last_trigger == "idle"
    assert window._schedule_last_slot == ""
    # 空闲触发不改写定时判定用的上一个按点时段
    assert window.config.get("meta.schedule_last_slot") == "2026-12-18 09:00"

    events.clear()
    window.schedule_controller._pending_slot = "2026-12-19 22:00"
    window._on_schedule_due("time")
    assert events == ["run", "mark"]
    assert window._schedule_last_trigger == "time"
    assert window._schedule_last_slot == "2026-12-19 22:00"
    assert window.config.get("meta.schedule_last_slot") == "2026-12-19 22:00"


def test_cli_scheduled_clean_skips_when_only_protected_or_small(
    config, monkeypatch
) -> None:
    from app.core import cli
    from app.core.presence import Presence

    monkeypatch.setattr("app.core.single_instance.gui_running", lambda *a, **k: False)
    monkeypatch.setattr("app.core.schedule.is_on_battery", lambda: False)
    monkeypatch.setattr("app.core.presence.detect", lambda: Presence())
    config.set("cleanup.schedule_enabled", True, autosave=False)
    config.set("cleanup.min_process_memory_mb", 50, autosave=False)
    config.set("cleanup.protected_process_names", [], autosave=False)
    status = _quiet_status(
        [
            ProcessMatch(pid=101, name="small.exe", memory_mb=10.0, private_mb=5.0),
            ProcessMatch(pid=102, name="lsass.exe", memory_mb=1500.0, private_mb=900.0),
        ]
    )
    monkeypatch.setattr(
        "app.core.cli.AgentScanner.scan", lambda self, rules: [status]
    )
    assert cli.run_scheduled_clean(config) == 0
    assert float(config.get("meta.schedule_last_ts", 0) or 0) == 0.0
    assert config.history() == []


# ---------------------------------------------------------------------------
# 3. 规则包预览：重复跳过项按出现顺序全部进表
# ---------------------------------------------------------------------------
def test_rule_pack_dialog_keeps_duplicate_skipped_rows_in_order(qtbot, tmp_path) -> None:
    pack = rp.build_pack(
        [
            {"name": "A", "process_names": ["a.exe"]},
            {"name": "B", "process_names": ["b.exe"]},
            {"name": "A 重复", "process_names": ["a.exe"]},
        ],
        name="重复规则包",
        version="1.0.0",
    )
    path = tmp_path / "dup.json"
    saved, error = rp.write_pack(pack, path)
    assert saved is not None, error
    preview = rp.load_pack(
        path,
        existing_rules=[{"id": "x", "process_names": ["a.exe"]}],
    )
    assert len(preview.rules) == 3
    assert len(preview.fresh) == 1
    assert preview.skipped == 2

    dialog = RulePackPreviewDialog(preview)
    qtbot.addWidget(dialog)
    assert dialog.table.rowCount() == 3
    statuses = [dialog.table.item(row, 0).text() for row in range(3)]
    assert statuses == ["跳过", "新增", "跳过"]
    assert "跳过 2 条" in dialog.lbl_summary.text()
    dialog.close()


# ---------------------------------------------------------------------------
# 4. 规则向导：回退不覆盖已编辑条件，切模板才重新应用
# ---------------------------------------------------------------------------
def test_rule_wizard_back_keeps_edited_conditions_until_template_changes(qtbot) -> None:
    dialog = RuleWizardDialog([])
    qtbot.addWidget(dialog)
    dialog.list_start.setCurrentRow(1)
    dialog._go_next()
    assert dialog.stack.currentIndex() == 1
    assert dialog.edt_name.text()
    dialog.edt_name.setText("保留我的修改")
    dialog.edt_names.setText("my-custom.exe")

    dialog._go_back()
    assert dialog.stack.currentIndex() == 0
    dialog._go_next()
    assert dialog.stack.currentIndex() == 1
    assert dialog.edt_name.text() == "保留我的修改"
    assert dialog.edt_names.text() == "my-custom.exe"

    # 真正换了模板选项才应该重新套用
    dialog._go_back()
    dialog.list_start.setCurrentRow(2)
    dialog._go_next()
    assert dialog.edt_name.text() != "保留我的修改"
    dialog.close()


# ---------------------------------------------------------------------------
# 5. 扫描对比：CSV 体积/行数上限与错误状态保留
# ---------------------------------------------------------------------------
def test_scan_csv_rejects_oversized_file_without_parsing(tmp_path) -> None:
    big = tmp_path / "big.csv"
    with big.open("wb") as handle:
        handle.truncate(scan_diff.MAX_SCAN_CSV_BYTES + 1)
    rows, error = scan_diff.read_scan_csv(big)
    assert rows == []
    assert "文件过大" in error and "上限" in error


def test_scan_csv_rejects_too_many_rows(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scan_diff, "MAX_SCAN_CSV_ROWS", 2)
    path = tmp_path / "many.csv"
    path.write_text(
        "agent_id,agent_name,total_mb,private_mb,process_count\n"
        "a,A,1,1,1\nb,B,1,1,1\nc,C,1,1,1\n",
        encoding="utf-8",
    )
    rows, error = scan_diff.read_scan_csv(path)
    assert rows == []
    assert "行数超过上限" in error


def test_scan_compare_dialog_keeps_error_and_idle_state(qtbot, tmp_path) -> None:
    dialog = ScanCompareDialog()
    qtbot.addWidget(dialog)
    dialog.lbl_summary.setText("旧汇总")
    dialog._fill()
    assert "还没有对比结果" in dialog.lbl_summary.text()
    assert "完全一致" not in dialog.lbl_summary.text()

    dialog.set_files("", "")
    dialog._compare()
    assert "先选好两份 CSV" in dialog.lbl_summary.text()
    dialog.cmb_min.setCurrentIndex(1)
    assert "先选好两份 CSV" in dialog.lbl_summary.text()
    assert "完全一致" not in dialog.lbl_summary.text()

    missing = tmp_path / "missing.csv"
    dialog.set_files(str(missing), str(missing))
    dialog._compare()
    error_text = dialog.lbl_summary.text()
    assert "读取失败" in error_text and "完全一致" not in error_text
    dialog.cmb_min.setCurrentIndex(2)
    assert dialog.lbl_summary.text() == error_text

    status = AgentStatus(
        rule_id="a",
        name="A",
        running=True,
        processes=[ProcessMatch(pid=1, name="a.exe", memory_mb=100.0, private_mb=50.0)],
        total_memory_mb=100.0,
        total_private_mb=50.0,
    )
    before = tmp_path / "before.csv"
    after = tmp_path / "after.csv"
    write_csv(rows_from_statuses([status]), before)
    write_csv(rows_from_statuses([status]), after)
    dialog.set_files(str(before), str(after))
    dialog._compare()
    assert "完全一致" in dialog.lbl_summary.text()
    assert dialog.tree.topLevelItemCount() == 0
    dialog.close()