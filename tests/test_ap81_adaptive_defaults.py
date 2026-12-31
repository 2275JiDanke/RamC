"""AP81（v0.68.0）：自适应默认值 —— 硬件探测、8/16/32/64 GB 矩阵、一键采用/恢复/回滚。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import adaptive, i18n, policy
from app.core.config import Config
from app.core.config.schema import DEFAULTS, SPECS, coerce_value

ROOT = Path(__file__).resolve().parents[1]


def _profile(
    memory_gb: float,
    disk: str = adaptive.DISK_SSD,
    laptop: bool = False,
    battery: bool = False,
) -> adaptive.HardwareProfile:
    return adaptive.HardwareProfile(
        memory_gb=memory_gb,
        disk_type=disk,
        is_laptop=laptop,
        on_battery=battery,
    )


@pytest.mark.parametrize(
    "gb, expected",
    [
        (4.0, 8),
        (7.8, 8),
        (8.0, 8),
        (12.0, 8),
        (12.1, 16),
        (15.6, 16),
        (16.0, 16),
        (24.0, 16),
        (24.1, 32),
        (31.2, 32),
        (32.0, 32),
        (48.0, 32),
        (48.1, 64),
        (62.0, 64),
        (64.0, 64),
    ],
)
def test_memory_tier_boundaries(gb: float, expected: int) -> None:
    assert adaptive.memory_tier(gb) == expected


def test_factory_values_match_schema_defaults() -> None:
    for key, value in adaptive.FACTORY_VALUES.items():
        assert key in SPECS, key
        section, name = key.split(".")
        assert DEFAULTS[section][name] == value, key
    for key in adaptive.ADAPTIVE_KEYS:
        assert key in adaptive.FACTORY_VALUES, key


@pytest.mark.parametrize("tier", adaptive.MEMORY_TIERS)
def test_tier_matrix_values_are_schema_valid_and_sensible(tier: int) -> None:
    rec = adaptive.recommend(_profile(float(tier)))
    values = rec.values
    assert rec.tier_gb == tier
    # 推荐值必须能被 schema 原样接受（不越界、不被夹取）
    for key, value in values.items():
        assert key in SPECS, key
        assert coerce_value(key, value) == value, key
    assert values["monitor.agent_limit_mb"] <= values["monitor.alert_threshold_mb"]
    assert values["cleanup.min_process_memory_mb"] >= 32
    assert 1 <= rec.schedule_frequency <= 2
    # 不自动开启定时清理：推荐范围里没有开关键
    assert "cleanup.schedule_enabled" not in values


def test_matrix_scales_with_memory_tier() -> None:
    recs = {
        tier: adaptive.recommend(_profile(float(tier))).values for tier in adaptive.MEMORY_TIERS
    }
    alerts = [recs[t]["monitor.alert_threshold_mb"] for t in adaptive.MEMORY_TIERS]
    limits = [recs[t]["monitor.agent_limit_mb"] for t in adaptive.MEMORY_TIERS]
    assert alerts == sorted(alerts) and len(set(alerts)) == 4
    assert limits == sorted(limits) and len(set(limits)) == 4
    # 8 GB 档比 16 GB 更保守：阈值更低、扫描更慢、小进程阈值更低
    assert recs[8]["monitor.alert_threshold_mb"] < recs[16]["monitor.alert_threshold_mb"]
    assert recs[8]["monitor.scan_interval_sec"] > recs[16]["monitor.scan_interval_sec"]
    assert recs[8]["cleanup.min_process_memory_mb"] < recs[16]["cleanup.min_process_memory_mb"]
    # 64 GB 不必高频扫描，定时频率降到每天一次
    assert recs[64]["monitor.scan_interval_sec"] == 10
    assert len(recs[64]["cleanup.schedule_times"]) == 1
    assert len(recs[8]["cleanup.schedule_times"]) == 2


def test_hdd_and_battery_modifiers_relax_intervals() -> None:
    base = adaptive.recommend(_profile(16.0))
    hdd = adaptive.recommend(_profile(16.0, disk=adaptive.DISK_HDD))
    battery = adaptive.recommend(_profile(16.0, laptop=True, battery=True))
    both = adaptive.recommend(_profile(16.0, disk=adaptive.DISK_HDD, laptop=True, battery=True))

    assert "hdd" not in base.modifiers
    assert hdd.modifiers == ("hdd",)
    assert hdd.values["monitor.scan_interval_sec"] > base.values["monitor.scan_interval_sec"]
    assert (
        hdd.values["cleanup.schedule_cooldown_min"] > base.values["cleanup.schedule_cooldown_min"]
    )
    assert hdd.values["cleanup.schedule_idle_min"] > base.values["cleanup.schedule_idle_min"]

    assert battery.modifiers == ("battery",)
    assert battery.values["monitor.scan_interval_sec"] > base.values["monitor.scan_interval_sec"]
    assert battery.values["cleanup.schedule_skip_on_battery"] is True
    assert (
        battery.values["cleanup.schedule_cooldown_min"]
        > base.values["cleanup.schedule_cooldown_min"]
    )

    assert both.modifiers == ("hdd", "battery")
    assert both.values["monitor.scan_interval_sec"] > hdd.values["monitor.scan_interval_sec"]
    assert both.values["monitor.scan_interval_sec"] <= 120
    assert both.values["cleanup.schedule_cooldown_min"] <= 720
    # 台式机不写电池相关推荐
    assert "cleanup.schedule_skip_on_battery" not in base.values


def test_unknown_disk_does_not_apply_hdd_penalty() -> None:
    unknown = adaptive.recommend(_profile(32.0, disk=adaptive.DISK_UNKNOWN))
    ssd = adaptive.recommend(_profile(32.0, disk=adaptive.DISK_SSD))
    assert unknown.values == ssd.values
    assert unknown.modifiers == ()


def test_detect_profile_uses_injected_probes_and_battery_guard() -> None:
    profile = adaptive.detect_profile(
        memory_bytes=16 * 1024**3,
        disk_type=adaptive.DISK_HDD,
        is_laptop=True,
        on_battery=True,
    )
    assert profile.tier_gb == 16
    assert profile.disk_type == adaptive.DISK_HDD
    assert profile.on_battery is True
    # 非笔记本即使传入 on_battery 也归一为 False
    desktop = adaptive.HardwareProfile(
        memory_gb=16, disk_type="weird", is_laptop=False, on_battery=True
    )
    normalized = desktop.normalized()
    assert normalized.on_battery is False
    assert normalized.disk_type == adaptive.DISK_UNKNOWN


def test_detect_disk_type_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adaptive.sys, "platform", "linux")
    assert adaptive.detect_disk_type() in (
        adaptive.DISK_SSD,
        adaptive.DISK_HDD,
        adaptive.DISK_UNKNOWN,
    )


def test_build_recommendation_without_injection_returns_valid_matrix() -> None:
    rec = adaptive.build_recommendation()
    assert rec.tier_gb in adaptive.MEMORY_TIERS
    assert "monitor.alert_threshold_mb" in rec.values


def test_apply_recommended_8gb_persists_and_marks_prompt(config: Config) -> None:
    rec = adaptive.recommend(_profile(8.0, disk=adaptive.DISK_SSD))
    result = adaptive.apply_defaults(config, "recommended", rec, dismiss_prompt=True)
    assert result.ok
    assert result.mode == "recommended"
    assert result.changed
    assert result.skipped_managed == ()
    for key, value in rec.values.items():
        assert config.get(key) == value, key
    assert config.get("scene.preset") == "custom"
    assert config.get("meta.adaptive_prompt_done") is True
    assert config.get("meta.onboarded") is True
    assert config.get("cleanup.schedule_enabled") is False
    reloaded = Config(str(config.path))
    assert reloaded.get("monitor.alert_threshold_mb") == 512
    assert reloaded.get("monitor.scan_interval_sec") == 8
    assert reloaded.get("cleanup.schedule_times") == ["10:00", "21:00"]
    assert reloaded.get("meta.adaptive_prompt_done") is True


def test_apply_recommended_16gb_maps_to_balanced_preset(config: Config) -> None:
    rec = adaptive.recommend(_profile(16.0))
    result = adaptive.apply_defaults(config, "recommended", rec)
    assert result.ok
    assert result.preset == "balanced"
    assert config.get("scene.preset") == "balanced"
    assert config.get("monitor.agent_limit_mb") == 640
    assert config.get("cleanup.schedule_times") == ["10:00", "21:00"]


def test_restore_factory_defaults_and_classify(config: Config) -> None:
    rec = adaptive.recommend(_profile(8.0))
    assert adaptive.apply_defaults(config, "recommended", rec).ok
    assert adaptive.classify(config, rec) == "recommended"

    restored = adaptive.apply_defaults(config, "factory")
    assert restored.ok
    assert restored.mode == "factory"
    for key, value in adaptive.FACTORY_VALUES.items():
        assert config.get(key) == value, key
    assert config.get("scene.preset") == "balanced"
    assert adaptive.classify(config, rec) == "factory"

    config.set("monitor.scan_interval_sec", 17)
    assert adaptive.classify(config, rec) == "custom"


def test_apply_skips_enterprise_managed_keys(tmp_path: Path) -> None:
    payload = {
        "schema": policy.POLICY_SCHEMA,
        "version": policy.POLICY_VERSION,
        "organization": "Acme",
        "description": "policy test",
        "updated_at": "2026-12-20",
        "settings": {"monitor.scan_interval_sec": 15},
    }
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(payload), encoding="utf-8")
    cfg = Config(str(tmp_path / "config.json"), policy_path=policy_path)
    rec = adaptive.recommend(_profile(8.0))
    result = adaptive.apply_defaults(cfg, "recommended", rec)
    assert result.ok
    assert "monitor.scan_interval_sec" in result.skipped_managed
    assert cfg.get("monitor.scan_interval_sec") == 15
    assert cfg.get("monitor.alert_threshold_mb") == 512
    assert "企业策略" in result.message


def test_save_failure_rolls_back_all_values_and_prompt(config: Config) -> None:
    config.set("monitor.scan_interval_sec", 33)
    config.set("scene.preset", "saver")
    before_preset = config.get("scene.preset")
    before_scan = config.get("monitor.scan_interval_sec")
    original_save = config.save
    config.save = lambda: False  # type: ignore[method-assign]
    try:
        result = adaptive.apply_defaults(
            config,
            "recommended",
            adaptive.recommend(_profile(8.0)),
            dismiss_prompt=True,
        )
    finally:
        config.save = original_save
    assert result.ok is False
    assert config.get("monitor.scan_interval_sec") == before_scan
    assert config.get("monitor.alert_threshold_mb") == 800
    assert config.get("scene.preset") == before_preset
    assert config.get("meta.adaptive_prompt_done") is False
    assert config.get("meta.onboarded") is False


def test_dismiss_prompt_saves_choice_and_rolls_back_on_failure(config: Config) -> None:
    assert adaptive.dismiss_prompt(config) is True
    assert config.get("meta.adaptive_prompt_done") is True
    assert Config(str(config.path)).get("meta.adaptive_prompt_done") is True

    config2 = Config(str(config.path.with_name("config2.json")))
    assert config2.get("meta.adaptive_prompt_done") is False
    original_save = config2.save
    config2.save = lambda: False  # type: ignore[method-assign]
    try:
        assert adaptive.dismiss_prompt(config2) is False
    finally:
        config2.save = original_save
    assert config2.get("meta.adaptive_prompt_done") is False


def test_apply_rejects_unknown_mode(config: Config) -> None:
    result = adaptive.apply_defaults(config, "turbo")
    assert result.ok is False
    assert "未知" in result.message


# ---------------------------------------------------------------------------
# 设置页 / 首启卡片 / 四语
# ---------------------------------------------------------------------------
def test_settings_adaptive_card_applies_and_restores(
    main_window, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adaptive, "detect_profile", lambda: _profile(16.0))
    page = main_window.settings_page
    assert hasattr(page, "btn_adaptive_apply")
    assert "16 GB" in page.lbl_adaptive_device.text()
    assert "640 MB" in page.lbl_adaptive_summary.text()
    assert "官方默认值" in page.lbl_adaptive_status.text()

    page.btn_adaptive_apply.click()
    assert config.get("monitor.agent_limit_mb") == 640
    assert config.get("monitor.alert_threshold_mb") == 800
    assert config.get("cleanup.schedule_times") == ["10:00", "21:00"]
    assert page._bound_widgets["monitor.agent_limit_mb"].value() == 640
    assert "推荐默认值" in page.lbl_adaptive_status.text()

    page.btn_adaptive_restore.click()
    assert config.get("monitor.agent_limit_mb") == 800
    assert config.get("cleanup.schedule_idle_min") == 0
    assert config.get("cleanup.schedule_times") == ["09:00"]
    assert page._bound_widgets["monitor.agent_limit_mb"].value() == 800
    assert "官方默认值" in page.lbl_adaptive_status.text()


def test_onboarding_adaptive_apply_applies_recommended_and_dismisses(
    main_window, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adaptive, "detect_profile", lambda: _profile(8.0))
    dash = main_window.dashboard
    dash._refresh_onboarding()
    assert not dash.onboarding_card.isHidden()
    assert not dash.onboard_adaptive_box.isHidden()
    dash._refresh_onboard_adaptive()
    assert "8 GB" in dash.lbl_onboard_adaptive_device.text()
    assert "512 MB" in dash.lbl_onboard_adaptive_summary.text()

    dash.btn_onboard_adaptive_apply.click()
    assert config.get("monitor.alert_threshold_mb") == 512
    assert config.get("monitor.agent_limit_mb") == 384
    assert config.get("cleanup.schedule_times") == ["10:00", "21:00"]
    assert config.get("meta.adaptive_prompt_done") is True
    assert config.get("meta.onboarded") is True
    assert dash.onboarding_card.isHidden()
    assert "推荐默认值" in main_window.settings_page.lbl_adaptive_status.text()


def test_onboarding_keep_defaults_does_not_touch_values(
    main_window, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adaptive, "detect_profile", lambda: _profile(8.0))
    dash = main_window.dashboard
    dash._refresh_onboarding()
    before = {key: config.get(key) for key in adaptive.ADAPTIVE_KEYS}
    dash.btn_onboard_adaptive_keep.click()
    assert config.get("meta.adaptive_prompt_done") is True
    assert config.get("meta.onboarded") is False
    assert dash.onboard_adaptive_box.isHidden()
    assert not dash.onboarding_card.isHidden()
    assert {key: config.get(key) for key in adaptive.ADAPTIVE_KEYS} == before
    assert Config(str(config.path)).get("meta.adaptive_prompt_done") is True


def test_adaptive_i18n_has_four_languages() -> None:
    from app.core.i18n_catalog_ui_v import ROW_COUNT, ROWS

    assert len(ROWS) == ROW_COUNT == 28
    kwargs = {
        "tier": "16",
        "disk": "SSD",
        "device": "Desktop",
        "alert": "800",
        "limit": "640",
        "acd": "120",
        "lcd": "900",
        "scan": "5",
        "minp": "50",
        "scd": "60",
        "freq": "2",
        "count": "3",
    }
    try:
        for locale, index in (("zh-TW", 1), ("en", 2), ("ja", 3)):
            i18n.set_language(locale)
            for row in ROWS:
                out = i18n.tr(row[0], **kwargs)
                assert out != row[0]
                assert out == row[index].format(**kwargs)
        i18n.set_language("en")
        assert i18n.tr("自适应默认") == "Adaptive defaults"
        assert i18n.tr("一键采用推荐") == "Apply recommended"
    finally:
        i18n.reset()
