"""AP31（v0.50.0）：自检 Doctor、保护名单与内存构成卡。

分四块：
  1. `core/doctor.py` 的纯函数判定（权限 / 扫描 / 水位 / 提交占比 / 回读 / 计划任务）；
  2. `doctor.collect()` 从配置与扫描结果取数（含自定义保护名单计数、最近错误）；
  3. 保护名单：硬名单合并、`reclaimable_summary` 与 `cleanup()` 真的跳过；
  4. 界面：设置页「自检」卡、保护名单行与对话框、控制台「内存构成」卡。
"""

from __future__ import annotations

import os
import types

import psutil
import pytest

from app.core import doctor
from app.core.memory import (
    HARD_PROTECTED_NAMES,
    MemoryComposition,
    cleanup,
    protected_names,
    reclaimable_summary,
)
from app.core.scanner import AgentStatus, ProcessMatch


def _status(
    rule_id: str = "doubao",
    memory_mb: float = 1500.0,
    private_mb: float = 1200.0,
    pid: int = 100,
    name: str = "",
    can_clean: bool = True,
) -> AgentStatus:
    proc = ProcessMatch(
        pid=pid,
        name=name or f"{rule_id}.exe",
        memory_mb=memory_mb,
        private_mb=private_mb,
        can_clean=can_clean,
    )
    return AgentStatus(
        rule_id=rule_id,
        name=rule_id,
        running=True,
        processes=[proc],
        total_memory_mb=memory_mb,
        total_private_mb=private_mb,
    )


def _by_key(checks):
    return {check.key: check for check in checks}


# ---------------------------------------------------------------------------
# 1. 纯函数：diagnose / worst_level / summary_text / report
# ---------------------------------------------------------------------------
def test_diagnose_covers_core_areas_in_order():
    checks = doctor.diagnose(doctor.Inputs())
    # 工作集 / 私有提交都为 0 时不产出 commit 段（无话可说就不占一行）
    assert [check.key for check in checks] == [
        "admin",
        "scan",
        "reclaimable",
        "pressure",
        "rules",
        "schedule",
        "settle",
    ]
    assert "protected" not in _by_key(checks)
    assert "error" not in _by_key(checks)
    # 加进提交数据后 commit 段插回第 5 位
    with_commit = doctor.diagnose(
        doctor.Inputs(
            working_total_mb=1000.0,
            private_total_mb=500.0,
        )
    )
    assert [check.key for check in with_commit][4] == "commit"


def test_every_check_answers_why_and_next_step():
    for check in doctor.diagnose(doctor.Inputs()):
        assert check.why.strip(), check.key
        assert check.next_step.strip(), check.key
        assert check.level in doctor.LEVEL_LABELS
        assert f"【{check.level_label}】" in check.text


def test_admin_warning_points_at_next_action():
    check = _by_key(doctor.diagnose(doctor.Inputs(is_admin=False)))["admin"]
    assert check.level == doctor.LEVEL_WARN
    assert "管理员" in check.next_step
    ok = _by_key(doctor.diagnose(doctor.Inputs(is_admin=True)))["admin"]
    assert ok.level == doctor.LEVEL_OK


def test_scan_failure_is_bad_and_zero_agents_is_warn():
    failed = _by_key(doctor.diagnose(doctor.Inputs(scan_ok=False)))["scan"]
    assert failed.level == doctor.LEVEL_BAD
    assert "扫描" in failed.title
    empty = _by_key(doctor.diagnose(doctor.Inputs(agent_count=0, scan_ms=120)))["scan"]
    assert empty.level == doctor.LEVEL_WARN
    found = _by_key(doctor.diagnose(doctor.Inputs(agent_count=3, scan_ms=120)))["scan"]
    assert found.level == doctor.LEVEL_OK and "3" in found.title


@pytest.mark.parametrize(
    "percent, level",
    [(50.0, doctor.LEVEL_OK), (88.0, doctor.LEVEL_WARN), (96.0, doctor.LEVEL_BAD)],
)
def test_pressure_levels(percent, level):
    check = _by_key(doctor.diagnose(doctor.Inputs(memory_percent=percent)))["pressure"]
    assert check.level == level


def test_low_reclaimable_says_already_clean():
    check = _by_key(doctor.diagnose(doctor.Inputs(reclaimable_mb=12.0)))["reclaimable"]
    assert check.level == doctor.LEVEL_OK
    assert "干净" in check.title


def test_private_dominates_working_set_warns():
    check = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                working_total_mb=1000.0,
                private_total_mb=950.0,
            )
        )
    )["commit"]
    assert check.level == doctor.LEVEL_WARN
    assert "提交" in check.why
    assert "0.9 倍" in check.why
    flat = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                working_total_mb=1000.0,
                private_total_mb=300.0,
            )
        )
    )["commit"]
    assert flat.level == doctor.LEVEL_OK


