"""AP113：界面与核心路径综合性能基准 CLI。

与 `tools/perf_regression.py` 的微基准互补，本脚本在离屏 Qt 中测量真实界面成本：

- 主窗口首次构造
- 仪表盘 `set_statuses()`：50 / 150 / 300 个 Agent 的同步耗时
- 懒加载页面首次打开（历史 / 设置 / 帮助 / 启动项 / 磁盘）
- 页面稳态切换耗时
- 四语切换（当前可见页与懒加载页的翻译/动态刷新）

用法：
    python tools/perf_ui.py
    python tools/perf_ui.py --update-baseline
    python tools/perf_ui.py --json
    python tools/perf_ui.py --baseline tests/baselines/perf_baseline_v0_0_2.json

脚本会自行隔离 APPDATA / LOCALAPPDATA 到临时目录，不触碰真实用户配置。
基线以毫秒中位数保存，比较逻辑复用 `app/core/perf_regression.py`。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("RAMC_A11Y_REDUCE_MOTION", "0")
os.environ.setdefault("RAMC_A11Y_HIGH_CONTRAST", "0")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.perf_regression import (  # noqa: E402
    DEFAULT_MAX_RATIO,
    DEFAULT_SLACK_MS,
    compare_benchmarks,
    load_baseline,
    save_baseline,
)

DEFAULT_BASELINE = ROOT / "tests" / "baselines" / "perf_baseline_v0_0_2.json"
BASELINE_VERSION = "beta0.0.2-dev"
PAGE_NAMES = {1: "history", 2: "settings", 3: "help", 4: "startup", 5: "disk"}


def _synthetic_statuses(count: int) -> list:
    from app.core.scanner import AgentStatus, ProcessMatch

    statuses = []
    for index in range(count):
        running = index % 3 != 0
        process_count = 2 if index % 5 == 0 else 1
        processes = [
            ProcessMatch(
                pid=20000 + index * 10 + offset,
                name=f"agent-{index:03d}.exe",
                memory_mb=80.0 + (index % 40) * 6.5 + offset * 4,
                private_mb=120.0 + (index % 35) * 7.5,
                cpu_percent=0.2 + (index % 7) * 0.3 if running else 0.0,
                can_clean=True,
                match_reason=f"process agent-{index:03d}.exe",
            )
            for offset in range(process_count)
        ]
        total_memory = sum(item.memory_mb for item in processes)
        statuses.append(
            AgentStatus(
                rule_id=f"rule_agent_{index:03d}",
                name=f"Agent {index:03d}",
                vendor="PerfBench",
                color="#00E5CC" if index % 2 else "#8B5CF6",
                running=running,
                processes=processes if running else [],
                total_memory_mb=total_memory if running else 0.0,
                total_private_mb=sum(item.private_mb for item in processes) if running else 0.0,
                cpu_percent=sum(item.cpu_percent for item in processes) if running else 0.0,
                idle_sec=120.0 if running and index % 4 == 0 else 0.0,
                last_seen=time.time() if running else 0.0,
            )
        )
    return statuses


def _median_call_ms(fn, *, rounds: int = 3) -> float:
    fn()
    samples: List[float] = []
    for _ in range(max(1, rounds)):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return float(statistics.median(samples))


def _cleanup_window(window) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    window._quitting = True
    for name in ("_settle_watchdog",):
        timer = getattr(window, name, None)
        if timer is not None and hasattr(timer, "stop"):
            timer.stop()
    controller = getattr(window, "schedule_controller", None)
    if controller is not None:
        controller.stop()
    service = getattr(window, "scan_service", None)
    if service is not None:
        service.stop()
        service.shutdown()
    cleanup = getattr(window, "cleanup_service", None)
    if cleanup is not None:
        cleanup.shutdown()
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _measure_event_loop_max_lag_ms(app, duration_ms: int = 3200) -> float:
    """AP117：启动后一段时间内 16ms 心跳的最大间隔，反映单次启动任务卡顿。

    这里用真实 QEventLoop 驱动窗口的启动任务队列（策略检查、趋势刷新、本地模型
    探测、周期定时器），而不是手动 processEvents，避免测到脚本自身节拍。
    """
    from PySide6.QtCore import QEventLoop, Qt, QTimer

    gaps: list[float] = []
    last_tick = [time.perf_counter()]

    def on_tick() -> None:
        now = time.perf_counter()
        gaps.append((now - last_tick[0]) * 1000.0)
        last_tick[0] = now

    heartbeat = QTimer()
    heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
    heartbeat.setInterval(16)
    heartbeat.timeout.connect(on_tick)
    heartbeat.start()
    loop = QEventLoop()
    QTimer.singleShot(duration_ms, loop, loop.quit)
    loop.exec()
    heartbeat.stop()
    app.processEvents()
    return max(gaps) if gaps else 0.0


def collect_ui_metrics(*, rounds: int = 3) -> dict[str, float]:
    sandbox = Path(tempfile.mkdtemp(prefix="ramc_perf_ui_"))
    old_env = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA")}
    os.environ["APPDATA"] = str(sandbox / "roaming")
    os.environ["LOCALAPPDATA"] = str(sandbox / "local")
    (sandbox / "roaming").mkdir(parents=True, exist_ok=True)
    (sandbox / "local").mkdir(parents=True, exist_ok=True)
    try:
        from PySide6.QtWidgets import QApplication

        from app.core import i18n
        from app.core.config import Config
        from app.core.memory import MemorySnapshot
        from app.ui.main_window import MainWindow

        inst = QApplication.instance()
        app = inst if isinstance(inst, QApplication) else QApplication(sys.argv[:1])
        config = Config(str(sandbox / "config.json"))
        config.set("monitor.auto_scan", False)
        config.set("meta.welcome_notice_dismissed", True)

        started = time.perf_counter()
        window = MainWindow(config)
        app.processEvents()
        metrics: dict[str, float] = {
            "mainwindow_build_ms": (time.perf_counter() - started) * 1000.0,
        }

        statuses_300 = _synthetic_statuses(300)
        dashboard = window.dashboard
        dashboard.set_statuses(statuses_300)
        app.processEvents()
        for count in (50, 150, 300):
            subset = statuses_300[:count]
            metrics[f"dashboard_set_statuses_{count}_ms"] = _median_call_ms(
                lambda subset=subset: dashboard.set_statuses(subset),
                rounds=rounds,
            )

        # AP115：真实扫描里数值每轮都会小幅变化；单独测「显示值变化」路径，
        # 避免无变化签名跳过把旧指标压到接近 0 而掩盖更新成本。
        statuses_150 = statuses_300[:150]
        dashboard.set_statuses(statuses_150)
        app.processEvents()

        def dashboard_changed_150() -> None:
            for status in statuses_150:
                if status.running:
                    status.total_memory_mb += 1.0
                    status.cpu_percent = (status.cpu_percent + 0.1) % 100.0
                    if status.processes:
                        status.processes[0].memory_mb += 0.5
            dashboard.set_statuses(statuses_150)

        metrics["dashboard_set_statuses_150_changed_ms"] = _median_call_ms(
            dashboard_changed_150, rounds=rounds
        )

        def dashboard_filter_cycle() -> None:
            dashboard.search.setText("agent-00")
            dashboard.search.setText("")

        metrics["dashboard_filter_150_cycle_ms"] = _median_call_ms(
            dashboard_filter_cycle, rounds=rounds
        )

        snapshot = MemorySnapshot.capture()
        metrics["dashboard_update_memory_ms"] = _median_call_ms(
            lambda: dashboard.update_memory(snapshot), rounds=rounds
        )

        # AP117：先测启动后 3.2s 内错峰任务队列对事件循环的最大阻塞，再清空队列
        # 单独测页面打开，避免启动一次性任务与切页基准偶然叠加影响结果。
        window.show()
        app.processEvents()
        metrics["startup_event_loop_max_lag_ms"] = _measure_event_loop_max_lag_ms(app)
        window._startup_tasks.clear()
        app.processEvents()
        for index, name in PAGE_NAMES.items():
            page_started = time.perf_counter()
            window._switch_page(index)
            app.processEvents()
            metrics[f"page_first_frame_{name}_ms"] = (time.perf_counter() - page_started) * 1000.0
            deadline = time.perf_counter() + 5.0
            while not window._is_page_built(index) and time.perf_counter() < deadline:
                app.processEvents()
                time.sleep(0.001)
            app.processEvents()
            metrics[f"page_first_open_{name}_ms"] = (time.perf_counter() - page_started) * 1000.0

        def steady_cycle() -> None:
            for index in range(6):
                window._switch_page(index)
                app.processEvents()

        # 可见窗口下包含真实布局/绘制切换；随后隐藏窗口保留旧口径基线
        metrics["page_steady_switch_visible_cycle_ms"] = _median_call_ms(
            steady_cycle, rounds=rounds
        )
        window.hide()
        app.processEvents()
        metrics["page_steady_switch_cycle_ms"] = _median_call_ms(steady_cycle, rounds=rounds)

        def language_cycle() -> None:
            i18n.set_language("en")
            window._on_language_applied("en")
            app.processEvents()
            i18n.set_language("zh-CN")
            window._on_language_applied("zh-CN")
            app.processEvents()

        metrics["language_switch_cycle_ms"] = _median_call_ms(language_cycle, rounds=rounds)

        # AP114：主线程扫描回调（含 50 Agent 表格更新）在可见 / 隐藏两种状态下的耗时。
        subset_50 = statuses_300[:50]
        snapshot = MemorySnapshot.capture()
        from app.core.presence import Presence

        scan_context = {"memory": snapshot, "presence": Presence(), "on_battery": False}

        def scan_callback_visible() -> None:
            window._on_statuses(subset_50, 12.0, scan_context)

        def scan_callback_hidden() -> None:
            window._on_statuses(subset_50, 12.0, scan_context)

        window.show()
        app.processEvents()
        window._switch_page(0)
        app.processEvents()
        window.alerts.check = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
        metrics["scan_callback_visible_50_ms"] = _median_call_ms(
            scan_callback_visible, rounds=rounds
        )
        window.hide()
        app.processEvents()
        metrics["scan_callback_hidden_50_ms"] = _median_call_ms(scan_callback_hidden, rounds=rounds)

        _cleanup_window(window)
        app.processEvents()
        return metrics
    finally:
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(sandbox, ignore_errors=True)


def collect_metrics(*, rounds: int = 3) -> dict[str, float]:
    """微基准 + 界面基准统一收集，方便单文件归档对比。"""
    from tools.perf_regression import collect_metrics as collect_micro

    metrics = dict(collect_micro())
    metrics.update(collect_ui_metrics(rounds=rounds))
    return metrics


def main(argv: list[str] | None = None) -> int:
    from app.core.console import ensure_utf8_stdio

    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--max-ratio", type=float, default=DEFAULT_MAX_RATIO)
    parser.add_argument("--slack-ms", type=float, default=DEFAULT_SLACK_MS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    baseline_path = Path(args.baseline)
    current = collect_metrics(rounds=max(1, args.rounds))
    if args.update_baseline:
        save_baseline(baseline_path, current, version=BASELINE_VERSION)
        print(f"baseline updated: {baseline_path}")
        print(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    try:
        baseline = load_baseline(baseline_path)
    except (OSError, ValueError) as exc:
        print(f"无法读取性能基线 {baseline_path}: {exc}", file=sys.stderr)
        return 2
    verdict = compare_benchmarks(
        current,
        baseline,
        max_ratio=args.max_ratio,
        slack_ms=args.slack_ms,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": verdict.ok,
                    "baseline": str(baseline_path),
                    "version": BASELINE_VERSION,
                    "current_ms": current,
                    "report": verdict.report,
                    "missing": list(verdict.missing),
                    "regressions": [item.format() for item in verdict.regressions],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for name, row in sorted(verdict.report.items()):
            state = "OK" if row["current_ms"] <= row["limit_ms"] else "REGRESSION"
            print(
                f"{state:<10} {name:<36} 当前 {row['current_ms']:8.2f} ms "
                f"上限 {row['limit_ms']:8.2f} ms（基线 {row['baseline_ms']:7.2f} ms）"
            )
        for name in verdict.missing:
            print(f"MISSING    {name}")
        for regression in verdict.regressions:
            print(f"REGRESSION {regression.format()}")
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
