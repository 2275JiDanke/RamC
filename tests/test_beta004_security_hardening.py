"""beta0.0.4 阶段 1：安全封板 I（AP127–AP132）回归测试。

覆盖 H-1 / H-2 / M-1 / M-2 / M-5 / M-6 的关键 fail-closed 边界。
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import diagnostic, github_update, memory, project_links, safe_fs
from app.core.config import Config, rules_store
from app.core.config.schema import DEFAULTS


# ----------------------------------------------------------------------
# AP127 / H-1：在线更新提权拒绝与哈希复核
# ----------------------------------------------------------------------
def test_elevated_instance_blocks_all_online_update_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github_update, "_is_elevated", lambda: True)
    assert github_update.online_updates_allowed() is False

    info = github_update.check_latest()
    assert info.ok is False and info.status == "elevated_denied"
    assert info.error == github_update.ELEVATED_UPDATE_ERROR

    checksums, error = github_update.fetch_checksums(
        "https://github.com/2275JiDanke/RamC/releases/download/vbeta0.0.4/SHA256SUMS.txt"
    )
    assert checksums == {} and error == github_update.ELEVATED_UPDATE_ERROR

    ok, digest, error, total = github_update.download_asset(
        "https://github.com/2275JiDanke/RamC/releases/download/vbeta0.0.4/a.exe",
        tmp_path / "a.exe",
    )
    assert not ok and digest == "" and total == 0
    assert error == github_update.ELEVATED_UPDATE_ERROR

    prepared = github_update.download_and_prepare(
        github_update.OnlineUpdateInfo(
            ok=True,
            status="update_available",
            version="0.0.5",
            asset_name="RamC-beta0.0.5-Setup.exe",
            asset_url="https://github.com/2275JiDanke/RamC/releases/download/vbeta0.0.5/RamC-beta0.0.5-Setup.exe",
            release_url="https://github.com/2275JiDanke/RamC/releases/tag/vbeta0.0.5",
        ),
        tmp_path,
    )
    assert prepared.ok is False and prepared.error == github_update.ELEVATED_UPDATE_ERROR

    pid, error = github_update.apply_prepared_update(
        github_update.PreparedUpdate(
            ok=True,
            installer_path=str(tmp_path / "RamC-beta0.0.5-Setup.exe"),
            sha256="a" * 64,
        ),
        tmp_path / "RamC.exe",
        wait_pid=1,
        helper_dir=tmp_path / "helpers",
        launch=False,
    )
    assert pid is None and error == github_update.ELEVATED_UPDATE_ERROR


def test_apply_prepared_update_rejects_tampered_installer_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github_update, "_is_elevated", lambda: False)
    install_dir = tmp_path / "installed"
    install_dir.mkdir()
    exe = install_dir / "RamC.exe"
    exe.write_bytes(b"exe")
    (install_dir / "uninstall.ps1").write_text("x", encoding="utf-8")
    (install_dir / "Uninstall.cmd").write_text("x", encoding="utf-8")
    installer = tmp_path / "RamC-beta0.0.4-Setup.exe"
    installer.write_bytes(b"tampered")
    prepared = github_update.PreparedUpdate(
        ok=True,
        installer_path=str(installer),
        asset_name=installer.name,
        sha256=hashlib.sha256(b"original").hexdigest(),
        size=len(b"original"),
        version="0.0.4",
    )
    pid, error = github_update.apply_prepared_update(
        prepared, exe, wait_pid=1, helper_dir=tmp_path / "helpers", launch=False
    )
    assert pid is None and "SHA-256" in error
    assert not (tmp_path / "helpers" / "apply_online_update.ps1").exists()


def test_install_helper_requires_valid_sha256(tmp_path: Path) -> None:
    installer = tmp_path / "RamC-Setup.exe"
    installer.write_bytes(b"x")
    with pytest.raises(ValueError):
        github_update.write_install_helper(
            installer,
            tmp_path / "app",
            wait_pid=1,
            expected_sha256="not-a-hash",
            helper_dir=tmp_path / "helpers",
        )


# ----------------------------------------------------------------------
# AP131 / M-5：更新源与外链白名单
# ----------------------------------------------------------------------
def test_update_host_whitelist_rejects_untrusted_sources() -> None:
    assert (
        github_update._check_https(
            "https://github.com/2275JiDanke/RamC/releases/download/v1/a.exe",
            github_update.UPDATE_ALLOWED_HOSTS,
        )
        is None
    )
    for bad in (
        "http://github.com/a",
        "https://github.com.evil.example/a",
        "https://user:pass@github.com/a",
        "https://github.com:8443/a",
        "https://raw.githubusercontent.com/a",
        "file:///C:/Windows/System32/calc.exe",
    ):
        assert github_update._check_https(bad, github_update.UPDATE_ALLOWED_HOSTS)


def test_project_links_reject_hostile_overrides_and_frozen_ignores_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RAMC_GITHUB_REPO", raising=False)
    monkeypatch.setenv("RAMC_GITHUB_REPO", "evil/repo?x=1")
    assert project_links.github_repo() == project_links.PLACEHOLDER_REPO
    assert project_links.repo_configured() is False
    assert "?" not in project_links.github_repo_url()

    monkeypatch.setenv("RAMC_GITHUB_REPO", "someone/RamC")
    assert project_links.github_repo() == "someone/RamC"

    monkeypatch.setenv("RAMC_FEEDBACK_QQ_GROUP", "javascript:alert(1)")
    assert project_links.feedback_qq_group() == project_links.DEFAULT_QQ_GROUP
    monkeypatch.setenv("RAMC_FEEDBACK_QQ_GROUP", "https://qm.qq.com/q/abc")
    assert project_links.feedback_qq_group() == "https://qm.qq.com/q/abc"

    monkeypatch.setenv("RAMC_FEEDBACK_TELEGRAM_URL", "https://evil.example/x")
    assert project_links.feedback_telegram_url() == project_links.DEFAULT_TELEGRAM_URL
    monkeypatch.setenv("RAMC_FEEDBACK_TELEGRAM_URL", "https://t.me/RamC_test")
    assert project_links.feedback_telegram_url() == "https://t.me/RamC_test"

    monkeypatch.setenv("RAMC_GITHUB_REPO", "attacker/Evil")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert project_links.github_repo() == project_links.DEFAULT_REPO
    assert project_links.feedback_telegram_url() == project_links.DEFAULT_TELEGRAM_URL


# ----------------------------------------------------------------------
# AP128 / H-2：提权实例不信任用户配置与跨会话/高完整性目标
# ----------------------------------------------------------------------
def test_policy_section_includes_guard() -> None:
    from app.core import policy

    assert "guard" in policy.POLICY_SECTIONS


def test_guard_service_ignores_user_config_when_elevated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.guard_service import GuardService

    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("guard.enabled", True, autosave=False)
    cfg.set("guard.target_rule_ids", ["doubao"], autosave=False)
    cfg.set("guard.mode", "global", autosave=False)
    monkeypatch.setattr(memory, "is_admin", lambda: True)
    service = GuardService(cfg)
    assert service.elevated_config_ignored() is True
    effective = service.guard_config()
    assert effective.enabled is False
    assert list(effective.target_rule_ids) == []
    assert effective.mode == DEFAULTS["guard"]["mode"]

    # 企业策略明确管理的键仍然生效，未管理的键维持默认值。
    monkeypatch.setattr(
        cfg, "is_managed", lambda key: key in ("guard.enabled", "guard.target_rule_ids")
    )
    cfg.set("guard.target_rule_ids", ["doubao"], autosave=False)
    cfg = service.guard_config()
    assert cfg.enabled is True
    assert list(cfg.target_rule_ids) == ["doubao"]


def test_eco_apply_refuses_in_elevated_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import eco

    item = SimpleNamespace(pid=1234, name="doubao.exe")
    monkeypatch.setattr(eco, "is_elevated", lambda: True)
    result = eco.apply_to_processes(
        [item],
        eco.EcoStore(str(tmp_path / "eco.json")),
        use_qos=False,
        lower_priority=True,
        memory_priority=False,
    )
    assert result.applied == []
    assert result.skipped and "管理员" in result.skipped[0][1]


def test_elevated_target_boundary_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(memory, "is_admin", lambda: True)
    own = os.getpid()
    monkeypatch.setattr(
        memory,
        "_process_session_id",
        lambda pid: {own: 1, 101: 1, 102: 2, 103: None}.get(pid),
    )
    monkeypatch.setattr(
        memory,
        "_process_integrity_rid",
        lambda pid: {own: 12288, 101: 8192, 102: 8192, 103: 8192, 104: 16384}.get(pid),
    )
    assert memory._elevated_target_allowed(101)[0] is True
    for pid in (102, 103, 104, 999):
        allowed, reason = memory._elevated_target_allowed(pid)
        assert allowed is False and reason


def test_alert_manager_skips_auto_trim_when_elevated(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.memory import MemorySnapshot
    from app.core.scanner import AgentStatus
    from app.ui.alert_manager import AlertManager

    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("monitor.alert_enabled", False, autosave=False)
    cfg.set("monitor.limit_enabled", False, autosave=False)
    cfg.set("monitor.baseline_alert_enabled", False, autosave=False)
    status = AgentStatus(
        rule_id="doubao",
        name="豆包",
        running=True,
        total_memory_mb=2000.0,
        auto_trim=True,
        trim_idle_sustain_sec=0,
    )
    status.idle_sec = 3600
    called: list[str] = []

    manager = AlertManager(cfg)
    qtbot.addWidget(manager) if hasattr(
        manager, "isWidgetType"
    ) and manager.isWidgetType() else None
    monkeypatch.setattr(manager, "_try_request_clean", lambda rid: called.append(rid) or True)
    monkeypatch.setattr(memory, "is_admin", lambda: False)
    manager.check([status], MemorySnapshot(percent=30.0, available_mb=4096.0, total_mb=8192.0))
    assert called == ["doubao"]

    called.clear()
    monkeypatch.setattr(memory, "is_admin", lambda: True)
    manager._last_alert.clear()
    manager.check([status], MemorySnapshot(percent=30.0, available_mb=4096.0, total_mb=8192.0))
    assert called == []


# ----------------------------------------------------------------------
# AP129 / M-1：清理链路必须携带扫描期 create_time
# ----------------------------------------------------------------------
def test_cleanup_rejects_bare_pid_and_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeProc:
        pid = 424244

        def name(self) -> str:
            return "fake.exe"

        def create_time(self) -> float:
            return 200.0

    monkeypatch.setattr(memory.psutil, "Process", lambda pid: _FakeProc())
    monkeypatch.setattr(memory, "_rss_bytes", lambda proc: 200 * memory.MB)
    monkeypatch.setattr(memory, "process_counters", lambda proc: (0, 0, 0))
    called: list[tuple[int, float | None]] = []
    monkeypatch.setattr(
        memory,
        "empty_process_working_set",
        lambda pid, expected=None: called.append((pid, expected)) or (True, "OK"),
    )
    options = {
        "process_working_set": True,
        "min_process_memory_mb": 0,
        "cost_sample_ms": 0,
        "system_cache_enabled": False,
    }
    bare = memory.cleanup([424244], options, True)
    assert bare.cleaned_processes == 0
    assert any("缺少进程创建时间" in error for error in bare.errors)

    stale = memory.cleanup([(424244, 100.0)], options, True)
    assert stale.cleaned_processes == 0
    assert any("身份" in error for error in stale.errors)

    wrong = memory.cleanup([(424244, 0.0)], options, True)
    assert wrong.cleaned_processes == 0
    assert any("身份缺失" in error for error in wrong.errors)
    assert called == []


# ----------------------------------------------------------------------
# AP130 / M-2：诊断包与规则文件拒绝硬链接/不安全目标
# ----------------------------------------------------------------------
def test_diagnostic_pack_rejects_hardlinked_target(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.data["agent_rules"] = []
    decoy = tmp_path / "decoy.txt"
    decoy.write_text("keep", encoding="utf-8")
    target = tmp_path / "diag.zip"
    os.link(decoy, target)
    with pytest.raises(diagnostic.DiagnosticError):
        diagnostic.build_pack(config, target, scan=False)
    assert decoy.read_text(encoding="utf-8") == "keep"


def test_rules_store_rejects_hardlinked_file(tmp_path: Path) -> None:
    original = tmp_path / "rules.json"
    original.write_text("[]", encoding="utf-8")
    link = tmp_path / "rules-link.json"
    os.link(original, link)
    entries, error = rules_store.load(link)
    assert entries == [] and error


def test_static_guard_marks_diagnostic_modules_sensitive() -> None:
    from app.core import static_guard

    assert "app/core/diagnostic.py" in static_guard.SENSITIVE_WRITE_MODULES
    assert "app/core/scene_snapshot.py" in static_guard.SENSITIVE_WRITE_MODULES


# ----------------------------------------------------------------------
# AP132 / M-6：safe_fs 拒绝硬链接
# ----------------------------------------------------------------------
def test_safe_fs_rejects_hardlinks(tmp_path: Path) -> None:
    original = tmp_path / "original.json"
    original.write_text('{"a": 1}', encoding="utf-8")
    link = tmp_path / "linked.json"
    os.link(original, link)

    assert safe_fs.is_plain_file_no_reparse(link) is False
    assert safe_fs.is_plain_file_no_reparse(original) is False
    with pytest.raises(safe_fs.SafePathError):
        safe_fs.open_no_follow(link, os.O_RDONLY)
    with pytest.raises((safe_fs.SafePathError, OSError)):
        safe_fs.read_bounded_no_follow(link, 1024)
    with pytest.raises(safe_fs.SafePathError):
        safe_fs.write_new_atomic_no_follow(link, b"{}", mode=0o600)
    assert original.read_text(encoding="utf-8") == '{"a": 1}'
    link.unlink()
    assert safe_fs.is_plain_file_no_reparse(original) is True
