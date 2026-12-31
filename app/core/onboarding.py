"""onboarding.py - 首启三步引导、体验模式与阈值口语化（beta0.0.7）。

把「第一次打开软件」收敛成三步：选场景 → 看/调整安全预设 → 一键守护当前应用
或先安全整理一次。这里只放不依赖 Qt 的配置逻辑，界面层（welcome_dialog /
dashboard / settings）负责展示与触发清理。

兼容约定：
  - 旧配置键（agents.rules、meta.onboarded、meta.welcome_notice_dismissed 等）
    全部原样保留；
  - 体验模式默认 simple，可切到 advanced，切换只影响显隐，不改清理/守护值；
  - 场景只写现有 scene_presets 与 guard.* 配置，不引入隐式覆盖层。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from . import i18n, scene_presets
from .app_profiles import suggest_rule_from_process
from .config.app_profile_data import HEAVY_APP_RULES

MODE_SIMPLE = "simple"
MODE_ADVANCED = "advanced"
MODE_CHOICES: Tuple[str, ...] = (MODE_SIMPLE, MODE_ADVANCED)
MODE_LABELS: Dict[str, str] = {MODE_SIMPLE: "简单", MODE_ADVANCED: "高级"}


@dataclass(frozen=True)
class SceneSpec:
    key: str
    label: str
    summary: str
    preset: str
    rule_ids: Tuple[str, ...]


SCENES: Tuple[SceneSpec, ...] = (
    SceneSpec(
        "study",
        "学习办公",
        "文档、浏览器与在线会议优先；静默提醒，自动整理更保守",
        "focus",
        ("vscode",),
    ),
    SceneSpec(
        "development",
        "开发编程",
        "给 IDE 与编译器留足内存；其他应用超过上限才回收闲置工作集",
        "balanced",
        ("vscode", "pycharm", "clion", "intellij-idea", "visual-studio"),
    ),
    SceneSpec(
        "design",
        "设计创作",
        "保护 Adobe 全家桶，避免渲染与导出时被清理打断",
        "balanced",
        (
            "adobe-photoshop",
            "adobe-illustrator",
            "adobe-premiere",
            "adobe-aftereffects",
            "adobe-lightroom",
            "adobe-media-encoder",
        ),
    ),
    SceneSpec(
        "simulation",
        "工程仿真",
        "保护 MATLAB、Keil 等工程工具，优先保障长时间计算任务",
        "balanced",
        ("matlab", "keil-uv4"),
    ),
    SceneSpec(
        "gaming",
        "游戏娱乐",
        "全屏游戏不被弹窗打扰；自动清理其他后台应用的闲置内存",
        "gaming",
        (),
    ),
)

_SCENE_BY_KEY = {scene.key: scene for scene in SCENES}


def scene_spec(key: str) -> SceneSpec | None:
    return _SCENE_BY_KEY.get(str(key or ""))


def current_mode(config: Any) -> str:
    """读取体验模式；未知值回落到 simple，避免旧配置进入半隐藏状态。"""
    value = str(config.get("ui.experience_mode", MODE_SIMPLE) or MODE_SIMPLE).strip().lower()
    return value if value in MODE_CHOICES else MODE_SIMPLE


def set_mode(config: Any, mode: str) -> bool:
    """保存体验模式；失败时回滚内存值。"""
    target = str(mode or "").strip().lower()
    if target not in MODE_CHOICES:
        return False
    previous = current_mode(config)
    if target == previous:
        return True
    return config.set("ui.experience_mode", target)


def _known_rule_ids(config: Any) -> set[str]:
    try:
        return {str(rule.get("id", "")) for rule in config.rules}
    except Exception:  # noqa: BLE001 - 配置不可读时退回内置清单
        return {str(rule.get("id", "")) for rule in HEAVY_APP_RULES}


def apply_scene(config: Any, scene_key: str) -> Tuple[bool, str]:
    """套用首启场景：只写场景预设与守护目标，不开启守护（第三步再确认）。"""
    spec = scene_spec(scene_key)
    if spec is None:
        return False, "未知场景"
    ok, message = scene_presets.apply_preset(config, spec.preset)
    if not ok:
        return False, message
    known = _known_rule_ids(config)
    targets = [rule_id for rule_id in spec.rule_ids if rule_id in known]
    if targets:
        current = [str(item) for item in config.get("guard.target_rule_ids", []) or []]
        merged = list(dict.fromkeys([*current, *targets]))
        if not config.set("guard.target_rule_ids", merged):
            return False, "保存守护目标失败"
    if not config.set("meta.onboarding_scene", spec.key):
        return False, "保存场景选择失败"
    return True, f"已按「{spec.label}」准备预设"


def _foreground_name(foreground_pid: int = 0) -> Tuple[str, str]:
    """返回前台进程 (name, exe)；任何失败都返回空串，由调用方回退场景目标。"""
    pid = int(foreground_pid or 0)
    try:
        import psutil

        if not pid:
            from . import eco

            pids = sorted(eco.foreground_pids())
            if pids:
                pid = pids[0]
        if not pid or pid == os.getpid():
            return "", ""
        proc = psutil.Process(pid)
        name = str(proc.name() or "").strip().lower()
        # 向导打开时前台通常是 RamC 自己或运行它的解释器，不能把自己加成守护目标
        self_name = os.path.basename(sys.executable).lower()
        if name in {self_name, "ramc.exe", "ramc"} or name.startswith("python"):
            return "", ""
        return name, str(proc.exe() or "").strip()
    except Exception:  # noqa: BLE001 - 权限不足或进程已退出
        return "", ""


def protect_process(
    config: Any,
    *,
    process_name: str = "",
    exe_path: str = "",
    foreground_pid: int = 0,
    scene_key: str = "",
    save: bool = True,
) -> Tuple[bool, str, Tuple[str, ...]]:
    """把当前前台应用（或场景推荐应用）加入守护目标并开启自动守护。

    返回 (ok, message, protected_names)。前台进程未收录时会创建一条自定义规则
    （标记 builtin=False，可在设置页删除），不会跳过或修改保护名单。

    ``save=False`` 供首启向导 2.0 的事务式提交使用：只改内存配置，由调用方统一
    落盘并在失败时回滚完整快照。
    """
    name = str(process_name or "").strip().lower()
    exe = str(exe_path or "").strip()
    if not name:
        name, detected_exe = _foreground_name(foreground_pid)
        exe = exe or detected_exe
    rules = list(config.rules)
    target_ids: List[str] = []
    protected_names: List[str] = []
    created_rule_id = ""
    if name:
        for rule in rules:
            names = {
                str(item).strip().lower()
                for item in rule.get("process_names", []) or []
                if str(item).strip()
            }
            if name in names:
                target_ids.append(str(rule.get("id", "")))
                protected_names.append(str(rule.get("name") or name))
                break
        else:
            from .app_profiles import ensure_rule_defaults
            from .config import rules_store

            if len(rules) >= rules_store.MAX_RULE_ENTRIES:
                return False, "应用规则数量已达上限，无法再创建自定义规则", ()
            existing_ids = [str(rule.get("id", "")) for rule in rules]
            rule = suggest_rule_from_process(name, exe, existing_ids=existing_ids, category="other")
            rule.setdefault("builtin", False)
            rule.setdefault("enabled", True)
            rule.setdefault("color", "#00E5CC")
            rule.setdefault("category", "agent")
            rule.setdefault("priority", 0)
            ensure_rule_defaults(rule)
            config.rules.append(rule)
            created_rule_id = str(rule.get("id", ""))
            target_ids.append(str(rule["id"]))
            protected_names.append(str(rule.get("name") or name))

    if not target_ids:
        spec = scene_spec(scene_key or str(config.get("meta.onboarding_scene", "") or ""))
        if spec is not None:
            known = _known_rule_ids(config)
            target_ids = [rule_id for rule_id in spec.rule_ids if rule_id in known]
            protected_names = [
                str(rule.get("name") or rule.get("id"))
                for rule in rules
                if str(rule.get("id", "")) in target_ids
            ]
    if not target_ids:
        return False, "没有可保护的应用：请先打开要守护的应用，或在设置里添加应用规则", ()

    current = [str(item) for item in config.get("guard.target_rule_ids", []) or []]
    merged = list(dict.fromkeys([*current, *target_ids]))
    before_targets = list(current)
    before_mode = str(config.get("guard.mode", "guard") or "guard")
    before_enabled = bool(config.get("guard.enabled", False))

    def _rollback() -> None:
        config.set("guard.target_rule_ids", before_targets, autosave=False)
        config.set("guard.mode", before_mode, autosave=False)
        config.set("guard.enabled", before_enabled, autosave=False)
        if created_rule_id:
            config.rules[:] = [
                item for item in config.rules if str(item.get("id", "")) != created_rule_id
            ]

    if not config.set("guard.target_rule_ids", merged, autosave=False):
        _rollback()
        return False, "保存守护目标失败", ()
    if not config.set("guard.mode", "guard", autosave=False):
        _rollback()
        return False, "保存守护模式失败", ()
    if not config.set("guard.enabled", True, autosave=False):
        _rollback()
        return False, "保存守护配置失败", ()
    if save and not config.save():
        _rollback()
        return False, "保存守护配置失败", ()
    return (
        True,
        i18n.tr("已保护：{names}", names=i18n.join_list(protected_names)),
        tuple(protected_names),
    )


def complete_onboarding(config: Any, action: str = "done", *, autosave: bool = True) -> bool:
    """首启向导完成：同时兼容旧的 onboarded / adaptive / welcome 标记，并记录版本 2。"""
    if action not in ("protect", "cleanup", "done", "skip_setup"):
        action = "done"
    ok = True
    ok = config.set("meta.onboarded", True, autosave=False) and ok
    ok = config.set("meta.adaptive_prompt_done", True, autosave=False) and ok
    ok = config.set("meta.onboarding_action", action, autosave=False) and ok
    ok = config.set("meta.welcome_notice_dismissed", True, autosave=False) and ok
    ok = config.set("meta.onboarding_version", 2, autosave=False) and ok
    if not autosave:
        return ok
    if ok:
        return bool(config.save())
    return False


@dataclass(frozen=True)
class ThresholdTerm:
    key: str
    plain: str
    explanation: str
    legacy: str


# AP147：四套阈值在界面上收敛成四个问题；旧字段名保留在 legacy 里供帮助页对照。
THRESHOLD_TERMS: Tuple[ThresholdTerm, ...] = (
    ThresholdTerm(
        "monitor.alert_threshold_mb",
        "系统内存用到多少时提醒我",
        "整机内存占用超过这个值时，在右下角提醒你可以整理。",
        "旧字段 monitor.alert_threshold_mb（内存告警阈值）",
    ),
    ThresholdTerm(
        "monitor.agent_limit_mb",
        "单个应用最多用多少",
        "任一受管应用超过这个值时单独提醒；填 0 表示不限制。",
        "旧字段 monitor.agent_limit_mb（单应用限值）",
    ),
    ThresholdTerm(
        "cleanup.schedule_idle_min",
        "空闲多久后自动整理",
        "CPU 和磁盘都安静这么久，才允许自动整理；填 0 表示不按空闲触发。",
        "旧字段 cleanup.schedule_idle_min（空闲触发分钟）",
    ),
    ThresholdTerm(
        "monitor.scan_interval_sec",
        "多久检查一次",
        "检查越频繁越及时，但扫描本身也占一点 CPU。",
        "旧字段 monitor.scan_interval_sec（扫描间隔）",
    ),
)

THRESHOLD_BY_KEY: Dict[str, ThresholdTerm] = {term.key: term for term in THRESHOLD_TERMS}


def threshold_term(key: str) -> ThresholdTerm | None:
    return THRESHOLD_BY_KEY.get(str(key or ""))


def threshold_mapping_text() -> str:
    """设置/帮助页共用的一份「旧字段 → 口语」映射说明（整段随界面语言翻译）。"""
    return i18n.tr(
        "系统内存用到多少时提醒我（旧字段：monitor.alert_threshold_mb）\n"
        "单个应用最多用多少（旧字段：monitor.agent_limit_mb）\n"
        "空闲多久后自动整理（旧字段：cleanup.schedule_idle_min）\n"
        "多久检查一次（旧字段：monitor.scan_interval_sec）"
    )


__all__: Sequence[str] = (
    "MODE_ADVANCED",
    "MODE_CHOICES",
    "MODE_LABELS",
    "MODE_SIMPLE",
    "SCENES",
    "SceneSpec",
    "THRESHOLD_BY_KEY",
    "THRESHOLD_TERMS",
    "ThresholdTerm",
    "apply_scene",
    "complete_onboarding",
    "current_mode",
    "protect_process",
    "scene_spec",
    "set_mode",
    "threshold_mapping_text",
    "threshold_term",
)
