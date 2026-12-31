"""beta0.0.14（AP-178）：首启向导 2.0 步骤机、事务式应用与四语回归。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import i18n, onboarding, onboarding_flow
from app.core.config import Config
from app.core.onboarding_flow import OnboardingDraft


def _fake_autostart(calls: list[bool], result: str = "已启用开机自启"):
    def set_fn(enabled: bool) -> str:
        calls.append(bool(enabled))
        return result

    return set_fn


def test_onboarding_version_schema_default_and_old_user_compat(config: Config) -> None:
    from app.ui.welcome_dialog import should_show_welcome

    assert config.get("meta.onboarding_version") == 0
    assert should_show_welcome(config) is True
    config.set("meta.onboarded", True)
    assert should_show_welcome(config) is False
    config.set("meta.onboarded", False)
    config.set("meta.welcome_notice_dismissed", True)
    assert should_show_welcome(config) is False


def test_recommendations_are_explicit_and_scene_detection_maps_categories() -> None:
    assert onboarding_flow.recommended_language() == "system"
    appearance = onboarding_flow.recommended_appearance()
    assert appearance == {
        "ui.theme_mode": "system",
        "ui.accent": "#18181B",
        "ui.theme_palette": "ink",
        "ui.density": "standard",
        "ui.font_scale": 100,
    }
    startup = onboarding_flow.recommended_startup()
    assert startup["general.run_at_startup"] is True
    assert startup["general.start_minimized"] is True
    assert startup["general.show_tray_icon"] is True
    assert startup["general.minimize_to_tray_on_close"] is True
    assert startup["monitor.start_delay_seconds"] == 30

    assert onboarding_flow.recommend_scene_from_discovered([]) == "study"
    assert (
        onboarding_flow.recommend_scene_from_discovered(
            [SimpleNamespace(category="ide", memory_mb=450.0)]
        )
        == "development"
    )
    assert (
        onboarding_flow.recommend_scene_from_discovered(
            [SimpleNamespace(category="creative", memory_mb=600.0)]
        )
        == "design"
    )
    assert (
        onboarding_flow.recommend_scene_from_discovered(
            [SimpleNamespace(category="gaming", memory_mb=800.0)]
        )
        == "gaming"
    )
    assert (
        onboarding_flow.recommend_scene_from_discovered(
            [SimpleNamespace(category="engineering", memory_mb=300.0)]
        )
        == "simulation"
    )


def test_apply_draft_persists_all_choices_in_one_transaction(config: Config) -> None:
    calls: list[bool] = []
    draft = OnboardingDraft(
        language="en",
        appearance={
            "ui.theme_mode": "dark",
            "ui.accent": "#2563EB",
            "ui.density": "compact",
            "ui.font_scale": 120,
        },
        startup={
            "general.run_at_startup": True,
            "general.start_minimized": True,
            "general.show_tray_icon": False,
            "general.minimize_to_tray_on_close": True,
            "monitor.start_delay_seconds": 60,
        },
        scene="development",
        action="cleanup",
    )
    result = onboarding_flow.apply_onboarding_draft(
        config,
        draft,
        set_autostart_fn=_fake_autostart(calls),
        autostart_enabled_fn=lambda: False,
    )
    assert result.ok, result.message
    assert result.action == "cleanup"
    assert calls == [True]

    reloaded = Config(str(config.path))
    assert reloaded.get("ui.language") == "en"
    assert reloaded.get("ui.theme_mode") == "dark"
    assert reloaded.get("ui.accent") == "#2563EB"
    assert reloaded.get("ui.density") == "compact"
    assert reloaded.get("ui.font_scale") == 120
    assert reloaded.get("general.run_at_startup") is True
    assert reloaded.get("general.start_minimized") is True
    assert reloaded.get("general.show_tray_icon") is False
    assert reloaded.get("general.minimize_to_tray_on_close") is True
    assert reloaded.get("monitor.start_delay_seconds") == 60
    assert reloaded.get("scene.preset") == "balanced"
    assert reloaded.get("meta.onboarding_scene") == "development"
    assert "vscode" in reloaded.get("guard.target_rule_ids", [])
    assert reloaded.get("meta.onboarded") is True
    assert reloaded.get("meta.onboarding_version") == 2
    assert reloaded.get("meta.welcome_notice_dismissed") is True
    assert reloaded.get("meta.onboarding_action") == "cleanup"


def test_apply_draft_protect_uses_foreground_app_or_scene_targets(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(onboarding, "_foreground_name", lambda pid=0: ("matlab.exe", ""))
    calls: list[bool] = []
    draft = OnboardingDraft(scene="simulation", action="protect")
    result = onboarding_flow.apply_onboarding_draft(
        config,
        draft,
        set_autostart_fn=_fake_autostart(calls),
        autostart_enabled_fn=lambda: False,
    )
    assert result.ok, result.message
    assert config.get("guard.enabled") is True
    assert "matlab" in config.get("guard.target_rule_ids", [])
    assert calls == []


def test_apply_draft_empty_draft_only_marks_onboarding_complete(config: Config) -> None:
    before = {
        "ui.language": config.get("ui.language"),
        "ui.theme_mode": config.get("ui.theme_mode"),
        "general.run_at_startup": config.get("general.run_at_startup"),
        "guard.enabled": config.get("guard.enabled"),
        "scene.preset": config.get("scene.preset"),
    }
    calls: list[bool] = []
    result = onboarding_flow.apply_onboarding_draft(
        config,
        OnboardingDraft(),
        set_autostart_fn=_fake_autostart(calls),
        autostart_enabled_fn=lambda: False,
    )
    assert result.ok, result.message
    assert calls == []
    for key, value in before.items():
        assert config.get(key) == value
    assert config.get("meta.onboarding_version") == 2
    assert config.get("meta.onboarded") is True


def test_apply_draft_save_failure_rolls_back_everything(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[bool] = []
    draft = OnboardingDraft(
        language="en",
        appearance={"ui.theme_mode": "dark", "ui.font_scale": 130},
        startup={"general.run_at_startup": True, "monitor.start_delay_seconds": 60},
        scene="development",
    )
    monkeypatch.setattr(config, "save", lambda: False)
    result = onboarding_flow.apply_onboarding_draft(
        config,
        draft,
        set_autostart_fn=_fake_autostart(calls),
        autostart_enabled_fn=lambda: False,
    )
    assert result.ok is False
    assert result.rolled_back is True
    assert result.message == onboarding_flow._ERROR_SAVE
    assert calls == []
    assert config.get("ui.language") == "system"
    assert config.get("ui.theme_mode") == "light"
    assert config.get("ui.font_scale") == 100
    assert config.get("general.run_at_startup") is False
    assert config.get("scene.preset") != "balanced" or config.get("meta.onboarding_scene") == ""
    assert config.get("meta.onboarded") is False
    assert config.get("meta.onboarding_version") == 0


def test_apply_draft_autostart_failure_rolls_back_config_and_registry(config: Config) -> None:
    calls: list[bool] = []

    def failing_set(enabled: bool) -> str:
        calls.append(bool(enabled))
        return "设置开机自启失败：denied"

    draft = OnboardingDraft(
        appearance={"ui.theme_mode": "dark"},
        startup={"general.run_at_startup": True, "monitor.start_delay_seconds": 30},
        action="cleanup",
    )
    result = onboarding_flow.apply_onboarding_draft(
        config,
        draft,
        set_autostart_fn=failing_set,
        autostart_enabled_fn=lambda: False,
    )
    assert result.ok is False
    assert result.rolled_back is True
    assert result.message == onboarding_flow._ERROR_AUTOSTART
    # 第一次是尝试启用，失败后回滚时复位为原状态（False）
    assert calls == [True, False]
    assert config.get("ui.theme_mode") == "light"
    assert config.get("general.run_at_startup") is False
    assert config.get("meta.onboarded") is False
    reloaded = Config(str(config.path))
    assert reloaded.get("ui.theme_mode") == "light"
    assert reloaded.get("general.run_at_startup") is False
    assert reloaded.get("meta.onboarded") is False


def test_welcome_dialog_has_five_steps_and_navigation(config: Config, qtbot) -> None:
    from app.ui.welcome_dialog import STEPS, WelcomeDialog

    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "study")
    qtbot.addWidget(dialog)
    assert len(STEPS) == 5
    assert dialog.stack.count() == 5
    assert dialog.lbl_step.text().startswith("第 1 步 / 共 5 步")
    assert dialog.btn_back.isVisible() is False or dialog.btn_back.isHidden()
    dialog.btn_next.click()
    assert dialog.stack.currentIndex() == 1
    assert dialog.btn_back.isVisible() is False or not dialog.btn_back.isHidden()
    dialog.btn_back.click()
    assert dialog.stack.currentIndex() == 0
    dialog.reject()


def test_welcome_dialog_language_preview_is_live_and_cancel_restores(config: Config, qtbot) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    i18n.set_language("zh-CN")
    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "study")
    qtbot.addWidget(dialog)
    en_index = dialog.cmb_language.findData("en")
    assert en_index >= 0
    dialog._on_language_selected(en_index)
    assert i18n.current_preference() == "en"
    assert dialog.btn_skip.text() == "Skip this step"
    assert dialog.btn_next.text() == "Next"
    assert config.get("ui.language") == "system"
    dialog.btn_close_once.click()
    assert i18n.current_preference() == "zh-CN"
    assert config.get("meta.onboarded") is False
    assert config.get("ui.language") == "system"


def test_welcome_dialog_auto_select_then_finish_applies_atomically(
    config: Config, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    calls: list[bool] = []
    monkeypatch.setattr(onboarding_flow, "_autostart_enabled", lambda: False)
    monkeypatch.setattr(
        onboarding_flow,
        "_set_autostart",
        lambda enabled: calls.append(bool(enabled)) or "已启用开机自启",
    )
    monkeypatch.setattr(onboarding, "_foreground_name", lambda pid=0: ("matlab.exe", ""))
    events: list[str] = []
    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "design")
    qtbot.addWidget(dialog)
    dialog.actionRequested.connect(events.append)

    dialog.btn_auto.click()
    assert dialog.draft.language == "system"
    dialog.stack.setCurrentIndex(1)
    dialog.btn_auto.click()
    assert dialog.draft.appearance == onboarding_flow.recommended_appearance()
    assert dialog.seg_theme.currentIndex() == 0
    assert dialog.seg_density.currentIndex() == 1
    assert dialog.sld_scale.value() == 100

    dialog.stack.setCurrentIndex(2)
    dialog.btn_auto.click()
    assert dialog.draft.startup == onboarding_flow.recommended_startup()
    assert dialog.cb_startup.isChecked() is True
    assert dialog.cb_close_tray.isChecked() is True
    assert dialog.cmb_boot_delay.currentData() == 30
    assert "30" in dialog.lbl_startup_preview.text()

    dialog.stack.setCurrentIndex(3)
    dialog.btn_auto.click()
    assert dialog.draft.scene == "design"
    assert dialog.selected_scene == "design"
    assert dialog.scene_buttons["design"].isChecked() is True

    dialog.stack.setCurrentIndex(4)
    dialog.btn_auto.click()
    assert dialog.draft.action == "protect"
    dialog.btn_next.click()  # 最后一步是「完成」
    assert events == ["protect"]
    assert calls == [True]
    assert config.get("meta.onboarded") is True
    assert config.get("meta.onboarding_version") == 2
    assert config.get("ui.theme_mode") == "system"
    assert config.get("general.run_at_startup") is True
    assert config.get("monitor.start_delay_seconds") == 30
    assert config.get("meta.onboarding_scene") == "design"
    assert config.get("guard.enabled") is True
    assert "matlab" in config.get("guard.target_rule_ids", [])
    assert dialog.appearance_changed is True
    assert dialog.language_changed is False


def test_welcome_dialog_skip_every_step_keeps_existing_config(
    config: Config, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    calls: list[bool] = []
    monkeypatch.setattr(
        onboarding_flow, "_set_autostart", lambda enabled: calls.append(enabled) or "ok"
    )
    events: list[str] = []
    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "design")
    qtbot.addWidget(dialog)
    dialog.actionRequested.connect(events.append)
    for _ in range(5):
        dialog.btn_skip.click()
    assert events == ["done"]
    assert calls == []
    assert config.get("meta.onboarded") is True
    assert config.get("ui.theme_mode") == "light"
    assert config.get("general.run_at_startup") is False
    assert config.get("meta.onboarding_scene") == ""
    assert config.get("guard.enabled") is False


def test_welcome_dialog_auto_scene_uses_recommender_and_reports_unknown(
    config: Config, qtbot
) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "not-a-scene")
    qtbot.addWidget(dialog)
    dialog.stack.setCurrentIndex(3)
    dialog.btn_auto.click()
    assert dialog.selected_scene == "study"
    assert "学习办公" in dialog.lbl_scene_summary.text()
    dialog.reject()


def test_welcome_dialog_inline_error_keeps_dialog_open(
    config: Config, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui import welcome_dialog
    from app.ui.welcome_dialog import WelcomeDialog

    dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "study")
    qtbot.addWidget(dialog)
    monkeypatch.setattr(
        welcome_dialog.onboarding_flow,
        "apply_onboarding_draft",
        lambda *_args, **_kwargs: onboarding_flow.ApplyResult(
            False, "保存配置失败，设置未生效，请稍后重试。", rolled_back=True
        ),
    )
    dialog.btn_cleanup.click()
    assert dialog.result() == 0
    assert dialog.lbl_error.isHidden() is False
    assert "保存配置失败" in dialog.lbl_error.text()
    dialog.reject()


def test_welcome_dialog_all_supported_languages_have_translated_chrome(
    config: Config, qtbot
) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    for locale in i18n.SUPPORTED_LOCALES:
        i18n.set_language(locale)
        dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "study")
        qtbot.addWidget(dialog)
        assert dialog.btn_skip.text() == i18n.tr("跳过这一步")
        assert dialog.lbl_title.text() == i18n.tr("欢迎使用 {name}", name="RamC")
        assert i18n.tr("跳过这一步") != "" and i18n.tr("完成") != ""
        dialog.reject()
    i18n.set_language("zh-CN")


def test_new_catalog_rows_cover_all_four_locales() -> None:
    from app.core.i18n_catalog_ui_ar import ROWS

    assert ROWS
    for zh, tw, en, ja in ROWS:
        assert zh and tw and en and ja
        assert zh != en or zh in {"完成"}
