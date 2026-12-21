"""scene_policy.py - 场景策略升级（v0.68.0，批次 AP82）。

把「进入游戏 / 会议前整理一次、结束后恢复」做成显式、可回滚的状态机：

  - 用户点「进入前整理一次」：程序先保存即将被场景预设改写的键原值，
    再套用对应预设（游戏 → gaming，会议 → focus），随后由主窗口执行一次
    用户主动触发的整理；不把这次整理算进自动路径。
  - 检测到匹配场景正在前台：只记录 seen_active，不清理、不弹告警；
    场景期间定时清理 / 空闲触发 / 告警自动回收全部避让。
  - 匹配场景结束：只把「当前值仍等于当时预设值」的键恢复到 before，
    场景期间用户主动改过的键保留用户值；企业策略托管的键跳过。
  - 所有写盘失败都全量回滚内存配置，状态机不留下半套值。

另提供两项 AP82 能力：
  - 前台 Agent 生成中只标记不清理：按前台 PID 归属 + 本 Agent CPU 活跃判断，
    写入 AgentStatus.cleanup_mark，供自动路径跳过与界面标记；
  - 锁屏 / 电池 / 演示 / 会议规则可视化：返回每条规则的启用、当前触发与
    是否拦住自动路径的状态，供设置页渲染。
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import scene_presets
from .presence import (
    SCENE_FULLSCREEN,
    SCENE_LOCKED,
    SCENE_MEETING,
    SCENE_NONE,
    SCENE_PRESENTATION,
    Presence,
)

KIND_GAMING = "gaming"
KIND_MEETING = "meeting"
KIND_ORDER: Tuple[str, ...] = (KIND_GAMING, KIND_MEETING)
KIND_LABELS: Dict[str, str] = {
    KIND_GAMING: "游戏 / 全屏",
    KIND_MEETING: "会议",
}
PRESET_FOR_KIND: Dict[str, str] = {
    KIND_GAMING: "gaming",
    KIND_MEETING: "focus",
}
SCENE_FOR_KIND: Dict[str, str] = {
    KIND_GAMING: SCENE_FULLSCREEN,
    KIND_MEETING: SCENE_MEETING,
}
# 场景预设会改写的全部键（focus / gaming 的并集 + scene.preset）
SNAPSHOT_KEYS: Tuple[str, ...] = tuple(
    sorted(
        {
            "scene.preset",
            *(
                key
                for preset in scene_presets.PRESETS
                if preset.key in PRESET_FOR_KIND.values()
                for key, _value in preset.values
            ),
        }
    )
)
# 生成中阈值兜底：配置缺省或异常时仍能保守判断「不空闲」
DEFAULT_GENERATING_CPU_PERCENT = 5.0
MARK_GENERATING = "generating"


@dataclass(frozen=True)
class PrepareResult:
    ok: bool
    kind: str
    preset: str = ""
    changed: Tuple[str, ...] = ()
    skipped_managed: Tuple[str, ...] = ()
    already_armed: bool = False
    message: str = ""


@dataclass(frozen=True)
class RestoreResult:
    ok: bool
    kind: str = ""
    changed: Tuple[str, ...] = ()
    kept_user: Tuple[str, ...] = ()
    skipped_managed: Tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class SceneEvent:
    event: str  # none / armed / entered / active / restored / restore_failed
    kind: str = ""
    restore: Optional[RestoreResult] = None


@dataclass(frozen=True)
class SceneRuleStatus:
    key: str  # lock / battery / presentation / meeting
    enabled: bool
    active: bool
    blocked: bool


def normalize_kind(kind: str) -> str:
    value = str(kind or "").strip()
    return value if value in PRESET_FOR_KIND else ""


def scene_matches(kind: str, presence: Optional[Presence]) -> bool:
    if presence is None:
        return False
    expected = SCENE_FOR_KIND.get(normalize_kind(kind), "")
    return bool(expected and presence.scene == expected)


def _validated_state(config: Any) -> Optional[Dict[str, Any]]:
    """读取并校验已保存的准备状态；损坏或缺失时返回 None（不抛异常）。"""
    kind = normalize_kind(str(config.get("meta.scene_armed", "") or ""))
    raw = config.get("meta.scene_restore_snapshot", {})
    if not kind or not isinstance(raw, dict):
        return None
    if raw.get("kind") != kind:
        return None
    before = raw.get("before")
    applied = raw.get("applied")
    if not isinstance(before, dict) or not isinstance(applied, dict):
        return None
    if set(before) != set(applied) or not before:
        return None
    allowed = set(SNAPSHOT_KEYS)
    if not set(before).issubset(allowed):
        return None
    if "scene.preset" not in before:
        return None
    return copy.deepcopy(raw)


def armed_state(config: Any) -> Optional[Dict[str, Any]]:
    """返回已校验准备的只读副本；没有准备时返回 None。"""
    return _validated_state(config)


def armed_kind(config: Any) -> str:
    state = _validated_state(config)
    return str(state["kind"]) if state else ""


def prepare_scene(
    config: Any,
    kind: str,
    *,
    now: Optional[float] = None,
) -> PrepareResult:
    """保存原值并套用场景预设；写盘失败全量回滚。"""
    normalized = normalize_kind(kind)
    if not normalized:
        return PrepareResult(False, "", message="未知的场景准备类型")
    current = _validated_state(config)
    if current is not None:
        if current["kind"] == normalized:
            return PrepareResult(
                True,
                normalized,
                preset=str(current.get("preset", "")),
                already_armed=True,
                message=f"已准备进入{KIND_LABELS[normalized]}，无需重复整理",
            )
        return PrepareResult(
            False,
            normalized,
            message=(
                f"当前已准备进入{KIND_LABELS.get(current['kind'], current['kind'])}，"
                "请先恢复原设置再切换"
            ),
        )
    preset_key = PRESET_FOR_KIND[normalized]
    preset = scene_presets.get_preset(preset_key)
    if preset is None:
        return PrepareResult(False, normalized, message="找不到对应的场景预设")

    target_values: Dict[str, Any] = dict(preset.values)
    target_values["scene.preset"] = preset_key

    before: Dict[str, Any] = {}
    applied: Dict[str, Any] = {}
    skipped: List[str] = []
    for key, value in target_values.items():
        if config.is_managed(key):
            skipped.append(key)
            continue
        before[key] = copy.deepcopy(config.get(key))
        applied[key] = copy.deepcopy(value)
        config.set(key, copy.deepcopy(value), autosave=False)

    snapshot = {
        "kind": normalized,
        "preset": preset_key,
        "before": before,
        "applied": applied,
        "seen_active": False,
        "prepared_ts": float(time.time() if now is None else now),
    }
    old_armed = config.get("meta.scene_armed", "")
    old_snapshot = copy.deepcopy(config.get("meta.scene_restore_snapshot", {}))
    config.set("meta.scene_armed", normalized, autosave=False)
    config.set("meta.scene_restore_snapshot", snapshot, autosave=False)

    if not config.save():
        for key in before:
            config.set(key, copy.deepcopy(before[key]), autosave=False)
        config.set("meta.scene_armed", old_armed, autosave=False)
        config.set(
            "meta.scene_restore_snapshot",
            copy.deepcopy(old_snapshot) if isinstance(old_snapshot, dict) else {},
            autosave=False,
        )
        return PrepareResult(False, normalized, message="保存配置失败，场景准备未生效")

    changed = tuple(
        key for key, value in applied.items() if before.get(key) != value
    )
    return PrepareResult(
        True,
        normalized,
        preset_key,
        changed,
        tuple(skipped),
        False,
        message=(
            f"已准备进入{KIND_LABELS[normalized]}：已切换到"
            f"「{preset.name}」预设并记录原设置"
        ),
    )


def restore_scene(config: Any) -> RestoreResult:
    """恢复进入场景前的设置；场景期间用户主动改过的键保留用户值。"""
    state = _validated_state(config)
    if state is None:
        return RestoreResult(False, message="当前没有待恢复的场景准备")
    kind = str(state["kind"])
    before: Dict[str, Any] = state["before"]
    applied: Dict[str, Any] = state["applied"]

    changed: List[str] = []
    kept_user: List[str] = []
    skipped: List[str] = []
    rollback: Dict[str, Any] = {}
    for key, before_value in before.items():
        if config.is_managed(key):
            skipped.append(key)
            continue
        current_value = config.get(key)
        if current_value == before_value:
            continue
        if current_value != applied.get(key):
            kept_user.append(key)
            continue
        rollback[key] = copy.deepcopy(current_value)
        config.set(key, copy.deepcopy(before_value), autosave=False)
        changed.append(key)

    old_armed = config.get("meta.scene_armed", "")
    old_snapshot = copy.deepcopy(config.get("meta.scene_restore_snapshot", {}))
    config.set("meta.scene_armed", "", autosave=False)
    config.set("meta.scene_restore_snapshot", {}, autosave=False)

    if not config.save():
        for key, value in rollback.items():
            config.set(key, value, autosave=False)
        config.set("meta.scene_armed", old_armed, autosave=False)
        config.set(
            "meta.scene_restore_snapshot",
            old_snapshot if isinstance(old_snapshot, dict) else {},
            autosave=False,
        )
        return RestoreResult(False, kind, message="保存配置失败，原设置未恢复")

    message = f"已恢复进入{KIND_LABELS.get(kind, kind)}前的设置"
    if kept_user:
        message += f"（保留你主动修改的 {len(kept_user)} 项）"
    if skipped:
        message += f"（{len(skipped)} 项由企业策略管理，保持策略值）"
    return RestoreResult(
        True,
        kind,
        tuple(changed),
        tuple(kept_user),
        tuple(skipped),
        message,
    )


def advance_presence(
    config: Any,
    presence: Optional[Presence],
    *,
    now: Optional[float] = None,
) -> SceneEvent:
    """推进场景状态：进入时标记 seen_active，结束后自动恢复原设置。

    只改记录，不执行任何清理；是否清理永远由主窗口与告警层按避让规则决定。
    """
    state = _validated_state(config)
    if state is None:
        return SceneEvent("none")
    kind = str(state["kind"])
    if not bool(state.get("seen_active", False)):
        if not scene_matches(kind, presence):
            return SceneEvent("armed", kind)
        snapshot = copy.deepcopy(state)
        snapshot["seen_active"] = True
        snapshot["active_since"] = float(time.time() if now is None else now)
        config.set("meta.scene_restore_snapshot", snapshot, autosave=False)
        # 尽量落盘；写盘失败不阻断恢复（内存里已标记，结束时仍会尝试恢复并提示）
        config.save()
        return SceneEvent("entered", kind)
    if scene_matches(kind, presence):
        return SceneEvent("active", kind)
    result = restore_scene(config)
    return SceneEvent("restored" if result.ok else "restore_failed", kind, result)


def generating_rule_ids(
    statuses: Any,
    presence: Optional[Presence],
    idle_cpu_max: float = DEFAULT_GENERATING_CPU_PERCENT,
) -> set[str]:
    """前台 Agent 正在生成（CPU 活跃）的规则 id 集合。

    只看 PID 归属与 CPU 活动，不读窗口标题或会话内容。阈值沿用「空闲」口径：
    高于 alert_idle_cpu_max 视为仍在活动，只标记、不自动清理。
    """
    if presence is None or presence.foreground_pid <= 0 or not statuses:
        return set()
    pid = int(presence.foreground_pid)
    try:
        threshold = max(0.0, float(idle_cpu_max))
    except (TypeError, ValueError):
        threshold = DEFAULT_GENERATING_CPU_PERCENT
    result: set[str] = set()
    for status in statuses:
        if not getattr(status, "running", False):
            continue
        processes = getattr(status, "processes", ()) or ()
        if not any(int(getattr(proc, "pid", 0) or 0) == pid for proc in processes):
            continue
        try:
            cpu = float(getattr(status, "cpu_percent", 0.0) or 0.0)
        except (TypeError, ValueError):
            cpu = 0.0
        if cpu > threshold:
            result.add(str(getattr(status, "rule_id", "") or ""))
    result.discard("")
    return result


def apply_generating_marks(
    statuses: Any,
    presence: Optional[Presence],
    idle_cpu_max: float = DEFAULT_GENERATING_CPU_PERCENT,
) -> set[str]:
    """按前台生成状态刷新每个 AgentStatus.cleanup_mark，返回被标记的规则 id。"""
    ids = generating_rule_ids(statuses, presence, idle_cpu_max)
    for status in statuses or ():
        mark = MARK_GENERATING if str(getattr(status, "rule_id", "")) in ids else ""
        if getattr(status, "cleanup_mark", "") != mark:
            status.cleanup_mark = mark
    return ids


def scene_rules(
    config: Any,
    presence: Optional[Presence] = None,
    on_battery: bool = False,
) -> Tuple[SceneRuleStatus, ...]:
    """锁屏 / 电池 / 演示（含全屏）/ 会议规则的当前状态，供设置页可视化。"""
    current = presence if presence is not None else Presence()
    lock_enabled = bool(config.get("cleanup.pause_when_locked", True))
    battery_enabled = bool(config.get("cleanup.schedule_skip_on_battery", True))
    presentation_enabled = bool(config.get("cleanup.pause_on_fullscreen", True))
    meeting_enabled = bool(config.get("cleanup.pause_on_meeting", True))

    locked = current.scene == SCENE_LOCKED
    meeting = current.scene == SCENE_MEETING
    presentation = current.scene in (SCENE_PRESENTATION, SCENE_FULLSCREEN)
    battery = bool(on_battery)
    return (
        SceneRuleStatus("lock", lock_enabled, locked, lock_enabled and locked),
        SceneRuleStatus("battery", battery_enabled, battery, battery_enabled and battery),
        SceneRuleStatus(
            "presentation", presentation_enabled, presentation,
            presentation_enabled and presentation,
        ),
        SceneRuleStatus("meeting", meeting_enabled, meeting, meeting_enabled and meeting),
    )


def current_scene_is_avoided(
    config: Any,
    presence: Optional[Presence],
) -> bool:
    """当前场景是否已被避让开关拦住（供状态条 / 测试快速判断）。"""
    if presence is None or not presence.active:
        return False
    if presence.scene == SCENE_LOCKED:
        return bool(config.get("cleanup.pause_when_locked", True))
    if presence.scene == SCENE_MEETING:
        return bool(config.get("cleanup.pause_on_meeting", True))
    if presence.scene in (SCENE_FULLSCREEN, SCENE_PRESENTATION):
        return bool(config.get("cleanup.pause_on_fullscreen", True))
    return presence.scene == SCENE_NONE