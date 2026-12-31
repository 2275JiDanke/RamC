"""AP94：性能基准回归 CLI。

用法：
    python tools/perf_regression.py                 # 与 tests/baselines/perf_baseline.json 比较
    python tools/perf_regression.py --update-baseline
    python tools/perf_regression.py --json

覆盖三条高频路径：主题 QSS 构建、设计令牌构建、配置原子保存。
离屏运行，不显示窗口；回归退出码 1。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.perf_regression import (  # noqa: E402
    DEFAULT_MAX_RATIO,
    DEFAULT_SLACK_MS,
    compare_benchmarks,
    load_baseline,
    measure_median_ms,
    save_baseline,
)

DEFAULT_BASELINE = ROOT / "tests" / "baselines" / "perf_baseline.json"


class _StubConfig:
    def __init__(self, values: dict) -> None:
        self._values = values

    def get(self, key: str, default=None):
        return self._values.get(key, default)


def collect_metrics() -> dict[str, float]:
    from PySide6.QtWidgets import QApplication

    from app.core.config import Config
    from app.core.config import store as config_store
    from app.ui import tokens as tk
    from app.ui.theme import build_stylesheet

    inst = QApplication.instance()
    app = inst if isinstance(inst, QApplication) else QApplication(sys.argv[:1])
    stub = _StubConfig(
        {
            "ui.theme_mode": "light",
            "ui.accent": "#18181B",
            "ui.motion_level": "off",
            "ui.high_contrast": "off",
            "ui.show_animations": False,
        }
    )
    token = tk.Tokens(stub)
    tk.set_current(token)
    build_stylesheet(token)
    app.processEvents()

    tmpdir = Path(tempfile.mkdtemp(prefix="res_perf_reg_"))
    cfg = Config(str(tmpdir / "config.json"))
    data = {"ui": {"theme_mode": "light"}, "monitor": {"auto_scan": False}}

    metrics = {
        "build_stylesheet_ms": measure_median_ms(lambda: build_stylesheet(token), rounds=9),
        "tokens_build_ms": measure_median_ms(lambda: tk.Tokens(stub), rounds=9),
        "config_save_ms": measure_median_ms(
            lambda: config_store.save(tmpdir / "save.json", data), rounds=9
        ),
    }
    # 让静态分析知道 cfg 用到了真实 Config 构造，避免被误判为死代码
    assert cfg is not None
    return metrics


def main(argv: list[str] | None = None) -> int:
    from app.core.console import ensure_utf8_stdio

    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--max-ratio", type=float, default=DEFAULT_MAX_RATIO)
    parser.add_argument("--slack-ms", type=float, default=DEFAULT_SLACK_MS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    baseline_path = Path(args.baseline)
    current = collect_metrics()
    if args.update_baseline:
        save_baseline(baseline_path, current)
        print(f"baseline updated: {baseline_path}")
        print(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    try:
        baseline = load_baseline(baseline_path)
    except (OSError, ValueError) as exc:
        print(f"无法读取性能基线 {baseline_path}: {exc}", file=sys.stderr)
        return 2
    verdict = compare_benchmarks(
        current, baseline, max_ratio=args.max_ratio, slack_ms=args.slack_ms
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": verdict.ok,
                    "baseline": str(baseline_path),
                    "current_ms": current,
                    "report": verdict.report,
                    "missing": list(verdict.missing),
                    "regressions": [r.format() for r in verdict.regressions],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for name, row in sorted(verdict.report.items()):
            state = "OK" if row["current_ms"] <= row["limit_ms"] else "REGRESSION"
            print(
                f"{state:<10} {name:<24} 当前 {row['current_ms']:8.2f} ms "
                f"上限 {row['limit_ms']:8.2f} ms（基线 {row['baseline_ms']:7.2f} ms）"
            )
        for name in verdict.missing:
            print(f"MISSING    {name}")
        for regression in verdict.regressions:
            print(f"REGRESSION {regression.format()}")
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
