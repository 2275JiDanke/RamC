"""history_store.py - 清理历史：append-only 的 JSONL 日志。

为什么不再放在 config.json：
  1. 历史是「只增不改」的流水，塞进配置后每次 `save()` 都要重写整份 120 条记录；
  2. 配置一旦损坏被隔离，历史记录跟着一起没了；
  3. 配置该只放「用户设置」，日志放日志的地方，出问题也好单独清理。

文件格式：每行一个 JSON 对象，新的写在文件尾；读取时反转成倒序返回。
写入只 append，不解析全文；行数超过上限 2 倍时才压缩重写一次（原子替换）。
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..log import get_logger
from . import i18n
from .csv_safe import csv_safe

logger = get_logger("history")

MAX_RECORDS = 120
# 单行上限：历史记录很小，超长行视为损坏并跳过
MAX_LINE_CHARS = 64 * 1024

# ---- 来源分类 ----
# scope 是自由文本：手动是「选中清理」，一键优化是「一键优化」，定时是「定时清理」，
# 告警是「<Agent> 提醒清理」。判定用等值 / 后缀而不是子串——Agent 名字里带「清理」
# 这类词时，子串匹配会把来源认错。
SCOPE_FILTERS: List[Tuple[str, str]] = [
    ("all", "全部来源"),
    ("optimize", "一键优化"),
    ("schedule", "定时清理"),
    ("alert", "提醒清理"),
    ("manual", "选中清理"),
    ("other", "其他来源"),
]

SCOPE_KINDS: Tuple[str, ...] = tuple(key for key, _label in SCOPE_FILTERS)

_SCOPE_LABELS: Dict[str, str] = dict(SCOPE_FILTERS)


def scope_label(kind: str) -> str:
    return _SCOPE_LABELS.get(kind, _SCOPE_LABELS["other"])


def classify_scope(scope: Any) -> str:
    """把一条记录的 `scope` 归成五类之一，供记录页按来源筛选。

    未知来源归 `other` 而不是硬塞进手动——老版本或将来新增的调用方
    写的自定义范围，不该在「选中清理」里冒充手动。
    """
    text = str(scope or "").strip()
    if not text:
        return "other"
    if text.endswith("提醒清理"):
        return "alert"
    # v0.52.0：计划任务兜底写的是「定时清理（计划任务兜底）」，同样归定时清理，
    # 否则记录页筛「定时清理」会漏掉它，周报也会把它算进「其他来源」。
    if text == "定时清理" or text.startswith("定时清理（"):
        return "schedule"
    if text == "一键优化":
        return "optimize"
    if text in ("选中清理", "清理"):
        return "manual"
    return "other"

def display_scope(value: Any) -> str:
    """界面 / CSV / 导出里的来源显示；记录内的原始 scope 仍保留中文规范值用于筛选。"""
    text = str(value or "清理").strip() or "清理"
    if text.endswith("提醒清理"):
        prefix = text[: -len("提醒清理")].strip()
        if prefix:
            return i18n.tr("{name} 提醒清理", name=prefix)
        return i18n.tr("提醒清理")
    return i18n.translate_text(text)


# CSV 表头：顺序按「人读数」的直觉来，内部字段名只在括号里提示
CSV_COLUMNS: List[Tuple[str, Callable[[Dict[str, Any]], Any]]] = [
    ("时间", lambda r: _fmt_ts(r.get("ts"))),
    ("范围", lambda r: display_scope(r.get("scope", "清理"))),
    ("请求进程", lambda r: r.get("pids", 0)),
    ("清理进程", lambda r: r.get("cleaned", r.get("pids", 0))),
    ("跳过", lambda r: r.get("skipped", 0)),
    ("释放(MB)", lambda r: round(float(r.get("freed", 0) or 0), 2)),
    ("工作集(MB)", lambda r: round(float(r.get("reclaimed", 0) or 0), 2)),
    ("缓存(MB)", lambda r: round(float(r.get("cache", 0) or 0), 2)),
    ("缺页(次)", lambda r: int(r.get("refaults", 0) or 0)),
    ("磁盘读(MB)", lambda r: round(float(r.get("io_read", 0) or 0), 2)),
    ("磁盘写(MB)", lambda r: round(float(r.get("io_write", 0) or 0), 2)),
    ("层级", lambda r: r.get("level", "L1")),
    ("系统动作", lambda r: r.get("system") or ""),
    ("60 秒实测(MB)", lambda r: _settle_dropped(r)),
    ("各 Agent 释放", lambda r: _agent_text(r)),
]


def _settle_dropped(record: Dict[str, Any]) -> Any:
    """回读结果里的实际回落；没回读过的记录留空，而不是写 0 让人误以为「一点没回」。"""
    settle = record.get("settle")
    if not isinstance(settle, dict):
        return ""
    try:
        return round(float(settle.get("dropped_mb", 0) or 0), 1)
    except (TypeError, ValueError):
        return ""


def _agent_text(record: Dict[str, Any]) -> str:
    """把逐 Agent 明细压成一格：`豆包 812MB / Cursor 300MB`。

    v0.4.9 之前的记录没有 agents 字段，返回空串而不是报错。
    """
    rows = record.get("agents")
    if not isinstance(rows, list):
        return ""
    parts: List[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            mb = float(row.get("mb", 0) or 0)
        except (TypeError, ValueError):
            continue
        if mb <= 0:
            continue
        name = str(row.get("name") or row.get("id") or "?")
        parts.append(f"{name} {mb:.0f}MB")
    return " / ".join(parts)


def _fmt_ts(value: Any) -> str:
    try:
        stamp = float(value or 0)
    except (TypeError, ValueError):
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp)) if stamp else ""


def history_csv(records: Iterable[Dict[str, Any]]) -> str:
    """把历史记录转成 CSV 文本（时间从旧到新，方便直接画趋势）。

    缺字段的老记录留空/0 而不是报错：v0.4.1 之前的记录没有代价字段，
    导出时不该整份失败。
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([i18n.tr(name) for name, _getter in CSV_COLUMNS])
    for record in reversed([item for item in records if isinstance(item, dict)]):
        row = []
        for _name, getter in CSV_COLUMNS:
            try:
                row.append(csv_safe(getter(record)))
            except Exception:  # noqa: BLE001 - 单字段异常不该毁掉整次导出
                row.append("")
        writer.writerow(row)
    return buffer.getvalue()


