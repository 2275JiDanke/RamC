"""onboarding_flow.py - 首启向导 2.0 的草稿、自动推荐与事务式应用（beta0.0.14）。

界面层只负责收集选择到 ``OnboardingDraft``；真正写配置集中在 ``apply_onboarding_draft``：
  - 所有键先写入内存（autosave=False），最后只调用一次 ``config.save()``；
  - 任何一步写失败或保存失败都会恢复完整配置快照，不留下半截配置；
  - 开机自启注册表副作用在配置保存成功后应用，失败时回滚配置与注册表；
  - 回滚本身失败时返回明确提示，要求用户到设置页核对。

纯逻辑不依赖 Qt，便于单测覆盖回滚与推荐规则。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import autostart, i18n, onboarding, scene_presets

ONBOARDING_VERSION = 2
_MISSING = object()
_SECTION_KEYS: Tuple[str, ...] = ("ui", "general", "monitor", "scene", "guard", "meta", "agents")

SUPPORTED_APPEARANCE_KEYS: Tuple[str, ...] = (
    "ui.theme_mode",
    "ui.accent",
    "ui.theme_palette",
    "ui.density",
    "ui.font_scale",
)
SUPPORTED_STARTUP_KEYS: Tuple[str, ...] = (
    "general.run_at_startup",
    "general.start_minimized",
    "general.show_tray_icon",
    "general.minimize_to_tray_on_close",
    "monitor.start_delay_seconds",
)

_ERROR_SAVE = "保存配置失败，设置未生效，请稍后重试。"
_ERROR_MANAGED = "部分设置由企业策略管理，无法在向导中修改；设置未生效。"
_ERROR_AUTOSTART = "开机自启设置失败，已回滚向导更改。"
_ERROR_ROLLBACK = "回滚失败，请到设置页核对当前配置。"


@dataclass
class OnboardingDraft:
    """首启五步的暂存选择；None 表示该步跳过、保持现有配置。"""

    language: Optional[str] = None
    appearance: Optional[Dict[str, Any]] = None
    startup: Optional[Dict[str, Any]] = None
    scene: Optional[str] = None
    action: Optional[str] = None

    def clear(self, field_name: str) -> None:
        if field_name in {
            "language",
            "appearance",
            "startup",
            "scene",
            "action",
        }:
            setattr(self, field_name, None)


@dataclass
class ApplyResult:
    ok: bool
    message: str = ""
    rolled_back: bool = False
    rollback_failed: bool = False
    action: str = "done"
    changed_sections: Tuple[str, ...] = field(default_factory=tuple)


def recommended_language() -> str:
    """自动选择 = 跟随系统语言（写入偏好 system，由 i18n 解析实际语言）。"""
    return "system"


def recommended_appearance() -> Dict[str, Any]:
    """自动选择 = 跟随系统主题 + 墨白主色（紫色高亮点）+ 标准密度 + 100% 字号。"""
    return {
        "ui.theme_mode": "system",
        "ui.accent": "#18181B",
        "ui.theme_palette": "ink",
        "ui.density": "standard",
        "ui.font_scale": 100,
    }


def recommended_startup() -> Dict[str, Any]:
    """自动选择 = 推荐常驻配置（会在启动页明确列出将写入的值）。"""
    return {
        "general.run_at_startup": True,
        "general.start_minimized": True,
        "general.show_tray_icon": True,
        "general.minimize_to_tray_on_close": True,
        "monitor.start_delay_seconds": 30,
    }


_CATEGORY_TO_SCENE: Dict[str, str] = {
    "ide": "development",
    "devops": "development",
    "agent": "development",
    "engineering": "simulation",
    "creative": "design",
    "gaming": "gaming",
    "office": "study",
    "browser": "study",
    "communication": "study",
    "storage": "study",
    "media": "study",
    "other": "study",
}

_SCENE_PRIORITY: Tuple[str, ...] = (
    "development",
    "simulation",
    "design",
    "gaming",
    "study",
)


def recommend_scene_from_discovered(items: Iterable[Any]) -> str:
    """根据发现结果推荐场景；没有任何线索时回退「学习办公」。"""
    scores: Dict[str, float] = {}
    for item in items:
        category = str(getattr(item, "category", "") or "").strip().lower()
        scene = _CATEGORY_TO_SCENE.get(category, "study")
        try:
            memory_mb = float(getattr(item, "memory_mb", 0.0) or 0.0)
        except (TypeError, ValueError):
            memory_mb = 0.0
        weight = max(1.0, memory_mb / 100.0)
        scores[scene] = scores.get(scene, 0.0) + weight
    if not scores:
        return "study"
    best = max(scores.values())
    for scene in _SCENE_PRIORITY:
        if scores.get(scene, 0.0) == best:
            return scene
    return "study"


def recommend_scene_for_config(config: Any) -> str:
    """基于本机发现结果（优先 24h 缓存，缺失时做一次只读已安装扫描）推荐场景。"""
    try:
        from . import app_discovery

        cached = app_discovery.load_cached_result(config)
        if cached is not None and cached.items:
            return recommend_scene_from_discovered(cached.items)
        installed = app_discovery.collect_installed_apps()
        result = app_discovery.scan_apps(
            config,
            process_samples=[],
            installed_apps=installed,
            peak_threshold_mb=10_000.0,
            current_threshold_mb=10_000.0,
            max_items=120,
        )
        return recommend_scene_from_discovered(result.items)
    except Exception:  # noqa: BLE001 - 发现失败不能阻断首启向导
        return "study"


def _capture_sections(config: Any) -> Dict[str, Any]:
    raw = getattr(config, "data", None)
    if not isinstance(raw, dict):
        return {}
    return {name: copy.deepcopy(raw[name]) if name in raw else _MISSING for name in _SECTION_KEYS}


def _restore_sections(config: Any, snapshot: Dict[str, Any]) -> bool:
    raw = getattr(config, "data", None)
    if not isinstance(raw, dict) or not snapshot:
        return False
    for name, value in snapshot.items():
        if value is _MISSING:
            raw.pop(name, None)
        else:
            raw[name] = copy.deepcopy(value)
    return True


def _autostart_enabled() -> bool:
    try:
        return bool(autostart.registered_command())
    except Exception:  # noqa: BLE001 - 读取失败按未登记处理
        return False


def _set_autostart(enabled: bool) -> str:
    return autostart.set_autostart(enabled)


def _is_autostart_failure(note: str) -> bool:
    text = str(note or "")
    return "失败" in text or "error" in text.lower() or "denied" in text.lower()


def _apply_appearance(config: Any, values: Dict[str, Any]) -> bool:
    for key in SUPPORTED_APPEARANCE_KEYS:
        if key not in values:
            continue
        if not config.set(key, values[key], autosave=False):
            return False
    return True


def _apply_startup(config: Any, values: Dict[str, Any]) -> bool:
    for key in SUPPORTED_STARTUP_KEYS:
        if key not in values:
            continue
        if not config.set(key, values[key], autosave=False):
            return False
    return True


def _apply_scene(config: Any, scene_key: str) -> bool:
    spec = onboarding.scene_spec(scene_key)
    if spec is None:
        return False
    preset = scene_presets.get_preset(spec.preset)
    if preset is None:
        return False
    for key, value in preset.values:
        if not config.set(key, value, autosave=False):
            return False
    if not config.set("scene.preset", spec.preset, autosave=False):
        return False
    known = {
        str(rule.get("id", "")) for rule in getattr(config, "rules", []) if str(rule.get("id", ""))
    }
    targets = [rule_id for rule_id in spec.rule_ids if rule_id in known]
    if targets:
        current = [str(item) for item in config.get("guard.target_rule_ids", []) or []]
        merged = list(dict.fromkeys([*current, *targets]))
        if not config.set("guard.target_rule_ids", merged, autosave=False):
            return False
    return bool(config.set("meta.onboarding_scene", spec.key, autosave=False))


def apply_onboarding_draft(
    config: Any,
    draft: OnboardingDraft,
    *,
    set_autostart_fn: Optional[Callable[[bool], str]] = None,
    autostart_enabled_fn: Optional[Callable[[], bool]] = None,
) -> ApplyResult:
    """事务式应用向导草稿：一次落盘、失败完整回滚，再处理开机自启副作用。"""
    snapshot = _capture_sections(config)
    action = str(draft.action or "done")
    if action not in ("protect", "cleanup", "done"):
        action = "done"

    def rollback_memory() -> bool:
        return _restore_sections(config, snapshot)

    # 1) 所有配置改动先写内存，不触发落盘
    if draft.language is not None:
        if str(draft.language) not in i18n.LANGUAGE_CHOICES:
            rollback_memory()
            return ApplyResult(False, _ERROR_SAVE, rolled_back=True, action=action)
        if not config.set("ui.language", i18n.normalize_preference(draft.language), autosave=False):
            rollback_memory()
            return ApplyResult(False, _ERROR_MANAGED, rolled_back=True, action=action)

    if draft.appearance is not None and not _apply_appearance(config, draft.appearance):
        rollback_memory()
        return ApplyResult(False, _ERROR_MANAGED, rolled_back=True, action=action)

    if draft.startup is not None and not _apply_startup(config, draft.startup):
        rollback_memory()
        return ApplyResult(False, _ERROR_MANAGED, rolled_back=True, action=action)

    if draft.scene is not None and not _apply_scene(config, draft.scene):
        rollback_memory()
        return ApplyResult(False, _ERROR_SAVE, rolled_back=True, action=action)

    if action == "protect":
        ok, _message, _names = onboarding.protect_process(
            config, scene_key=str(draft.scene or ""), save=False
        )
        if not ok:
            rollback_memory()
            return ApplyResult(False, _ERROR_MANAGED, rolled_back=True, action=action)

    if not onboarding.complete_onboarding(config, action, autosave=False):
        rollback_memory()
        return ApplyResult(False, _ERROR_SAVE, rolled_back=True, action=action)

    # 2) 单次落盘；失败恢复整份内存快照（磁盘尚未变化）
    try:
        saved = bool(config.save())
    except Exception:  # noqa: BLE001 - 保存异常同样回滚
        saved = False
    if not saved:
        rollback_memory()
        return ApplyResult(False, _ERROR_SAVE, rolled_back=True, action=action)

    # 3) 开机自启注册表副作用：保存成功后应用，失败则回滚配置并尽量复位注册表
    if draft.startup is not None and "general.run_at_startup" in draft.startup:
        desired = bool(config.get("general.run_at_startup", False))
        was_enabled_fn = autostart_enabled_fn or _autostart_enabled
        set_fn = set_autostart_fn or _set_autostart
        previous_enabled = False
        try:
            previous_enabled = bool(was_enabled_fn())
        except Exception:  # noqa: BLE001
            previous_enabled = False
        failure = ""
        try:
            note = set_fn(desired)
            if _is_autostart_failure(note):
                failure = note
        except Exception as exc:  # noqa: BLE001
            failure = str(exc)
        if failure:
            rollback_memory()
            restored = False
            try:
                restored = bool(config.save())
            except Exception:  # noqa: BLE001
                restored = False
            if not restored:
                return ApplyResult(
                    False,
                    _ERROR_ROLLBACK,
                    rolled_back=False,
                    rollback_failed=True,
                    action=action,
                )
            registry_restored = True
            try:
                set_fn(previous_enabled)
            except Exception:  # noqa: BLE001
                registry_restored = False
            message = _ERROR_AUTOSTART if registry_restored else _ERROR_ROLLBACK
            return ApplyResult(
                False,
                message,
                rolled_back=True,
                rollback_failed=not registry_restored,
                action=action,
            )

    changed: List[str] = []
    if draft.language is not None:
        changed.append("ui.language")
    if draft.appearance is not None:
        changed.extend(k for k in draft.appearance if k in SUPPORTED_APPEARANCE_KEYS)
    if draft.startup is not None:
        changed.extend(k for k in draft.startup if k in SUPPORTED_STARTUP_KEYS)
    if draft.scene is not None:
        changed.append("meta.onboarding_scene")
    return ApplyResult(True, "", action=action, changed_sections=tuple(changed))


__all__: Sequence[str] = (
    "ApplyResult",
    "OnboardingDraft",
    "ONBOARDING_VERSION",
    "SUPPORTED_APPEARANCE_KEYS",
    "SUPPORTED_STARTUP_KEYS",
    "apply_onboarding_draft",
    "recommend_scene_for_config",
    "recommend_scene_from_discovered",
    "recommended_appearance",
    "recommended_language",
    "recommended_startup",
)
