"""startup_impact_text.py - 启动项影响评估的界面文案（AP84）。"""

from __future__ import annotations

from typing import Dict, Iterable, Optional

from ..core import i18n
from ..core.startup_impact import (
    REASON_ALREADY_DISABLED,
    REASON_HIGH_MEMORY,
    REASON_LOW_IMPACT,
    REASON_NO_SAMPLE,
    REASON_NOT_RUNNING,
    REASON_PROTECTED,
    REASON_READONLY_TASK,
    REASON_SLOW_STARTUP,
    REASON_SYSTEM_COMPONENT,
    REASON_SYSTEM_SOURCE,
    REASON_UNSUPPORTED_COMMAND,
    StartupImpact,
)

_REASON_KEYS = {
    REASON_HIGH_MEMORY: "当前内存占位偏高（≥100 MB），可考虑禁用",
    REASON_SLOW_STARTUP: "启动耗时偏长（≥3000 ms），可考虑禁用",
    REASON_LOW_IMPACT: "已采样占用较低，建议保留",
    REASON_ALREADY_DISABLED: "已禁用，无需处理",
    REASON_SYSTEM_SOURCE: "系统级 / 所有用户启动项，建议保留",
    REASON_SYSTEM_COMPONENT: "系统 / 安全组件，建议保留",
    REASON_PROTECTED: "本程序自启项，请在「设置 → 运行」中管理",
    REASON_READONLY_TASK: "登录任务为只读展示，请在任务计划程序中确认",
    REASON_NOT_RUNNING: "未检测到运行中进程，内存与启动耗时未采样；默认保留",
    REASON_UNSUPPORTED_COMMAND: "快捷方式 / 脚本未解析目标，无法采样；默认保留",
    REASON_NO_SAMPLE: "进程采样不可用，未获取到影响数据；默认保留",
}


def _fmt_number(value: float) -> str:
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 0.05:
        return f"{int(round(rounded))}"
    return f"{rounded:.1f}"


def _reason_text(impact: StartupImpact) -> str:
    key = _REASON_KEYS.get(impact.reason_code, _REASON_KEYS[REASON_NO_SAMPLE])
    return i18n.tr(key)


def impact_row_text(item_text_note: str, impact: Optional[StartupImpact]) -> str:
    """行内备注列：建议结论 + 原因 + 可得的数据。"""
    if impact is None:
        return item_text_note
    verdict = i18n.tr("建议禁用") if impact.recommended_disable else i18n.tr("建议保留")
    headline = f"{verdict}：{_reason_text(impact)}"
    data = []
    if impact.memory_mb is not None:
        data.append(
            i18n.tr(
                "内存占位 {memory} MB", memory=_fmt_number(impact.memory_mb)
            )
        )
    if impact.startup_ms is not None:
        data.append(
            i18n.tr("启动耗时 {ms} ms", ms=_fmt_number(impact.startup_ms))
        )
    elif impact.boot_delay_s is not None:
        data.append(
            i18n.tr(
                "开机后 {seconds} 秒启动（按进程创建时间估算）",
                seconds=_fmt_number(impact.boot_delay_s),
            )
        )
    if not data:
        return headline
    return f"{headline} · {'；'.join(data)}"


def impact_tooltip(
    impact: Optional[StartupImpact], note_text: str = ""
) -> str:
    if impact is None:
        return note_text
    lines = [impact_row_text("", impact)]
    if impact.pids:
        lines.append(
            i18n.tr(
                "相关进程 PID：{pids}",
                pids=", ".join(str(pid) for pid in impact.pids),
            )
        )
    if note_text:
        lines.append(i18n.tr("原备注：{note}", note=note_text))
    lines.append(
        i18n.tr(
            "评估只读：不会自动修改启动项；禁用 / 恢复仍沿用现有安全校验。"
        )
    )
    return "\n".join(lines)


def impact_summary_text(
    item_ids: Iterable[str], impacts: Dict[str, StartupImpact]
) -> str:
    """总览行：建议禁用 / 保留计数与已采样内存合计。"""
    if not impacts:
        return i18n.tr("影响评估：本次未采集到评估数据")
    assessed = [impacts[item_id] for item_id in item_ids if item_id in impacts]
    if not assessed:
        return i18n.tr("影响评估：本次未采集到评估数据")
    disable = sum(1 for impact in assessed if impact.recommended_disable)
    keep = len(assessed) - disable
    sampled = [impact for impact in assessed if impact.memory_mb is not None]
    total_memory = sum(float(impact.memory_mb or 0.0) for impact in assessed)
    return i18n.tr(
        "影响评估：建议禁用 {disable} 项、建议保留 {keep} 项；"
        "已采样 {sampled} 项内存数据，合计内存占位 {memory} MB",
        disable=disable,
        keep=keep,
        sampled=len(sampled),
        memory=_fmt_number(total_memory),
    )