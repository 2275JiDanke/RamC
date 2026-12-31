"""beta0.0.7（AP144–AP148）：去 Agent 化、简单/高级模式、首启三步与阈值口语化。"""

from __future__ import annotations

from app.core import onboarding
from app.core.config import Config


def test_mode_defaults_to_simple_and_persists(config: Config) -> None:
    assert config.get("ui.experience_mode") == "simple"
    assert onboarding.current_mode(config) == "simple"
    assert onboarding.set_mode(config, "advanced") is True
    assert Config(str(config.path)).get("ui.experience_mode") == "advanced"
    assert onboarding.current_mode(config) == "advanced"
    assert onboarding.set_mode(config, "unknown") is False
    assert onboarding.current_mode(config) == "advanced"


def test_apply_scene_writes_preset_and_targets_without_enabling_guard(config: Config) -> None:
    before = bool(config.get("guard.enabled", False))
    ok, message = onboarding.apply_scene(config, "development")
    assert ok, message
    assert config.get("scene.preset") == "balanced"
    assert config.get("meta.onboarding_scene") == "development"
    targets = set(config.get("guard.target_rule_ids", []))
    assert {"vscode", "pycharm", "clion"} <= targets
    assert bool(config.get("guard.enabled", False)) == before


def test_protect_process_creates_custom_rule_and_enables_guard(config: Config) -> None:
    ok, message, names = onboarding.protect_process(config, process_name="MyLocalTool.exe")
    assert ok, message
    assert names == ("Mylocaltool",)
    rules = [rule for rule in config.rules if rule.get("id") == "mylocaltool"]
    assert rules and rules[0]["process_names"] == ["mylocaltool.exe"]
    assert "mylocaltool" in config.get("guard.target_rule_ids", [])
    assert config.get("guard.enabled") is True
    assert config.get("guard.mode") == "guard"


def test_protect_process_reuses_builtin_rule(config: Config) -> None:
    ok, message, names = onboarding.protect_process(config, process_name="matlab.exe")
    assert ok, message
    assert names == ("MATLAB",)
    assert "matlab" in config.get("guard.target_rule_ids", [])
    count = len([rule for rule in config.rules if rule.get("id") == "matlab"])
    assert count == 1


def test_complete_onboarding_sets_compat_flags(config: Config) -> None:
    assert onboarding.complete_onboarding(config, "cleanup") is True
    reloaded = Config(str(config.path))
    assert reloaded.get("meta.onboarded") is True
    assert reloaded.get("meta.adaptive_prompt_done") is True
    assert reloaded.get("meta.welcome_notice_dismissed") is True
    assert reloaded.get("meta.onboarding_action") == "cleanup"


def test_threshold_terms_use_plain_language_and_keep_legacy_mapping() -> None:
    keys = {term.key for term in onboarding.THRESHOLD_TERMS}
    assert keys == {
        "monitor.alert_threshold_mb",
        "monitor.agent_limit_mb",
        "cleanup.schedule_idle_min",
        "monitor.scan_interval_sec",
    }
    for term in onboarding.THRESHOLD_TERMS:
        assert term.key in term.legacy
        assert "旧字段" in term.legacy
        assert term.plain and term.explanation
    text = onboarding.threshold_mapping_text()
    assert "monitor.alert_threshold_mb" in text
    assert "空闲多久后自动整理" in text


def test_welcome_cleanup_flow_uses_five_step_wizard(config: Config, qtbot) -> None:
    from app.ui.welcome_dialog import WelcomeDialog, should_show_welcome

    events: list[str] = []
    dialog = WelcomeDialog(config)
    qtbot.addWidget(dialog)
    dialog.actionRequested.connect(events.append)
    assert dialog.stack.count() == 5
    assert dialog.stack.currentIndex() == 0
    dialog.stack.setCurrentIndex(3)
    dialog.scene_buttons["development"].click()
    assert dialog.selected_scene == "development"
    dialog.stack.setCurrentIndex(4)
    dialog.btn_cleanup.click()
    assert dialog.chosen_action == "cleanup"
    assert events == ["cleanup"]
    assert config.get("meta.onboarded") is True
    assert config.get("meta.onboarding_version") == 2
    assert config.get("meta.onboarding_action") == "cleanup"
    assert should_show_welcome(config) is False
    assert Config(str(config.path)).get("scene.preset") == "balanced"


def test_welcome_protect_action_prefers_foreground_app(config: Config, qtbot, monkeypatch) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    monkeypatch.setattr(onboarding, "_foreground_name", lambda pid=0: ("matlab.exe", ""))
    dialog = WelcomeDialog(config)
    qtbot.addWidget(dialog)
    dialog.stack.setCurrentIndex(3)
    dialog.scene_buttons["simulation"].click()
    dialog.stack.setCurrentIndex(4)
    dialog.btn_protect.click()
    assert dialog.chosen_action == "protect"
    assert config.get("guard.enabled") is True
    assert "matlab" in config.get("guard.target_rule_ids", [])


def test_dashboard_simple_mode_and_guard_switch(main_window) -> None:
    config = main_window.config
    dash = main_window.dashboard
    assert onboarding.current_mode(config) == "simple"
    assert not dash.simple_panel.isHidden()
    assert dash.composition_card.isHidden()
    assert dash.trend_card.isHidden()
    assert dash.attribution_card.isHidden()
    assert dash.llm_card.isHidden()
    assert dash.onboarding_card.isHidden()

    dash.sw_simple_guard.toggle()
    assert config.get("guard.enabled") is True
    assert Config(str(config.path)).get("guard.enabled") is True

    assert onboarding.set_mode(config, "advanced") is True
    main_window._on_behavior_changed()
    assert dash.simple_panel.isHidden()
    assert not dash.composition_card.isHidden()
    assert not dash.trend_card.isHidden()
    assert not dash.attribution_card.isHidden()
    assert not dash.llm_card.isHidden()
    assert not dash.onboarding_card.isHidden()


def test_dashboard_simple_result_explains_cleanup(main_window) -> None:
    dash = main_window.dashboard
    dash._refresh_simple_result([{"ts": 1700000000.0, "freed": 256.0}])
    assert "256 MB" in dash.lbl_simple_result.text()
    dash._refresh_simple_result([{"ts": 1700000000.0, "freed": 0.0}])
    assert "没有释放" in dash.lbl_simple_result.text()


def test_settings_experience_mode_toggle_controls_visibility(config: Config, qtbot) -> None:
    from app.ui.settings import SettingsPage

    page = SettingsPage(config)
    qtbot.addWidget(page)
    if hasattr(page, "finish_deferred_now"):
        page.finish_deferred_now()
    assert page.seg_experience_mode.currentIndex() == 0
    monitor_card = page._cards_by_title["监控与告警"][0]
    assert monitor_card.isHidden()
    assert not page.simple_rules_notice.isHidden()

    page._on_experience_mode_changed(1)
    assert config.get("ui.experience_mode") == "advanced"
    assert not monitor_card.isHidden()
    assert page.simple_rules_notice.isHidden()

    page._on_experience_mode_changed(0)
    assert config.get("ui.experience_mode") == "simple"
    assert monitor_card.isHidden()
    assert not page.simple_rules_notice.isHidden()


def test_onboarding_and_simple_strings_are_localized_and_de_agent(config: Config, qtbot) -> None:
    from app.core import i18n
    from app.core.i18n_catalog_ui import UI_CATALOG

    keys = (
        "简单模式",
        "安全整理",
        "自动守护",
        "体验模式",
        "学习办公",
        "开发编程",
        "设计创作",
        "工程仿真",
        "游戏娱乐",
        "应用规则",
        "多久检查一次",
        "单个应用最多用多少",
        "空闲多久后自动整理",
    )
    for key in keys:
        entry = UI_CATALOG.get(key)
        assert entry, key
        assert entry["zh-TW"] and entry["en"] and entry["ja"]
        assert entry["en"] != key or key in ("正常",)

    from app.core.scanner import AgentScanner
    from app.ui.dashboard import DashboardPage
    from app.ui.welcome_dialog import WelcomeDialog

    dialog = WelcomeDialog(config)
    qtbot.addWidget(dialog)
    visible_text = " ".join(label.text() for label in dialog.findChildren(type(dialog.lbl_step)))
    assert "AI Agent" not in visible_text
    assert "展开 Agent" not in visible_text

    dashboard = DashboardPage(config, AgentScanner(config))
    qtbot.addWidget(dashboard)
    dash_text = " ".join(label.text() for label in dashboard.findChildren(type(dialog.lbl_step)))
    assert "展开 Agent" not in dash_text
    assert "Agent 私有" not in dash_text
    i18n.set_language("zh-CN")
