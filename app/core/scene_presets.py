"""scene_presets.py - 场景模式预设（v0.55.0，批次 AP36）。

把常用的行为组合收敛成四个一键套餐，适合「现在要开会 / 打游戏 / 用电池」这种
临时场景，省得在设置里逐项翻：

  - balanced 均衡：默认行为，恢复告警/清理/扫描的常规定义
  - focus 会议 / 专注：静默不弹告警、把冷却拉长、扫描放慢，自动清理更保守
  - gaming 游戏：在会议基础上进一步拉长冷却，全屏/会议/锁屏避让全部保持开启
  - saver 省电：扫描更慢、电池时跳过定时清理、冷却加倍，适合离电轻办公

设计取舍：
  - 预设只是把值写进现有配置项（显式可编辑），不引入隐式覆盖层，避免「设置页
    显示的数值和实际生效不一致」；
  - `custom` 只记录状态，不改任何值：用户手动调过设置后选「自定义」表示不再套用；
  - 预设不碰用户的规则、定时时段、保护名单、端口等个性化配置。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

CUSTOM_KEY = "custom"
PRESET_ORDER: Tuple[str, ...] = ("balanced", "focus", "gaming", "saver", CUSTOM_KEY)


@dataclass(frozen=True)
class ScenePreset:
    key: str
    name: str
    summary: str
    values: Tuple[Tuple[str, Any], ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.values)


_COMMON_AVOID = (
    ("cleanup.skip_foreground_agent", True),
    ("cleanup.pause_on_fullscreen", True),
    ("cleanup.pause_on_meeting", True),
    ("cleanup.pause_when_locked", True),
    ("cleanup.schedule_quiet_only", True),
    ("cleanup.schedule_skip_on_battery", True),
)

PRESETS: Tuple[ScenePreset, ...] = (
    ScenePreset(
        key="balanced",
        name="均衡",
        summary="默认推荐：告警冷却 2 分钟、扫描每 5 秒、避让保持开启",
        values=(
            ("monitor.silent_mode", False),
            ("monitor.alert_cooldown_sec", 120),
            ("monitor.agent_limit_cooldown_sec", 900),
            ("monitor.agent_limit_auto_clean", False),
            ("monitor.scan_interval_sec", 5),
            ("cleanup.schedule_cooldown_min", 60),
            *_COMMON_AVOID,
        ),
    ),
    ScenePreset(
        key="focus",
        name="会议 / 专注",
        summary="静默不弹告警：冷却 5 分钟、扫描每 10 秒、避让全部开启",
        values=(
            ("monitor.silent_mode", True),
            ("monitor.alert_cooldown_sec", 300),
            ("monitor.agent_limit_cooldown_sec", 1800),
            ("monitor.agent_limit_auto_clean", False),
            ("monitor.scan_interval_sec", 10),
            ("cleanup.schedule_cooldown_min", 120),
            *_COMMON_AVOID,
        ),
    ),
    ScenePreset(
        key="gaming",
        name="游戏",
        summary="全屏与会议强制避让、静默不弹窗：冷却 10 分钟、扫描每 10 秒",
        values=(
            ("monitor.silent_mode", True),
            ("monitor.alert_cooldown_sec", 600),
            ("monitor.agent_limit_cooldown_sec", 3600),
            ("monitor.agent_limit_auto_clean", False),
            ("monitor.scan_interval_sec", 10),
            ("cleanup.schedule_cooldown_min", 120),
            *_COMMON_AVOID,
        ),
    ),
    ScenePreset(
        key="saver",
        name="省电",
        summary="扫描放慢到每 15 秒、电池供电时跳过定时清理、冷却加倍",
        values=(
            ("monitor.silent_mode", False),
            ("monitor.alert_cooldown_sec", 300),
            ("monitor.agent_limit_cooldown_sec", 1800),
            ("monitor.agent_limit_auto_clean", False),
            ("monitor.scan_interval_sec", 15),
            ("cleanup.schedule_cooldown_min", 120),
            *_COMMON_AVOID,
        ),
    ),
)

_BY_KEY = {preset.key: preset for preset in PRESETS}


def get_preset(key: str) -> Optional[ScenePreset]:
    return _BY_KEY.get(str(key or ""))


def preset_for_config(config: Any) -> str:
    """读当前场景键；未知值回落到 custom。"""
    key = str(config.get("scene.preset", CUSTOM_KEY) or CUSTOM_KEY)
    return key if key in PRESET_ORDER else CUSTOM_KEY


def apply_preset(config: Any, key: str) -> Tuple[bool, str]:
    """套用预设并落盘；返回 (是否成功, 说明)。

    `custom` 只记录状态、不覆盖任何设置。配置写盘失败时尽力回滚内存值。
    """
    key = str(key or CUSTOM_KEY)
    if key not in PRESET_ORDER:
        return False, f"未知的场景预设：{key}"
    preset = _BY_KEY.get(key)
    before_preset = config.get("scene.preset", CUSTOM_KEY)
    if preset is not None:
        before: Dict[str, Tuple[bool, Any]] = {}
        for setting_key, value in preset.values:
            existed = True
            try:
                old = config.get(setting_key)
            except Exception:  # noqa: BLE001
                existed = False
                old = None
            before[setting_key] = (existed, old)
            config.set(setting_key, value, autosave=False)
    config.set("scene.preset", key, autosave=False)
    if not config.save():
        if preset is not None:
            for setting_key, (existed, old) in before.items():
                if existed:
                    config.set(setting_key, old, autosave=False)
        config.set("scene.preset", before_preset, autosave=False)
        return False, "保存配置失败，场景预设未生效"
    if preset is None:
        return True, "已切换到自定义场景：不再套用预设，当前设置保持不变"
    return True, f"已应用「{preset.name}」场景预设：{preset.summary}"
