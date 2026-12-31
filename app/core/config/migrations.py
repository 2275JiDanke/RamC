"""migrations.py - 配置版本迁移链。

规则：
  1. 每一步只做「上一步 → 下一步」的增量变换，函数名叫 migrate_vN；
  2. 所有变换必须是幂等的（旧配置被重复加载不能越迁越坏）；
  3. 实在无法识别的值一律回落到新默认值，不让程序起不来；
  4. 返回 changed 标记：为 True 时调用方应尽快落盘，避免每次都重复迁移。
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Tuple

from ...log import get_logger
from ..constants import CONFIG_VERSION
from .rules import DEFAULT_RULES

logger = get_logger("config.migrations")

# 已废弃的键：无论版本，加载时一律摘除，避免旧字段长期留在配置里
DEPRECATED_KEYS: Tuple[Tuple[str, str], ...] = (
    ("general", "single_instance"),  # 单实例改为恒定行为，不再可配
    ("cleanup", "skip_protected_processes"),  # 系统进程改为恒定跳过，不再可配
    ("ui", "accent_preset"),  # 主色预设标识从未被读取
    ("cleanup", "schedule_time"),  # v9 起由 schedule_times 列表取代
    ("meta", "schedule_last_date"),  # v9 起按「时段」记账，不再按天
)


def _safe_int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _migrate_v2(data: Dict[str, Any]) -> None:
    """v1 曾把 start_minimized 置为 true，导致启动后窗口与托盘都「看不见」。"""
    data.setdefault("general", {})["start_minimized"] = False


def _migrate_v3(data: Dict[str, Any]) -> None:
    """v3：界面改为令牌驱动（明暗模式 / 字体 / 字号 / 密度可调）。"""
    ui = data.setdefault("ui", {})
    ui.setdefault("theme_mode", "dark")
    ui.setdefault("accent", "#22D3EE")
    ui.setdefault("font_family", "")
    ui.setdefault("mono_family", "")
    ui.setdefault("font_scale", 100)
    ui.setdefault("show_animations", True)
    # 旧的「紧凑模式」布尔开关升级为三档密度
    legacy_compact = bool(ui.pop("compact_mode", False))
    ui.setdefault("density", "compact" if legacy_compact else "standard")
    ui.pop("theme", None)


def _migrate_v4(data: Dict[str, Any]) -> None:
    """v4：Standby 清理由两个并列开关合并为三态单选。

    旧逻辑是 `if clean_standby_list: 全量; elif clean_low_priority: 低优先级`，
    两个开关都打开时「仅低优先级」被静默忽略，用户以为在温和清理。
    注意：默认配置合并会先补出 standby_mode，所以要按旧键是否存在来判断。
    """
    cleanup = data.setdefault("cleanup", {})
    legacy_present = "clean_standby_list" in cleanup or "clean_low_priority_standby" in cleanup
    if legacy_present:
        if cleanup.get("clean_standby_list", True):
            cleanup["standby_mode"] = "all"
        elif cleanup.get("clean_low_priority_standby", True):
            cleanup["standby_mode"] = "low"
        else:
            cleanup["standby_mode"] = "off"
        cleanup.pop("clean_standby_list", None)
        cleanup.pop("clean_low_priority_standby", None)
    cleanup.setdefault("standby_mode", "all")


def _migrate_v5(data: Dict[str, Any]) -> None:
    """v5：清理历史搬去 history.jsonl，配置里不再保留 meta.history。

    真正的数据搬运由 Config 在调用迁移链之前完成（它才有机会写文件），
    这里只负责把残留键摘掉，保证配置干净、每次保存不必重写 120 条记录。
    """
    meta = data.get("meta")
    if isinstance(meta, dict):
        meta.pop("history", None)


def _migrate_v6(data: Dict[str, Any]) -> None:
    """v6：新增「一键优化跳过名单」。

    只做结构兜底：旧配置没有这个键时补空列表；已有值留给 schema.normalize()
    与 Config.cleanup_skip_ids() 去重、过滤失效规则 id。
    """
    cleanup = data.setdefault("cleanup", {})
    skip = cleanup.get("skip_rule_ids")
    if not isinstance(skip, list):
        cleanup["skip_rule_ids"] = []


def _migrate_v7(data: Dict[str, Any]) -> None:
    """v7：新增「定时清理」。

    只补结构，不替用户打开开关：旧版本用户升级后仍然是「不自动清理」，
    必须自己在设置里勾选——自动清内存这种动作不该由升级悄悄开启。
    """
    from ..schedule import DEFAULT_TIME, format_hhmm, parse_hhmm

    cleanup = data.setdefault("cleanup", {})
    cleanup.setdefault("schedule_enabled", False)
    parsed = parse_hhmm(str(cleanup.get("schedule_time", DEFAULT_TIME)))
    cleanup["schedule_time"] = DEFAULT_TIME if parsed is None else format_hhmm(parsed[0], parsed[1])
    cleanup.setdefault("schedule_idle_min", 0)
    cleanup.setdefault("schedule_cooldown_min", 60)
    cleanup.setdefault("schedule_quiet_only", True)

    meta = data.setdefault("meta", {})
    meta.setdefault("schedule_last_ts", 0.0)
    meta.setdefault("schedule_last_date", "")


def _migrate_v8(data: Dict[str, Any]) -> None:
    """v8：定时清理加两个条件（只在工作日、电池供电时跳过）。

    同样只补结构：
      - `schedule_weekdays_only` 默认 False——学生周末也可能想在 9 点清一次，
        不能因为升级就把周末的触发悄悄关掉；
      - `schedule_skip_on_battery` 默认 True——这是安全侧默认值，
        但对台式机没有影响（`is_on_battery()` 恒为 False），不会误伤。
    """
    cleanup = data.setdefault("cleanup", {})
    cleanup.setdefault("schedule_weekdays_only", False)
    cleanup.setdefault("schedule_skip_on_battery", True)


def _migrate_v9(data: Dict[str, Any]) -> None:
    """v9：定时清理支持一天多个时段。

    两处结构变化：
      - `cleanup.schedule_time`（单值）→ `cleanup.schedule_times`（列表）。
        旧值直接当成唯一时段，用户不需要重设；
      - `meta.schedule_last_date`（按天记账）→ `meta.schedule_last_slot`（按时段记账）。
        旧账本是日期，没法还原成「跑的是哪个时段」，所以升级后直接清空：
        最坏结果是升级当天多清一次，有 60 分钟冷却兜着，不会连清。
    """
    from ..schedule import DEFAULT_TIME, normalize_times

    cleanup = data.setdefault("cleanup", {})
    legacy = cleanup.pop("schedule_time", None)
    raw = cleanup.get("schedule_times")
    if not isinstance(raw, list) or not raw:
        raw = [legacy if isinstance(legacy, str) and legacy else DEFAULT_TIME]
    cleanup["schedule_times"] = normalize_times(raw) or [DEFAULT_TIME]

    meta = data.setdefault("meta", {})
    meta.pop("schedule_last_date", None)
    meta.setdefault("schedule_last_slot", "")


def _migrate_v10(data: Dict[str, Any]) -> None:
    """v10：新增 `meta.schedule_skip_date`（托盘「今天不再按点清理」）。

    只补结构，空串表示「没有跳过任何一天」——升级不该让用户今天的按点清理消失。
    """
    meta = data.setdefault("meta", {})
    meta.setdefault("schedule_skip_date", "")


def _migrate_v11(data: Dict[str, Any]) -> None:
    """v11：全局视觉升级为黑白灰「高级白」体系（AP45 / v0.63.0）。

    旧默认外观是「深色 + 极光青 #22D3EE」。只在这两个值都仍是旧默认时，
    自动切到新的「浅色 + 墨白 #18181B」；用户手动改过任一值的保留原选择，
    避免升级把个人配色冲掉。
    """
    ui = data.setdefault("ui", {})
    old_mode = str(ui.get("theme_mode", "dark"))
    old_accent = str(ui.get("accent", "#22D3EE")).strip().upper()
    if old_mode == "dark" and old_accent == "#22D3EE":
        ui["theme_mode"] = "light"
        ui["accent"] = "#18181B"
    ui.setdefault("theme_mode", "light")
    ui.setdefault("accent", "#18181B")


def _migrate_v12(data: Dict[str, Any]) -> None:
    """v12：通用受管应用与性能守护模式（beta0.0.3）。

    - 补齐 `guard` 配置段，默认关闭、保护任意受管应用；
    - 旧规则补 `category=agent`、`priority=0` 与应用级清理策略默认值；
    - 不迁移/不改写旧 `agents.rules` 键，保持旧配置与规则包兼容。
    """
    from dataclasses import asdict

    from .schema import GuardSettings

    guard = data.setdefault("guard", {})
    if isinstance(guard, dict):
        for key, value in asdict(GuardSettings()).items():
            guard.setdefault(key, value)
    agents = data.get("agents")
    if isinstance(agents, dict) and isinstance(agents.get("rules"), list):
        for rule in agents["rules"]:
            if not isinstance(rule, dict):
                continue
            rule.setdefault("category", "agent")
            rule.setdefault("priority", 0)
            rule.setdefault("auto_trim", False)
            rule.setdefault("trim_skip_foreground", True)
            rule.setdefault("trim_idle_sustain_sec", 60)


def _migrate_v13(data: Dict[str, Any]) -> None:
    """v13：默认主色从墨白 #18181B 升级为高饱和电光蓝 #2563EB（beta0.0.21）。

    只有仍停留在旧默认 #18181B 的配置才迁移；用户主动选过的其他主色保持不变。
    该默认在主色上已被 beta0.0.22 的 v14 回退为墨白，保留此步以维持迁移链完整。
    """
    ui = data.setdefault("ui", {})
    old_accent = str(ui.get("accent", "#18181B")).strip().upper()
    if old_accent in ("#18181B", "18181B"):
        ui["accent"] = "#2563EB"
    ui.setdefault("accent", "#2563EB")


def _migrate_v14(data: Dict[str, Any]) -> None:
    """v14：默认主色回退为墨白 #18181B，并回收 beta0.0.21 的电光蓝默认（beta0.0.22）。

    beta0.0.21 的蓝色默认是自动迁移写进去的，且预设里已移除电光蓝；这里把
    #2563EB 统一迁回墨白，避免老用户升级后仍停留在被否决的蓝色界面。
    其他自定义主色（紫 / 青 / 橙等）保持不变。
    """
    ui = data.setdefault("ui", {})
    old_accent = str(ui.get("accent", "#18181B")).strip().upper()
    if old_accent in ("#2563EB", "2563EB"):
        ui["accent"] = "#18181B"
    ui.setdefault("accent", "#18181B")


# 版本 N 对应「把数据从 N-1 升到 N」的函数
STEPS = {
    2: _migrate_v2,
    3: _migrate_v3,
    4: _migrate_v4,
    5: _migrate_v5,
    6: _migrate_v6,
    7: _migrate_v7,
    8: _migrate_v8,
    9: _migrate_v9,
    10: _migrate_v10,
    11: _migrate_v11,
    12: _migrate_v12,
    13: _migrate_v13,
    14: _migrate_v14,
}


def _repair_legacy(data: Dict[str, Any]) -> bool:
    """兜底修补：不看 version，只按「旧键是否存在」处理。

    为什么需要它：版本号不一定可信——手工改过配置、或旧构建写错版本，
    都会出现「version=3 但还留着 v2 的 compact_mode」这种组合。
    迁移链按版本走（保证不回退用户已设置的值），这里只做安全的残渣清理：
      - compact_mode 仅当 density 缺失时才作为来源，之后一律删除；
      - start_minimized 不是布尔值就回默认 False。
    """
    changed = False
    ui = data.get("ui")
    if isinstance(ui, dict):
        legacy = ui.pop("compact_mode", None)
        if legacy is not None:
            if "density" not in ui:
                ui["density"] = "compact" if bool(legacy) else "standard"
            changed = True
        if ui.pop("theme", None) is not None:
            changed = True
        # v0.62.1：新增三档动效 ui.motion_level；老配置只有布尔键时按其值换算，
        # 之后再确保两者一致（旧键保留用于兼容旧版本配置读取）。
        if "motion_level" not in ui:
            ui["motion_level"] = "full" if ui.get("show_animations", True) else "off"
            changed = True
        expected_bool = ui.get("motion_level") != "off"
        if "show_animations" in ui and bool(ui.get("show_animations")) != expected_bool:
            ui["show_animations"] = expected_bool
            changed = True

    general = data.get("general")
    if isinstance(general, dict) and "start_minimized" in general:
        value = general["start_minimized"]
        if not isinstance(value, bool):
            general["start_minimized"] = False
            changed = True
    return changed


def run(data: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """执行迁移链 + 废弃键清理 + 内置规则补齐，返回 (数据, 是否改动)。"""
    changed = False
    version = _safe_int(data.get("version", 1), 1)
    if version < 1:
        version = 1

    for target in sorted(STEPS):
        if version < target:
            try:
                STEPS[target](data)
            except Exception as exc:  # noqa: BLE001 - 单步失败不应阻塞启动
                logger.error("配置迁移到 v%d 失败: %s", target, exc)
            version = target
            data["version"] = target
            changed = True

    if _safe_int(data.get("version", version), version) != CONFIG_VERSION:
        data["version"] = CONFIG_VERSION
        changed = True

    for section, key in DEPRECATED_KEYS:
        node = data.get(section)
        if isinstance(node, dict) and key in node:
            node.pop(key, None)
            changed = True

    if _repair_legacy(data):
        changed = True

    if _sync_builtin_rules(data):
        changed = True
    return data, changed


def _sync_builtin_rules(data: Dict[str, Any]) -> bool:
    """补齐缺失的内置规则：新版本新增的 Agent 无需用户手动添加。"""
    changed = False
    agents = data.get("agents")
    if not isinstance(agents, dict):
        agents = {}
        data["agents"] = agents
        changed = True
    rules = agents.get("rules")
    if not isinstance(rules, list):
        rules = []
        agents["rules"] = rules
        changed = True
    existing = {rule.get("id") for rule in rules if isinstance(rule, dict)}
    added = False
    for rule in DEFAULT_RULES:
        if rule["id"] not in existing:
            rules.append(copy.deepcopy(rule))
            added = True
    return changed or added
