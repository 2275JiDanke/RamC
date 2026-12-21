"""adaptive.py - 按本机硬件推荐默认值（v0.68.0 / AP81）。

目标不是「猜一个更聪明的魔法值」，而是把 8 / 16 / 32 / 64 GB 这些主流内存档位
对应到一组经过推导、好解释、可随时恢复的默认设置：

  - 内存越大：单 Agent 限值 / 冗余阈值越高，扫描间隔越松，定时间隔越长；
  - 机械硬盘：进一步放慢扫描、拉长定时冷却与空闲触发，少制造随机 IO；
  - 电池供电（笔记本且当前未接电源）：再放慢扫描并拉长定时间隔；
  - 笔记本始终建议「电池供电时跳过定时清理」（沿用现有安全默认）。

设计取舍：
  - 只推荐「默认值」：扫描间隔、阈值、冷却、小进程阈值、定时时段 / 冷却 / 空闲触发，
    不碰 Agent 规则、保护名单、忽略名单、开关类配置，也不自动开启定时清理；
  - 推荐完全由可注入的 :class:`HardwareProfile` 计算，方便离屏测试 8/16/32/64 GB；
  - 写配置走 ``autosave=False`` 批量修改，最后一次 ``save()``；保存失败全量回滚；
  - 企业策略接管的键跳过并回报，不覆盖策略值。
"""

from __future__ import annotations

import copy
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

import psutil

from . import scene_presets, winpath

DISK_SSD = "ssd"
DISK_HDD = "hdd"
DISK_UNKNOWN = "unknown"

MEMORY_TIERS: Tuple[int, ...] = (8, 16, 32, 64)

# 推荐覆盖的配置项（也是「恢复官方默认」的恢复范围）
ADAPTIVE_KEYS: Tuple[str, ...] = (
    "monitor.alert_threshold_mb",
    "monitor.agent_limit_mb",
    "monitor.alert_cooldown_sec",
    "monitor.agent_limit_cooldown_sec",
    "monitor.baseline_cooldown_sec",
    "monitor.scan_interval_sec",
    "cleanup.min_process_memory_mb",
    "cleanup.schedule_cooldown_min",
    "cleanup.schedule_idle_min",
    "cleanup.schedule_times",
    "cleanup.schedule_skip_on_battery",
)

# 与 app/core/config/schema.py 的字段默认值保持一致；测试会核对两者不漂移。
FACTORY_VALUES: Dict[str, Any] = {
    "monitor.alert_threshold_mb": 800,
    "monitor.agent_limit_mb": 800,
    "monitor.alert_cooldown_sec": 120,
    "monitor.agent_limit_cooldown_sec": 900,
    "monitor.baseline_cooldown_sec": 1800,
    "monitor.scan_interval_sec": 5,
    "cleanup.min_process_memory_mb": 50,
    "cleanup.schedule_cooldown_min": 60,
    "cleanup.schedule_idle_min": 0,
    "cleanup.schedule_times": ["09:00"],
    "cleanup.schedule_skip_on_battery": True,
}

