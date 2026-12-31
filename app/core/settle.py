"""settle.py - 清理后的回读：60 秒后实际回落了多少（纯逻辑 + 小文件持久化）。

为什么需要：
  历史里记的 `freed` 是 EmptyWorkingSet 当刻报告的「工作集被清掉多少」。
  系统随后可能立刻把页面拉回（Agent 正在跑），用户看到的数字就成了空头支票。
  这里在清理后等一段时间再扫一次，把「报告值」和「实测回落」并排记下来。

口径：
  - `dropped_mb`：清理前在跑、回读后仍在跑（或已退出）的 Agent，工作集减少量之和，
    逐 Agent 先取非负，避免「一个退出、一个暴涨」互相抵消；
  - `rebound_mb`：报告值减去实测回落，正数表示被系统拿回去了多少。
  两者都不改历史里的原值，只作为附注挂在同一条记录上（UI 与 CSV 都读它）。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..log import get_logger
from . import datadir
from .safe_json import load_json_file

logger = get_logger("settle")

MAX_RECORDS = 40


@dataclass
class SettleResult:
    ref_ts: float
    freed_mb: float
    before_mb: float
    after_mb: float
    dropped_mb: float
    rebound_mb: float
    agents: List[Dict[str, Any]] = field(default_factory=list)
    # AP76：60 秒回读期间系统可用内存变化（单位 MB；旧调用方 / 旧记录可为 None）
    system_avail_before_mb: Optional[float] = None
    system_avail_after_mb: Optional[float] = None
    system_delta_mb: Optional[float] = None

    @property
    def effective_mb(self) -> float:
        """有效回落：60 秒后仍留住的回落量（与 dropped_mb 同义）。"""
        return round(float(self.dropped_mb), 1)

    @property
    def refill_mb(self) -> float:
        """回填：报告释放量里被应用重新取回的部分（不小于 0）。"""
        return round(max(0.0, float(self.freed_mb) - float(self.dropped_mb)), 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref_ts": round(float(self.ref_ts), 3),
            "freed_mb": round(float(self.freed_mb), 1),
            "before_mb": round(float(self.before_mb), 1),
            "after_mb": round(float(self.after_mb), 1),
            "dropped_mb": round(float(self.dropped_mb), 1),
            "rebound_mb": round(float(self.rebound_mb), 1),
            "effective_mb": self.effective_mb,
            "refill_mb": self.refill_mb,
            "system_avail_before_mb": (
                round(float(self.system_avail_before_mb), 1)
                if self.system_avail_before_mb is not None
                else None
            ),
            "system_avail_after_mb": (
                round(float(self.system_avail_after_mb), 1)
                if self.system_avail_after_mb is not None
                else None
            ),
            "system_delta_mb": (
                round(float(self.system_delta_mb), 1) if self.system_delta_mb is not None else None
            ),
            "agents": self.agents,
        }

    @property
    def summary(self) -> str:
        """一行话，给状态条用：先说实测，再交代与报告值的差。"""
        text = f"60 秒后实测回落 {self.dropped_mb:.0f} MB"
        if self.rebound_mb > 0:
            text += f"（报告 {self.freed_mb:.0f} MB，回弹 {self.rebound_mb:.0f} MB）"
        elif self.dropped_mb > self.freed_mb + 0.5:
            text += f"（比报告 {self.freed_mb:.0f} MB 还多，含自然退出）"
        if self.system_delta_mb is not None:
            text += f"，系统可用 {self.system_delta_mb:+.0f} MB"
        return text


def _optional_mb(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, 1)


def measure(
    ref_ts: float,
    before: Dict[str, float],
    after: Dict[str, float],
    names: Optional[Dict[str, str]] = None,
    freed_mb: float = 0.0,
    system_avail_before_mb: Optional[float] = None,
    system_avail_after_mb: Optional[float] = None,
) -> SettleResult:
    """把清理前 / 回读后的 Agent 合计算成一条可存档结果。

    AP76 起可附带清理前 / 回读后的系统可用内存（MB）；两者都有时才计算
    `system_delta_mb = after - before`，缺失时保持 None，不用 0 冒充采样。
    """
    names = names or {}
    sys_before = _optional_mb(system_avail_before_mb)
    sys_after = _optional_mb(system_avail_after_mb)
    sys_delta = (
        round(sys_after - sys_before, 1)
        if sys_before is not None and sys_after is not None
        else None
    )
    rows: List[Dict[str, Any]] = []
    dropped = 0.0
    for agent_id, old in before.items():
        new = float(after.get(agent_id, 0.0) or 0.0)
        delta = max(0.0, float(old or 0.0) - new)
        dropped += delta
        if delta >= 0.5:
            rows.append(
                {
                    "id": agent_id,
                    "name": names.get(agent_id, agent_id),
                    "before_mb": round(float(old or 0.0), 1),
                    "after_mb": round(new, 1),
                    "dropped_mb": round(delta, 1),
                }
            )
    rows.sort(key=lambda row: -float(row["dropped_mb"]))
    return SettleResult(
        ref_ts=float(ref_ts),
        freed_mb=float(freed_mb),
        before_mb=round(sum(float(value or 0.0) for value in before.values()), 1),
        after_mb=round(sum(float(value or 0.0) for value in after.values()), 1),
        dropped_mb=round(dropped, 1),
        rebound_mb=round(max(0.0, float(freed_mb) - dropped), 1),
        agents=rows[:6],
        system_avail_before_mb=sys_before,
        system_avail_after_mb=sys_after,
        system_delta_mb=sys_delta,
    )


def default_path() -> Path:
    return datadir.settle_path()


class SettleStore:
    """`settles.json` 的读写：条数很少，整体重写比追加更简单可靠。"""

    def __init__(self, path: Optional[str] = None, max_records: int = MAX_RECORDS) -> None:
        self.path = Path(path).expanduser() if path else default_path()
        self.max_records = max(1, int(max_records))

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        payload, error = load_json_file(
            self.path,
            max_bytes=1 * 1024 * 1024,
            max_depth=8,
            prefix="读取回读结果失败：",
        )
        if error:
            logger.warning("读取回读结果失败: %s", error)
            return []
        records = payload.get("records") if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            return []
        return [row for row in records if isinstance(row, dict) and row.get("ref_ts")]

    def put(self, result: SettleResult) -> bool:
        rows = [row for row in self.load() if str(row.get("ref_ts")) != str(result.ref_ts)]
        rows.append(result.to_dict())
        rows = rows[-self.max_records :]
        return self._write(rows)

    def clear(self) -> bool:
        return self._write([])

    def _write(self, rows: Iterable[Dict[str, Any]]) -> bool:
        payload = {"version": 1, "records": list(rows)}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, tmp_path = tempfile.mkstemp(
                prefix="res_settle_", suffix=".json", dir=str(self.path.parent)
            )
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.path)
            return True
        except OSError as exc:
            logger.error("写入回读结果失败: %s", exc)
            return False
