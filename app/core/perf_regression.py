"""AP94：性能基准回归判定核心（纯 Python，无 Qt 依赖）。

基准以毫秒中位数为单位保存；当前值超过 ``baseline * max_ratio + slack_ms``
即判定为回归。比值与绝对松弛同时使用，避免极小耗时（<1 ms）抖动误报，
也避免慢机器上完全忽略真实退化。
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Tuple

BASELINE_SCHEMA = "ramc/perf-baseline"
DEFAULT_MAX_RATIO = 2.5
DEFAULT_SLACK_MS = 40.0


@dataclass(frozen=True)
class Regression:
    name: str
    baseline_ms: float
    current_ms: float
    limit_ms: float
    ratio: float

    def format(self) -> str:
        return (
            f"{self.name}: 当前 {self.current_ms:.2f} ms > 上限 {self.limit_ms:.2f} ms"
            f"（基线 {self.baseline_ms:.2f} ms，放宽 {self.ratio:.1f}x）"
        )


@dataclass(frozen=True)
class Verdict:
    ok: bool
    regressions: Tuple[Regression, ...] = ()
    missing: Tuple[str, ...] = ()
    report: Dict[str, Dict[str, float]] = field(default_factory=dict)


def measure_median_ms(fn: Callable[[], object], *, rounds: int = 7) -> float:
    """预热 1 次后测多轮，返回中位数毫秒。"""
    fn()
    samples: List[float] = []
    for _ in range(max(1, int(rounds))):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return float(statistics.median(samples))


def compare_benchmarks(
    current: Mapping[str, float],
    baseline: Mapping[str, float],
    *,
    max_ratio: float = DEFAULT_MAX_RATIO,
    slack_ms: float = DEFAULT_SLACK_MS,
) -> Verdict:
    """逐项比较；基线缺失项单列（不算回归，但不算通过）。"""
    regressions: List[Regression] = []
    missing: List[str] = []
    report: Dict[str, Dict[str, float]] = {}
    for name in sorted(set(current) | set(baseline)):
        if name not in baseline:
            missing.append(name)
            continue
        base = max(0.0, float(baseline[name]))
        if name not in current:
            missing.append(name)
            continue
        cur = max(0.0, float(current[name]))
        limit = base * float(max_ratio) + float(slack_ms)
        ratio = cur / base if base > 0 else (1.0 if cur <= slack_ms else float("inf"))
        report[name] = {
            "baseline_ms": round(base, 4),
            "current_ms": round(cur, 4),
            "limit_ms": round(limit, 4),
            "ratio": round(ratio, 4),
        }
        if cur > limit:
            regressions.append(
                Regression(
                    name=name,
                    baseline_ms=base,
                    current_ms=cur,
                    limit_ms=limit,
                    ratio=ratio,
                )
            )
    return Verdict(
        ok=not regressions and not missing,
        regressions=tuple(regressions),
        missing=tuple(missing),
        report=report,
    )


def load_baseline(path: Path) -> Dict[str, float]:
    from .safe_json import load_json_file

    raw, error = load_json_file(
        Path(path), max_bytes=1024 * 1024, max_depth=8, prefix="读取性能基线失败："
    )
    if error:
        raise ValueError(error)
    if not isinstance(raw, dict) or raw.get("schema") != BASELINE_SCHEMA:
        raise ValueError("性能基线文件格式不正确")
    metrics = raw.get("metrics_ms")
    if not isinstance(metrics, dict):
        raise ValueError("性能基线缺少 metrics_ms")
    out: Dict[str, float] = {}
    for key, value in metrics.items():
        if isinstance(key, str) and isinstance(value, (int, float)) and value >= 0:
            out[key] = float(value)
    if not out:
        raise ValueError("性能基线为空")
    return out


def save_baseline(path: Path, metrics: Mapping[str, float], *, version: str = "v0.68.0-dev") -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": BASELINE_SCHEMA,
        "version": version,
        "metrics_ms": {k: round(float(v), 4) for k, v in sorted(metrics.items())},
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )