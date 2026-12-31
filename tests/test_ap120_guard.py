"""beta0.0.3（AP120–AP124）受管应用、性能守护与分类筛选回归。"""

from __future__ import annotations

from pathlib import Path

from app.core import cli, matcher, scene_policy
from app.core.config import Config
from app.core.config.app_profile_data import HEAVY_APP_RULES
from app.core.config.rules import DEFAULT_RULES
from app.core.memory_guard import GuardConfig, MemoryGuardEngine, ProcessView
from app.core.scanner import AgentStatus, ProcessMatch


def _config(tmp_path: Path) -> Config:
    return Config(str(tmp_path / "config.json"))


def _status(rule_id: str, name: str, *, running: bool = True, processes=(), category="agent"):
    return AgentStatus(
        rule_id=rule_id,
        name=name,
        running=running,
        processes=list(processes),
        total_memory_mb=sum(p.memory_mb for p in processes),
        total_private_mb=sum(p.private_mb for p in processes),
        category=category,
    )


def _sample(
    pid: int, name: str, mb: float, *, rule_id: str = "", ppid: int = 0, can_clean: bool = True
):
    return ProcessView(
        pid=pid,
        name=name,
        ppid=ppid,
        memory_mb=mb,
        private_mb=mb,
        rule_id=rule_id,
        can_clean=can_clean,
    )


def test_config_v12_guard_defaults(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    assert int(cfg.data.get("version", 0)) == 14
    assert cfg.get("guard.enabled") is False
    assert cfg.get("guard.mode") == "guard"
    assert cfg.get("guard.per_app_cap_mb") == 800
    assert cfg.get("guard.global_cap_mb") == 4096
    assert cfg.get("guard.link_gaming_scene") is True
    assert cfg.get("guard.target_rule_ids") == []


def test_heavy_app_profiles_are_builtin_and_categorized() -> None:
    by_id = {str(rule["id"]): rule for rule in DEFAULT_RULES}
    expected = {
        "matlab": "engineering",
        "pycharm": "ide",
        "clion": "ide",
        "vscode": "ide",
        "keil-uv4": "engineering",
        "adobe-photoshop": "creative",
        "adobe-premiere": "creative",
    }
    for rid, category in expected.items():
        assert rid in by_id, f"missing built-in profile {rid}"
        assert by_id[rid]["category"] == category
        assert by_id[rid].get("builtin") is True
    assert len(HEAVY_APP_RULES) >= 10


def test_priority_puts_cline_before_generic_vscode() -> None:
    rule, _reason = matcher.first_match(
        DEFAULT_RULES,
        "code.exe",
        "Code.exe --folder-uri vscode C:/Users/me/.vscode/extensions/saoudrizwan.claude-dev-3.0",
        "C:/Program Files/Microsoft VS Code/Code.exe",
    )
    assert rule is not None and rule["id"] == "cline"


def test_old_rules_get_category_and_trim_defaults(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    rule = cfg.get_rule("doubao")
    assert rule is not None
    assert rule.get("category") == "agent"
    assert rule.get("priority") == 0
    assert rule.get("auto_trim") is False
    assert rule.get("trim_skip_foreground") is True
    assert int(rule.get("trim_idle_sustain_sec", -1)) == 60


def test_guard_engine_per_app_cap_protects_target() -> None:
    engine = MemoryGuardEngine()
    cfg = GuardConfig(
        enabled=True,
        mode="guard",
        target_rule_ids=("target",),
        per_app_cap_enabled=True,
        per_app_cap_mb=1000,
        cooldown_sec=30,
    )
    statuses = [
        _status("target", "Game", processes=[ProcessMatch(10, "game.exe", 300, 300)]),
        _status("browser", "Browser", processes=[ProcessMatch(20, "browser.exe", 1200, 1200)]),
    ]
    samples = [
        _sample(10, "game.exe", 300, rule_id="target"),
        _sample(20, "browser.exe", 1200, rule_id="browser"),
        _sample(30, "browser.exe", 900, rule_id="browser"),
    ]
    decision = engine.evaluate(cfg, statuses, samples, now=100.0)
    assert decision.state == "active"
    assert 10 in decision.protected_pids
    assert decision.actions
    assert all(action.pid != 10 for action in decision.actions)
    assert all(action.reason == "per_app_cap" for action in decision.actions)
    assert "browser" in decision.per_app_over


def test_guard_engine_global_mode_works_without_target() -> None:
    engine = MemoryGuardEngine()
    cfg = GuardConfig(
        enabled=True,
        mode="global",
        target_rule_ids=("target",),
        per_app_cap_enabled=False,
        global_cap_enabled=True,
        global_cap_mb=1000,
    )
    samples = [
        _sample(20, "browser.exe", 900, rule_id="browser"),
        _sample(21, "ide.exe", 600, rule_id="ide"),
    ]
    decision = engine.evaluate(cfg, [], samples, now=100.0)
    assert decision.state == "active"
    assert decision.mode == "global"
    assert decision.actions
    assert decision.actions[0].reason == "global_cap"


def test_guard_engine_cooldown_and_pause() -> None:
    engine = MemoryGuardEngine()
    cfg = GuardConfig(
        enabled=True,
        mode="guard",
        target_rule_ids=("target",),
        per_app_cap_mb=100,
        cooldown_sec=30,
    )
    statuses = [_status("target", "Game", processes=[ProcessMatch(10, "game.exe", 100, 100)])]
    samples = [
        _sample(10, "game.exe", 100, rule_id="target"),
        _sample(20, "big.exe", 800, rule_id="browser"),
    ]
    first = engine.evaluate(cfg, statuses, samples, now=100.0)
    assert [a.pid for a in first.actions] == [20]
    # AP137：evaluate 只给候选；清理任务被接受后 commit_actions 才写冷却 / 配额
    engine.commit_actions(first.actions, now=100.0)
    second = engine.evaluate(cfg, statuses, samples, now=105.0)
    assert not second.actions
    assert second.blocked_reason in ("cooldown", "no_eligible")
    paused = engine.evaluate(cfg, statuses, samples, now=110.0, meeting=True)
    assert paused.state == "paused"
    assert not paused.actions


def test_guard_service_links_gaming_scene(tmp_path: Path) -> None:
    from app.services.guard_service import GuardService

    cfg = _config(tmp_path)
    cfg.set("guard.enabled", False)
    cfg.set("guard.target_rule_ids", ["matlab"])
    cfg.set("guard.link_gaming_scene", True)
    service = GuardService(cfg)
    assert service.guard_config().enabled is False
    result = scene_policy.prepare_scene(cfg, scene_policy.KIND_GAMING)
    assert result.ok
    assert service.guard_config().enabled is True
    assert service.is_enabled() is True
    assert scene_policy.restore_scene(cfg).ok
    assert service.guard_config().enabled is False


def test_cli_guard_status_json(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    cfg.set("guard.enabled", True)
    cfg.set("guard.mode", "global")
    cfg.set("guard.target_rule_ids", ["matlab"])
    assert cli.run_guard_status(cfg, json_out=False) == 0
    assert cli.run_guard_status(cfg, json_out=True) == 0


def test_settings_guard_card_and_targets(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt

    from app.ui.settings import SettingsPage

    cfg = _config(tmp_path)
    page = SettingsPage(cfg)
    assert hasattr(page, "sw_guard_enabled")
    assert page.list_guard_targets.count() == len(cfg.rules)
    page.sw_guard_enabled.toggle()
    assert cfg.get("guard.enabled") is True
    page._on_guard_mode_changed(1)
    assert cfg.get("guard.mode") == "global"
    # 勾选 MATLAB 规则项 -> 写入 target_rule_ids
    found = False
    for index in range(page.list_guard_targets.count()):
        item = page.list_guard_targets.item(index)
        if item.data(0x0100) == "matlab":  # Qt.UserRole
            item.setCheckState(Qt.Checked)
            found = True
            break
    assert found
    assert "matlab" in cfg.get("guard.target_rule_ids", [])


def test_dashboard_category_filter(tmp_path: Path) -> None:
    from app.ui.dashboard import DashboardPage

    cfg = _config(tmp_path)
    scanner = __import__("app.core.scanner", fromlist=["AgentScanner"]).AgentScanner(cfg)
    page = DashboardPage(cfg, scanner)
    statuses = [
        _status("agent-a", "My Agent", category="agent"),
        _status("idea", "IntelliJ IDEA", category="ide"),
    ]
    page.set_statuses(statuses)
    page.category_filter.setCurrentIndex(page.category_filter.findData("ide"))
    root = page.tree.invisibleRootItem()
    visible = [
        root.child(i).data(0, 0x0100)
        for i in range(root.childCount())
        if not root.child(i).isHidden()
    ]
    assert visible == ["idea"]
    page.category_filter.setCurrentIndex(page.category_filter.findData("all"))
    visible = [
        root.child(i).data(0, 0x0100)
        for i in range(root.childCount())
        if not root.child(i).isHidden()
    ]
    assert set(visible) == {"agent-a", "idea"}
