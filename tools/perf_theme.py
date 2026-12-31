"""主题重建成本探针。

用途：改外观相关代码前后各跑一次，确认没有把 600ms 级的重建引入到高频路径。

    python tools/perf_theme.py

结果写到 build_check/perf_report.txt（不进版本库）。
"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.config import Config  # noqa: E402

BUILD = ROOT / "build_check"
BUILD.mkdir(exist_ok=True)
out = BUILD / "perf_report.txt"
lines: list[str] = []


def log(text: str = "") -> None:
    lines.append(text)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


tmpdir = Path(tempfile.mkdtemp(prefix="res_perf_"))
cfg = Config(str(tmpdir / "config.json"))
cfg.set("monitor.auto_scan", False)
cfg.set("general.minimize_to_tray_on_close", False)

app = QApplication(sys.argv[:1])
from app.ui import main_window as mw_mod  # noqa: E402
from app.ui import tokens as tk  # noqa: E402
from app.ui.theme import build_stylesheet  # noqa: E402

window = mw_mod.MainWindow(cfg)
window.resize(1500, 1150)
window.show()


def pump(ms: int) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


pump(800)


def bench(name: str, fn, rounds: int = 3) -> None:
    samples = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        app.processEvents()
        samples.append((time.perf_counter() - t0) * 1000)
    log(f"{name:<40} 中位 {statistics.median(samples):7.1f} ms  {[f'{s:.0f}' for s in samples]}")


from PySide6.QtWidgets import QWidget  # noqa: E402

log(f"控件数 {len(window.findChildren(QWidget))}，QSS {len(app.styleSheet())} 字符")
log("")

bench("build_stylesheet()（纯字符串）", lambda: build_stylesheet(tk.current()))
bench("_apply_theme()（QSS 未变，应跳过重设）", window._apply_theme, rounds=3)


def accent_roundtrip() -> None:
    window.settings_page._apply_accent("#F97316")
    window._flush_theme()
    window.settings_page._apply_accent("#22D3EE")
    window._flush_theme()


def theme_roundtrip() -> None:
    window._toggle_theme_mode()
    window._toggle_theme_mode()


bench("主色改动 + 落地重建（往返）", accent_roundtrip, rounds=2)
bench("明暗切换（往返，各一次整表重建）", theme_roundtrip, rounds=2)


def slider_drag() -> None:
    """模拟用户把字号从 100 拖到 130：只该落地一次。"""
    before = window._theme_applied
    page = window.settings_page
    for value in range(101, 131, 2):
        page.sld_scale.setValue(value)
    page._commit_scale()
    pump(120)
    applied = window._theme_applied - before
    log(f"拖动 15 档字号 → 实际重建 {applied} 次（期望 1）")
    page.sld_scale.setValue(100)
    page._commit_scale()
    pump(120)


slider_drag()
pump(150)
window._quitting = True
window.close()
pump(200)
log("done")
print(out.read_text(encoding="utf-8"))
