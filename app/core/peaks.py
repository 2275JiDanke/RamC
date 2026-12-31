"""peaks.py - 会话峰值的跨会话记录。

为什么单独存一份、而不是塞进 config.json：
  1. 它是「观测结果」不是「用户设置」，写配置会污染「改了什么」的语义；
  2. 崩溃或损坏时最多丢一次峰值，不该连主题、规则一起赔进去。

只记真的见过的工作集最高值，绝不按当前值反向推算。超过 MAX_AGE_DAYS 的
条目在读取时丢弃——两周前的峰值对「这个 Agent 平时能涨到多少」已经没有
参考价值，留着反而误导。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from ..log import get_logger
from .safe_json import load_json_file

logger = get_logger("peaks")

MAX_AGE_DAYS = 14


def default_path() -> Path:
    """峰值默认跟随数据目录：便携模式下与本机数据完全隔离。"""
    from .datadir import peaks_path

    return peaks_path()


def load_with_error(
    path: Optional[str] = None, now: Optional[float] = None
) -> Tuple[Dict[str, Tuple[float, float]], Optional[str]]:
    """同 load()，但把「为什么是空」一并返回，供界面提示一次。

    只报读取/解析层面的问题（文件坏了、没有权限），不报过期条目——
    过期是设计行为，不是故障。
    """
    target = Path(path).expanduser() if path else default_path()
    if not target.exists():
        return {}, None
    raw, error = load_json_file(
        target,
        max_bytes=2 * 1024 * 1024,
        max_depth=8,
        prefix="峰值记录读取失败：",
    )
    if error:
        logger.warning("峰值文件读取失败，忽略：%s", error)
        return {}, f"峰值记录读取失败，本次从零开始统计：{error}"

    entries = raw.get("peaks") if isinstance(raw, dict) else None
    if not isinstance(entries, dict):
        logger.warning("峰值文件结构异常，忽略")
        return {}, "峰值记录结构异常，已忽略（不影响清理）"

    stamp = time.time() if now is None else now
    cutoff = stamp - MAX_AGE_DAYS * 86400
    result: Dict[str, Tuple[float, float]] = {}
    for rule_id, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        try:
            mb = float(entry.get("mb", 0) or 0)
            ts = float(entry.get("ts", 0) or 0)
        except (TypeError, ValueError):
            continue
        if mb <= 0 or ts < cutoff:
            continue
        result[str(rule_id)] = (mb, ts)
    return result, None


def load(path: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Tuple[float, float]]:
    """返回 {rule_id: (峰值 MB, 时间戳)}；文件缺失或损坏一律当空，不打扰用户。"""
    return load_with_error(path, now)[0]


def save(
    path: str,
    peaks: Dict[str, Tuple[float, float]],
    now: Optional[float] = None,
) -> Optional[str]:
    """原子写盘；返回写入路径，失败返回 None（调用方只记日志，不弹窗）。

    peaks 里的时间戳原样保留：如果每次退出都把 ts 刷成「现在」，14 天 TTL 就永远
    不会生效，tooltip 也会把一个两周前观测到的峰值说成今天的。
    """
    if not peaks:
        return None
    stamp = time.time() if now is None else now
    payload = {
        "version": 1,
        "saved_at": stamp,
        "peaks": {
            rule_id: {"mb": round(float(mb), 1), "ts": float(ts) or stamp}
            for rule_id, (mb, ts) in peaks.items()
            if float(mb) > 0
        },
    }
    target = Path(path).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".peaks-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
    except OSError as exc:
        logger.warning("峰值文件写入失败：%s", exc)
        return None
    return str(target)
