"""adaptive_text.py - 自适应默认值的四语文案拼装（AP81）。"""

from __future__ import annotations

from typing import Any, Optional

from ..core import adaptive, i18n


def device_text(profile: adaptive.HardwareProfile) -> str:
    if profile.disk_type == adaptive.DISK_SSD:
        disk = "SSD"
    elif profile.disk_type == adaptive.DISK_HDD:
        disk = i18n.tr("机械硬盘")
    else:
        disk = i18n.tr("磁盘类型未识别")
    if profile.is_laptop:
        device = (
            i18n.tr("笔记本（电池供电）")
            if profile.on_battery
            else i18n.tr("笔记本（接电源）")
        )
    else:
        device = i18n.tr("台式机")
    return i18n.tr(
        "检测到：{tier} GB 内存 · {disk} · {device}",
        tier=profile.tier_gb,
        disk=disk,
        device=device,
    )


def summary_text(rec: adaptive.Recommendation) -> str:
    values = rec.values
    return i18n.tr(
        "推荐：告警阈值 {alert} MB · 单 Agent 限值 {limit} MB · 告警冷却 {acd} 秒 · "
        "单 Agent 冷却 {lcd} 秒 · 扫描每 {scan} 秒 · 小进程阈值 {minp} MB · "
        "定时冷却 {scd} 分钟 · 定时频率每天 {freq} 次",
        alert=values["monitor.alert_threshold_mb"],
        limit=values["monitor.agent_limit_mb"],
        acd=values["monitor.alert_cooldown_sec"],
        lcd=values["monitor.agent_limit_cooldown_sec"],
        scan=values["monitor.scan_interval_sec"],
        minp=values["cleanup.min_process_memory_mb"],
        scd=values["cleanup.schedule_cooldown_min"],
        freq=rec.schedule_frequency,
    )


def reason_text(rec: adaptive.Recommendation) -> str:
    reason = i18n.tr("按 {tier} GB 内存档推荐", tier=rec.tier_gb)
    if "hdd" in rec.modifiers:
        reason += i18n.tr(" · 已按机械硬盘放宽扫描与定时间隔")
    if "battery" in rec.modifiers:
        reason += i18n.tr(" · 已按电池供电放宽扫描与定时间隔")
    return reason


def state_text(config: Any, rec: Optional[adaptive.Recommendation] = None) -> str:
    state = adaptive.classify(config, rec)
    if state == "recommended":
        return i18n.tr("当前：推荐默认值")
    if state == "factory":
        return i18n.tr("当前：官方默认值")
    return i18n.tr("当前：自定义（与推荐值和官方默认都不同）")