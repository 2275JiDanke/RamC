"""scene_policy_text.py - AP82 场景策略与规则可视化的四语统一文案。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

from ..core import i18n, scene_policy, scene_presets
from ..core.presence import Presence


@dataclass(frozen=True)
class RuleLine:
    key: str
    text: str
    blocked: bool


def status_text(config: Any, active: bool = False) -> str:
    """设置页「场景策略」状态行。"""
    state = scene_policy.armed_state(config)
    if state is None:
        return i18n.tr("尚未准备进入场景：自动避让照常生效，手动清理始终可用")
    kind = str(state.get("kind", ""))
    scene_name = i18n.tr(scene_policy.KIND_LABELS.get(kind, kind))
    preset = scene_presets.get_preset(str(state.get("preset", "")))
    preset_name = i18n.tr(preset.name) if preset is not None else "—"
    if bool(state.get("seen_active", False)):
        if active:
            return i18n.tr(
                "{scene}进行中：自动路径已避让，场景结束后自动恢复原设置",
                scene=scene_name,
            )
        return i18n.tr("已准备进入{scene}：场景尚未被检测到，可随时恢复原设置", scene=scene_name)
    return i18n.tr(
        "已准备进入{scene}：已整理一次并切换为「{preset}」预设，场景开始后自动避让",
        scene=scene_name,
        preset=preset_name,
    )


def _current_text(
    key: str, presence: Presence, on_battery: bool
) -> str:
    if key == "lock":
        return (
            i18n.tr("当前：已锁屏")
            if presence.scene == scene_policy.SCENE_LOCKED
            else i18n.tr("当前：未锁屏")
        )
    if key == "battery":
        return i18n.tr("当前：电池供电") if on_battery else i18n.tr("当前：外接电源")
    if key == "presentation":
        if presence.scene == scene_policy.SCENE_FULLSCREEN:
            return i18n.tr("当前：全屏应用")
        if presence.scene == scene_policy.SCENE_PRESENTATION:
            return i18n.tr("当前：演示模式")
        return i18n.tr("当前：未演示或全屏")
    if presence.scene == scene_policy.SCENE_MEETING:
        return i18n.tr("当前：会议中")
    return i18n.tr("当前：未在会议")


def rule_lines(
    config: Any,
    presence: Optional[Presence] = None,
    on_battery: bool = False,
) -> List[RuleLine]:
    """把核心层规则状态映射成四语文本行，供设置页可视化。"""
    current = presence if presence is not None else Presence()
    titles = {
        "lock": i18n.tr("锁屏规则"),
        "battery": i18n.tr("电池规则"),
        "presentation": i18n.tr("演示 / 全屏规则"),
        "meeting": i18n.tr("会议规则"),
    }
    effects = {
        ("lock", True): i18n.tr("生效时暂停自动清理与告警避让"),
        ("lock", False): i18n.tr("关闭后锁屏仍会按原规则自动清理"),
        ("battery", True): i18n.tr("生效时跳过定时清理（手动仍可用）"),
        ("battery", False): i18n.tr("关闭后电池供电仍按定时计划清理"),
        ("presentation", True): i18n.tr("生效时暂停自动清理与告警避让"),
        ("presentation", False): i18n.tr("关闭后全屏或演示仍会按原规则自动清理"),
        ("meeting", True): i18n.tr("生效时暂停自动清理与告警避让"),
        ("meeting", False): i18n.tr("关闭后会议中仍会按原规则自动清理"),
    }
    lines: List[RuleLine] = []
    for status in scene_policy.scene_rules(config, current, bool(on_battery)):
        enabled_text = i18n.tr("已开启") if status.enabled else i18n.tr("已关闭")
        effect_text = effects[(status.key, status.enabled)]
        text = i18n.tr(
            "场景规则｜{title}：{state} · {current} · {effect}",
            title=titles[status.key],
            state=enabled_text,
            current=_current_text(status.key, current, bool(on_battery)),
            effect=effect_text,
        )
        lines.append(RuleLine(status.key, text, status.blocked))
    return lines


def kind_label(kind: str) -> str:
    return i18n.tr(scene_policy.KIND_LABELS.get(kind, kind))


def preset_name(kind: str) -> str:
    preset = scene_presets.get_preset(scene_policy.PRESET_FOR_KIND.get(kind, ""))
    return i18n.tr(preset.name) if preset is not None else "—"