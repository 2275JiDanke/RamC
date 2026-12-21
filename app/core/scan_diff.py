"""scan_diff.py - 两份扫描 CSV 的差值（纯逻辑，零 Qt）。

为什么要它：
  v0.17.0 只能把「此刻」导成 CSV；想知道「开了两个 IDE 之后谁变胖了」，
  还得自己拉 Excel 做减法。这里把同一套 CSV 读回来，按 Agent 聚合前后两份，
  直接给出增减量——回答的是「变化」，不是「现状」。

约定：
  - 列名按「（」前的前缀识别，中英双语表头都能读；没有表头里的中文也不影响。
  - 缺失的 Agent 按 0 处理：新出现的计为「新增」，消失的计为「已退出」。
  - 只按 Agent 聚合，不下钻到进程：PID 每轮都会变，逐进程对比噪音大于信息。
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


class ScanCsvError(Exception):
    """CSV 结构不可用（不是扫描导出、表头缺失等）。"""


# 对比窗口在 GUI 线程同步解析 CSV，必须先限制文件体积与行数，
# 避免误选超大文件把界面卡死或把内存吃光。
MAX_SCAN_CSV_BYTES = 8 * 1024 * 1024
MAX_SCAN_CSV_ROWS = 10_000


@dataclass(frozen=True)
class AgentTotal:
    agent_id: str
    name: str
    total_mb: float
    private_mb: float
    processes: int


@dataclass(frozen=True)
class AgentDiff:
    agent_id: str
    name: str
    before_mb: float
    after_mb: float
    before_private: float
    after_private: float
    before_processes: int
    after_processes: int

    @property
    def delta_mb(self) -> float:
        return round(self.after_mb - self.before_mb, 1)

    @property
    def delta_private(self) -> float:
        return round(self.after_private - self.before_private, 1)

    @property
    def delta_processes(self) -> int:
        return self.after_processes - self.before_processes

    @property
    def is_new(self) -> bool:
        return self.before_processes == 0 and self.after_processes > 0

    @property
    def is_gone(self) -> bool:
        return self.before_processes > 0 and self.after_processes == 0


def _base_name(field: str) -> str:
    """表头可能是「agent_id（规则 id）」，取括号前的英文列名。"""
    return field.split("（", 1)[0].split("(", 1)[0].strip().lower()


def _to_float(text: object) -> float:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _to_int(text: object) -> int:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(value):
        return 0
    try:
        return int(value)
    except (OverflowError, ValueError):
        return 0


def read_scan_csv(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """读一份扫描 CSV；返回 (行, 错误说明)。"""
    target = Path(path).expanduser()
    try:
        size = target.stat().st_size
    except OSError as exc:
        return [], f"读取失败：{exc}"
    if size > MAX_SCAN_CSV_BYTES:
        return [], (
            f"文件过大（{size / (1024 * 1024):.1f} MB，上限 "
            f"{MAX_SCAN_CSV_BYTES // (1024 * 1024)} MB），请换一份更小的扫描 CSV"
        )
    try:
        with target.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                return [], "文件是空的"
            mapping = {name: _base_name(name) for name in reader.fieldnames}
            required = {"agent_id", "agent_name"}
            if not required.issubset(set(mapping.values())):
                return [], "表头不像扫描导出：缺少 agent_id / agent_name 列"
            rows: List[Dict[str, Any]] = []
            seen_rows = 0
            for raw in reader:
                seen_rows += 1
                if seen_rows > MAX_SCAN_CSV_ROWS:
                    return [], f"CSV 行数超过上限（{MAX_SCAN_CSV_ROWS} 行），已拒绝读取"
                row = {mapping[key]: value for key, value in raw.items() if key in mapping}
                if not str(row.get("agent_id") or "").strip():
                    continue
                rows.append(row)
            return rows, ""
    except UnicodeDecodeError:
        return [], "文件不是 UTF-8 编码，请另存为 UTF-8 后重试"
    except OSError as exc:
        return [], f"读取失败：{exc}"
    except csv.Error as exc:
        return [], f"CSV 格式不对：{exc}"


def agent_totals(rows: Iterable[Dict[str, Any]]) -> Dict[str, AgentTotal]:
    """按 Agent 聚合；同一 Agent 的多行只取一次合计（导出时每行都带合计）。"""
    totals: Dict[str, AgentTotal] = {}
    for row in rows:
        agent_id = str(row.get("agent_id") or "").strip()
        if not agent_id:
            continue
        totals[agent_id] = AgentTotal(
            agent_id=agent_id,
            name=str(row.get("agent_name") or agent_id),
            total_mb=_to_float(row.get("total_mb")),
            private_mb=_to_float(row.get("private_mb")),
            processes=_to_int(row.get("process_count")),
        )
    return totals


def diff_totals(
    before: Dict[str, AgentTotal], after: Dict[str, AgentTotal]
) -> List[AgentDiff]:
    """两份聚合结果的差；按「增长最多」排序，新增/退出排在相应位置。"""
    result: List[AgentDiff] = []
    for agent_id in set(before) | set(after):
        old = before.get(agent_id)
        new = after.get(agent_id)
        name = new.name if new else old.name if old else agent_id
        result.append(
            AgentDiff(
                agent_id=agent_id,
                name=name,
                before_mb=old.total_mb if old else 0.0,
                after_mb=new.total_mb if new else 0.0,
                before_private=old.private_mb if old else 0.0,
                after_private=new.private_mb if new else 0.0,
                before_processes=old.processes if old else 0,
                after_processes=new.processes if new else 0,
            )
        )
    result.sort(key=lambda item: (-item.delta_mb, item.name.lower()))
    return result


def diff_scans(before_path: Path, after_path: Path) -> Tuple[List[AgentDiff], str]:
    """便捷入口：直接读两份 CSV 并给出差值。"""
    before_rows, error = read_scan_csv(before_path)
    if error:
        return [], f"{Path(before_path).name}：{error}"
    after_rows, error = read_scan_csv(after_path)
    if error:
        return [], f"{Path(after_path).name}：{error}"
    return diff_totals(agent_totals(before_rows), agent_totals(after_rows)), ""


def summarize(diffs: Sequence[AgentDiff], min_delta: float = 0.0) -> Dict[str, Any]:
    """给 CLI / 对话框用的汇总数字；所有指标都只统计达到阈值的同一条目集合。

    这样 before → after（delta）始终满足 after - before == delta，
    新增 / 退出计数也与表格里显示的行一致。
    """
    picked = [item for item in diffs if abs(item.delta_mb) >= min_delta]
    return {
        "agents": len(picked),
        "grew": sum(1 for item in picked if item.delta_mb > 0),
        "shrunk": sum(1 for item in picked if item.delta_mb < 0),
        "new": sum(1 for item in picked if item.is_new),
        "gone": sum(1 for item in picked if item.is_gone),
        "delta_mb": round(sum(item.delta_mb for item in picked), 1),
        "before_mb": round(sum(item.before_mb for item in picked), 1),
        "after_mb": round(sum(item.after_mb for item in picked), 1),
    }


def default_hint() -> Optional[Path]:
    """对话框初始目录：数据目录，和导出默认落点保持一致。"""
    try:
        from . import datadir

        return datadir.roaming_root()
    except Exception:  # noqa: BLE001 - 纯提示用途，取不到就交给系统默认
        return None
