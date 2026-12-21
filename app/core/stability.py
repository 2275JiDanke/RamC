"""stability.py - 长时驻留稳定性：资源采样、启动耗时记录与压测判定。

AP93 把「跑久一点会不会崩 / 会不会涨」变成可复现的本地证据：

  - 采样：每秒/每轮读取本进程的工作集、私有提交、RSS、句柄数、线程数与
    CPU 占用（psutil，非 Windows 句柄 / 线程字段按不可用处理，不抛异常）；
  - 落盘：`stability_soak.jsonl` 追加写、有大小上限并按字节轮转，读取时
    按行有界解析，坏行跳过不阻断（不信任磁盘上的旧记录）；
  - 判定：按项目稳定性预算给出通过 / 失败项：
    空闲 CPU < 0.5%、托盘工作集 < 30 MB、首屏构造 < 1 s，24 小时驻留
    （压测工具默认 24h，短跑必须显式指定时长，不把短跑冒充 24h）；
    另检查预热后首尾中位数的句柄 / 工作集增长，避免长时缓慢泄漏；
  - 启动：`stability_startup.json` 只保留最近 20 次启动的构造耗时与总耗时，
    用于首屏预算核对（只写本地数据目录，不上传）。

纯 Python，不依赖 Qt；psutil 缺失时采样函数返回 None。
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import stat
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import datadir
from .safe_json import load_json_file

SOAK_FILE = "stability_soak.jsonl"
STARTUP_FILE = "stability_startup.json"
SOAK_SCHEMA = "ramc/stability-soak-sample"
SUMMARY_SCHEMA = "ramc/stability-soak-summary"
STARTUP_SCHEMA = "ramc/stability-startup"

# 与升级计划 9.2 的轻量预算一致；工作集按任务管理器可见的 working set 口径，
# 私有提交单独汇报（Python / Qt 对象仍驻留，不把修剪工作集说成释放提交）。
BUDGET_IDLE_CPU_PCT = 0.5
BUDGET_TRAY_WORKING_SET_MB = 30.0
BUDGET_FIRST_SCREEN_MS = 1000.0
BUDGET_WORKING_SET_GROWTH_MB = 10.0
BUDGET_HANDLE_GROWTH = 64
DEFAULT_EXPECTED_HOURS = 24.0

SOAK_MAX_BYTES = 8 * 1024 * 1024
SOAK_MAX_LINE_BYTES = 4096
STARTUP_HISTORY_LIMIT = 20
STARTUP_MAX_BYTES = 64 * 1024


@dataclass(frozen=True)
class StabilitySample:
    """一次进程资源采样（单位：MB / 百分比 / 计数）。"""

    ts: float
    elapsed_s: float
    working_set_mb: float
    private_mb: float
    rss_mb: float
    handles: Optional[int] = None
    threads: Optional[int] = None
    cpu_pct: Optional[float] = None
    visible: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["StabilitySample"]:
        if not isinstance(raw, dict):
            return None
        ts = _number(raw.get("ts"))
        elapsed = _number(raw.get("elapsed_s"))
        working = _number(raw.get("working_set_mb"))
        private = _number(raw.get("private_mb"))
        rss = _number(raw.get("rss_mb"))
        if ts is None or elapsed is None or working is None or private is None or rss is None:
            return None
        handles = _optional_int(raw.get("handles"))
        threads = _optional_int(raw.get("threads"))
        cpu = _number(raw.get("cpu_pct"))
        visible_raw = raw.get("visible")
        visible = visible_raw if isinstance(visible_raw, bool) else None
        return cls(
            ts=ts,
            elapsed_s=max(0.0, elapsed),
            working_set_mb=max(0.0, working),
            private_mb=max(0.0, private),
            rss_mb=max(0.0, rss),
            handles=handles,
            threads=threads,
            cpu_pct=max(0.0, cpu) if cpu is not None else None,
            visible=visible,
        )


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _optional_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return int(number)


def sample_process(
    proc: Any,
    *,
    elapsed_s: float = 0.0,
    cpu_pct: Optional[float] = None,
    visible: Optional[bool] = None,
) -> Optional[StabilitySample]:
    """采样一个 psutil.Process；失败返回 None，绝不抛出。"""
    try:
        info = proc.memory_info()
        rss_mb = max(0.0, float(getattr(info, "rss", 0)) / 2**20)
        private_mb = max(0.0, float(getattr(info, "private", 0)) / 2**20)
        handles: Optional[int] = None
        num_handles = getattr(proc, "num_handles", None)
        if callable(num_handles):
            try:
                handles = max(0, int(num_handles()))
            except Exception:  # noqa: BLE001 - 非 Windows / 权限不足按不可用
                handles = None
        threads: Optional[int] = None
        num_threads = getattr(proc, "num_threads", None)
        if callable(num_threads):
            try:
                threads = max(0, int(num_threads()))
            except Exception:  # noqa: BLE001
                threads = None
        return StabilitySample(
            ts=time.time(),
            elapsed_s=max(0.0, float(elapsed_s)),
            working_set_mb=rss_mb,
            private_mb=private_mb,
            rss_mb=rss_mb,
            handles=handles,
            threads=threads,
            cpu_pct=max(0.0, float(cpu_pct)) if cpu_pct is not None else None,
            visible=visible,
        )
    except Exception:  # noqa: BLE001 - 进程退出 / 读数失败按无样本
        return None


def _is_link_like(path: Path) -> bool:
    """符号链接或 Windows 重解析点都视为不可跟随的目标。"""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _open_no_follow_append(path: Path) -> int:
    """以不跟随链接的方式打开追加写句柄；链接 / 重解析点直接拒绝。"""
    if _is_link_like(path):
        raise OSError(f"拒绝写入链接或重解析点：{path}")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    return os.open(path, flags, 0o600)


def _truncate_no_follow(path: Path) -> None:
    """轮转失败时的截断兜底：同样不跟随链接 / 重解析点。"""
    if _is_link_like(path):
        return
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open(path, flags, 0o600)
    os.close(fd)


def _write_new_staging_no_follow(path: Path, text: str) -> None:
    """写全新临时文件再原子替换；O_EXCL 保证不会跟随预置链接。"""
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(text.encode("utf-8"))


class SoakRecorder:
    """有界追加写 `stability_soak.jsonl`；写失败只返回 False，不抛异常。"""

    def __init__(self, path: Optional[Path] = None, max_bytes: int = SOAK_MAX_BYTES) -> None:
        self.path = Path(path) if path is not None else datadir.local_root() / SOAK_FILE
        self.max_bytes = max(4096, int(max_bytes))

    def append(self, sample: StabilitySample) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"schema": SOAK_SCHEMA, **sample.to_dict()}
            line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
            encoded = line.encode("utf-8")
            self._rotate_if_needed(len(encoded))
            fd = _open_no_follow_append(self.path)
            with os.fdopen(fd, "ab") as stream:
                stream.write(encoded)
            return True
        except OSError:
            return False

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size + incoming <= self.max_bytes:
            return
        backup = self.path.with_suffix(self.path.suffix + ".1")
        try:
            if backup.exists():
                backup.unlink()
            os.replace(self.path, backup)
        except OSError:
            # 轮转失败时宁可截断当前文件，也不让日志无限增长
            with contextlib.suppress(OSError):
                _truncate_no_follow(self.path)


def load_soak_samples(
    path: Optional[Path] = None, *, max_bytes: int = SOAK_MAX_BYTES
) -> List[StabilitySample]:
    """按字节上限读取压测记录；坏行 / 截断行跳过，不抛异常。"""
    target = Path(path) if path is not None else datadir.local_root() / SOAK_FILE
    samples: List[StabilitySample] = []
    try:
        size = target.stat().st_size
        with open(target, "rb") as stream:
            start = max(0, size - max(1024, int(max_bytes)))
            stream.seek(start)
            raw = stream.read(max(1024, int(max_bytes)))
    except OSError:
        return samples
    for raw_line in raw.splitlines():
        if not raw_line or len(raw_line) > SOAK_MAX_LINE_BYTES:
            continue
        try:
            parsed = json.loads(raw_line.decode("utf-8", "ignore"))
        except (ValueError, UnicodeError):
            continue
        sample = StabilitySample.from_dict(parsed)
        if sample is not None:
            samples.append(sample)
    return samples


def _percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = min(1.0, max(0.0, q)) * (len(ordered) - 1)
    low = int(math.floor(pos))
    high = int(math.ceil(pos))
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def summarize_soak(
    samples: Sequence[StabilitySample],
    *,
    expected_hours: float = DEFAULT_EXPECTED_HOURS,
    idle_cpu_pct_max: float = BUDGET_IDLE_CPU_PCT,
    tray_working_set_mb_max: float = BUDGET_TRAY_WORKING_SET_MB,
    first_screen_ms: Optional[float] = None,
    handle_growth_max: int = BUDGET_HANDLE_GROWTH,
    working_set_growth_mb_max: float = BUDGET_WORKING_SET_GROWTH_MB,
    process_exit_ok: Optional[bool] = None,
) -> Dict[str, Any]:
    """汇总压测样本并逐项对照预算；任何未测项记为 None，不伪装通过。"""
    budgets = {
        "expected_hours": float(expected_hours),
        "idle_cpu_pct_max": float(idle_cpu_pct_max),
        "tray_working_set_mb_max": float(tray_working_set_mb_max),
        "first_screen_ms_max": float(BUDGET_FIRST_SCREEN_MS),
        "handle_growth_max": int(handle_growth_max),
        "working_set_growth_mb_max": float(working_set_growth_mb_max),
    }
    checks: Dict[str, Optional[bool]] = {
        "samples": bool(samples),
        "duration": None,
        "idle_cpu": None,
        "tray_memory": None,
        "first_screen": None,
        "handle_growth": None,
        "working_set_growth": None,
        "process_exit": None,
    }
    if not samples:
        checks["samples"] = False
        return {
            "schema": SUMMARY_SCHEMA,
            "passed": False,
            "checks": checks,
            "failed_checks": ["samples"],
            "budgets": budgets,
            "sample_count": 0,
            "reason": "no_samples",
        }

    ordered = sorted(samples, key=lambda item: (item.elapsed_s, item.ts))
    span_ts = max(0.0, ordered[-1].ts - ordered[0].ts)
    duration_s = ordered[-1].elapsed_s if ordered[-1].elapsed_s > 0 else span_ts
    duration_hours = duration_s / 3600.0
    if expected_hours > 0:
        checks["duration"] = duration_hours + 1e-9 >= expected_hours * 0.99

    cpu_values = [s.cpu_pct for s in ordered if s.cpu_pct is not None]
    ws_values = [s.working_set_mb for s in ordered]
    private_values = [s.private_mb for s in ordered]
    handle_values = [s.handles for s in ordered if s.handles is not None]

    if cpu_values:
        avg_cpu = statistics.fmean(cpu_values)
        p95_cpu = _percentile(cpu_values, 0.95)
        checks["idle_cpu"] = avg_cpu <= idle_cpu_pct_max
    else:
        avg_cpu = None
        p95_cpu = None

    ws_p95 = _percentile(ws_values, 0.95)
    ws_median = statistics.median(ws_values)
    checks["tray_memory"] = bool(ws_p95 is not None and ws_p95 <= tray_working_set_mb_max)

    if first_screen_ms is not None and math.isfinite(first_screen_ms) and first_screen_ms >= 0:
        checks["first_screen"] = first_screen_ms <= BUDGET_FIRST_SCREEN_MS

    # 预热后取前 10% / 后 10% 的中位数差值作为慢增长指标
    k = max(1, len(ordered) // 10)
    early = ordered[:k]
    tail = ordered[-k:]
    early_handles: Optional[float] = None
    tail_handles: Optional[float] = None
    handle_growth: Optional[float] = None
    if len(handle_values) >= max(2, k * 2):
        early_handle_values = [s.handles for s in early if s.handles is not None]
        tail_handle_values = [s.handles for s in tail if s.handles is not None]
        if early_handle_values and tail_handle_values:
            early_handles = statistics.median(early_handle_values)
            tail_handles = statistics.median(tail_handle_values)
            handle_growth = tail_handles - early_handles
            allowed = max(float(handle_growth_max), early_handles * 0.1)
            checks["handle_growth"] = handle_growth <= allowed

    early_ws = statistics.median([s.working_set_mb for s in early])
    tail_ws = statistics.median([s.working_set_mb for s in tail])
    ws_growth = tail_ws - early_ws
    checks["working_set_growth"] = ws_growth <= working_set_growth_mb_max

    if process_exit_ok is not None:
        checks["process_exit"] = bool(process_exit_ok)

    failed = [name for name, value in checks.items() if value is False]
    return {
        "schema": SUMMARY_SCHEMA,
        "passed": not failed,
        "checks": checks,
        "failed_checks": failed,
        "budgets": budgets,
        "sample_count": len(ordered),
        "duration_s": _round(duration_s, 1),
        "duration_hours": _round(duration_hours, 3),
        "cpu_samples": len(cpu_values),
        "idle_cpu_avg_pct": _round(avg_cpu),
        "idle_cpu_p95_pct": _round(p95_cpu),
        "working_set_median_mb": _round(ws_median, 2),
        "working_set_p95_mb": _round(ws_p95, 2),
        "working_set_max_mb": _round(max(ws_values), 2),
        "working_set_growth_mb": _round(ws_growth, 2),
        "private_median_mb": _round(statistics.median(private_values), 2),
        "private_max_mb": _round(max(private_values), 2),
        "handles_early_median": _round(early_handles, 1),
        "handles_tail_median": _round(tail_handles, 1),
        "handle_growth": _round(handle_growth, 1),
        "threads_max": max(
            (s.threads for s in ordered if s.threads is not None), default=None
        ),
        "first_screen_ms": _round(first_screen_ms, 1),
        "crashed": process_exit_ok is False,
    }


# ---------------------------------------------------------------------------
# 启动耗时记录（首屏预算）
# ---------------------------------------------------------------------------
def startup_path() -> Path:
    return datadir.local_root() / STARTUP_FILE


def load_startup_history(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """有界读取最近启动记录；损坏 / 越界返回空列表。"""
    target = Path(path) if path is not None else startup_path()
    parsed, error = load_json_file(
        target, max_bytes=STARTUP_MAX_BYTES, max_depth=4, prefix="启动耗时记录读取失败："
    )
    if error or not isinstance(parsed, dict):
        return []
    raw_samples = parsed.get("samples")
    if not isinstance(raw_samples, list):
        return []
    history: List[Dict[str, Any]] = []
    for raw in raw_samples[-STARTUP_HISTORY_LIMIT:]:
        if not isinstance(raw, dict):
            continue
        total = _number(raw.get("total_ms"))
        construct = _number(raw.get("construct_ms"))
        if total is None or construct is None:
            continue
        mode = raw.get("mode")
        version = raw.get("version")
        recorded_at = raw.get("recorded_at")
        history.append(
            {
                "recorded_at": recorded_at if isinstance(recorded_at, str) else "",
                "version": version if isinstance(version, str) else "",
                "mode": mode if isinstance(mode, str) else "unknown",
                "construct_ms": round(construct, 1),
                "total_ms": round(total, 1),
            }
        )
    return history


def record_startup(
    total_ms: float,
    construct_ms: float,
    *,
    mode: str = "visible",
    version: str = "",
    path: Optional[Path] = None,
) -> bool:
    """记录一次启动耗时；原子替换，失败只返回 False。"""
    total = _number(total_ms)
    construct = _number(construct_ms)
    if total is None or construct is None:
        return False
    target = Path(path) if path is not None else startup_path()
    history = load_startup_history(target)
    history.append(
        {
            "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "version": str(version or "")[:40],
            "mode": str(mode or "visible")[:20],
            "construct_ms": round(construct, 1),
            "total_ms": round(total, 1),
        }
    )
    payload = {"schema": STARTUP_SCHEMA, "samples": history[-STARTUP_HISTORY_LIMIT:]}
    staging = target.with_suffix(target.suffix + ".new")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_new_staging_no_follow(
            staging, json.dumps(payload, ensure_ascii=False, indent=2)
        )
        os.replace(staging, target)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            staging.unlink(missing_ok=True)
        return False


def latest_startup(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    history = load_startup_history(path)
    return history[-1] if history else None