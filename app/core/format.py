"""format.py - 数值与时间的统一格式化。

以前 dashboard / history / main_window 各写一份 _fmt_mb，单位精度与
进位阈值都不一致（1024 进位 vs 1000 进位），用户看到同一数字两种写法。
这里收敛成一份，UI 只调用，不再各自实现。
"""

from __future__ import annotations

import time
from typing import Tuple


def split_mb(mb: float) -> Tuple[str, str]:
    """把 MB 数值拆成（数值文本，单位），≥1024 自动升到 GB。"""
    try:
        value = float(mb)
    except (TypeError, ValueError):
        value = 0.0
    if abs(value) >= 1024:
        return f"{value / 1024:.2f}", "GB"
    return f"{value:.0f}", "MB"


def fmt_mb(mb: float) -> str:
    """组合形式，如 '812 MB' / '1.50 GB'。"""
    value, unit = split_mb(mb)
    return f"{value} {unit}"


def fmt_pct(percent: float, digits: int = 0) -> str:
    try:
        return f"{float(percent):.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def fmt_bytes(num: float) -> str:
    """文件 / 磁盘大小：B / KB / MB / GB / TB，1024 进位，非法值返回占位符。"""
    try:
        value = float(num)
    except (TypeError, ValueError):
        return "—"
    if value < 0 or value != value:  # NaN 或负数
        return "—"
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    if index == 0:
        return f"{int(value)} B"
    return f"{value:.1f} {units[index]}"


def fmt_time(timestamp: float, pattern: str = "%m-%d %H:%M:%S") -> str:
    """本地时间格式化；0 或非法值返回占位符，避免显示 1970。"""
    try:
        value = float(timestamp)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "—"
    try:
        return time.strftime(pattern, time.localtime(value))
    except (OSError, OverflowError, ValueError):
        return "—"


def fmt_count(value: float) -> str:
    """计数压缩：18432 -> 18k，避免长数字把一行状态文字撑爆。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if abs(number) >= 1000:
        return f"{number / 1000:.0f}k"
    return f"{number:.0f}"


def fmt_duration_ms(ms: float) -> str:
    """耗时：<1000 用毫秒，否则用秒，避免出现 3200 ms 这种读起来费劲的数字。"""
    try:
        value = float(ms)
    except (TypeError, ValueError):
        return "—"
    if value < 1000:
        return f"{value:.0f} ms"
    return f"{value / 1000:.2f} s"
