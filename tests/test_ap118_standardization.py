"""AP118：发布清洁检查、统一预检与环境等价回归。"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

from tools import check_release_clean, make_release, preflight

ROOT = Path(__file__).resolve().parents[1]


def _minimal_project(root: Path) -> None:
    (root / "app" / "core").mkdir(parents=True)
    (root / "app" / "core" / "constants.py").write_text(
        'APP_NAME = "RamC"\nAPP_VERSION = "beta0.0.1"\n', encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "ramc"\nversion = "0.0.1"\n', encoding="utf-8"
    )
    (root / "installer").mkdir()
    (root / "installer" / "_build_version.py").write_text(
        'VERSION = "beta0.0.1"\n', encoding="utf-8"
    )
    (root / "CHANGELOG.md").write_text("## [beta0.0.1] - 2026-12-21\n", encoding="utf-8")


def test_release_clean_check_passes_on_source_tree():
    file_count, issues = check_release_clean.check_source_files(ROOT)
    assert file_count > 300
    assert issues == []


def test_source_collection_excludes_dev_artifacts():
    files = make_release.collect_source_files(ROOT)
    rels = {path.relative_to(ROOT).as_posix() for path in files}
    assert not any(rel.startswith("scratch/") for rel in rels)
    assert "docs/ap80_baseline_eval.json" not in rels
    assert "tools/benchmark_ap80_baseline.py" not in rels
    assert "version_info.txt" not in rels


def test_clean_checker_detects_paths_secrets_and_ignores_scratch(tmp_path):
    _minimal_project(tmp_path)
    user = "jdk" + "_luo"
    token = "ghp" + "_" + "A" * 36
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "leak.md").write_text(
        "本机目录 C:\\Users\\" + user + "\\project\n令牌 " + token + "\n",
        encoding="utf-8",
    )
    (tmp_path / "scratch").mkdir()
    dev_path = "F:\\" + "临时文件" + "\\\\RES" + "_cleaner\\scratch"
    (tmp_path / "scratch" / "plan.md").write_text(f"开发记录 {dev_path}\n", encoding="utf-8")
    file_count, issues = check_release_clean.check_source_files(tmp_path)
    joined = "\n".join(issues)
    assert "本机用户目录" in joined
    assert "GitHub Token" in joined
    assert "scratch" not in joined
    # 最小项目 + docs/leak.md；scratch 不进入源码清单
    assert file_count == 5


def test_clean_checker_flags_version_mismatch(tmp_path):
    _minimal_project(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "ramc"\nversion = "0.0.2"\n', encoding="utf-8"
    )
    (tmp_path / "CHANGELOG.md").write_text("## [beta0.0.0]\n", encoding="utf-8")
    issues = check_release_clean.check_versions(tmp_path)
    joined = "\n".join(issues)
    assert "pyproject.toml=0.0.2" in joined
    assert "CHANGELOG.md 未找到 beta0.0.1" in joined


def test_source_zip_check_detects_forbidden_entries(tmp_path):
    zip_path = tmp_path / "RamC-beta0.0.1-source.zip"
    user = "jdk" + "_luo"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("RamC-beta0.0.1/README.md", "正常内容\n")
        archive.writestr("RamC-beta0.0.1/scratch/plan.md", "开发记录\n")
        archive.writestr(
            "RamC-beta0.0.1/docs/leak.md",
            "C:\\Users\\" + user + "\\secret\n",
        )
    _, issues = check_release_clean.check_source_zip(zip_path)
    joined = "\n".join(issues)
    assert "禁止进入发布包的目录：scratch/" in joined
    assert "本机用户目录" in joined


def test_ensure_utf8_stdio_reconfigures_pipe_and_tty(monkeypatch):
    from app.core import console

    class FakeStream:
        def __init__(self, is_tty: bool) -> None:
            self.is_tty = is_tty
            self.calls: list[dict[str, str]] = []

        def isatty(self) -> bool:
            return self.is_tty

        def reconfigure(self, **kwargs: str) -> None:
            self.calls.append(kwargs)

    pipe_out = FakeStream(False)
    pipe_err = FakeStream(False)
    monkeypatch.setattr(console, "sys", SimpleNamespace(stdout=pipe_out, stderr=pipe_err))
    console.ensure_utf8_stdio()
    assert pipe_out.calls == [{"encoding": "utf-8", "errors": "replace"}]
    assert pipe_err.calls == [{"encoding": "utf-8", "errors": "replace"}]

    tty_out = FakeStream(True)
    tty_err = FakeStream(True)
    monkeypatch.setattr(console, "sys", SimpleNamespace(stdout=tty_out, stderr=tty_err))
    console.ensure_utf8_stdio()
    assert tty_out.calls == [{"errors": "replace"}]
    assert tty_err.calls == [{"errors": "replace"}]


def test_preflight_plan_modes_include_expected_steps():
    fast = preflight.build_plan(mode="fast", root=ROOT, python=sys.executable)
    fast_names = [name for name, _ in fast.steps]
    assert "Ruff lint" in fast_names
    assert "Ruff format check" in fast_names
    assert "Mypy app/tools" in fast_names
    assert "i18n audit" in fast_names
    assert "pytest" not in fast_names

    full = preflight.build_plan(mode="full", root=ROOT, python=sys.executable)
    full_names = [name for name, _ in full.steps]
    assert "pytest" in full_names
    assert "perf regression" in full_names
    assert "perf ui benchmark" in full_names

    release = preflight.build_plan(
        mode="release",
        root=ROOT,
        python=sys.executable,
        release_dir=str(ROOT / "release" / "vbeta0.0.1"),
    )
    release_names = [name for name, _ in release.steps]
    assert "release clean check" in release_names
    assert "SBOM clean snapshot check" in release_names


def test_ap113_perf_baseline_and_synthetic_statuses():
    import json

    from tools import perf_ui

    baseline = json.loads(
        (ROOT / "tests" / "baselines" / "perf_baseline_v0_0_2.json").read_text(encoding="utf-8")
    )
    assert baseline["schema"] == "ramc/perf-baseline"
    assert baseline["version"] == perf_ui.BASELINE_VERSION
    metrics = baseline["metrics_ms"]
    for key in (
        "mainwindow_build_ms",
        "startup_event_loop_max_lag_ms",
        "dashboard_set_statuses_50_ms",
        "dashboard_set_statuses_150_ms",
        "dashboard_set_statuses_150_changed_ms",
        "dashboard_set_statuses_300_ms",
        "dashboard_filter_150_cycle_ms",
        "page_first_frame_history_ms",
        "page_first_frame_settings_ms",
        "page_first_frame_help_ms",
        "page_first_frame_startup_ms",
        "page_first_frame_disk_ms",
        "page_first_open_history_ms",
        "page_first_open_settings_ms",
        "page_first_open_help_ms",
        "page_first_open_startup_ms",
        "page_first_open_disk_ms",
        "page_steady_switch_cycle_ms",
        "page_steady_switch_visible_cycle_ms",
        "language_switch_cycle_ms",
    ):
        assert key in metrics and metrics[key] >= 0, key

    statuses = perf_ui._synthetic_statuses(12)
    assert len(statuses) == 12
    assert statuses[0].rule_id == "rule_agent_000"
    assert statuses[1].running and statuses[1].processes
    assert statuses[0].total_memory_mb == 0.0
