"""time_policy.py - 工作时段 / 游戏时段自动整理避让（beta0.0.9 AP155）。

用户可配置「工作时段」「游戏时段」两个时间段（支持跨午夜），落在时段内时
自动路径（定时清理、告警自动回收、守护自动回收）一律跳过，手动优化与手动
清理始终可用。每个跳过都返回稳定原因键，界面用四语目录翻译，保证原因与
决策一致。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

REASON_WORK_HOURS = "work_hours"
REASON_GAME_HOURS = "game_hours"

_LABELS = {
    REASON_WORK_HOURS: "工作时段内，自动整理已避让",
    REASON_GAME_HOURS: "游戏时段内，自动整理已避让",
}


def parse_hhmm(value: Any, fallback: str = "09:00") -> int:
    """把 HH:MM 解析为当天分钟数；非法值退回 fallback，避免配置损坏卡死。"""
    for candidate in (value, fallback):
        text = str(candidate or "").strip()
        parts = text.split(":")
        if len(parts) != 2:
            continue
        try:
            hour, minute = int(parts[0]), int(parts[1])
        except (TypeError, ValueError):
            continue
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
    return 9 * 60


def _within(now_min: int, start_min: int, end_min: int) -> bool:
    if start_min == end_min:
        return False
    if start_min < end_min:
        return start_min <= now_min < end_min
    # 跨午夜：例如 22:00–06:00
    return now_min >= start_min or now_min < end_min


def _window_enabled(config: Any, prefix: str) -> bool:
    try:
        return bool(config.get(f"cleanup.{prefix}_enabled", False))
    except Exception:  # noqa: BLE001 - 配置读不到视为未配置
        return False


def _in_window(config: Any, prefix: str, now: datetime) -> bool:
    if not _window_enabled(config, prefix):
        return False
    try:
        weekdays_only = bool(config.get(f"cleanup.{prefix}_weekdays_only", False))
    except Exception:  # noqa: BLE001
        weekdays_only = False
    if weekdays_only and now.weekday() >= 5:
        return False
    try:
        start = parse_hhmm(config.get(f"cleanup.{prefix}_start", "09:00"), "09:00")
        end = parse_hhmm(config.get(f"cleanup.{prefix}_end", "18:00"), "18:00")
    except Exception:  # noqa: BLE001
        return False
    return _within(now.hour * 60 + now.minute, start, end)


def pause_reason(config: Any, now: Optional[datetime] = None) -> str:
    """返回避让原因键；不在任何时段内返回空串。"""
    moment = now or datetime.now()
    if _in_window(config, "work_hours", moment):
        return REASON_WORK_HOURS
    if _in_window(config, "game_hours", moment):
        return REASON_GAME_HOURS
    return ""


def reason_label(reason: str) -> str:
    """把原因键转成中文可读原因（调用方负责再交给 i18n.tr）。"""
    return _LABELS.get(reason, "")


def describe(config: Any, now: Optional[datetime] = None) -> str:
    """状态条 / 侧栏使用的一句可读原因。"""
    reason = pause_reason(config, now)
    return reason_label(reason) if reason else ""