# 四档内存基准矩阵：只放按内存决定的项；硬盘 / 电池修正见 recommend()。
_TIER_BASE: Dict[int, Dict[str, Any]] = {
    8: {
        "monitor.alert_threshold_mb": 512,
        "monitor.agent_limit_mb": 384,
        "monitor.alert_cooldown_sec": 90,
        "monitor.agent_limit_cooldown_sec": 600,
        "monitor.baseline_cooldown_sec": 1200,
        "monitor.scan_interval_sec": 8,
        "cleanup.min_process_memory_mb": 32,
        "cleanup.schedule_cooldown_min": 90,
        "cleanup.schedule_idle_min": 10,
        "cleanup.schedule_times": ["10:00", "21:00"],
    },
    16: {
        "monitor.alert_threshold_mb": 800,
        "monitor.agent_limit_mb": 640,
        "monitor.alert_cooldown_sec": 120,
        "monitor.agent_limit_cooldown_sec": 900,
        "monitor.baseline_cooldown_sec": 1800,
        "monitor.scan_interval_sec": 5,
        "cleanup.min_process_memory_mb": 50,
        "cleanup.schedule_cooldown_min": 60,
        "cleanup.schedule_idle_min": 15,
        "cleanup.schedule_times": ["10:00", "21:00"],
    },
    32: {
        "monitor.alert_threshold_mb": 1536,
        "monitor.agent_limit_mb": 1280,
        "monitor.alert_cooldown_sec": 180,
        "monitor.agent_limit_cooldown_sec": 1200,
        "monitor.baseline_cooldown_sec": 2400,
        "monitor.scan_interval_sec": 5,
        "cleanup.min_process_memory_mb": 64,
        "cleanup.schedule_cooldown_min": 120,
        "cleanup.schedule_idle_min": 20,
        "cleanup.schedule_times": ["20:00"],
    },
    64: {
        "monitor.alert_threshold_mb": 3072,
        "monitor.agent_limit_mb": 2560,
        "monitor.alert_cooldown_sec": 300,
        "monitor.agent_limit_cooldown_sec": 1800,
        "monitor.baseline_cooldown_sec": 3600,
        "monitor.scan_interval_sec": 10,
        "cleanup.min_process_memory_mb": 80,
        "cleanup.schedule_cooldown_min": 180,
        "cleanup.schedule_idle_min": 30,
        "cleanup.schedule_times": ["20:00"],
    },
}


@dataclass(frozen=True)
class HardwareProfile:
    """一次硬件探测的结果；测试可直接构造，不依赖真实机器。"""

    memory_gb: float = 16.0
    disk_type: str = DISK_UNKNOWN
    is_laptop: bool = False
    on_battery: bool = False

    @property
    def tier_gb(self) -> int:
        return memory_tier(self.memory_gb)

    def normalized(self) -> "HardwareProfile":
        disk = self.disk_type if self.disk_type in (DISK_SSD, DISK_HDD) else DISK_UNKNOWN
        memory = self.memory_gb if self.memory_gb > 0 else 16.0
        laptop = bool(self.is_laptop)
        on_battery = bool(self.on_battery) and laptop
        return HardwareProfile(
            memory_gb=float(memory),
            disk_type=disk,
            is_laptop=laptop,
            on_battery=on_battery,
        )


@dataclass(frozen=True)
class Recommendation:
    """推荐结果：最终写配置的值 + 修正标记。"""

    profile: HardwareProfile
    values: Dict[str, Any] = field(default_factory=dict)
    modifiers: Tuple[str, ...] = ()

    @property
    def tier_gb(self) -> int:
        return self.profile.tier_gb

    @property
    def schedule_frequency(self) -> int:
        times = self.values.get("cleanup.schedule_times", [])
        return len(times) if isinstance(times, (list, tuple)) else 0


@dataclass
class ApplyResult:
    ok: bool
    mode: str
    changed: Tuple[str, ...]
    skipped_managed: Tuple[str, ...]
    preset: str
    message: str
    values: Dict[str, Any] = field(default_factory=dict)


def memory_tier(memory_gb: float) -> int:
    """把物理内存归入 8 / 16 / 32 / 64 GB 四档之一。"""
    try:
        gb = float(memory_gb)
    except (TypeError, ValueError):
        gb = 16.0
    if gb <= 12.0:
        return 8
    if gb <= 24.0:
        return 16
    if gb <= 48.0:
        return 32
    return 64


def _detect_memory_gb() -> float:
    try:
        total = float(psutil.virtual_memory().total)
    except Exception:  # noqa: BLE001 - 探测失败回退 16 GB 安全档
        return 16.0
    return total / float(1024 ** 3) if total > 0 else 16.0


def _detect_battery() -> Tuple[bool, bool]:
    """返回 (是否笔记本 / 是否正在用电池)。台式机或探测失败按台式机处理。"""
    try:
        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        battery = None
    if battery is None:
        return False, False
    plugged = getattr(battery, "power_plugged", None)
    return True, plugged is False