def test_private_far_above_working_set_explains_paging():
    # 真机见过私有提交 7.22 GB / 工作集 3.63 GB：不能写成「占 199%」
    check = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                working_total_mb=3630.0,
                private_total_mb=7220.0,
            )
        )
    )["commit"]
    assert check.level == doctor.LEVEL_WARN
    assert "2.0 倍" in check.why
    assert "倍" in check.title or "工作集" in check.title
    assert "%" not in check.why


def test_rules_all_disabled_is_bad_and_skip_list_warns():
    bad = _by_key(doctor.diagnose(doctor.Inputs(rules_total=27, rules_enabled=0)))["rules"]
    assert bad.level == doctor.LEVEL_BAD
    skip = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                rules_total=27,
                rules_enabled=27,
                skip_count=2,
            )
        )
    )["rules"]
    assert skip.level == doctor.LEVEL_WARN and "2" in skip.title


def test_settle_checks_use_median_not_average():
    none_yet = _by_key(doctor.diagnose(doctor.Inputs(history_count=0)))["settle"]
    assert none_yet.level == doctor.LEVEL_OK
    unread = _by_key(doctor.diagnose(doctor.Inputs(history_count=5)))["settle"]
    assert unread.level == doctor.LEVEL_OK
    low = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                history_count=5,
                median_drop_pct=25.0,
            )
        )
    )["settle"]
    assert low.level == doctor.LEVEL_WARN
    good = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                history_count=5,
                median_drop_pct=72.0,
            )
        )
    )["settle"]
    assert good.level == doctor.LEVEL_OK


def test_schedule_backup_not_ready_is_the_only_schedule_problem():
    warn = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                schedule_task_backup=True,
                schedule_task_ready=False,
            )
        )
    )["schedule"]
    assert warn.level == doctor.LEVEL_WARN
    ready = _by_key(
        doctor.diagnose(
            doctor.Inputs(
                schedule_enabled=True,
                schedule_task_backup=True,
                schedule_task_ready=True,
            )
        )
    )["schedule"]
    assert ready.level == doctor.LEVEL_OK and "计划任务" in ready.why


def test_extra_protected_and_recent_error_are_reported():
    checks = doctor.diagnose(doctor.Inputs(protected_extra=2, recent_error="拒绝访问"))
    keys = _by_key(checks)
    assert keys["protected"].level == doctor.LEVEL_OK
    assert "2" in keys["protected"].title
    assert keys["error"].level == doctor.LEVEL_WARN
    assert "拒绝访问" in keys["error"].why


def test_worst_level_and_summary_text():
    checks = doctor.diagnose(doctor.Inputs(is_admin=False, memory_percent=97.0))
    assert doctor.worst_level(checks) == doctor.LEVEL_BAD
    assert "异常" in doctor.summary_text(checks)
    clean = doctor.diagnose(
        doctor.Inputs(
            is_admin=True,
            agent_count=2,
            reclaimable_mb=800.0,
            memory_percent=40.0,
            rules_total=27,
            rules_enabled=27,
        )
    )
    assert doctor.worst_level(clean) == doctor.LEVEL_OK
    assert "全部正常" in doctor.summary_text(clean)


def test_report_is_json_ready():
    payload = doctor.report(
        doctor.diagnose(
            doctor.Inputs(
                is_admin=False,
                rules_total=27,
                rules_enabled=27,
            )
        )
    )
    assert payload["worst"] == doctor.LEVEL_WARN
    assert isinstance(payload["summary"], str)
    first = payload["checks"][0]
    assert set(first) == {"key", "level", "level_label", "title", "why", "next_step"}


# ---------------------------------------------------------------------------
# 2. 回读中位数
# ---------------------------------------------------------------------------
def _record(freed: float, dropped: float) -> dict:
    return {"freed": freed, "settle": {"freed_mb": freed, "dropped_mb": dropped}}


def test_median_drop_pct_handles_odd_and_even_samples():
    assert doctor.median_drop_pct([_record(100, 80)]) == 80.0
    assert doctor.median_drop_pct([_record(100, 60), _record(100, 80)]) == 70.0
    assert doctor.median_drop_pct([_record(100, 10), _record(100, 60), _record(100, 90)]) == 60.0


def test_median_drop_pct_ignores_unmeasurable_records():
    assert doctor.median_drop_pct([]) is None
    assert doctor.median_drop_pct([{"freed": 0, "settle": {}}]) is None
    assert doctor.median_drop_pct([_record(0, 0), _record(100, 50)]) == 50.0


