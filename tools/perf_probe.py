"""RamC 性能探针（Phase P / beta0.0.18）。

在隔离的临时配置目录与离屏 Qt 中测量关键界面/文件路径耗时，输出可对比的 JSON：

- 主窗口构建、首帧与设置页首次打开（首个可见帧 / 延迟分片完成）
- 设置页分区切换、运行子页签切换、滚动帧耗时
- 主题应用、规则表重建、诊断包导出
- 合成的 800 文件磁盘扫描、MCP 只读状态调用

用法：
    python tools/perf_probe.py --output scratch/perf_baseline.json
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
from typing import Any, Callable, Dict, List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("RAMC_A11Y_REDUCE_MOTION", "0")
os.environ.setdefault("RAMC_A11Y_HIGH_CONTRAST", "0")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _median_call_ms(fn: Callable[[], None], *, rounds: int = 3, warmup: bool = True) -> float:
    if warmup:
        fn()
    samples: List[float] = []
    for _ in range(max(1, rounds)):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return float(statistics.median(samples))


def _cleanup_window(window: Any) -> None:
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


def collect_probe(*, rounds: int = 3) -> Dict[str, float]:
    sandbox = Path(tempfile.mkdtemp(prefix="ramc_perf_probe_"))
    old_env = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA")}
    os.environ["APPDATA"] = str(sandbox / "roaming")
    os.environ["LOCALAPPDATA"] = str(sandbox / "local")
    (sandbox / "roaming").mkdir(parents=True, exist_ok=True)
    (sandbox / "local").mkdir(parents=True, exist_ok=True)
    try:
        from PySide6.QtWidgets import QApplication

        from app.core import diagnostic, disk_clean
        from app.core.config import Config
        from app.core.mcp_service import get_status
        from app.mcp_server import McpServer
        from app.ui.main_window import MainWindow

        inst = QApplication.instance()
        app = inst if isinstance(inst, QApplication) else QApplication(sys.argv[:1])
        config = Config(str(sandbox / "config.json"))
        config.set("monitor.auto_scan", False)
        config.set("meta.welcome_notice_dismissed", True)
        config.set("integrations.mcp_enabled", True)

        started = time.perf_counter()
        window = MainWindow(config)
        app.processEvents()
        metrics: Dict[str, float] = {
            "mainwindow_build_ms": (time.perf_counter() - started) * 1000.0,
        }
        window.show()
        app.processEvents()
        metrics["window_show_first_frame_ms"] = (time.perf_counter() - started) * 1000.0
        # 与 perf_ui 同口径：先清空启动错峰任务，避免本地模型探测等后台任务
        # 在同一事件循环里与设置页构建/主题落地叠加，污染对比数据。
        window._startup_tasks.clear()
        app.processEvents()

        # 设置页首次打开：首个占位帧 vs 分片完整安装；同时记录事件循环最大卡顿
        from PySide6.QtCore import Qt, QTimer

        lag_samples: List[float] = []
        last_tick = [time.perf_counter()]

        def _on_tick() -> None:
            now = time.perf_counter()
            lag_samples.append((now - last_tick[0]) * 1000.0)
            last_tick[0] = now

        heartbeat = QTimer()
        heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
        heartbeat.setInterval(16)
        heartbeat.timeout.connect(_on_tick)
        heartbeat.start()
        first_frame = time.perf_counter()
        window._switch_page(2)
        app.processEvents()
        metrics["settings_first_frame_ms"] = (time.perf_counter() - first_frame) * 1000.0
        deadline = time.perf_counter() + 15.0
        while time.perf_counter() < deadline:
            app.processEvents()
            pending = getattr(window, "_pending_settings_page", None)
            page = getattr(window, "_settings_page", None)
            if (
                page is not None
                and not pending
                and not getattr(page, "_deferred_sections_pending", False)
            ):
                break
            time.sleep(0.001)
        app.processEvents()
        heartbeat.stop()
        metrics["settings_open_max_lag_ms"] = max(lag_samples) if lag_samples else 0.0
        metrics["settings_first_complete_ms"] = (time.perf_counter() - first_frame) * 1000.0
        page = window.ensure_page_ready(2)
        assert page is not None
        page_obj: Any = page
        app.processEvents()

        def section_cycle() -> None:
            for index in (0, 1, 2, 0):
                page_obj._switch_section(index)
                app.processEvents()

        metrics["settings_section_switch_cycle_ms"] = _median_call_ms(section_cycle, rounds=rounds)

        def runtime_tab_cycle() -> None:
            page_obj._switch_section(1)
            app.processEvents()
            for index in (0, 1, 2, 3, 0):
                page_obj._switch_runtime_tab(index)
                app.processEvents()

        metrics["settings_runtime_tab_cycle_ms"] = _median_call_ms(runtime_tab_cycle, rounds=rounds)

        page_obj._switch_section(0)
        app.processEvents()
        scroll = page_obj.pages.widget(0)
        assert scroll is not None
        bar = scroll.verticalScrollBar()
        bar.setValue(0)
        app.processEvents()

        def scroll_cycle() -> None:
            bar.setValue(0)
            app.processEvents()
            span = max(1, bar.maximum())
            for step in range(1, 25):
                bar.setValue(int(span * step / 24))
                app.processEvents()
            bar.setValue(0)
            app.processEvents()

        metrics["settings_scroll_cycle_ms"] = _median_call_ms(scroll_cycle, rounds=rounds)

        samples: List[float] = []
        for _ in range(rounds):
            bar.setValue(0)
            app.processEvents()
            span = max(1, bar.maximum())
            for step in range(1, 25):
                t0 = time.perf_counter()
                bar.setValue(int(span * step / 24))
                app.processEvents()
                samples.append((time.perf_counter() - t0) * 1000.0)
            bar.setValue(0)
            app.processEvents()
        metrics["settings_scroll_max_ms"] = float(max(samples)) if samples else 0.0

        def rules_load() -> None:
            page_obj._load_rules()
            app.processEvents()

        metrics["rules_load_ms"] = _median_call_ms(rules_load, rounds=rounds)

        # 主题应用：改主色后触发一次完整落地，再恢复
        original_accent = str(config.get("ui.accent"))
        theme_accents = ["#F97316", "#22D3EE", "#F97316", "#22D3EE"]
        theme_samples: List[float] = []
        for accent in theme_accents:
            config.set("ui.accent", accent)
            t0 = time.perf_counter()
            window._apply_theme()
            app.processEvents()
            theme_samples.append((time.perf_counter() - t0) * 1000.0)
        config.set("ui.accent", original_accent)
        window._apply_theme()
        app.processEvents()
        metrics["theme_apply_ms"] = float(statistics.median(theme_samples))

        # 诊断包导出（不含实时扫描）
        diag_dir = sandbox / "diag"
        diag_dir.mkdir(exist_ok=True)
        diag_samples: List[float] = []
        for index in range(2):
            t0 = time.perf_counter()
            diagnostic.build_pack(config, diag_dir / f"diag_{index}.zip", scan=False)
            diag_samples.append((time.perf_counter() - t0) * 1000.0)
        metrics["diagnostic_export_ms"] = float(statistics.median(diag_samples))

        # 合成 800 文件目录扫描
        junk = sandbox / "junk"
        junk.mkdir()
        for index in range(800):
            sub = junk / f"d{index // 50:02d}"
            sub.mkdir(exist_ok=True)
            (sub / f"item_{index:04d}.tmp").write_bytes(b"x" * 128)
        scanner = disk_clean.DiskCleanScanner(
            root_overrides={"user_temp": [junk]}, home=sandbox / "home"
        )
        now = time.time() + 30.0
        t0 = time.perf_counter()
        scan = scanner.scan(categories=["user_temp"], max_items=1200, max_visited=60000, now=now)
        metrics["disk_scan_800_files_ms"] = (time.perf_counter() - t0) * 1000.0
        metrics["disk_scan_800_items"] = float(scan.total_count)

        # MCP 只读状态调用
        server = McpServer(config)
        import json as _json

        line = _json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "ramc_get_status", "arguments": {}},
            }
        )
        t0 = time.perf_counter()
        response = server.handle_line(line)
        metrics["mcp_get_status_ms"] = (time.perf_counter() - t0) * 1000.0
        metrics["mcp_ok"] = 1.0 if response and '"ok":true' in response else 0.0
        t0 = time.perf_counter()
        get_status(config)
        metrics["mcp_get_status_direct_ms"] = (time.perf_counter() - t0) * 1000.0

        from PySide6.QtWidgets import QWidget

        metrics["widget_count"] = float(len(window.findChildren(QWidget)))
        metrics["qss_chars"] = float(len(app.styleSheet()))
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


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args(argv)
    metrics = collect_probe(rounds=max(1, args.rounds))
    text = json.dumps(metrics, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