def detect_disk_type(drive: Optional[str] = None) -> str:
    """探测系统盘介质类型：ssd / hdd / unknown。

    Windows 走 ``DeviceIoControl(IOCTL_STORAGE_QUERY_PROPERTY)`` 查询
    ``StorageDeviceSeekPenaltyProperty``：无寻道代价即视为 SSD；无权限、
    非系统盘控制器或调用失败一律回退 unknown（不做写盘基准测试，避免 IO 干扰）。
    """
    if sys.platform == "win32":
        return _detect_disk_type_windows(drive)
    return _detect_disk_type_linux()


_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z](?::[\\/]?)?$")


def _windows_drive_letter(drive: Optional[str] = None) -> str:
    """规范化用于设备查询的盘符；不读取 SYSTEMDRIVE 等可伪造环境变量。

    ``drive`` 只接受单个盘符（可带冒号 / 斜杠，如 ``C`` / ``C:`` / ``D:\\``）；
    缺省时通过 ``GetSystemDirectoryW`` 推导系统盘，失败回退固定盘符 ``C``。
    """
    if drive is None:
        try:
            system_dir = winpath.system_directory()
        except Exception:  # noqa: BLE001 - 探测失败回退固定系统盘
            system_dir = None
        raw = str(system_dir or "")
        if len(raw) >= 2 and raw[0].isascii() and raw[0].isalpha() and raw[1] == ":":
            return raw[0].upper()
        return "C"
    text = str(drive).strip()
    if not _WINDOWS_DRIVE_RE.fullmatch(text):
        return ""
    return text[0].upper()


