"""AP55：审计报告 P0 第 4–6 项回归测试。

- F-cb6c2efd9a：doctor.collect() 不再对 dict 规则访问 .id；
- F-8eae0542a3：clean_system_file_cache 的恢复进入 finally，并保护临界区不被强杀；
- F-0ea27281d5 / F-3b75d8cf6c：畸形 GPO 整数字符串容错，移除环境变量策略旁路。
"""

from __future__ import annotations

import contextlib
import os
import types

import pytest

from app.core import diagnostic, doctor, memory, policy
from app.core.config import Config
from app.services import cleanup_service as cs


def _snapshot():
    return types.SimpleNamespace(
        percent=40.0, total_mb=16000.0, available_mb=9000.0, cached_mb=1000.0
    )


# ---------------------------------------------------------------------------
# 1. doctor.collect() 与 dict 规则（F-cb6c2efd9a）
# ---------------------------------------------------------------------------
def test_doctor_collect_handles_dict_rules_and_counts_valid_skips(config):
    config.data.setdefault("agents", {})["rules"] = [
        {"id": "doubao", "name": "Doubao", "enabled": True},
        {"id": "cursor", "name": "Cursor", "enabled": True},
    ]
    config.set("cleanup.skip_rule_ids", ["doubao", "ghost"], autosave=False)

    checks = doctor.collect(config, [], memory=_snapshot())
    by_key = {check.key: check for check in checks}

    # 修复前这里会因 r.id（dict 没有 .id）抛 AttributeError。
    assert by_key["rules"].level == doctor.LEVEL_WARN
    assert "1 个 Agent" in by_key["rules"].title


def test_diagnostic_build_pack_does_not_crash_with_dict_rules(tmp_path):
    config = Config(str(tmp_path / "config.json"))
    config.data.setdefault("agents", {})["rules"] = [
        {"id": "doubao", "name": "Doubao", "enabled": True},
    ]
    saved = diagnostic.build_pack(config, tmp_path / "diag.zip", scan=False)
    assert saved.is_file()


# ---------------------------------------------------------------------------
# 2. clean_system_file_cache 恢复与临界区保护（F-8eae0542a3）
# ---------------------------------------------------------------------------
class _FakeKernel32:
    def __init__(self, get_values: tuple[int, int, int] = (1, 111, 444), set_results=None):
        self.get_values = get_values
        self.set_results = list(set_results or [1, 1])
        self.get_calls = 0
        self.set_calls: list[tuple[int, int, int]] = []

    def GetSystemFileCacheSize(self, min_ptr, max_ptr, flags_ptr):  # noqa: N802
        self.get_calls += 1
        ok, min_value, max_value = self.get_values
        if ok:
            min_ptr._obj.value = min_value
            max_ptr._obj.value = max_value
            flags_ptr._obj.value = 0
        return ok

    def SetSystemFileCacheSize(self, min_size, max_size, flags):  # noqa: N802
        self.set_calls.append((int(min_size), int(max_size), int(flags)))
        return self.set_results.pop(0) if self.set_results else 1


def test_file_cache_cleanup_restores_original_limits(monkeypatch):
    fake = _FakeKernel32()
    monkeypatch.setattr(memory, "IS_WINDOWS", True)
    monkeypatch.setattr(memory, "kernel32", fake)
    monkeypatch.setattr(memory.time, "sleep", lambda _s: None)

    ok, msg = memory.clean_system_file_cache()
    assert ok is True and msg == "OK"
    assert fake.get_calls == 1
    assert [call[:2] for call in fake.set_calls] == [(0, 0), (111, 444)]
    # 临界区锁已释放
    assert memory.acquire_file_cache_critical_guard(0.0) is True
    memory.release_file_cache_critical_guard()


@pytest.mark.parametrize("sleep_exc", [RuntimeError("interrupted")])
def test_file_cache_cleanup_restores_even_if_wait_raises(monkeypatch, sleep_exc):
    fake = _FakeKernel32()
    monkeypatch.setattr(memory, "IS_WINDOWS", True)
    monkeypatch.setattr(memory, "kernel32", fake)
    monkeypatch.setattr(memory.time, "sleep", lambda _s: (_ for _ in ()).throw(sleep_exc))

    ok, msg = memory.clean_system_file_cache()
    assert ok is False
    assert "interrupted" in msg
    assert [call[:2] for call in fake.set_calls] == [(0, 0), (111, 444)]


def test_file_cache_cleanup_reports_restore_failure(monkeypatch):
    fake = _FakeKernel32(set_results=[1, 0])
    monkeypatch.setattr(memory, "IS_WINDOWS", True)
    monkeypatch.setattr(memory, "kernel32", fake)
    monkeypatch.setattr(memory.time, "sleep", lambda _s: None)

    ok, msg = memory.clean_system_file_cache()
    assert ok is False
    assert "恢复原设置失败" in msg
    assert len(fake.set_calls) == 2


def test_file_cache_cleanup_restores_even_if_initial_set_fails(monkeypatch):
    fake = _FakeKernel32(set_results=[0, 1])
    monkeypatch.setattr(memory, "IS_WINDOWS", True)
    monkeypatch.setattr(memory, "kernel32", fake)
    monkeypatch.setattr(memory.time, "sleep", lambda _s: None)

    ok, msg = memory.clean_system_file_cache()
    assert ok is False
    assert "SetSystemFileCacheSize 失败" in msg
    assert [call[:2] for call in fake.set_calls] == [(0, 0), (111, 444)]


