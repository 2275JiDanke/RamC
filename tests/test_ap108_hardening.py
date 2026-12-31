"""AP108：AutoText 动态文本清零、stage_meta 展示字段白名单、PID 复用核对与规则包审计完整性。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import memory, rule_pack, static_guard  # noqa: E402
from app.core import update as upd  # noqa: E402


def _rsa_keypair() -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private_key.private_numbers()
    public = numbers.public_numbers
    private = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    pub = {"n": format(public.n, "x"), "e": format(public.e, "x")}
    return private, pub


def test_static_guard_flags_dynamic_autotext_forms() -> None:
    unsafe = """
def render(widget, user_text):
    widget.setToolTip(user_text)
    box.setInformativeText(user_text)
    box.setDetailedText(user_text)
    QMessageBox.warning(widget, "标题", user_text)
    QMessageBox(widget, "标题", user_text)
    label = QLabel(user_text)
"""
    codes = {issue.rule for issue in static_guard.scan_autotext(unsafe, "unsafe.py")}
    assert "AUTOTEXT_DYNAMIC_TOOLTIP" in codes
    assert "AUTOTEXT_DYNAMIC_MSGBOX_TEXT" in codes
    assert "AUTOTEXT_DYNAMIC_MSGBOX" in codes
    assert "AUTOTEXT_DYNAMIC_QLABEL" in codes

    safe = """
def render(widget, user_text):
    widget.setToolTip(escape_qt_text(user_text))
    box.setInformativeText(escape_qt_text(user_text))
    QMessageBox.warning(widget, "标题", escape_qt_text(user_text))
    QLabel(escape_qt_text(user_text))
