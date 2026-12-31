"""AP94：测试工程（安全变体静态检查 / 性能基准回归 / UI 截图回归）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.static_guard import (
    scan_autotext,
    scan_following_writes,
    scan_path_tools,
    scan_tree,
    scan_unbounded_json,
)

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 静态守卫：安全变体合成用例
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "source",
    [
        "import subprocess\nsubprocess.run(['powershell', '-Command', 'x'])\n",
        "import subprocess\nsubprocess.Popen(['nvidia-smi.exe'])\n",
        "import subprocess\nexe = 'cmd'\nsubprocess.run([exe, '/c', 'dir'])\n",
        "import subprocess\nexe = 'cmd.exe'\ncmd = [exe, '/c', 'whoami']\nsubprocess.check_output(cmd)\n",
        "import subprocess\nsubprocess.run('powershell -NoProfile', shell=True)\n",
        "import subprocess\nsubprocess.Popen(f'cmd /c {1}')\n",
        "import os\nos.system('cmd /c ver')\n",
        "import shutil\nshutil.which('powershell')\n",
    ],
)
def test_path_variants_are_blocked(source: str) -> None:
    assert scan_path_tools(source), source


def test_path_safe_absolute_list_passes() -> None:
    source = (
        "import subprocess\n"
        "exe = r'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'\n"
        "subprocess.run([exe, '-NoProfile', '-Command', 'x'])\n"
    )
    assert scan_path_tools(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from PySide6.QtWidgets import QLabel\n"
        "def f(name):\n    label = QLabel(name)\n    return label\n",
        "from PySide6.QtWidgets import QLabel\n"
        "class W:\n    def f(self, name):\n        self.title = QLabel()\n        self.title.setText(name)\n",
        "from PySide6.QtWidgets import QLabel\n"
        "def f(text):\n    label = QLabel()\n    label.setTextFormat(Qt.AutoText)\n    label.setText(text)\n",
    ],
)
def test_autotext_variants_are_blocked(source: str) -> None:
    assert scan_autotext(source), source


def test_autotext_plain_and_explicit_rich_pass() -> None:
    plain = (
        "from PySide6.QtWidgets import QLabel\n"
        "def f(text):\n    label = QLabel()\n"
        "    label.setTextFormat(Qt.PlainText)\n    label.setText(text)\n"
    )
    rich = (
        "import html\nfrom PySide6.QtWidgets import QLabel\n"
        "def f(text):\n    label = QLabel()\n"
        "    label.setTextFormat(Qt.RichText)\n"
        "    label.setText(f'<b>{html.escape(text)}</b>')\n"
    )
    rich_unsafe = (
        "from PySide6.QtWidgets import QLabel\n"
        "def f(text):\n    label = QLabel()\n"
        "    label.setTextFormat(Qt.RichText)\n    label.setText(f'<b>{text}</b>')\n"
    )
    static = "from PySide6.QtWidgets import QLabel\ndef f():\n    label = QLabel('静态')\n"
    assert scan_autotext(plain) == []
    assert scan_autotext(rich) == []
    assert scan_autotext(static) == []
    rules = {issue.rule for issue in scan_autotext(rich_unsafe)}
    assert "AUTOTEXT_DYNAMIC_RICHTEXT" in rules


@pytest.mark.parametrize(
    "source",
    [
        "import json\njson.load(open('a.json'))\n",
        "import json\nfrom pathlib import Path\ntext = Path('a.json').read_text()\njson.loads(text)\n",
        "import json\nfrom pathlib import Path\njson.loads(Path('a.json').read_bytes().decode())\n",
        "import json\nfrom pathlib import Path\ndef f(p):\n    raw = p.read_text()\n    alias = raw.strip()\n    return json.loads(alias)\n",
    ],
)
def test_json_file_read_variants_are_blocked(source: str) -> None:
    assert scan_unbounded_json(source), source


def test_json_memory_parse_passes() -> None:
    source = "import json\ndef f(text):\n    return json.loads(text)\n"
    assert scan_unbounded_json(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from pathlib import Path\nPath('a').write_text('x')\n",
        "from pathlib import Path\nPath('a').write_bytes(b'x')\n",
        "import shutil\nshutil.copy2('a', 'b')\n",
        "import shutil\nshutil.move('a', 'b')\n",
        "def f(path):\n    with open(path, 'w') as stream:\n        stream.write('x')\n",
        "from pathlib import Path\ndef f(path):\n    with path.open('wb') as stream:\n        stream.write(b'x')\n",
        "import os\ndef f(path):\n    os.open(path, os.O_WRONLY | os.O_CREAT)\n",
    ],
)
def test_following_write_variants_are_blocked(source: str) -> None:
    assert scan_following_writes(source), source


def test_link_safe_write_helpers_pass() -> None:
    source = (
        "import os, tempfile\n"
        "def f(path, text):\n"
        "    fd, tmp = tempfile.mkstemp(dir=str(path.parent))\n"
        "    with os.fdopen(fd, 'w', encoding='utf-8') as stream:\n"
        "        stream.write(text)\n"
        "    os.replace(tmp, path)\n"
        "def g(path):\n"
        "    flags = os.O_WRONLY | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)\n"
        "    return os.open(path, flags, 0o600)\n"
    )
    assert scan_following_writes(source) == []


def test_production_tree_has_zero_guard_issues() -> None:
    issues = scan_tree(ROOT)
    assert issues == [], "\n".join(item.format() for item in issues)


def test_static_guard_cli_passes() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "static_guard.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 issue(s)" in result.stdout


# ---------------------------------------------------------------------------
# AP94 守卫发现并修复的真实问题回归
# ---------------------------------------------------------------------------
def test_backup_rejects_oversized_and_deep_config(tmp_path) -> None:
    from app.core import backup

    rules = tmp_path / "rules.json"
    rules.write_text('{"rules": []}', encoding="utf-8")
    huge = tmp_path / "huge.json"
    huge.write_bytes(b" " * (backup.MAX_UNCOMPRESSED + 1))
    with pytest.raises(backup.BackupError, match="过大"):
        backup.create_backup(huge, rules, tmp_path / "out.zip", "0.68.0", 11)

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 40 + "]" * 40, encoding="utf-8")
    with pytest.raises(backup.BackupError, match="嵌套"):
        backup.create_backup(deep, rules, tmp_path / "out.zip", "0.68.0", 11)


def test_stability_append_refuses_link_like_target(tmp_path, monkeypatch) -> None:
    from app.core import stability

    recorder = stability.SoakRecorder(tmp_path / "soak.jsonl")
    sample = stability.StabilitySample(
        ts=1.0,
        elapsed_s=1.0,
        cpu_pct=0.1,
        working_set_mb=10.0,
        private_mb=8.0,
        rss_mb=9.0,
        handles=10,
        threads=2,
    )
    assert recorder.append(sample) is True
    monkeypatch.setattr(stability, "_is_link_like", lambda _path: True)
    assert recorder.append(sample) is False


def test_elevate_relaunch_argv_uses_absolute_executable() -> None:
    from app.core import elevate

    argv = elevate._relaunch_argv()
    assert argv and os.path.isabs(argv[0])
    exe, params = elevate.current_target()
    assert exe == argv[0]
    assert isinstance(params, str)


# ---------------------------------------------------------------------------
# 性能基准回归
# ---------------------------------------------------------------------------
def test_perf_compare_passes_and_detects_regression() -> None:
    from app.core.perf_regression import compare_benchmarks

    baseline = {"a": 10.0, "b": 0.2}
    current = {"a": 15.0, "b": 0.3}
    verdict = compare_benchmarks(current, baseline, max_ratio=2.5, slack_ms=40.0)
    assert verdict.ok and not verdict.regressions and not verdict.missing

    slow = compare_benchmarks({"a": 300.0, "b": 0.3}, baseline, max_ratio=2.5, slack_ms=40.0)
    assert not slow.ok and slow.regressions[0].name == "a"

    missing = compare_benchmarks({"a": 10.0}, baseline)
    assert not missing.ok and missing.missing == ("b",)


def test_perf_baseline_file_and_cli_are_healthy() -> None:
    from app.core.perf_regression import load_baseline

    path = ROOT / "tests" / "baselines" / "perf_baseline.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema"] == "ramc/perf-baseline"
    metrics = load_baseline(path)
    assert {"build_stylesheet_ms", "tokens_build_ms", "config_save_ms"} <= set(metrics)
    assert all(value >= 0 for value in metrics.values())

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "perf_regression.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "REGRESSION" not in result.stdout


# ---------------------------------------------------------------------------
# UI 截图回归
# ---------------------------------------------------------------------------
def test_screenshot_compare_accepts_same_and_rejects_blank_or_wrong_size() -> None:
    from PySide6.QtGui import QColor, QImage, QPainter

    from app.core.screenshot_regression import compare_images

    def make_pattern() -> QImage:
        image = QImage(320, 200, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        painter.fillRect(0, 0, 320, 200, QColor("#18181B"))
        painter.fillRect(24, 24, 160, 60, QColor("#FFFFFF"))
        painter.fillRect(40, 110, 240, 12, QColor("#22D3EE"))
        painter.end()
        return image

    baseline = make_pattern()
    same = make_pattern()
    assert compare_images(baseline, same).ok

    blank = QImage(320, 200, QImage.Format.Format_RGB32)
    blank.fill(0xFFFFFFFF)
    verdict = compare_images(baseline, blank)
    assert not verdict.ok and verdict.reasons

    wrong_size = QImage(300, 200, QImage.Format.Format_RGB32)
    wrong_size.fill(0xFF000000)
    assert not compare_images(baseline, wrong_size).ok


def test_ui_snapshot_baseline_and_cli_are_healthy() -> None:
    baseline_dir = ROOT / "tests" / "baselines" / "ui_snapshots"
    expected = {"card_light.png", "card_dark.png", "card_high_contrast.png"}
    assert {p.name for p in baseline_dir.glob("*.png")} == expected

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ui_snapshot.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("OK      ") == 3