def _detect_disk_type_windows(drive: Optional[str] = None) -> str:
    letter = _windows_drive_letter(drive)
    if not letter:
        return DISK_UNKNOWN
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001
        return DISK_UNKNOWN

    volume = f"\\\\.\\{letter}:"

    class StoragePropertyQuery(ctypes.Structure):
        _fields_ = [
            ("PropertyId", ctypes.c_uint32),
            ("QueryType", ctypes.c_uint32),
            ("AdditionalParameters", ctypes.c_ubyte * 4),
        ]

    class DeviceSeekPenaltyDescriptor(ctypes.Structure):
        _fields_ = [
            ("Version", ctypes.c_uint32),
            ("Size", ctypes.c_uint32),
            ("IncursSeekPenalty", ctypes.c_ubyte),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        device_io = kernel32.DeviceIoControl
        device_io.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        device_io.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        invalid_handle = ctypes.c_void_p(-1).value
        handle = create_file(
            volume,
            0,  # 只查询属性，不请求读写权限
            0x1 | 0x2,  # FILE_SHARE_READ | FILE_SHARE_WRITE
            None,
            3,  # OPEN_EXISTING
            0,
            None,
        )
        if handle is None or handle == invalid_handle:
            return DISK_UNKNOWN
        try:
            query = StoragePropertyQuery()
            query.PropertyId = 7  # StorageDeviceSeekPenaltyProperty
            query.QueryType = 0   # PropertyStandardQuery
            descriptor = DeviceSeekPenaltyDescriptor()
            returned = wintypes.DWORD(0)
            ok = device_io(
                handle,
                0x2D1400,  # IOCTL_STORAGE_QUERY_PROPERTY
                ctypes.byref(query),
                ctypes.sizeof(query),
                ctypes.byref(descriptor),
                ctypes.sizeof(descriptor),
                ctypes.byref(returned),
                None,
            )
            if not ok:
                return DISK_UNKNOWN
            return DISK_HDD if bool(descriptor.IncursSeekPenalty) else DISK_SSD
        finally:
            close_handle(handle)
    except Exception:  # noqa: BLE001 - 探测是尽力而为，失败不影响任何功能
        return DISK_UNKNOWN


def _detect_disk_type_linux() -> str:
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8").splitlines()
        root_device = ""
        for line in mounts:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "/":
                root_device = parts[0].rsplit("/", 1)[-1]
                break
        if not root_device:
            return DISK_UNKNOWN
        rotational = Path(f"/sys/class/block/{root_device}/queue/rotational")
        value = rotational.read_text(encoding="ascii").strip()
    except Exception:  # noqa: BLE001
        return DISK_UNKNOWN
    if value == "0":
        return DISK_SSD
    if value == "1":
        return DISK_HDD
    return DISK_UNKNOWN


def detect_profile(
    *,
    memory_bytes: Optional[int] = None,
    disk_type: Optional[str] = None,
    is_laptop: Optional[bool] = None,
    on_battery: Optional[bool] = None,
) -> HardwareProfile:
    """探测（或按传入参数覆盖）当前硬件画像。"""
    if memory_bytes is not None and memory_bytes > 0:
        memory_gb = float(memory_bytes) / float(1024 ** 3)
    else:
        memory_gb = _detect_memory_gb()
    if disk_type is None:
        disk_type = detect_disk_type()
    battery_laptop, battery_on = _detect_battery()
    if is_laptop is None:
        is_laptop = battery_laptop
    if on_battery is None:
        on_battery = battery_on if battery_laptop else False
    return HardwareProfile(
        memory_gb=memory_gb,
        disk_type=disk_type,
        is_laptop=bool(is_laptop),
        on_battery=bool(on_battery),
    ).normalized()


def recommend(profile: Optional[HardwareProfile] = None) -> Recommendation:
    """按硬件画像生成推荐值；不修改任何配置。"""
    prof = (profile or detect_profile()).normalized()
    tier = prof.tier_gb
    values: Dict[str, Any] = copy.deepcopy(_TIER_BASE[tier])
    modifiers: list[str] = []

    if prof.disk_type == DISK_HDD:
        modifiers.append("hdd")
        base_scan = int(values["monitor.scan_interval_sec"])
        values["monitor.scan_interval_sec"] = min(60, max(base_scan + 5, round(base_scan * 1.5)))
        values["cleanup.schedule_cooldown_min"] = min(
            720, int(values["cleanup.schedule_cooldown_min"]) + 30
        )
        values["cleanup.schedule_idle_min"] = min(
            240, int(values["cleanup.schedule_idle_min"]) + 10
        )

    if prof.on_battery:
        modifiers.append("battery")
        values["monitor.scan_interval_sec"] = min(
            60, int(values["monitor.scan_interval_sec"]) + 5
        )
        values["cleanup.schedule_cooldown_min"] = min(
            720, int(values["cleanup.schedule_cooldown_min"]) + 30
        )
        values["cleanup.schedule_idle_min"] = min(
            240, int(values["cleanup.schedule_idle_min"]) + 10
        )

    if prof.is_laptop:
        values["cleanup.schedule_skip_on_battery"] = True

    return Recommendation(profile=prof, values=values, modifiers=tuple(modifiers))


def build_recommendation(profile: Optional[HardwareProfile] = None) -> Recommendation:
    """detect_profile + recommend 的便捷入口。"""
    return recommend(profile if profile is not None else detect_profile())


def _matches(config: Any, values: Mapping[str, Any]) -> bool:
    for key, expected in values.items():
        current = config.get(key)
        if key == "cleanup.schedule_times" and isinstance(current, (list, tuple)):
            if list(current) != list(expected):
                return False
            continue
        if current != expected:
            return False
    return True


def _matching_preset(config: Any) -> str:
    """应用后尽量保持场景预设标签与数值一致；对不上任何预设就标 custom。"""
    for preset in scene_presets.PRESETS:
        if _matches(config, preset.as_dict()):
            return preset.key
    return scene_presets.CUSTOM_KEY


def classify(config: Any, recommendation: Optional[Recommendation] = None) -> str:
    """判断当前配置状态：recommended / factory / custom。"""
    rec = recommendation if recommendation is not None else build_recommendation()
    if _matches(config, rec.values):
        return "recommended"
    if _matches(config, FACTORY_VALUES):
        return "factory"
    return "custom"


def _rollback(config: Any, before: Mapping[str, Any], before_preset: Any) -> None:
    for key, old in before.items():
        config.set(key, copy.deepcopy(old), autosave=False)
    config.set("scene.preset", before_preset, autosave=False)


def apply_defaults(
    config: Any,
    mode: str = "recommended",
    recommendation: Optional[Recommendation] = None,
    *,
    dismiss_prompt: bool = False,
) -> ApplyResult:
    """把推荐值或官方默认值写进配置并落盘。

    - ``mode="recommended"``：采用硬件推荐；``mode="factory"``：恢复官方默认；
    - 企业策略管理的键跳过并在 ``skipped_managed`` 中回报；
    - 写盘失败全量回滚内存值，返回 ``ok=False``；
    - ``dismiss_prompt=True`` 同时把首启推荐标记为已处理并收起三步引导。
    """
    if mode not in ("recommended", "factory"):
        return ApplyResult(
            ok=False,
            mode=mode,
            changed=(),
            skipped_managed=(),
            preset=scene_presets.preset_for_config(config),
            message=f"未知的自适应模式：{mode}",
        )

    rec = recommendation
    if mode == "recommended":
        if rec is None:
            rec = build_recommendation()
        target: Dict[str, Any] = copy.deepcopy(rec.values)
    else:
        target = copy.deepcopy(FACTORY_VALUES)
    before: Dict[str, Any] = {key: copy.deepcopy(config.get(key)) for key in ADAPTIVE_KEYS}
    before_preset = config.get("scene.preset", scene_presets.CUSTOM_KEY)
    before_meta: Dict[str, Any] = {}
    if dismiss_prompt:
        before_meta = {
            "meta.adaptive_prompt_done": bool(config.get("meta.adaptive_prompt_done", False)),
            "meta.onboarded": bool(config.get("meta.onboarded", False)),
        }

    skipped: list[str] = []
    changed: list[str] = []
    for key, value in target.items():
        if config.is_managed(key):
            skipped.append(key)
            continue
        if config.get(key) != value:
            changed.append(key)
        config.set(key, copy.deepcopy(value), autosave=False)

    new_preset = _matching_preset(config)
    if new_preset != before_preset:
        config.set("scene.preset", new_preset, autosave=False)
    if dismiss_prompt:
        config.set("meta.adaptive_prompt_done", True, autosave=False)
        config.set("meta.onboarded", True, autosave=False)

    if not config.save():
        _rollback(config, before, before_preset)
        for key, old in before_meta.items():
            config.set(key, old, autosave=False)
        return ApplyResult(
            ok=False,
            mode=mode,
            changed=(),
            skipped_managed=tuple(skipped),
            preset=scene_presets.preset_for_config(config),
            message="保存配置失败，自适应默认值未生效",
            values=target,
        )

    preset_after = scene_presets.preset_for_config(config)
    if changed:
        label = "自适应推荐默认值" if mode == "recommended" else "官方默认值"
        message = f"已应用{label}（更新 {len(changed)} 项）"
    else:
        message = "自适应默认值已是最新，无需改动"
    if skipped:
        message += f"；{len(skipped)} 项由企业策略管理，已保持策略值"
    return ApplyResult(
        ok=True,
        mode=mode,
        changed=tuple(changed),
        skipped_managed=tuple(skipped),
        preset=preset_after,
        message=message,
        values=target,
    )


def dismiss_prompt(config: Any) -> bool:
    """首启推荐点「先用默认」：只记下不再提示，不改任何默认值。"""
    before = bool(config.get("meta.adaptive_prompt_done", False))
    config.set("meta.adaptive_prompt_done", True, autosave=False)
    if config.save():
        return True
    config.set("meta.adaptive_prompt_done", before, autosave=False)
    return False