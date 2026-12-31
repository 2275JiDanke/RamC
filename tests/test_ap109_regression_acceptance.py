"""AP109：回归门禁与真实环境等价验收。

覆盖：
  - 新增静态守卫规则（未校验环境变量根、吞掉 PermissionError 的路径存在性检查）；
  - AP102–AP108 每项独立回归测试文件存在且生产树静态守卫 0 issue；
  - 环境变量根经安全校验，UNC / 设备 / ADS 回退到可信本地路径；
  - 真实 Windows 目录联接（mklink /J）覆盖磁盘根、启动项、快照日志、趋势 SQLite 与策略目录。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple

import pytest

from app.core import datadir, disk_clean, policy, scene_snapshot, startup_items
from app.core.startup_items import (
    SOURCE_FOLDER_USER,
    StartupItem,
    StartupManager,
)
from app.core.static_guard import (
    scan_env_roots,
    scan_swallowed_permission,
    scan_tree,
)
from app.core.trend_store import TrendStore

ROOT = Path(__file__).resolve().parents[1]


# ----------------------------------------------------------------------
# 辅助
# ----------------------------------------------------------------------
def _junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        timeout=30,
    )
    if result.returncode != 0:
        pytest.skip(f"当前环境无法创建目录联接：{result.stderr!r}")


def _remove_junction(link: Path) -> None:
    if link.exists() or link.is_symlink():
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=30)


class _NoopRegistry:
    def enum_strings(self, *_args: Any) -> List[Tuple[str, str]]:
        return []

    def query_binary(self, *_args: Any) -> Optional[bytes]:
        return None

    def set_binary(self, *_args: Any) -> None:
        raise AssertionError("不应写注册表")

    def delete_value(self, *_args: Any) -> None:
        raise AssertionError("不应删注册表")


def _startup_manager(tmp_path: Path) -> StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    return StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=_NoopRegistry(),
        task_provider=lambda: ([], None),
    )


# ----------------------------------------------------------------------
# 1. 静态守卫：环境变量根与权限吞没
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "source",
    [
        "from pathlib import Path\nimport os\ndef f():\n    return Path(os.environ.get('LOCALAPPDATA')) / 'x'\n",
        "import os\ndef f():\n    root = os.environ['TEMP']\n    return os.path.join(root, 'a.tmp')\n",
        "from pathlib import Path\nimport os\ndef f():\n    base = os.getenv('PROGRAMDATA')\n    return Path(base) / 'RamC'\n",
        "import os\ndef f():\n    return os.path.exists(os.environ.get('APPDATA') or '')\n",
        "from pathlib import Path\nimport os\ndef f():\n    p = Path(os.environ.get('WINDIR'))\n    return p.is_dir()\n",
    ],
)
def test_static_guard_blocks_unvalidated_env_roots(source: str) -> None:
    assert any(issue.rule == "ENV_ROOT_UNVALIDATED" for issue in scan_env_roots(source))


@pytest.mark.parametrize(
    "source",
    [
        "from pathlib import Path\nimport os\nfrom app.core import safe_fs\ndef f():\n    return Path(safe_fs.absolute_local_path(os.environ.get('LOCALAPPDATA'))) / 'RamC'\n",
        "from pathlib import Path\nfrom app.core import datadir\ndef f():\n    return datadir._validated_env_root('PROGRAMDATA', r'C:\\ProgramData') / 'RamC'\n",
        "import os\ndef f():\n    return os.environ.get('TEMP')  # 仅读取字符串、不进入路径操作\n",
    ],
)
def test_static_guard_accepts_validated_env_roots(source: str) -> None:
    assert scan_env_roots(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from pathlib import Path\ndef f(p: Path):\n    try:\n        return p.exists()\n    except OSError:\n        pass\n",
        "from pathlib import Path\ndef path_exists(p: Path) -> bool:\n    try:\n        return p.is_file()\n    except PermissionError:\n        return False\n",
        "from pathlib import Path\ndef is_dir_here(p: Path):\n    try:\n        return p.is_dir()\n    except OSError:\n        return None\n",
        "import os\ndef f(p):\n    try:\n        return os.path.lexists(p)\n    except Exception:\n        return []\n",
    ],
)
def test_static_guard_blocks_swallowed_permission_errors(source: str) -> None:
    assert any(issue.rule == "PERMISSION_SWALLOWED" for issue in scan_swallowed_permission(source))


def test_static_guard_accepts_explicit_permission_handling() -> None:
    source = (
        "from pathlib import Path\n"
        "def is_plain_file(p: Path) -> bool:\n"
        "    try:\n"
        "        return p.is_file()\n"
        "    except FileNotFoundError:\n"
        "        return False\n"
        "    except PermissionError:\n"
        "        raise\n"
        "def report(p: Path) -> bool:\n"
        "    try:\n"
        "        return p.exists()\n"
        "    except OSError as exc:\n"
        "        access_denied = True\n"
        "        return False\n"
    )
    assert scan_swallowed_permission(source) == []


def test_regression_gate_files_and_production_tree_clean() -> None:
    expected = [
        "tests/test_ap102_policy_acl_access.py",
        "tests/test_ap103_update_elevated_trust.py",
        "tests/test_ap104_safe_fs_trusted_tools.py",
        "tests/test_ap105_disk_startup_hardening.py",
        "tests/test_ap106_snapshot_redaction_startup.py",
        "tests/test_ap107_hardening.py",
        "tests/test_ap108_hardening.py",
        "tests/test_ap109_regression_acceptance.py",
    ]
    for rel in expected:
        assert (ROOT / rel).is_file(), rel
    issues = scan_tree(ROOT)
    assert issues == [], "\n".join(issue.format() for issue in issues)


# ----------------------------------------------------------------------
# 2. 环境变量根校验（真实路径）
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        r"\\192.0.2.1\share\Local",
        r"\\?\C:\Users\Public",
        r"C:\Temp\data:stream",
        "relative\\path",
        "",
    ],
)
def test_validated_env_root_rejects_unsafe_and_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", raw)
    fallback = tmp_path / "safe_fallback"
    assert datadir._validated_env_root("LOCALAPPDATA", str(fallback)) == fallback


def test_validated_env_root_accepts_local_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "local_root"
    monkeypatch.setenv("LOCALAPPDATA", str(target))
    assert datadir._validated_env_root("LOCALAPPDATA", r"C:\Fallback") == target


def test_user_data_roots_ignore_hostile_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", r"\\192.0.2.1\share\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"\\192.0.2.1\share\Local")
    for root in (datadir.roaming_root(), datadir.local_root()):
        text = str(root)
        assert os.path.isabs(text)
        assert not text.startswith(("\\\\", "//", "\\\\?", "\\\\.\\"))
    assert datadir.is_portable() is False


# ----------------------------------------------------------------------
# 3. 真实目录联接等价验证
# ----------------------------------------------------------------------
def test_junction_disk_root_is_not_accepted(tmp_path: Path) -> None:
    real = tmp_path / "real_temp"
    real.mkdir()
    (real / "payload.tmp").write_bytes(b"payload")
    link = tmp_path / "linked_temp"
    _junction(link, real)
    try:
        assert disk_clean._first_existing([link]) == []
        roots = disk_clean.default_category_roots(
            env={
                "TEMP": str(link),
                "TMP": str(link),
                "LOCALAPPDATA": str(tmp_path / "Local"),
                "APPDATA": str(tmp_path / "Roaming"),
                "USERPROFILE": str(tmp_path / "User"),
                "SYSTEMROOT": r"C:\Windows",
            }
        )
        assert link not in roots["user_temp"]
    finally:
        _remove_junction(link)


def test_junction_startup_disabled_dir_rejected(tmp_path: Path) -> None:
    manager = _startup_manager(tmp_path)
    shortcut = manager.user_folder / "Link.lnk"
    shortcut.write_bytes(b"payload")
    outside = tmp_path / "outside"
    outside.mkdir()
    _junction(manager.disabled_dir, outside)
    try:
        item = StartupItem(
            id=f"{SOURCE_FOLDER_USER}:Link.lnk",
            source=SOURCE_FOLDER_USER,
            source_label=startup_items.SOURCE_LABELS[SOURCE_FOLDER_USER],
            name="Link.lnk",
            command="",
            location=str(manager.user_folder),
            enabled=True,
            can_toggle=True,
        )
        ok, message = manager.set_enabled(item, False)
        assert ok is False
        assert message
        assert not (outside / "Link.lnk").exists()
    finally:
        _remove_junction(manager.disabled_dir)


def test_junction_snapshot_log_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real_logs"
    real.mkdir()
    (real / "ramc.log").write_text("SECRET-LOG\n", encoding="utf-8")
    link = tmp_path / "linked_logs"
    _junction(link, real)
    try:
        monkeypatch.setattr(datadir, "log_dir", lambda: link)
        section = scene_snapshot._log_section(log_tail=5)
        assert section["available"] is False
        assert "SECRET-LOG" not in str(section)
    finally:
        _remove_junction(link)


def test_junction_trend_sqlite_is_unreadable(tmp_path: Path) -> None:
    real = tmp_path / "real_db"
    real.mkdir()
    (real / "trend.db").write_bytes(b"SQLite format 3\x00")
    link = tmp_path / "linked_db"
    _junction(link, real)
    store = TrendStore(str(link / "trend.db"), read_only=True)
    try:
        store.stats()
        assert store.read_error
        assert "不可读" in store.read_error
    finally:
        store.close()
        _remove_junction(link)


def test_junction_policy_directory_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ProgramData"
    root.mkdir()
    outside = tmp_path / "outside_policy"
    outside.mkdir()
    (outside / "policy.json").write_text(
        '{"schema":"ramc/policy","version":1,"settings":{"monitor.scan_interval_sec":5}}',
        encoding="utf-8",
    )
    app_dir = root / "RamC"
    _junction(app_dir, outside)
    try:
        monkeypatch.setattr(datadir, "machine_program_data_root", lambda: root)
        target = datadir.machine_policy_path()
        assert target.exists()
        snap = policy.load_policy(target, use_registry=False, trusted_keys=[])
        assert snap.ok is False
        detail = f"{snap.error} {snap.signature_detail}"
        assert "重解析" in detail or "符号链接" in detail
    finally:
        _remove_junction(app_dir)
