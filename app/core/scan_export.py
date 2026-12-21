"""scan_export.py - 把一次扫描结果写成 CSV（纯逻辑，不依赖 Qt）。

为什么用 CSV：
  界面上只能看见「此刻」的排行；想比较「开了两个 IDE 之后豆包多占了多少」
  或者把数据丢进 Excel 画趋势，就得有一份能二次处理的表格。
  JSON 适合程序，CSV 适合人——两者都留着，各干各的活。

约定：
  - 一行一个进程；未运行的 Agent 也占一行（pid 等留空），
    这样「哪些 Agent 没开」在表里一眼可见，不用回头翻界面。
  - 文件用 UTF-8 **带 BOM**（utf-8-sig）写入：Excel 双击打开中文不乱码，
    Python/pandas 读也会自动去掉 BOM。
  - 命令行截断到 300 字符（扫描层本来就只保留这么多），避免个别进程把行撑爆。
"""

from __future__ import annotations

import csv
import io
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import i18n
from .csv_safe import csv_safe
from .scanner import AgentStatus

COLUMNS: Tuple[str, ...] = (
    "agent_id",
    "agent_name",
    "vendor",
    "running",
    "process_count",
    "total_mb",
    "private_mb",
    "cpu_percent",
    "idle_sec",
    "pid",
    "process_name",
    "process_mb",
    "process_private_mb",
    "can_clean",
    "keep_hint",
    "match_reason",
    "cmdline",
)

_HEADERS_CN = {
    "agent_id": "规则 id",
    "agent_name": "Agent",
    "vendor": "厂商",
    "running": "运行中",
    "process_count": "进程数",
    "total_mb": "工作集合计(MB)",
    "private_mb": "私有合计(MB)",
    "cpu_percent": "CPU%",
    "idle_sec": "空闲(秒)",
    "pid": "PID",
    "process_name": "进程名",
    "process_mb": "工作集(MB)",
    "process_private_mb": "私有(MB)",
    "can_clean": "可清理",
    "keep_hint": "保留原因",
    "match_reason": "归属原因",
    "cmdline": "命令行",
}


def rows_from_statuses(statuses: Sequence[AgentStatus]) -> List[Dict[str, Any]]:
    """把扫描结果摊平成「一行一个进程」；未运行 Agent 产出一行空进程。"""
    rows: List[Dict[str, Any]] = []
    for status in statuses:
        base = {
            "agent_id": status.rule_id,
            "agent_name": status.name,
            "vendor": status.vendor,
            "running": "是" if status.running else "否",
            "process_count": status.process_count,
            "total_mb": f"{status.total_memory_mb:.1f}",
            "private_mb": f"{status.total_private_mb:.1f}",
            "cpu_percent": f"{status.cpu_percent:.1f}",
            "idle_sec": f"{status.idle_sec:.0f}",
        }
        if not status.processes:
            rows.append(
                {
                    **base,
                    "pid": "",
                    "process_name": "",
                    "process_mb": "",
                    "process_private_mb": "",
                    "can_clean": "",
                    "keep_hint": "",
                    "match_reason": "",
                    "cmdline": "",
                }
            )
            continue
        for proc in status.processes:
            rows.append(
                {
                    **base,
                    "pid": proc.pid,
                    "process_name": proc.name,
                    "process_mb": f"{proc.memory_mb:.1f}",
                    "process_private_mb": f"{proc.private_mb:.1f}",
                    "can_clean": "是" if proc.can_clean else "否",
                    "keep_hint": proc.keep_hint,
                    "match_reason": proc.match_reason,
                    "cmdline": proc.cmdline,
                }
            )
    return rows


def _header(column: str, with_cn: bool) -> str:
    if not with_cn:
        return column
    label = i18n.tr(_HEADERS_CN[column])
    if i18n.current_locale() == "en":
        return f"{column} ({label})"
    return f"{column}（{label}）"


def _localize_cell(column: str, value: Any) -> Any:
    """把表内的人类可读枚举 / 提示按当前语言输出；机器字段保持原样。"""
    if not isinstance(value, str) or not value:
        return value
    if column in ("running", "can_clean"):
        if value == "是":
            return i18n.tr("是")
        if value == "否":
            return i18n.tr("否")
        return value
    if column in ("keep_hint", "match_reason"):
        return i18n.translate_text(value)
    return value


def csv_text(rows: Iterable[Dict[str, Any]], with_header_cn: bool = True) -> str:
    """和 write_csv 同一套列与表头，但返回文本（写进诊断包时不必落地临时文件）。"""
    fields = [_header(column, with_header_cn) for column in COLUMNS]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                _header(column, with_header_cn): csv_safe(
                    _localize_cell(column, row.get(column, ""))
                )
                for column in COLUMNS
            }
        )
    return buffer.getvalue()


def write_csv(
    rows: Iterable[Dict[str, Any]], path: Path, with_header_cn: bool = True
) -> Tuple[Optional[Path], str]:
    """写 CSV；返回 (实际路径, 错误说明)。表头可选中英双语，方便 Excel 里读。"""
    target = Path(path).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # newline="" 是 csv 模块在 Windows 上的要求，否则每行之间会多一个空行
        target.write_text(
            "\ufeff" + csv_text(rows, with_header_cn), encoding="utf-8", newline=""
        )
        return target, ""
    except OSError as exc:
        return None, str(exc)


def default_path(base_dir: Optional[Path] = None) -> Path:
    """默认落点：数据目录下的 scan-YYYYMMDD-HHMM.csv。"""
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime())
    folder = Path(base_dir) if base_dir else Path.cwd()
    return folder / f"scan-{stamp}.csv"