def test_median_drop_pct_respects_limit():
    records = [_record(100, 10), _record(100, 90)]
    assert doctor.median_drop_pct(records, limit=1) == 10.0


def test_settle_ratio_clamps_noise():
    # Agent 自己涨回来时 dropped_mb 可能是负数，不能算成「回落 -20%」
    assert doctor.median_drop_pct([_record(100, -20)]) == 0.0
    assert doctor.median_drop_pct([_record(100, 400)]) == 100.0


# ---------------------------------------------------------------------------
# 3. collect()：从配置与扫描结果取数
# ---------------------------------------------------------------------------
def _snapshot(percent=61.0, total=16000.0, available=6000.0, cached=4200.0):
    return types.SimpleNamespace(
        percent=percent,
        total_mb=total,
        available_mb=available,
        cached_mb=cached,
    )


def test_collect_reads_statuses_and_config(config):
    statuses = [
        _status("doubao", memory_mb=2000.0, private_mb=1500.0),
        _status("cursor", memory_mb=800.0, private_mb=600.0, pid=101),
    ]
    checks = doctor.collect(config, statuses, scan_ms=180.0, memory=_snapshot())
    keys = _by_key(checks)
    assert "2 个 Agent" in keys["scan"].title
    assert "180" in keys["scan"].why
    # 两条都能清，合计 2800 MB
    assert "2.73 GB" in keys["reclaimable"].title
    assert keys["commit"].level in (doctor.LEVEL_OK, doctor.LEVEL_WARN)


def test_collect_counts_only_extra_protected(config):
    config.set(
        "cleanup.protected_process_names",
        ["explorer.exe", "ollama.exe"],
        autosave=False,
    )
    checks = doctor.collect(config, [_status()], memory=_snapshot())
    protected = _by_key(checks)["protected"]
    # explorer.exe 属于硬保护，不该算进「自定义」计数
    assert "1 个" in protected.title


def test_collect_surfaces_recent_error(config, monkeypatch):
    history = [{"errors": ["PID 42: [WinError 5] 拒绝访问"], "freed": 100.0}]
    monkeypatch.setattr(config, "history", lambda: history)
    checks = doctor.collect(config, [_status()], memory=_snapshot())
    assert "拒绝访问" in _by_key(checks)["error"].why


def test_collect_without_scan_results_is_honest(config):
    checks = doctor.collect(config, [], scan_ok=False, memory=_snapshot())
    keys = _by_key(checks)
    assert keys["scan"].level == doctor.LEVEL_BAD
    assert keys["reclaimable"].level == doctor.LEVEL_OK


# ---------------------------------------------------------------------------
# 4. 保护名单
# ---------------------------------------------------------------------------
def test_hard_protected_covers_critical_classes():
    for name in ("lsass.exe", "dwm.exe", "explorer.exe", "msmpeng.exe", "sqlservr.exe"):
        assert name in HARD_PROTECTED_NAMES


def test_protected_names_merges_and_normalizes():
    merged = protected_names([" Ollama.EXE ", "", None, "ollama.exe"])
    assert "ollama.exe" in merged
    assert "dwm.exe" in merged
    assert len([name for name in merged if name == "ollama.exe"]) == 1
    assert protected_names(None) == set(HARD_PROTECTED_NAMES)


def test_reclaimable_summary_skips_protected_processes():
    statuses = [
        _status("a", memory_mb=600.0, name="a.exe", pid=1),
        _status("b", memory_mb=400.0, name="ollama.exe", pid=2),
    ]
    assert reclaimable_summary(statuses, [], 0, True)[0] == 1000.0
    assert reclaimable_summary(statuses, [], 0, True, ["OLLAMA.exe"])[0] == 600.0


def test_cleanup_skips_protected_process(monkeypatch):
    """把自己（python.exe）加进保护名单：一次清理必须整体跳过，不真的去 trim。"""
    monkeypatch.setattr("app.core.memory.IS_WINDOWS", True)
    options = {
        "process_working_set": True,
        "min_process_memory_mb": 0,
        "system_cache_enabled": False,
        "protected_process_names": [os.path.basename(os.sys.executable), "python.exe"],
    }
    me = psutil.Process()
    result = cleanup([(os.getpid(), me.create_time())], options)
    assert result.cleaned_processes == 0
    assert result.skipped_processes >= 1
    assert not result.errors


