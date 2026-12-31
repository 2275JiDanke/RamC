"""RamC 一键预检（AP118）。

把分散在 CI、release_all.ps1 与 tools/*.py 中的门禁收敛到同一条命令：

    python tools/preflight.py --fast      # 静态检查、类型、i18n、安全变体、无障碍
    python tools/preflight.py --full      # fast + 全量 pytest + 性能回归
    python tools/preflight.py --release   # full + 发布清洁检查 + 干净快照 SBOM 校验

可选：
    python tools/preflight.py --release --release-dir release/vbeta0.0.3

输出保持 UTF-8，失败时打印对应步骤的末尾日志并返回非 0 退出码。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

StepFn = Callable[[], "StepResult"]


@dataclass
class StepResult:
    name: str
    ok: bool
    elapsed_s: float
    returncode: int = 0
    output: str = ""
    error: str = ""


@dataclass
class PreflightPlan:
    steps: List[tuple[str, StepFn]] = field(default_factory=list)


def _base_env(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _run_command(
    name: str,
    argv: list[str],
    *,
    root: Path,
    env: dict[str, str],
    capture: bool = True,
) -> StepResult:
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(root),
            env=env,
            capture_output=capture,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        return StepResult(
            name=name,
            ok=False,
            elapsed_s=time.perf_counter() - started,
            returncode=127,
            error=str(exc),
        )
    output = (proc.stdout or "") + (proc.stderr or "")
    return StepResult(
        name=name,
        ok=proc.returncode == 0,
        elapsed_s=time.perf_counter() - started,
        returncode=proc.returncode,
        output=output.strip(),
    )


def _command_step(
    name: str,
    argv: List[str],
    *,
    root: Path,
    env: dict[str, str],
) -> StepFn:
    def run() -> StepResult:
        return _run_command(name, argv, root=root, env=env)

    return run


def _sbom_clean_snapshot_step(root: Path, python: str, env: dict[str, str]) -> StepFn:
    """在只包含源码包内容的临时快照上校验 SBOM，避免本地 dist/ 干扰。"""

    def run() -> StepResult:
        from tools import make_release

        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="ramc_sbom_clean_") as tmp:
            snapshot = Path(tmp)
            for path in make_release.collect_source_files(root):
                rel = path.relative_to(root)
                target = snapshot / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
            result = _run_command(
                "SBOM clean snapshot check",
                [python, str(snapshot / "tools" / "release_sbom.py"), "--check"],
                root=snapshot,
                env=env,
            )
            result.elapsed_s += time.perf_counter() - started - result.elapsed_s
            return result

    return run


def build_plan(
    *,
    mode: str,
    root: Path = ROOT,
    python: str | None = None,
    release_dir: str = "",
) -> PreflightPlan:
    python = python or sys.executable
    env = _base_env(root)
    mypy_cache = str(Path(tempfile.gettempdir()) / "ramc_mypy_cache")
    plan = PreflightPlan()

    plan.steps.append(
        (
            "Ruff lint",
            _command_step(
                "Ruff lint",
                [python, "-m", "ruff", "check", "--no-cache", "."],
                root=root,
                env=env,
            ),
        )
    )
    plan.steps.append(
        (
            "Ruff format check",
            _command_step(
                "Ruff format check",
                [python, "-m", "ruff", "format", "--check", "--no-cache", "."],
                root=root,
                env=env,
            ),
        )
    )
    plan.steps.append(
        (
            "Mypy app/tools",
            _command_step(
                "Mypy app/tools",
                [
                    python,
                    "-m",
                    "mypy",
                    "--cache-dir",
                    mypy_cache,
                    "app",
                    "main.py",
                    "tools",
                ],
                root=root,
                env=env,
            ),
        )
    )
    plan.steps.append(
        (
            "Mypy installer",
            _command_step(
                "Mypy installer",
                [
                    python,
                    "-m",
                    "mypy",
                    "--cache-dir",
                    mypy_cache,
                    "installer/setup_app.py",
                ],
                root=root,
                env=env,
            ),
        )
    )
    plan.steps.append(
        (
            "i18n audit",
            _command_step("i18n audit", [python, "tools/i18n_audit.py"], root=root, env=env),
        )
    )
    plan.steps.append(
        (
            "static guard",
            _command_step("static guard", [python, "tools/static_guard.py"], root=root, env=env),
        )
    )
    plan.steps.append(
        (
            "a11y audit",
            _command_step("a11y audit", [python, "tools/a11y_audit.py"], root=root, env=env),
        )
    )

    if mode in ("full", "release"):
        plan.steps.append(
            (
                "pytest",
                _command_step(
                    "pytest",
                    [python, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                    root=root,
                    env=env,
                ),
            )
        )
        plan.steps.append(
            (
                "perf regression",
                _command_step(
                    "perf regression",
                    [python, "tools/perf_regression.py"],
                    root=root,
                    env=env,
                ),
            )
        )
        plan.steps.append(
            (
                "perf ui benchmark",
                _command_step(
                    "perf ui benchmark",
                    [python, "tools/perf_ui.py"],
                    root=root,
                    env=env,
                ),
            )
        )

    if mode == "release":
        clean_argv = [python, "tools/check_release_clean.py"]
        if release_dir:
            clean_argv.extend(["--release-dir", release_dir])
        plan.steps.append(
            (
                "release clean check",
                _command_step(
                    "release clean check",
                    clean_argv,
                    root=root,
                    env=env,
                ),
            )
        )
        plan.steps.append(
            (
                "SBOM clean snapshot check",
                _sbom_clean_snapshot_step(root, python, env),
            )
        )
    return plan


def run_plan(
    plan: PreflightPlan,
    *,
    json_output: bool = False,
    verbose: bool = False,
    tail_lines: int = 40,
) -> int:
    results: list[StepResult] = []
    for name, step in plan.steps:
        result = step()
        results.append(result)
        if not json_output:
            state = "PASS" if result.ok else "FAIL"
            print(f"[{state}] {name} ({result.elapsed_s:.2f}s)", flush=True)
            if not result.ok:
                if result.error:
                    print(f"  {result.error}", flush=True)
                lines = result.output.splitlines()
                for line in lines[-tail_lines:]:
                    print(f"  {line}", flush=True)
            elif verbose and result.output:
                for line in result.output.splitlines()[-5:]:
                    print(f"  {line}", flush=True)
        if not result.ok:
            # 后续步骤仍执行并汇总，便于一次看清所有问题
            continue
    failed = [item for item in results if not item.ok]
    summary: dict[str, Any] = {
        "ok": not failed,
        "mode_steps": len(results),
        "failed": [item.name for item in failed],
        "elapsed_s": round(sum(item.elapsed_s for item in results), 3),
        "steps": [
            {
                "name": item.name,
                "ok": item.ok,
                "returncode": item.returncode,
                "elapsed_s": round(item.elapsed_s, 3),
                "output": item.output if not item.ok else "",
                "error": item.error,
            }
            for item in results
        ],
    }
    if json_output:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        verdict = "ALL PASS" if summary["ok"] else f"FAILED: {', '.join(summary['failed'])}"
        print(
            f"preflight: {verdict}（{len(results)} 步，{summary['elapsed_s']:.2f}s）",
            flush=True,
        )
    return 0 if summary["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--fast", action="store_true", help="静态检查、类型、i18n、安全与无障碍"
    )
    mode_group.add_argument("--full", action="store_true", help="fast + 全量 pytest + 性能回归")
    mode_group.add_argument(
        "--release",
        action="store_true",
        help="full + 发布清洁检查 + 干净快照 SBOM 校验",
    )
    parser.add_argument("--release-dir", default="", help="--release 时额外校验归档目录")
    parser.add_argument("--root", default=str(ROOT), help="项目根目录")
    parser.add_argument("--python", default="", help="指定解释器（默认当前解释器）")
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    mode = "release" if args.release else "full" if args.full else "fast"
    root = Path(args.root).expanduser().resolve()
    plan = build_plan(
        mode=mode, root=root, python=args.python or None, release_dir=args.release_dir
    )
    return run_plan(plan, json_output=args.json_output, verbose=args.verbose)


if __name__ == "__main__":
    raise SystemExit(main())
