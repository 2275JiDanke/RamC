"""beta0.0.8（AP149–AP153）应用档案 v1、守护选择器与未识别进程快速受管回归。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import app_profile_pack, matcher
from app.core.app_profiles import category_options, suggest_rule_from_process
from app.core.config import Config
from app.core.config.app_profile_data import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    HEAVY_APP_RULES,
    PROFILE_SCHEMA_VERSION,
)
from app.core.config.rules import DEFAULT_RULES
from app.core.memory import MemorySnapshot
from app.core.scanner import AgentScanner, AgentStatus, ProcessMatch
from app.ui.alert_manager import AlertManager


def test_builtin_profiles_have_schema_v1_fields() -> None:
    assert PROFILE_SCHEMA_VERSION == 1
    assert len(CATEGORY_ORDER) == 12
    assert set(CATEGORY_ORDER) == set(CATEGORY_LABELS)
    assert len({rule["id"] for rule in HEAVY_APP_RULES}) == len(HEAVY_APP_RULES)
    required = {
        "id",
        "name",
        "vendor",
        "category",
        "priority",
        "process_names",
        "exe_keywords",
        "signature_publishers",
        "protected_children",
        "include_children",
        "enabled",
        "builtin",
        "auto_trim",
        "auto_trim_allowed",
        "trim_skip_foreground",
        "trim_idle_sustain_sec",
        "suggested_scene",
        "profile_source",
        "profile_version",
    }
    for rule in HEAVY_APP_RULES:
        assert required <= set(rule), rule["id"]
        assert rule["category"] in CATEGORY_ORDER
        assert rule["profile_source"] == "builtin"
        assert rule["profile_version"] == "1"
        assert rule["auto_trim"] is False
        assert isinstance(rule["protected_children"], list)
        assert isinstance(rule["signature_publishers"], list)
        if rule["category"] in {
            "browser",
            "office",
            "communication",
            "gaming",
            "devops",
            "storage",
            "media",
        }:
            assert rule["auto_trim_allowed"] is False, rule["id"]
        if rule["id"] in {"chrome", "edge", "firefox"}:
            assert rule["protected_children"]


def test_shared_host_profiles_do_not_auto_clean() -> None:
    by_id = {rule["id"]: rule for rule in HEAVY_APP_RULES}
    for rid in (
        "chrome",
        "edge",
        "microsoft-word",
        "wechat",
        "steam",
        "cs2",
        "docker-desktop",
        "wsl",
    ):
        rule = by_id[rid]
        assert rule["auto_trim"] is False
        assert rule["auto_trim_allowed"] is False
    for rid in ("chrome", "edge", "wechat", "cs2", "docker-desktop", "wsl"):
        assert by_id[rid]["protected_children"]


def test_signature_publisher_is_fail_closed() -> None:
    rule = {
        "id": "signed-app",
        "name": "Signed App",
        "process_names": ["signedapp.exe"],
        "signature_publishers": ["Example Corp"],
    }
    assert matcher.match_reason(rule, "signedapp.exe", "", publisher="") is None
    assert matcher.match_reason(rule, "signedapp.exe", "", publisher="Evil Corp") is None
    assert matcher.match_reason(rule, "signedapp.exe", "", publisher="Example Corp")


def test_protected_child_is_marked_not_cleanable() -> None:
    rule = {
        "id": "matlab",
        "name": "MATLAB",
        "process_names": ["matlab.exe"],
        "protected_children": ["mex.exe"],
    }
    match = ProcessMatch(pid=1, name="mex.exe", memory_mb=100.0, private_mb=100.0, can_clean=True)
    AgentScanner._mark_protected(rule, match)
    assert match.can_clean is False
    assert "受保护子进程" in match.keep_hint


def test_alert_manager_respects_auto_trim_allowed(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("alerts.default_limit_mb", 2048)
    manager = AlertManager(cfg)
    cleaned: list[str] = []
    manager.cleanRequested.connect(cleaned.append)
    snapshot = MemorySnapshot(total_mb=16000, available_mb=8000, used_mb=8000, percent=50)
    blocked = AgentStatus(
        rule_id="chrome",
        name="Google Chrome",
        running=True,
        total_memory_mb=900,
        total_private_mb=900,
        idle_sec=999,
        alert_mb=512,
        auto_trim=True,
        auto_trim_allowed=False,
        trim_skip_foreground=False,
        trim_idle_sustain_sec=0,
    )
    manager.check([blocked], snapshot)
    assert cleaned == []
    allowed = AgentStatus(
        rule_id="matlab",
        name="MATLAB",
        running=True,
        total_memory_mb=900,
        total_private_mb=900,
        idle_sec=999,
        alert_mb=512,
        auto_trim=True,
        auto_trim_allowed=True,
        trim_skip_foreground=False,
        trim_idle_sustain_sec=0,
    )
    manager.check([allowed], snapshot)
    assert cleaned == ["matlab"]


def test_suggest_rule_and_legacy_defaults(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    old_rule = {
        "id": "legacy",
        "name": "Legacy",
        "process_names": ["legacy.exe"],
        "category": "agent",
        "auto_trim": False,
    }
    assert cfg.add_rule(old_rule)
    stored = next(rule for rule in cfg.rules if rule.get("id") == "legacy")
    assert stored["auto_trim_allowed"] is True
    assert stored["profile_source"] == "custom"
    suggestion = suggest_rule_from_process(
        "NewAgent.exe",
        r"c:\apps\newagent\newagent.exe --serve",
        existing_ids=[rule["id"] for rule in cfg.rules],
    )
    assert suggestion["process_names"] == ["newagent.exe"]
    assert suggestion["exe_keywords"]
    assert suggestion["include_children"] is True
    assert suggestion["auto_trim_allowed"] is True
    assert suggestion["profile_source"] == "custom"
    assert suggestion["id"] not in {rule["id"] for rule in cfg.rules}


def test_profile_pack_build_validate_write_and_tamper(tmp_path: Path) -> None:
    pack = app_profile_pack.build_pack(HEAVY_APP_RULES)
    assert pack["schema"] == app_profile_pack.PACK_SCHEMA
    assert pack["schema_version"] == 1
    assert pack["integrity"]["algorithm"] == "sha256"
    validated, signature_status = app_profile_pack.validate_pack(pack)
    assert validated["profiles"][0]["id"] == pack["profiles"][0]["id"]
    assert signature_status == "unsigned"
    output = tmp_path / "profiles.json"
    written, error = app_profile_pack.write_pack(pack, output)
    assert written == output and error == ""
    loaded, status, load_error = app_profile_pack.load_pack(output)
    assert loaded is not None and status == "unsigned" and load_error == ""
    raw = json.loads(output.read_text(encoding="utf-8"))
    raw["profiles"][0]["name"] = "Tampered"
    with pytest.raises(ValueError, match="integrity"):
        app_profile_pack.validate_pack(raw)


def test_profile_pack_privacy_and_signature_shape() -> None:
    base = {
        "id": "x",
        "name": "X",
        "process_names": ["x.exe"],
    }
    assert app_profile_pack.privacy_issues(base) == []
    assert app_profile_pack.privacy_issues({**base, "exe_keywords": [r"c:\apps\x"]})
    assert app_profile_pack.privacy_issues({**base, "cmdline_keywords": ["api_key=123"]})
    with pytest.raises(ValueError):
        app_profile_pack.validate_signature_block({"algorithm": "md5"})
    block, status = app_profile_pack.validate_signature_block(
        {"algorithm": "rsa-pss-sha256", "key_id": "release", "signature": "abcdef"}
    )
    assert block is not None and status == "present_unverified"


def test_pack_to_rule_conversion() -> None:
    pack = app_profile_pack.build_pack(HEAVY_APP_RULES)
    profile = next(item for item in pack["profiles"] if item["id"] == "chrome")
    rule = app_profile_pack.to_rule(profile)
    assert rule["builtin"] is False
    assert rule["auto_trim"] is False
    assert rule["auto_trim_allowed"] is False


def test_guard_picker_filters_and_sorts(tmp_path: Path) -> None:
    from app.ui.settings import SettingsPage

    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    total = page.list_guard_targets.count()
    assert total == len(cfg.rules)
    page.edt_guard_search.setText("MATLAB")
    assert page.list_guard_targets.count() == 1
    page.edt_guard_search.setText("")
    index = page.cmb_guard_category.findData("browser")
    assert index >= 0
    page.cmb_guard_category.setCurrentIndex(index)
    expected_browsers = sum(1 for rule in cfg.rules if rule.get("category") == "browser")
    assert page.list_guard_targets.count() == expected_browsers
    page.cmb_guard_category.setCurrentIndex(page.cmb_guard_category.findData("all"))
    assert cfg.set("guard.target_rule_ids", ["vscode"])
    page.refresh_guard_targets()
    page.chk_guard_only.setChecked(True)
    assert page.list_guard_targets.count() == 1
    page.chk_guard_only.setChecked(False)
    page.cmb_guard_sort.setCurrentIndex(page.cmb_guard_sort.findData("memory"))
    page.update_guard_statuses(
        [
            AgentStatus(rule_id="matlab", name="MATLAB", running=True, total_memory_mb=1200.0),
            AgentStatus(rule_id="vscode", name="VS Code", running=True, total_memory_mb=800.0),
        ]
    )
    assert "MATLAB" in page.list_guard_targets.item(0).text()
    page.remove() if hasattr(page, "remove") else page.deleteLater()


def test_guard_protect_foreground_success_and_failure(tmp_path: Path, monkeypatch) -> None:
    from app.ui.settings import SettingsPage

    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    messages: list[str] = []
    page.statusMessage.connect(messages.append)
    monkeypatch.setattr(
        "app.core.onboarding.protect_process",
        lambda _cfg: (False, "", []),
    )
    page._guard_protect_foreground()
    assert messages and "未能识别当前前台窗口" in messages[-1]
    monkeypatch.setattr(
        "app.core.onboarding.protect_process",
        lambda _cfg: (True, "已守护 MATLAB", ["matlab"]),
    )
    page._guard_protect_foreground()
    assert messages[-1] == "已守护 MATLAB"
    page.deleteLater()


def test_category_options_cover_labels() -> None:
    options = category_options()
    assert [key for key, _label in options] == list(CATEGORY_ORDER)
    assert all(label == CATEGORY_LABELS[key] for key, label in options)
    assert {rule["id"] for rule in DEFAULT_RULES}  # 旧默认规则仍可用