# ---------------------------------------------------------------------------
# 5. 内存构成
# ---------------------------------------------------------------------------
def test_memory_composition_capture_is_sane():
    info = MemoryComposition.capture()
    assert info.physical_total_mb > 0
    assert info.physical_available_mb >= 0
    assert 0 <= info.used_percent <= 100
    assert 0 <= info.commit_percent <= 100
    if info.available:
        assert info.processes > 0 and info.threads >= info.processes
        assert info.commit_limit_mb > 0


def test_commit_percent_handles_missing_limits():
    assert MemoryComposition().commit_percent == 0.0
    item = MemoryComposition(commit_used_mb=9000.0, commit_limit_mb=10000.0)
    assert item.commit_percent == 90.0
    over = MemoryComposition(commit_used_mb=12000.0, commit_limit_mb=10000.0)
    assert over.commit_percent == 100.0


# ---------------------------------------------------------------------------
# 6. 界面：自检卡、保护名单行与对话框、内存构成卡
# ---------------------------------------------------------------------------
def test_format_checks_compacts_normal_items():
    checks = doctor.diagnose(doctor.Inputs(is_admin=False))
    text = doctor.summary_text(checks)
    rendered = __import__("app.ui.settings_doctor", fromlist=["format_checks"]).format_checks(
        checks
    )
    assert text in rendered
    assert "下一步：" in rendered
    assert "· " in rendered  # 正常项被压成一行
    assert rendered.count("下一步：") < len(checks)


def test_format_checks_handles_empty():
    from app.ui.settings_doctor import format_checks

    assert format_checks([]) == "还没有结果。"


def test_settings_page_has_doctor_section(config, monkeypatch):
    from app.ui.settings import RUN_SECTION_ORDER, SettingsPage

    assert "自检" in RUN_SECTION_ORDER

    class FakeScanner:
        last_scan_ms = 12.0

        def __init__(self, _config):
            pass

        def scan(self, _rules=None, **_kwargs):
            return [_status()]

    monkeypatch.setattr("app.core.scanner.AgentScanner", FakeScanner)
    page = SettingsPage(config)
    try:
        assert page.lbl_doctor.text().startswith("点「开始自检」")
        page._run_doctor()
        text = page.lbl_doctor.text()
        assert "项检查" in text
        assert "1 个 Agent" in text
        assert page.btn_doctor.isEnabled()
    finally:
        page.deleteLater()


def test_settings_doctor_reports_scan_failure(config, monkeypatch):
    from app.ui.settings import SettingsPage

    class BrokenScanner:
        last_scan_ms = 0.0

        def __init__(self, _config):
            pass

        def scan(self, _rules=None, **_kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr("app.core.scanner.AgentScanner", BrokenScanner)
    page = SettingsPage(config)
    try:
        page._run_doctor()
        assert "扫描失败" in page.lbl_doctor.text()
    finally:
        page.deleteLater()


def test_settings_cleanup_protect_row_tracks_config(config):
    from app.ui.settings import SettingsPage

    page = SettingsPage(config)
    try:
        assert "未追加自定义项" in page.lbl_protect.text()
        assert "内置硬保护" in page.lbl_protect.toolTip()
        config.set("cleanup.protected_process_names", ["ollama.exe"], autosave=False)
        page.refresh_protect_list()
        assert "自定义 1 个" in page.lbl_protect.text()
        assert "ollama.exe" in page.lbl_protect.text()
    finally:
        page.deleteLater()


def test_protect_dialog_add_and_remove(config):
    from app.ui.settings_dialogs import ProtectListDialog

    dialog = ProtectListDialog(config)
    try:
        dialog.edt_name.setText(" Ollama.EXE ")
        dialog._add_name()
        assert config.protected_process_names() == ["ollama.exe"]
        assert dialog.list_items.count() == 1

        # 硬保护项不能重复添加，也不能被当成自定义项落盘
        dialog.edt_name.setText("dwm.exe")
        dialog._add_name()
        assert config.protected_process_names() == ["ollama.exe"]
        assert "硬保护" in dialog.lbl_status.text()

        dialog.list_items.selectAll()
        dialog._remove_selected()
        assert config.protected_process_names() == []
        assert dialog.list_items.count() == 0
    finally:
        dialog.deleteLater()


def test_dashboard_has_composition_card(main_window):
    dashboard = main_window.dashboard
    dashboard._update_composition()
    assert "提交" in dashboard.chip_commit.text()
    assert "Standby" in dashboard.lbl_composition_hint.text()


def test_dashboard_reclaim_respects_protect_list(main_window):
    main_window.config.set("cleanup.protected_process_names", ["a.exe"], autosave=False)
    main_window.dashboard.set_statuses([_status("a", memory_mb=300.0, name="a.exe")])
    assert "300" not in main_window.dashboard.stat_reclaim.value.text()