def write_history_csv(path: Path, records: Iterable[Dict[str, Any]]) -> Path:
    """写 UTF-8 BOM 的 CSV：Excel 直接双击打开不会把中文显示成乱码。"""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\ufeff" + history_csv(records), encoding="utf-8", newline="")
    return target


def write_csv_rows(
    path: Path, header: Iterable[str], rows: Iterable[Iterable[Any]]
) -> Path:
    """通用 CSV 写出（带 BOM）；供按周汇总等「非逐条记录」的视图复用。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([csv_safe(cell) for cell in header])
    for row in rows:
        writer.writerow([csv_safe(cell) for cell in row])
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\ufeff" + buffer.getvalue(), encoding="utf-8", newline="")
    return target


def default_path() -> Path:
    """历史是「可再生的本地日志」，默认放 LOCALAPPDATA，不跟漫游配置一起同步。

    `--data-dir` 优先：便携模式下历史也留在同一目录，拔盘即走。
    """
    from .datadir import history_path

    return history_path()


class HistoryStore:
    def __init__(self, path: Optional[str] = None, max_records: int = MAX_RECORDS) -> None:
        self.path = Path(path).expanduser() if path else default_path()
        self.max_records = max(1, int(max_records))

    # ---------- 读 ----------
    def records(self) -> List[Dict[str, Any]]:
        """按时间倒序返回；坏行跳过，不让一条脏数据毁掉整页。"""
        if not self.path.exists():
            return []
        items: List[Dict[str, Any]] = []
        try:
            with open(self.path, encoding="utf-8") as handle:
                while True:
                    line = handle.readline(MAX_LINE_CHARS + 1)
                    if not line:
                        break
                    if len(line) > MAX_LINE_CHARS:
                        while line and not line.endswith("\n"):
                            line = handle.readline(MAX_LINE_CHARS + 1)
                        continue
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(record, dict):
                        items.append(record)
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("读取清理历史失败: %s", exc)
            return []
        items.reverse()
        return items[: self.max_records]

    def count(self) -> int:
        if not self.path.exists():
            return 0
        try:
            with open(self.path, encoding="utf-8") as handle:
                return sum(1 for line in handle if line.strip())
        except (OSError, UnicodeDecodeError):
            return 0

    # ---------- 写 ----------
    def append(self, record: Dict[str, Any]) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.error("写入清理历史失败: %s", exc)
            return False
        if self.count() > self.max_records * 2:
            self._compact()
        return True

    def clear(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8"):
                pass
            return True
        except OSError as exc:
            logger.error("清空清理历史失败: %s", exc)
            return False

    def _compact(self) -> None:
        """只保留最近 max_records 条，原子替换，避免文件无线增长。"""
        keep = list(reversed(self.records()))     # 转成从旧到新写回
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_path = tempfile.mkstemp(
            prefix="res_hist_", suffix=".jsonl", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                for record in keep:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.path)
        except Exception as exc:  # noqa: BLE001
            logger.error("压缩清理历史失败: %s", exc)
            if os.path.exists(tmp_path):
                with contextlib.suppress(OSError):
                    os.remove(tmp_path)

    # ---------- 迁移 ----------
    def migrate_from(self, legacy: List[Dict[str, Any]]) -> int:
        """把旧配置里的 meta.history 搬进 jsonl；已有记录时不重复搬。"""
        if not legacy or self.count() > 0:
            return 0
        moved = 0
        for record in reversed(legacy):     # 旧数据是倒序，写回要从旧到新
            if isinstance(record, dict) and self.append(record):
                moved += 1
        if moved:
            logger.info("已把 %d 条清理历史从 config.json 迁到 %s", moved, self.path.name)
        return moved
