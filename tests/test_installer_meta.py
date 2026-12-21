"""安装器版本判断：升级 / 同版 / 降级必须分得清。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_setup_app():
    spec = importlib.util.spec_from_file_location("setup_app", ROOT / "installer" / "setup_app.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_app = _load_setup_app()


def test_compare_versions_upgrade() -> None:
    assert setup_app.compare_versions("0.8.1", "0.9.0") == "upgrade"
    assert setup_app.compare_versions("0.8.1", "0.8.2") == "upgrade"
    assert setup_app.compare_versions("0.9", "0.10.0") == "upgrade"


def test_compare_versions_same_and_downgrade() -> None:
    assert setup_app.compare_versions("0.8.1", "0.8.1") == "same"
    assert setup_app.compare_versions("0.9.0", "0.8.1") == "downgrade"
    assert setup_app.compare_versions("1.0", "0.99.9") == "downgrade"


def test_compare_versions_unknown_for_empty_or_junk() -> None:
    assert setup_app.compare_versions("", "0.8.1") == "unknown"
    assert setup_app.compare_versions("abc", "0.8.1") == "unknown"


def test_replace_retries_transient_permission_error(tmp_path, monkeypatch) -> None:
    staging = tmp_path / "RamC.exe.new"
    target = tmp_path / "RamC.exe"
    staging.write_text("new payload", encoding="utf-8")
    target.write_text("old payload", encoding="utf-8")
    real_replace = setup_app.os.replace
    attempts = {"count": 0}

    def flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("locked by scanner")
        real_replace(src, dst)

    monkeypatch.setattr(setup_app.os, "replace", flaky_replace)
    monkeypatch.setattr(setup_app.time, "sleep", lambda _seconds: None)

    setup_app._replace_with_retry(staging, target)

    assert attempts["count"] == 3
    assert not staging.exists()
    assert target.read_text(encoding="utf-8") == "new payload"


def test_replace_reports_running_after_exhausting_retries(tmp_path, monkeypatch) -> None:
    staging = tmp_path / "RamC.exe.new"
    target = tmp_path / "RamC.exe"
    staging.write_text("new payload", encoding="utf-8")

    def always_locked(_src, _dst):
        raise PermissionError("locked")

    monkeypatch.setattr(setup_app.os, "replace", always_locked)
    monkeypatch.setattr(setup_app.time, "sleep", lambda _seconds: None)

    with pytest.raises(RuntimeError, match="正在运行"):
        setup_app._replace_with_retry(staging, target)

    assert not staging.exists()
