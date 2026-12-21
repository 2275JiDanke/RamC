"""AP93 稳定性压测工具：真实进程长时驻留采样 + 预算判定。

用法示例：
  - 24 小时托盘驻留（默认）：
      python tools\\soak_stability.py
  - 短跑冒烟（明确写秒数，不冒充 24h）：
      python tools\\soak_stability.py --seconds 120
  - 只汇总已有 jsonl：
      python tools\\soak_stability.py --report path\\stability_soak.jsonl

默认用独立临时 `--data-dir` 启动源码版 `main.py --recover`（隐藏到托盘），
先做一次可见启动首屏探针，再开始驻留采样；每 `--exercise-interval` 秒通过
认证后的单实例管道发送一次 `resume`，覆盖「托盘重挂 + 补扫 + 隐藏时自修剪」
的唤醒自愈路径。采样写 `stability_soak.jsonl`，最终输出 JSON 汇总，预算未达标
时退出码 1。全程只读监测，不修改系统设置。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

from app.core import datadir, single_instance, stability  # noqa: E402


def _log(message: str) -> None:
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


def _build_command(
    data_dir: Path, *, exe: Optional[str], hidden: bool
) -> List[str]:
    if exe:
        command = [str(Path(exe)), "--data-dir", str(data_dir)]
    else:
        command = [sys.executable, str(ROOT / "main.py"), "--data-dir", str(data_dir)]
    if hidden:
        command.append("--recover")
    return command


def _spawn(command: Sequence[str], log_path: Path) -> subprocess.Popen[bytes]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(log_path, "ab") as stream:
        return subprocess.Popen(
            list(command),
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=stream,
            creationflags=flags,
        )


def _stop_process(proc: subprocess.Popen[bytes], timeout: float = 6.0) -> None:
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:  # noqa: BLE001 - 超时 / 已退出都兜底强杀
            try:
                proc.kill()
                proc.wait(timeout=timeout)
            except Exception:  # noqa: BLE001
                pass


def _file_stamp(path: Path) -> Optional[int]:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def probe_first_screen(
    data_dir: Path, *, exe: Optional[str], timeout: float = 20.0
) -> Optional[Dict[str, Any]]:
    """启动真实可见主窗口，等它写入本题的启动耗时记录后退出。"""
    startup_file = data_dir / stability.STARTUP_FILE
    before = _file_stamp(startup_file)
    proc = _spawn(_build_command(data_dir, exe=exe, hidden=False), data_dir / "first_screen.log")
    deadline = time.monotonic() + max(3.0, timeout)
    record: Optional[Dict[str, Any]] = None
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            stamp = _file_stamp(startup_file)
            if stamp is not None and stamp != before:
                latest = stability.latest_startup(startup_file)
                if latest is not None:
                    record = latest
                    break
            time.sleep(0.1)
    finally:
        _stop_process(proc)
    return record


def _send_resume(data_dir: Path) -> bool:
    """用与生产相同的认证单实例管道发送 resume（仅本机临时数据目录）。"""
    try:
        datadir.set_override(data_dir)
        name = single_instance.server_name()
        return single_instance.send_to_primary(name, b"resume", timeout_ms=500)
    except Exception:  # noqa: BLE001 - 单次唤醒失败不影响采样
        return False


def run_soak(
    *,
    data_dir: Path,
    exe: Optional[str],
    duration_s: float,
    interval_s: float,
    warmup_s: float,
    hidden: bool,
    exercise_interval_s: float,
    first_screen_ms: Optional[float] = None,
) -> Dict[str, Any]:
    """启动真实程序并采样；返回带元数据的汇总 JSON。"""
    duration_s = max(1.0, float(duration_s))
    interval_s = max(0.2, float(interval_s))
    warmup_s = max(0.0, float(warmup_s))
    log_path = data_dir / "soak_child.log"
    command = _build_command(data_dir, exe=exe, hidden=hidden)
    data_dir.mkdir(parents=True, exist_ok=True)
    proc = _spawn(command, log_path)
    recorder = stability.SoakRecorder(data_dir / stability.SOAK_FILE)
    started_wall = time.time()
    elapsed = 0.0
    next_exercise = max(1.0, float(exercise_interval_s)) if exercise_interval_s > 0 else 0.0
    unexpected_exit_code: Optional[int] = None
    try:
        try:
            psproc = psutil.Process(proc.pid)
        except psutil.Error:
            psproc = None
        warmup_end = time.monotonic() + warmup_s
        while time.monotonic() < warmup_end:
            if proc.poll() is not None:
                unexpected_exit_code = int(proc.returncode or 0)
                break
            time.sleep(min(0.5, max(0.05, warmup_end - time.monotonic())))
        if psproc is not None and proc.poll() is None:
            try:
                psproc.cpu_percent(interval=None)  # 预热 CPU 计数器
            except psutil.Error:
                psproc = None
        start = time.monotonic()
        while proc.poll() is None:
            now = time.monotonic()
            elapsed = now - start
            if elapsed >= duration_s:
                break
            step = min(interval_s, duration_s - elapsed)
            time.sleep(max(0.05, step))
            now = time.monotonic()
            elapsed = now - start
            if proc.poll() is not None:
                break
            cpu_pct: Optional[float] = None
            if psproc is not None:
                try:
                    cpu_pct = float(psproc.cpu_percent(interval=None))
                except psutil.Error:
                    psproc = None
            sample = (
                stability.sample_process(
                    psproc,
                    elapsed_s=elapsed,
                    cpu_pct=cpu_pct,
                    visible=not hidden,
                )
                if psproc is not None
                else None
            )
            if sample is not None and not recorder.append(sample):
                _log("警告：压测采样写盘失败（继续运行）")
            if next_exercise > 0 and elapsed >= next_exercise:
                ok = _send_resume(data_dir)
                _log(
                    f"[{elapsed:.0f}s] 唤醒自愈脉冲 resume：{'成功' if ok else '未送达'}"
                )
                next_exercise += max(1.0, float(exercise_interval_s))
        if proc.poll() is not None and unexpected_exit_code is None:
            unexpected_exit_code = int(proc.returncode or 0)
    finally:
        intentional_stop = proc.poll() is None
        _stop_process(proc)
    samples = stability.load_soak_samples(data_dir / stability.SOAK_FILE)
    summary = stability.summarize_soak(
        samples,
        expected_hours=duration_s / 3600.0,
        process_exit_ok=unexpected_exit_code is None,
        first_screen_ms=first_screen_ms,
    )
    summary.update(
        {
            "mode": "tray" if hidden else "visible",
            "requested_duration_s": round(duration_s, 1),
            "interval_s": round(interval_s, 2),
            "warmup_s": round(warmup_s, 2),
            "exercise_interval_s": round(float(exercise_interval_s), 1),
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started_wall)),
            "ended_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "intentional_stop": intentional_stop,
            "exit_code": unexpected_exit_code,
            "data_dir": str(data_dir),
            "log": str(log_path),
            "source": "exe" if exe else "python-main",
        }
    )
    return summary


def summarize_report(
    path: Path,
    *,
    expected_hours: float,
    first_screen_ms: Optional[float],
    process_exit_ok: Optional[bool] = None,
) -> Dict[str, Any]:
    samples = stability.load_soak_samples(path)
    summary = stability.summarize_soak(
        samples,
        expected_hours=expected_hours,
        first_screen_ms=first_screen_ms,
        process_exit_ok=process_exit_ok,
    )
    summary.update({"report_path": str(path)})
    return summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="RamC AP93 稳定性压测：真实进程采样 + 预算判定"
    )
    parser.add_argument("--hours", type=float, default=stability.DEFAULT_EXPECTED_HOURS)
    parser.add_argument("--seconds", type=float, default=None, help="显式短跑秒数，覆盖 --hours")
    parser.add_argument("--interval", type=float, default=15.0, help="采样间隔秒")
    parser.add_argument("--warmup", type=float, default=5.0, help="开始采样前预热秒")
    parser.add_argument("--exercise-interval", type=float, default=60.0, help="唤醒脉冲间隔秒，0 关闭")
    parser.add_argument("--data-dir", default="", help="指定数据目录；默认创建独立临时目录")
    parser.add_argument("--exe", default="", help="测试打包版 exe；默认用当前 Python 启动 main.py")
    parser.add_argument("--visible", action="store_true", help="驻留时保持主窗口可见（默认隐藏到托盘）")
    parser.add_argument("--no-first-screen", action="store_true", help="跳过可见启动首屏探针")
    parser.add_argument("--first-screen-ms", type=float, default=None, help="报告模式附带的实测首屏 ms")
    parser.add_argument("--report", default="", help="只汇总已有 stability_soak.jsonl，不启动程序")
    parser.add_argument("--expected-hours", type=float, default=stability.DEFAULT_EXPECTED_HOURS, help="报告模式期望时长")
    parser.add_argument("--out", default="", help="把汇总 JSON 另存到文件")
    parser.add_argument("--keep-data", action="store_true", help="保留自动创建的临时数据目录")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.report:
        summary = summarize_report(
            Path(args.report),
            expected_hours=float(args.expected_hours),
            first_screen_ms=args.first_screen_ms,
        )
    else:
        duration_s = (
            float(args.seconds) if args.seconds is not None else float(args.hours) * 3600.0
        )
        created_temp = not bool(args.data_dir)
        data_dir = (
            Path(tempfile.mkdtemp(prefix="res_soak_"))
            if created_temp
            else Path(args.data_dir)
        )
        data_dir.mkdir(parents=True, exist_ok=True)
        first: Optional[Dict[str, Any]] = None
        if not args.no_first_screen and not args.visible:
            _log("首屏探针：启动可见主窗口并等待耗时记录…")
            first = probe_first_screen(data_dir / "first_screen_probe", exe=args.exe or None)
            if first:
                _log(
                    f"首屏探针：构造 {first.get('construct_ms')} ms，总耗时 {first.get('total_ms')} ms"
                )
            else:
                _log("首屏探针：未取得启动耗时记录（可能首屏超时或启动失败）")
        _log(f"开始驻留采样：{duration_s:.0f}s，间隔 {args.interval}s，模式 {'托盘隐藏' if not args.visible else '可见'}")
        first_ms: Optional[float] = None
        if first and isinstance(first.get("construct_ms"), (int, float)):
            # 计划 9.2 的「首屏构造」预算按主窗口构造耗时判定；冷启动总耗时
            # （含 Python/PySide 导入）单列为 startup_total_ms，不混用口径。
            first_ms = float(first["construct_ms"])
        summary = run_soak(
            data_dir=data_dir,
            exe=args.exe or None,
            duration_s=duration_s,
            interval_s=float(args.interval),
            warmup_s=float(args.warmup),
            hidden=not bool(args.visible),
            exercise_interval_s=float(args.exercise_interval),
            first_screen_ms=first_ms,
        )
        if first:
            summary["startup_total_ms"] = first.get("total_ms")
            summary["first_screen_mode"] = first.get("mode")
        if created_temp and not args.keep_data:
            shutil.rmtree(data_dir, ignore_errors=True)
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if summary.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())