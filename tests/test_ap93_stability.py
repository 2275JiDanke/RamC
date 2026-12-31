"""AP93：稳定性（采样 / 压测预算 / 启动耗时 / 崩溃恢复 / 多实例隔离 / 唤醒脉冲）。"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import psutil

from app import session as app_session
from app.core import datadir, single_instance, stability

ROOT = Path(__file__).resolve().parents[1]


def _sample(
    i: int,
    *,
    elapsed_s: float,
    working_set_mb: float = 12.0,
    private_mb: float = 100.0,
    handles: int = 1200,
    threads: int = 15,
    cpu_pct: float = 0.1,
) -> stability.StabilitySample:
    return stability.StabilitySample(
        ts=1_700_000_000.0 + elapsed_s,
        elapsed_s=elapsed_s,
        working_set_mb=working_set_mb,
        private_mb=private_mb,
        rss_mb=working_set_mb,
        handles=handles,
        threads=threads,
        cpu_pct=cpu_pct,
        visible=False,
    )


def _day_samples(**overrides) -> list[stability.StabilitySample]:
    samples = []
    for i in range(101):
        ws = 12.0 + (0.05 if i % 2 else 0.0)
        samples.append(_sample(i, elapsed_s=i * 864.0, working_set_mb=ws, **overrides))
    return samples


def test_sample_process_current_returns_valid_fields() -> None:
    sample = stability.sample_process(psutil.Process(), elapsed_s=1.5, cpu_pct=0.25)
    assert sample is not None
    assert sample.elapsed_s == 1.5
    assert sample.working_set_mb > 0 and sample.rss_mb > 0
    assert sample.private_mb >= 0
    assert sample.threads is not None and sample.threads >= 1
    assert sample.cpu_pct == 0.25
    if sys.platform == "win32":
        assert sample.handles is not None and sample.handles > 0


def test_recorder_roundtrip_corrupt_lines_and_rotation(tmp_path: Path) -> None:
    path = tmp_path / "stability_soak.jsonl"
    recorder = stability.SoakRecorder(path, max_bytes=4096)
    for i in range(60):
        assert recorder.append(_sample(i, elapsed_s=float(i)))
    # 有界轮转：文件 + 备份不会无限增长
    backup = path.with_suffix(path.suffix + ".1")
    total = path.stat().st_size + (backup.stat().st_size if backup.exists() else 0)
    assert total <= 4096 * 2
    # 手工塞入损坏行、超长行与字段不合法行：读取时跳过，不影响其余样本
    corrupt = tmp_path / "corrupt.jsonl"
    good = stability.SoakRecorder(corrupt)
    assert good.append(_sample(0, elapsed_s=1.0))
    with open(corrupt, "ab") as stream:
        stream.write(b"not json\n")
        stream.write(b"{" + b"x" * 5000 + b"}\n")
        stream.write(b'{"ts":1,"elapsed_s":-1,"working_set_mb":1,"private_mb":1,"rss_mb":1}\n')
    loaded = stability.load_soak_samples(corrupt)
    assert len(loaded) == 1 and loaded[0].working_set_mb > 0
    assert stability.load_soak_samples(path)
    assert stability.load_soak_samples(tmp_path / "missing.jsonl") == []


def test_summary_passes_24h_budget_and_flags_failures() -> None:
    samples = _day_samples()
    summary = stability.summarize_soak(
        samples, expected_hours=24.0, first_screen_ms=800.0, process_exit_ok=True
    )
    assert summary["schema"] == stability.SUMMARY_SCHEMA
    assert summary["passed"] is True, summary["failed_checks"]
    assert summary["duration_hours"] == 24.0
    assert summary["checks"]["tray_memory"] is True
    assert summary["checks"]["handle_growth"] is True
    assert summary["checks"]["first_screen"] is True
    assert summary["crashed"] is False

    bad = []
    for i in range(101):
        handles = 1200 + i * 6
        ws = 35.0 + i * 0.2 if i >= 5 else 35.0
        bad.append(
            _sample(
                i,
                elapsed_s=i * 36.0,  # 1 小时，不足 24 小时
                working_set_mb=ws,
                handles=handles,
                cpu_pct=2.0,
            )
        )
    failed = stability.summarize_soak(
        bad, expected_hours=24.0, first_screen_ms=1500.0, process_exit_ok=False
    )
    assert failed["passed"] is False
    assert failed["crashed"] is True
    for name in (
        "duration",
        "idle_cpu",
        "tray_memory",
        "first_screen",
        "handle_growth",
        "working_set_growth",
        "process_exit",
    ):
        assert failed["checks"][name] is False, name
        assert name in failed["failed_checks"]


def test_summary_without_samples_is_not_passed() -> None:
    summary = stability.summarize_soak([], expected_hours=24.0)
    assert summary["passed"] is False
    assert summary["failed_checks"] == ["samples"]
    assert summary["reason"] == "no_samples"


def test_startup_record_bounded_and_corrupt_tolerant(tmp_path: Path) -> None:
    path = tmp_path / stability.STARTUP_FILE
    for i in range(25):
        assert stability.record_startup(
            900.0 + i, 600.0 + i, mode="visible", version="0.67.0", path=path
        )
    history = stability.load_startup_history(path)
    assert len(history) == stability.STARTUP_HISTORY_LIMIT
    latest = stability.latest_startup(path)
    assert latest is not None
    assert latest["total_ms"] == 924.0 and latest["construct_ms"] == 624.0
    assert latest["version"] == "0.67.0" and latest["mode"] == "visible"
    assert stability.record_startup(-1, 1, path=path) is False
    path.write_text("not json", encoding="utf-8")
    assert stability.load_startup_history(path) == []
    assert stability.record_startup(500.0, 300.0, mode="recover", version="0.67.0", path=path)
    assert stability.latest_startup(path)["mode"] == "recover"
    # 原子写不会留下 .new 残留
    assert not path.with_suffix(path.suffix + ".new").exists()


def test_crash_recovery_session_and_user_quit_semantics(tmp_path: Path) -> None:
    datadir.set_override(tmp_path)
    assert app_session.read_stale() is None
    app_session.begin("0.67.0", pid=4321)
    stale = app_session.take_stale()
    assert stale is not None and stale["pid"] == 4321
    assert app_session.crash_path().exists()
    # 正常退出清掉会话标记与崩溃副本，但保留用户主动退出标记
    app_session.mark_user_quit("tray")
    app_session.end()
    assert not app_session.session_path().exists()
    assert not app_session.crash_path().exists()
    assert app_session.user_quit_marked() is True
    app_session.clear_user_quit()
    assert app_session.user_quit_marked() is False
    # 损坏的会话标记按异常退出处理，不抛异常
    app_session.session_path().write_bytes(b"{broken")
    corrupt = app_session.read_stale()
    assert corrupt is not None and corrupt.get("corrupt") is True


def test_portable_and_multi_user_instance_names_are_isolated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("USERNAME", "alice")
    datadir.set_override(tmp_path / "portable-a")
    name_a = single_instance.server_name()
    datadir.set_override(tmp_path / "portable-b")
    name_b = single_instance.server_name()
    base_prefix = name_a.rsplit("_", 1)[0]
    assert name_a != name_b and name_b.startswith(base_prefix)
    assert name_b == single_instance.server_name()
    monkeypatch.setenv("USERNAME", "bob")
    name_bob = single_instance.server_name()
    assert name_bob != name_b
    datadir.set_override(tmp_path / "portable-a")
    name_a_bob = single_instance.server_name()
    assert name_a_bob != name_a and name_a_bob != name_bob


def test_instance_message_semantics() -> None:
    import main as entry

    manual = entry._instance_message(["prog"], False, True)
    autostart = entry._instance_message(["prog", "--autostart"], True, True)
    recover = entry._instance_message(["prog", "--recover"], False, True)
    url = entry._instance_message(
        ["prog", "ramc://import?path=C%3A%5Crules%5Cpack.json"], False, True
    )
    assert manual == b"activate"
    assert autostart == b"autostart"
    assert recover == b"resume"
    assert url.startswith(b"rulepack:ramc://")


def test_repeated_wake_resume_does_not_duplicate_widgets_or_leave_debounce(
    main_window, monkeypatch
) -> None:
    calls = {"tray": 0, "scan": 0}
    monkeypatch.setattr(
        main_window.tray_controller,
        "reassert",
        lambda: calls.__setitem__("tray", calls["tray"] + 1) or True,
    )
    monkeypatch.setattr(
        main_window, "_restart_scan", lambda: calls.__setitem__("scan", calls["scan"] + 1) or True
    )
    main_window.config.set("monitor.auto_scan", True, autosave=False)
    monkeypatch.setattr(main_window, "_schedule_self_trim", lambda: None)
    before = len(main_window.findChildren(object))
    for _ in range(20):
        main_window._on_system_resume("power")
    after = len(main_window.findChildren(object))
    assert calls["tray"] == 20 and calls["scan"] == 20
    assert main_window._resume_debounce is False
    assert after <= before + 2


def test_scanner_commandline_validation_is_throttled(config, monkeypatch) -> None:
    """AP93：缓存命中时每 3 轮才核验一次创建时间，降低后台扫描 CPU。"""
    from app.core import scanner as scanner_module
    from app.core.scanner import AgentScanner

    class FakeProc:
        def exe(self) -> str:
            return r"c:\apps\demo.exe"

        def cmdline(self) -> list[str]:
            return [r"c:\apps\demo.exe", "--serve"]

    calls: list[int] = []

    def fake_created(pid: int) -> float:
        calls.append(pid)
        return 1000.0

    monkeypatch.setattr(scanner_module, "_win32_process_created", fake_created)
    scanner = AgentScanner(config)
    proc = FakeProc()
    for generation in (1, 2, 3):
        scanner._scan_generation = generation
        cmdline, exe = scanner._cmdline_cached(proc, 42, "demo.exe")  # type: ignore[arg-type]
        assert "--serve" in cmdline and exe.endswith("demo.exe")
    assert len(calls) == 1, "同一缓存条目连续两轮不应重复调用创建时间"
    scanner._scan_generation = 4
    scanner._cmdline_cached(proc, 42, "demo.exe")  # type: ignore[arg-type]
    assert len(calls) == 2, "第 3 轮间隔后应重新核验 PID 复用"


def test_hidden_window_defers_ui_rebuild_and_restores_on_show(main_window, qtbot) -> None:
    from app.core.scanner import AgentStatus

    window = main_window
    window.hide()
    qtbot.wait(20)
    status = AgentStatus(
        rule_id="doubao",
        name="豆包",
        running=True,
        total_memory_mb=321.0,
        total_private_mb=200.0,
    )
    window._on_statuses([status], 7.0)
    assert window._status_ui_dirty is True
    assert window.dashboard._peaks.get("doubao") == 321.0
    assert window.statuses and window.statuses[0].rule_id == "doubao"
    assert not window.dashboard.statuses, "隐藏到托盘时不应重绘整张 Agent 表"

    window.show()
    qtbot.wait(50)
    assert window._status_ui_dirty is False
    assert [item.rule_id for item in window.dashboard.statuses] == ["doubao"]


def test_hidden_scan_cadence_doubles_and_restores(main_window, qtbot) -> None:
    window = main_window
    window.config.set("monitor.scan_interval_sec", 5, autosave=False)
    window.show()
    qtbot.wait(20)
    assert window._effective_scan_interval_ms() == 5000
    window.hide()
    qtbot.wait(20)
    assert window._effective_scan_interval_ms() == 15000
    window.config.set("monitor.scan_interval_sec", 30, autosave=False)
    assert window._effective_scan_interval_ms() == 60000
    window.config.set("monitor.scan_interval_sec", 2, autosave=False)
    assert window._effective_scan_interval_ms() == 15000
    window.show()
    qtbot.wait(20)
    assert window._effective_scan_interval_ms() == 2000


def test_soak_tool_report_cli(tmp_path: Path) -> None:
    path = tmp_path / "stability_soak.jsonl"
    recorder = stability.SoakRecorder(path)
    for i in range(101):
        recorder.append(_sample(i, elapsed_s=i * 864.0))
    tool = ROOT / "tools" / "soak_stability.py"
    ok = subprocess.run(
        [
            sys.executable,
            str(tool),
            "--report",
            str(path),
            "--expected-hours",
            "24",
            "--first-screen-ms",
            "800",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ok.returncode == 0, ok.stderr
    data = json.loads(ok.stdout)
    assert data["passed"] is True and data["duration_hours"] == 24.0
    assert math.isclose(data["idle_cpu_avg_pct"], 0.1, rel_tol=0, abs_tol=1e-3)

    bad_path = tmp_path / "bad.jsonl"
    bad_recorder = stability.SoakRecorder(bad_path)
    for i in range(11):
        bad_recorder.append(_sample(i, elapsed_s=i * 360.0, cpu_pct=3.0, working_set_mb=45.0))
    failed = subprocess.run(
        [sys.executable, str(tool), "--report", str(bad_path), "--expected-hours", "24"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert failed.returncode == 1
    assert json.loads(failed.stdout)["passed"] is False