"""
    assert static_guard.scan_autotext(safe, "safe.py") == []


def test_all_ui_sources_have_no_dynamic_autotext_issue() -> None:
    issues = []
    for source_path in sorted((ROOT / "app" / "ui").rglob("*.py")):
        issues.extend(
            static_guard.scan_autotext(
                source_path.read_text(encoding="utf-8"),
                str(source_path.relative_to(ROOT)),
            )
        )
    assert issues == []


def test_stage_meta_display_whitelist_rejects_html_and_control_chars() -> None:
    valid = {
        "schema": "ramc/update-stage",
        "version": "9.9.9",
        "channel": "stable",
        "signer_key_id": "a" * 16,
    }
    assert upd._stage_meta_display_valid(valid)
    for field, hostile in (
        ("version", "<b>9.9.9</b>"),
        ("version", "9.9.9\n"),
        ("channel", "stable<img src=x>"),
        ("channel", "stable\nbeta"),
        ("channel", "STABLE"),
        ("signer_key_id", "<script>alert(1)</script>"),
        ("signer_key_id", "A" * 16),
        ("signer_key_id", 123),
    ):
        mutated = dict(valid)
        mutated[field] = hostile
        assert not upd._stage_meta_display_valid(mutated), (field, hostile)


def test_manifest_rejects_hostile_channel(tmp_path: Path) -> None:
    artifact = tmp_path / "RamC-9.9.9.exe"
    artifact.write_bytes(b"MZ-AP108-" + b"x" * 64)
    manifest = upd.build_manifest(
        "9.9.9",
        upd.assets_from_paths([artifact], ["exe"]),
        channel="<b>bad</b>",
    )
    private, _public = _rsa_keypair()
    signed = upd.sign_manifest(manifest, private)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(signed), encoding="utf-8")
    preview = upd.load_manifest(manifest_path)
    assert not preview.ok
    assert "channel" in preview.error


def test_empty_working_set_rejects_reused_pid_on_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_kernel32 = SimpleNamespace(OpenProcess=lambda *_a: 123, CloseHandle=lambda _h: 1)
    called = {"empty": 0}

    def _empty(_handle: int) -> int:
        called["empty"] += 1
        return 1

    monkeypatch.setattr(memory, "kernel32", fake_kernel32)
    monkeypatch.setattr(memory, "psapi_dll", SimpleNamespace(EmptyWorkingSet=_empty))
    monkeypatch.setattr(memory, "_handle_creation_time", lambda _h: 100.0)
    ok, msg = memory.empty_process_working_set(424242, 200.0)
    assert not ok and "复用" in msg
    assert called["empty"] == 0


@pytest.mark.skipif(not memory.IS_WINDOWS, reason="Windows 句柄创建时间")
def test_handle_creation_time_matches_current_process() -> None:
    import psutil

    handle = memory.kernel32.GetCurrentProcess()
    actual = memory._handle_creation_time(handle)
    assert actual is not None
    expected = psutil.Process().create_time()
    assert abs(actual - expected) < 2.0


def test_cleanup_detects_pid_identity_change_after_trim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ChangingProc:
        pid = 424243

        def __init__(self) -> None:
            self._times = iter((100.0, 200.0))

        def name(self) -> str:
            return "fake-agent.exe"

        def create_time(self) -> float:
            return next(self._times)

    seen = {}

    def fake_empty(pid: int, expected_create_time: float | None = None):
        seen["expected"] = expected_create_time
        return True, "OK"

    monkeypatch.setattr(memory.psutil, "Process", lambda pid: _ChangingProc())
    monkeypatch.setattr(memory, "_rss_bytes", lambda proc: 200 * memory.MB)
    monkeypatch.setattr(memory, "process_counters", lambda proc: (0, 0, 0))
    monkeypatch.setattr(memory, "empty_process_working_set", fake_empty)
    result = memory.cleanup(
        [(424243, 100.0)],
        {
            "process_working_set": True,
            "min_process_memory_mb": 0,
            "cost_sample_ms": 0,
            "system_cache_enabled": False,
        },
        True,
    )
    assert seen["expected"] == 100.0
    assert result.cleaned_processes == 0
    assert any("身份" in error for error in result.errors)


def test_rule_pack_audit_hash_chain_detects_tamper_and_truncation(
    tmp_path: Path,
) -> None:
    audit = tmp_path / "rule_pack_audit.json"
    assert (
        rule_pack.record_audit_event({"action": "import", "ok": True, "applied": True}, path=audit)
        == ""
    )
    assert (
        rule_pack.record_audit_event(
            {"action": "import", "ok": False, "applied": False}, path=audit
        )
        == ""
    )
    log, error = rule_pack.load_audit_log(audit)
    assert error == "" and log["integrity_status"] == "verified"
    assert [item["seq"] for item in log["entries"]] == [1, 2]
    assert len(log["entries"][0]["hash"]) == 64
    original_text = audit.read_text(encoding="utf-8")
    original = json.loads(original_text)

    tampered = json.loads(original_text)
    tampered["entries"][0]["ok"] = False
    audit.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    bad_log, bad_error = rule_pack.load_audit_log(audit)
    assert bad_log["entries"] == []
    assert "篡改" in bad_error

    truncated = dict(original)
    truncated["entries"] = original["entries"][:-1]
    audit.write_text(json.dumps(truncated, ensure_ascii=False), encoding="utf-8")
    _log, trunc_error = rule_pack.load_audit_log(audit)
    assert "计数不匹配" in trunc_error


def test_rule_pack_audit_reports_local_boundary_and_deletion(tmp_path: Path) -> None:
    audit = tmp_path / "rule_pack_audit.json"
    legacy = {
        "schema": rule_pack.AUDIT_SCHEMA,
        "version": rule_pack.AUDIT_VERSION,
        "entries": [{"action": "import", "ok": True, "applied": True}],
    }
    audit.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    legacy_log, error = rule_pack.load_audit_log(audit)
    assert error == "" and legacy_log["integrity_status"] == "legacy"
    legacy_report = rule_pack.build_compliance_report([], [], audit_path_override=audit)
    assert legacy_report["audit"]["exists"] is True
    assert legacy_report["audit"]["integrity_status"] == "legacy"
    assert legacy_report["audit"]["tamper_evidence"] == "none"
    assert legacy_report["audit"]["local_record_only"] is True
    assert "不可作为跨用户" in legacy_report["audit"]["boundary"]
    checks = {item["id"]: item for item in legacy_report["checks"]}
    assert checks["audit_log_boundary"]["ok"] is True

    recording = tmp_path / "recording.json"
    assert rule_pack.record_audit_event({"action": "import", "ok": True}, path=recording) == ""
    verified = rule_pack.build_compliance_report([], [], audit_path_override=recording)
    assert verified["audit"]["integrity_status"] == "verified"
    assert verified["audit"]["tamper_evidence"] == "sha256-chain"

    recording.unlink()
    deleted_log, deleted_error = rule_pack.load_audit_log(recording)
    assert deleted_error == "" and deleted_log["integrity_status"] == "missing"
    deleted_report = rule_pack.build_compliance_report([], [], audit_path_override=recording)
    assert deleted_report["audit"]["exists"] is False
    assert deleted_report["audit"]["integrity_status"] == "missing"
    assert deleted_report["audit"]["local_record_only"] is True
    assert deleted_report["audit"]["tamper_evidence"] == "none"
    assert "整文件删除" in deleted_report["audit"]["boundary"]


def test_sensitive_outputs_use_safe_fs_atomic_no_follow() -> None:
    for rel in (
        "app/core/policy.py",
        "tools/policy_sign.py",
        "tools/update_sign.py",
    ):
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert "write_new_atomic_no_follow" in source, rel
        assert "write_text(" not in source.replace("public key / 签名输出", ""), (
            f"{rel} 仍存在直接 write_text"
        )


def test_tray_notification_strips_control_and_multiline_text() -> None:
    from app.ui.tray_controller import TrayController

    cleaned = TrayController._plain_notice_text("警告\r\n第二行\x1b[31m<b>x</b>", 200)
    assert "\r" not in cleaned and "\n" not in cleaned and "\x1b" not in cleaned
    assert "第二行" in cleaned and "<b>x</b>" in cleaned
    assert len(TrayController._plain_notice_text("a" * 500, 80)) == 80