def test_force_terminate_refuses_when_file_cache_guard_unavailable(monkeypatch):
    class _FakeWorker:
        def __init__(self) -> None:
            self.running = True
            self.terminated = False

        def isRunning(self) -> bool:  # noqa: N802
            return self.running

        def terminate(self) -> None:
            self.terminated = True
            self.running = False

        def wait(self, _wait_ms: int) -> bool:
            return not self.running

    service = cs.CleanupService()
    fake = _FakeWorker()
    service._worker = fake  # type: ignore[assignment]
    service._busy = True
    monkeypatch.setattr(cs, "acquire_file_cache_critical_guard", lambda _timeout=0.0: False)
    try:
        assert service.force_terminate(100) is False
        assert fake.terminated is False
        assert service._worker is fake and service.busy is True
    finally:
        service._worker = None
        service._busy = False


def test_force_terminate_waits_for_real_file_cache_guard(qt_application):
    """保护锁被占用时等待，释放后才终止；避免在 0 上限窗口强杀线程。"""
    import threading
    import time

    class _FakeWorker:
        def __init__(self) -> None:
            self.running = True
            self.terminated = False

        def isRunning(self) -> bool:  # noqa: N802
            return self.running

        def terminate(self) -> None:
            self.terminated = True
            self.running = False

        def wait(self, _wait_ms: int) -> bool:
            return not self.running

    service = cs.CleanupService()
    fake = _FakeWorker()
    service._worker = fake  # type: ignore[assignment]
    service._busy = True
    assert memory.acquire_file_cache_critical_guard(0.0) is True

    def release_later() -> None:
        time.sleep(0.1)
        memory.release_file_cache_critical_guard()

    threading.Thread(target=release_later, daemon=True).start()
    started = time.monotonic()
    try:
        assert service.force_terminate(300) is True
        assert time.monotonic() - started >= 0.08
        assert fake.terminated is True
        assert service.busy is False
    finally:
        # 若断言失败导致锁未释放，这里兜底避免影响后续用例
        with contextlib.suppress(RuntimeError):
            memory.release_file_cache_critical_guard()


# ---------------------------------------------------------------------------
# 3. policy：畸形 GPO 值容错与环境变量旁路移除（F-0ea27281d5、F-3b75d8cf6c）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    ["--5", "²", "12a", "+5", "", None, [], {}, "9" * 5000],
)
def test_registry_int_malformed_values_are_rejected(raw):
    spec = next(item for item in policy.REGISTRY_SETTINGS if item.kind == "int")
    ok, value, error = policy._coerce_registry_value(spec, raw)
    assert ok is False
    assert value is None
    assert "需要整数" in error


@pytest.mark.parametrize("raw, expected", [(15, 15), ("15", 15), (" -15 ", -15)])
def test_registry_int_valid_values_still_coerce(raw, expected):
    spec = next(item for item in policy.REGISTRY_SETTINGS if item.kind == "int")
    ok, value, error = policy._coerce_registry_value(spec, raw)
    assert ok is True and value == expected and error == ""


def test_malformed_gpo_values_do_not_crash_policy_load():
    snapshot = policy.load_policy(
        registry_reader=lambda: {
            "ScanIntervalSec": "--5",
            "AlertThresholdMb": "²",
            "AgentLimitMb": "9" * 5000,
            "SystemAlertThresholdPct": None,
            "AutoScan": 1,
            "SilentMode": "true",
        },
        use_registry=True,
    )
    assert snapshot.settings["monitor.auto_scan"] is True
    assert snapshot.settings["monitor.silent_mode"] is True
    assert "monitor.scan_interval_sec" not in snapshot.settings
    assert "monitor.alert_threshold_mb" not in snapshot.settings
    assert "monitor.agent_limit_mb" not in snapshot.settings
    assert len(snapshot.warnings) >= 4


def test_registry_setting_unexpected_exception_only_skips_item(monkeypatch):
    real_validate = policy.validate_setting

    def flaky_validate(key, value):
        if key == "monitor.scan_interval_sec":
            raise RuntimeError("boom")
        return real_validate(key, value)

    monkeypatch.setattr(policy, "validate_setting", flaky_validate)
    snapshot = policy.load_policy(
        registry_reader=lambda: {"ScanIntervalSec": 15, "AutoScan": 1},
        use_registry=True,
    )
    assert snapshot.settings["monitor.auto_scan"] is True
    assert "monitor.scan_interval_sec" not in snapshot.settings
    assert any(
        "ScanIntervalSec" in warning and "值无法解析" in warning for warning in snapshot.warnings
    )


def test_malformed_gpo_registry_value_does_not_break_startup(tmp_path):
    """真实 Config() 启动路径：畸形 GPO 值只记警告，不阻断启动。"""
    snapshot = policy.load_policy(
        tmp_path / "missing.json",
        registry_reader=lambda: {"ScanIntervalSec": "--5"},
        use_registry=True,
    )
    assert snapshot.ok and snapshot.registry_error == ""
    assert snapshot.settings == {}
    assert any("ScanIntervalSec" in warning for warning in snapshot.warnings)


@pytest.mark.skipif(os.name != "nt", reason="winreg 仅在 Windows 可用")
def test_registry_disable_env_var_no_longer_bypasses_gpo(monkeypatch):
    import winreg

    calls: list[tuple[object, str]] = []

    def fake_open_key(hive, path):
        calls.append((hive, path))
        raise FileNotFoundError(path)

    monkeypatch.setattr(winreg, "OpenKey", fake_open_key)
    monkeypatch.setenv("RAMC_DISABLE_POLICY_REGISTRY", "1")
    assert policy._read_registry_values() == {}
    assert len(calls) == 1
    assert calls[0][1] == policy.REGISTRY_POLICY_PATH
    assert not hasattr(policy, "DISABLE_REGISTRY_ENV")


def test_gpo_reader_still_skipped_when_not_windows(monkeypatch):
    monkeypatch.setattr(policy.os, "name", "posix")
    assert policy._read_registry_values() == {}
