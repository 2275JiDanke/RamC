"""trend_store.py - 内存趋势：按分钟聚合的本地 SQLite 摘要（v0.51.0 / 阶段 B1）。

为什么不复用 history.jsonl：
  1. history 是「清理流水」——只在上限 120 条、只记清理那一刻，回答不了
     「这个 Agent 过去 6 小时是不是只涨不落」；
  2. 趋势是「观测采样」——每分钟一条、滚动保留 7–30 天，读写形态完全不同
     （写一追加一批、读按时间范围聚合），塞进 JSONL 会越读越慢。
所以单独一个 `trend.db`，与 peaks / settles 一样属于「可再生的本地观测」：
删掉只是曲线归零，不影响设置、规则、清理历史。

存储结构（两张表，按分钟桶 ts = floor(unix 秒 / 60) * 60）：
  system_sample(ts PRIMARY KEY, used_mb, avail_mb, percent)
  agent_sample(ts, rule_id, name, ws_mb, private_mb, PRIMARY KEY(ts, rule_id))

几条硬约束：
  - 只写「运行中」的 Agent（工作集 > 0），没跑的 Agent 不留 0 行；
  - 同一分钟只落一次（`_last_bucket` 去重），`INSERT OR REPLACE` 幂等；
  - 任何 sqlite / 磁盘错误都只记一次日志并返回 False，绝不把主流程带崩；
  - 库文件损坏就挪到旁边（`.bad-<时间戳>`）重建，从下一次采样重新积累；
  - 每小时最多清理一次过期行（`PRAGMA synchronous=NORMAL`，默认回滚日志，
    不用 WAL——便携目录可能在 U 盘 / 网络盘上，多出来的 -wal/-shm 容易出问题）。
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from ..log import get_logger
from . import safe_fs

logger = get_logger("trend")

BUCKET_SEC = 60
DEFAULT_RETENTION_DAYS = 14
MIN_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 30
_PRUNE_INTERVAL_SEC = 3600
_REQUIRED_TABLES = frozenset(
    {"system_sample", "agent_sample", "event_sample", "llm_sample", "gpu_sample"}
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS system_sample (
    ts INTEGER PRIMARY KEY,
    used_mb REAL NOT NULL,
    avail_mb REAL NOT NULL,
    percent REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_sample (
    ts INTEGER NOT NULL,
    rule_id TEXT NOT NULL,
    name TEXT NOT NULL,
    ws_mb REAL NOT NULL,
    private_mb REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, rule_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_ts ON agent_sample(ts);
CREATE TABLE IF NOT EXISTS event_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    value REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_event_ts ON event_sample(ts);
CREATE INDEX IF NOT EXISTS idx_event_rule_ts ON event_sample(rule_id, ts);
CREATE TABLE IF NOT EXISTS llm_sample (
    ts INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model_count INTEGER NOT NULL DEFAULT 0,
    memory_mb REAL NOT NULL DEFAULT 0,
    vram_mb REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, provider)
);
CREATE TABLE IF NOT EXISTS gpu_sample (
    ts INTEGER PRIMARY KEY,
    used_mb REAL NOT NULL,
    total_mb REAL NOT NULL,
    name TEXT NOT NULL DEFAULT ''
);
"""


def clamp_retention(days: Any) -> int:
    try:
        value = int(round(float(days)))
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return max(MIN_RETENTION_DAYS, min(MAX_RETENTION_DAYS, value))


def default_path() -> Path:
    """趋势库跟随数据目录：便携模式下与历史、峰值在同一个文件夹。"""
    from .datadir import trend_path

    return trend_path()


@dataclass(frozen=True)
class SystemPoint:
    ts: int
    used_mb: float
    available_mb: float
    percent: float


@dataclass(frozen=True)
class AgentPoint:
    ts: int
    rule_id: str
    name: str
    ws_mb: float
    private_mb: float = 0.0


@dataclass(frozen=True)
class EventRecord:
    """一条归因事件（v0.68.0 / AP75）。

    label / detail 只放「语义 token + 短用户数据」，不放完整命令行或路径；
    展示层按当前语言把 kind + label 拼成人话，避免事件表被某一时刻的界面语言写死。
    """

    ts: int
    kind: str
    rule_id: str = ""
    label: str = ""
    detail: str = ""
    value: float = 0.0


@dataclass(frozen=True)
class RecentAgent:
    """趋势库里最近一次出现的 Agent，供归因卡的 Agent 选择器使用。"""

    rule_id: str
    name: str
    ws_mb: float
    private_mb: float = 0.0
    ts: int = 0


@dataclass(frozen=True)
class LlmProviderPoint:
    """按分钟聚合的本地模型占用采样（v0.68.0 / AP77）。"""

    ts: int
    provider: str
    model_count: int
    memory_mb: float
    vram_mb: float


@dataclass(frozen=True)
class GpuPoint:
    ts: int
    used_mb: float
    total_mb: float
    name: str = ""


@dataclass(frozen=True)
class TrendStats:
    system_rows: int = 0
    agent_rows: int = 0
    event_rows: int = 0
    llm_rows: int = 0
    gpu_rows: int = 0
    first_ts: int = 0
    last_ts: int = 0
    retention_days: int = DEFAULT_RETENTION_DAYS
    db_bytes: int = 0

    def as_dict(self) -> dict:
        return {
            "system_rows": self.system_rows,
            "agent_rows": self.agent_rows,
            "event_rows": self.event_rows,
            "llm_rows": self.llm_rows,
            "gpu_rows": self.gpu_rows,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
            "retention_days": self.retention_days,
            "db_bytes": self.db_bytes,
        }


class TrendStore:
    def __init__(
        self,
        path: Optional[str] = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        *,
        read_only: bool = False,
    ) -> None:
        self.path = Path(path).expanduser() if path else default_path()
        self.retention_days = clamp_retention(retention_days)
        self.read_only = bool(read_only)
        self._read_error = ""
        self._conn: Optional[sqlite3.Connection] = None
        self._last_bucket = 0
        self._last_llm_bucket = 0
        self._last_prune = 0.0
        self._warned = False

    @property
    def read_error(self) -> str:
        """只读打开失败原因；空串表示未失败或尚未打开。"""
        return self._read_error

    # ------------------------------------------------------------------
    # 连接与容错
    # ------------------------------------------------------------------
    def _warn(self, message: str, exc: object) -> None:
        """同一类错误只记一次：磁盘满时每分钟刷日志比不写还糟。"""
        if not self._warned:
            self._warned = True
            logger.warning("%s: %s", message, exc)

    def _open_read_only(self) -> Optional[sqlite3.Connection]:
        """AP106：快照专用只读打开，不建目录 / 不建表 / 不提交 / 不隔离改名。"""
        if self._conn is not None:
            return self._conn
        self._read_error = ""
        try:
            candidate = safe_fs.absolute_local_path(self.path)
        except (OSError, ValueError) as exc:
            self._read_error = f"趋势库不可读：路径非法（{exc}）"
            return None
        if not safe_fs.is_plain_file_no_reparse(candidate):
            self._read_error = "趋势库不可读：不是普通文件或包含链接 / 重解析点"
            return None
        conn: Optional[sqlite3.Connection] = None
        try:
            absolute = Path(os.path.abspath(str(candidate)))
            uri = absolute.as_uri() + "?mode=ro&immutable=1"
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            conn.execute("PRAGMA query_only = ON")
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            present = {str(row[0]) for row in rows if row}
            if not _REQUIRED_TABLES.issubset(present):
                raise sqlite3.DatabaseError("趋势库结构不完整")
        except (sqlite3.Error, OSError) as exc:
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
            self._read_error = (
                "趋势库不可读：文件损坏、不是有效 SQLite 数据库或结构不完整"
            )
            logger.warning("以只读方式打开内存趋势库失败：%s", exc)
            return None
        self._conn = conn
        return conn

    def _open(self) -> Optional[sqlite3.Connection]:
        if self._conn is not None:
            return self._conn
        if self.read_only:
            return self._open_read_only()
        conn: Optional[sqlite3.Connection] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=2.0)
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        except (sqlite3.Error, OSError) as exc:
            self._warn("打开内存趋势库失败，本次不记录趋势", exc)
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
            # 只有「文件在却不是数据库」才挪走；权限 / 磁盘这类挪了也没用
            if isinstance(exc, sqlite3.DatabaseError) and "not a database" in str(exc).lower():
                self._quarantine()
            return None
        self._conn = conn
        return conn

    def _quarantine(self) -> None:
        """坏库挪走再从零开始：留着只会让每次启动都报同一个错。"""
        try:
            if self.path.exists():
                bad = self.path.with_name(f"{self.path.name}.bad-{int(time.time())}")
                self.path.replace(bad)
        except OSError as exc:
            self._warn("隔离损坏的趋势库失败", exc)

    def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(sqlite3.Error):
                self._conn.close()
            self._conn = None

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def record(
        self,
        snapshot: Any,
        statuses: Iterable[Any],
        now: Optional[float] = None,
    ) -> bool:
        """记录一轮采样；同一分钟内的后续调用直接跳过，返回是否真的落盘。

        snapshot 只要有 used_mb / available_mb / percent 三个属性即可
        （MemorySnapshot）；statuses 是 AgentStatus 列表，只取运行中且
        工作集 > 0 的。用 duck typing 而不是 import，避免与 UI 层耦合。
        """
        stamp = time.time() if now is None else float(now)
        bucket = int(stamp // BUCKET_SEC) * BUCKET_SEC
        if bucket == self._last_bucket:
            return False
        agents: List[Tuple[str, str, float, float]] = []
        for status in statuses:
            if not getattr(status, "running", False):
                continue
            try:
                ws = float(getattr(status, "total_memory_mb", 0.0) or 0.0)
                private = float(getattr(status, "total_private_mb", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if ws <= 0:
                continue
            rule_id = str(getattr(status, "rule_id", "") or "")
            if not rule_id:
                continue
            name = str(getattr(status, "name", "") or rule_id)
            agents.append((rule_id, name, round(ws, 1), round(private, 1)))
        ok = self.write_bucket(
            bucket,
            float(getattr(snapshot, "used_mb", 0.0) or 0.0),
            float(getattr(snapshot, "available_mb", 0.0) or 0.0),
            float(getattr(snapshot, "percent", 0.0) or 0.0),
            agents,
        )
        if ok:
            self._last_bucket = bucket
            self.prune(now=stamp)
        return ok

    def write_bucket(
        self,
        bucket: int,
        used_mb: float,
        available_mb: float,
        percent: float,
        agents: Sequence[Tuple[str, str, float, float]] = (),
    ) -> bool:
        conn = self._open()
        if conn is None:
            return False
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO system_sample (ts, used_mb, avail_mb, percent) "
                    "VALUES (?, ?, ?, ?)",
                    (int(bucket), round(used_mb, 1), round(available_mb, 1), round(percent, 1)),
                )
                conn.execute("DELETE FROM agent_sample WHERE ts = ?", (int(bucket),))
                if agents:
                    conn.executemany(
                        "INSERT OR REPLACE INTO agent_sample "
                        "(ts, rule_id, name, ws_mb, private_mb) VALUES (?, ?, ?, ?, ?)",
                        [
                            (int(bucket), str(rule_id), str(name), round(ws, 1), round(priv, 1))
                            for rule_id, name, ws, priv in agents
                        ],
                    )
        except sqlite3.Error as exc:
            self._warn("写入内存趋势失败", exc)
            return False
        return True

    def record_llm(self, snapshot: Any, now: Optional[float] = None) -> bool:
        """记录一轮本地模型 / 显存采样；同一分钟去重，失败不抛异常（AP77）。"""
        if snapshot is None or not bool(getattr(snapshot, "enabled", False)):
            return False
        stamp = time.time() if now is None else float(now)
        bucket = int(stamp // BUCKET_SEC) * BUCKET_SEC
        if bucket == self._last_llm_bucket:
            return False
        providers = list(getattr(snapshot, "providers", []) or [])
        rows: List[Tuple[Any, ...]] = []
        for state in providers:
            provider = self._clip(getattr(state, "provider", ""), 40)
            if not provider:
                continue
            models = list(getattr(state, "models", []) or [])
            memory_mb = 0.0
            vram_mb = 0.0
            for model in models:
                try:
                    memory_mb += float(getattr(model, "size_bytes", 0) or 0) / (1024 * 1024)
                    vram_mb += float(getattr(model, "vram_bytes", 0) or 0) / (1024 * 1024)
                except (TypeError, ValueError):
                    continue
            rows.append(
                (
                    bucket,
                    provider,
                    len(models),
                    round(max(0.0, memory_mb), 1),
                    round(max(0.0, vram_mb), 1),
                )
            )
        gpu = getattr(snapshot, "gpu", None)
        gpu_row: Optional[Tuple[Any, ...]] = None
        if gpu is not None:
            try:
                gpu_used = round(max(0.0, float(getattr(gpu, "used_mb", 0) or 0)), 1)
                gpu_total = round(max(0.0, float(getattr(gpu, "total_mb", 0) or 0)), 1)
            except (TypeError, ValueError):
                gpu_used = 0.0
                gpu_total = 0.0
            if gpu_total > 0 or gpu_used > 0:
                gpu_row = (
                    bucket,
                    gpu_used,
                    gpu_total,
                    self._clip(getattr(gpu, "name", ""), 120),
                )
        if not rows and gpu_row is None:
            return False
        conn = self._open()
        if conn is None:
            return False
        try:
            with conn:
                conn.execute("DELETE FROM llm_sample WHERE ts = ?", (int(bucket),))
                if rows:
                    conn.executemany(
                        "INSERT OR REPLACE INTO llm_sample "
                        "(ts, provider, model_count, memory_mb, vram_mb) "
                        "VALUES (?, ?, ?, ?, ?)",
                        rows,
                    )
                conn.execute("DELETE FROM gpu_sample WHERE ts = ?", (int(bucket),))
                if gpu_row is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO gpu_sample "
                        "(ts, used_mb, total_mb, name) VALUES (?, ?, ?, ?)",
                        gpu_row,
                    )
        except sqlite3.Error as exc:
            self._warn("写入本地模型显存趋势失败", exc)
            return False
        self._last_llm_bucket = bucket
        self.prune(now=stamp)
        return True

    def prune(self, now: Optional[float] = None, force: bool = False) -> int:
        """删除超过保留期的行；默认每小时最多执行一次，返回删掉的行数。"""
        stamp = time.time() if now is None else float(now)
        if not force and stamp - self._last_prune < _PRUNE_INTERVAL_SEC:
            return 0
        self._last_prune = stamp
        conn = self._open()
        if conn is None:
            return 0
        cutoff = int(stamp - self.retention_days * 86400)
        try:
            with conn:
                cur = conn.execute("DELETE FROM system_sample WHERE ts < ?", (cutoff,))
                removed = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                cur = conn.execute("DELETE FROM agent_sample WHERE ts < ?", (cutoff,))
                removed += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                cur = conn.execute("DELETE FROM event_sample WHERE ts < ?", (cutoff,))
                removed += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                cur = conn.execute("DELETE FROM llm_sample WHERE ts < ?", (cutoff,))
                removed += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
                cur = conn.execute("DELETE FROM gpu_sample WHERE ts < ?", (cutoff,))
                removed += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        except sqlite3.Error as exc:
            self._warn("清理过期趋势失败", exc)
            return 0
        return removed

    def clear(self) -> bool:
        conn = self._open()
        if conn is None:
            return False
        try:
            with conn:
                conn.execute("DELETE FROM system_sample")
                conn.execute("DELETE FROM agent_sample")
                conn.execute("DELETE FROM event_sample")
                conn.execute("DELETE FROM llm_sample")
                conn.execute("DELETE FROM gpu_sample")
        except sqlite3.Error as exc:
            self._warn("清空内存趋势失败", exc)
            return False
        self._last_bucket = 0
        self._last_llm_bucket = 0
        return True

    # ------------------------------------------------------------------
    # 归因事件（v0.68.0 / AP75）
    # ------------------------------------------------------------------
    @staticmethod
    def _clip(value: Any, limit: int = 160) -> str:
        text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
        return text[:limit]

    def add_event(
        self,
        ts: float,
        kind: str,
        rule_id: str = "",
        label: str = "",
        detail: str = "",
        value: float = 0.0,
    ) -> bool:
        """追加一条事件；只做短字段约束，失败返回 False（不影响主流程）。"""
        event_kind = self._clip(kind, 40)
        if not event_kind:
            return False
        conn = self._open()
        if conn is None:
            return False
        try:
            with conn:
                conn.execute(
                    "INSERT INTO event_sample (ts, kind, rule_id, label, detail, value) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        int(float(ts)),
                        event_kind,
                        self._clip(rule_id, 120),
                        self._clip(label, 160),
                        self._clip(detail, 240),
                        round(float(value or 0.0), 2),
                    ),
                )
        except (sqlite3.Error, TypeError, ValueError) as exc:
            self._warn("写入归因事件失败", exc)
            return False
        return True

    def add_events(self, events: Iterable[EventRecord]) -> int:
        """批量追加事件，返回成功写入条数；单条非法跳过。"""
        rows: List[Tuple[Any, ...]] = []
        for event in events:
            if not isinstance(event, EventRecord):
                continue
            event_kind = self._clip(event.kind, 40)
            if not event_kind:
                continue
            try:
                stamp = int(float(event.ts))
                value = round(float(event.value or 0.0), 2)
            except (TypeError, ValueError):
                continue
            rows.append((
                stamp,
                event_kind,
                self._clip(event.rule_id, 120),
                self._clip(event.label, 160),
                self._clip(event.detail, 240),
                value,
            ))
        if not rows:
            return 0
        conn = self._open()
        if conn is None:
            return 0
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO event_sample (ts, kind, rule_id, label, detail, value) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    rows,
                )
        except sqlite3.Error as exc:
            self._warn("批量写入归因事件失败", exc)
            return 0
        return len(rows)

    def events(
        self,
        since: float,
        until: Optional[float] = None,
        rule_id: Optional[str] = None,
        limit: int = 500,
    ) -> List[EventRecord]:
        """按时间升序返回窗口内事件；超过 limit 时保留最新的一批。"""
        bounds_args, bounds = self._bounds(since, until)
        args: List[Any] = []
        clauses: List[str] = []
        if rule_id is not None:
            clauses.append("rule_id = ?")
            args.append(str(rule_id))
        clauses.append(bounds[len("WHERE "):])
        args.extend(bounds_args)
        where = " AND ".join(f"({item})" for item in clauses)
        sql = (
            "SELECT ts, kind, rule_id, label, detail, value FROM event_sample "
            f"WHERE {where} ORDER BY ts DESC, id DESC LIMIT ?"
        )
        args.append(max(1, int(limit)))
        rows = self._query(sql, args)
        rows.reverse()
        return [
            EventRecord(
                ts=int(ts),
                kind=str(kind),
                rule_id=str(rid or ""),
                label=str(label or ""),
                detail=str(detail or ""),
                value=float(value or 0.0),
            )
            for ts, kind, rid, label, detail, value in rows
        ]

    def events_for_agent(
        self,
        rule_id: str,
        since: float,
        until: Optional[float] = None,
        limit: int = 500,
    ) -> List[EventRecord]:
        """返回与某个 Agent 相关的事件：它自己的事件 + 全局事件（场景切换）。"""
        args: List[Any] = [str(rule_id)]
        bounds_args, clause = self._bounds(since, until)
        args.extend(bounds_args)
        sql = (
            "SELECT ts, kind, rule_id, label, detail, value FROM event_sample "
            f"WHERE (rule_id = ? OR rule_id = '') AND {clause[len('WHERE '):]} "
            "ORDER BY ts DESC, id DESC LIMIT ?"
        )
        args.append(max(1, int(limit)))
        rows = self._query(sql, args)
        rows.reverse()
        return [
            EventRecord(
                ts=int(ts),
                kind=str(kind),
                rule_id=str(rid or ""),
                label=str(label or ""),
                detail=str(detail or ""),
                value=float(value or 0.0),
            )
            for ts, kind, rid, label, detail, value in rows
        ]

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _query(self, sql: str, args: Sequence[Any]) -> List[Tuple[Any, ...]]:
        conn = self._open()
        if conn is None:
            return []
        try:
            return list(conn.execute(sql, args).fetchall())
        except sqlite3.Error as exc:
            self._warn("读取内存趋势失败", exc)
            return []

    @staticmethod
    def _bounds(since: float, until: Optional[float]) -> Tuple[List[Any], str]:
        args: List[Any] = [int(since)]
        clause = "WHERE ts >= ?"
        if until is not None:
            clause += " AND ts <= ?"
            args.append(int(until))
        return args, clause

    def system_series(
        self, since: float, until: Optional[float] = None
    ) -> List[SystemPoint]:
        args, clause = self._bounds(since, until)
        rows = self._query(
            f"SELECT ts, used_mb, avail_mb, percent FROM system_sample {clause} ORDER BY ts",
            args,
        )
        return [
            SystemPoint(int(ts), float(used), float(avail), float(pct))
            for ts, used, avail, pct in rows
        ]

    def system_buckets(
        self, since: float, bucket_sec: int, until: Optional[float] = None
    ) -> List[Tuple[int, float, float]]:
        """按 bucket_sec 求均值，返回 (桶起点, 已用 MB, 占用率%)，时间升序。

        桶起点用 `ts - ts % b`：SQLite 的整数除法会向下取整，取模写法在
        负数时间戳下也不会错位，且一眼能看出业务含义。
        """
        step = max(BUCKET_SEC, int(bucket_sec))
        args, clause = self._bounds(since, until)
        rows = self._query(
            f"SELECT ts - ts % {step} AS b, AVG(used_mb), AVG(percent) "
            f"FROM system_sample {clause} GROUP BY b ORDER BY b",
            args,
        )
        return [(int(b), float(used), float(pct)) for b, used, pct in rows]

    def agent_buckets(
        self, since: float, bucket_sec: int, until: Optional[float] = None
    ) -> List[Tuple[int, str, str, float]]:
        """按 bucket_sec 聚合每个 Agent 的平均工作集，返回 (桶, rule_id, 名称, MB)。"""
        step = max(BUCKET_SEC, int(bucket_sec))
        args, clause = self._bounds(since, until)
        rows = self._query(
            f"SELECT ts - ts % {step} AS b, rule_id, MAX(name), AVG(ws_mb) "
            f"FROM agent_sample {clause} GROUP BY b, rule_id ORDER BY b, rule_id",
            args,
        )
        return [(int(b), str(rid), str(name), float(ws)) for b, rid, name, ws in rows]

    def agent_series(
        self,
        rule_id: str,
        since: float,
        until: Optional[float] = None,
        bucket_sec: int = 0,
    ) -> List[AgentPoint]:
        """返回单个 Agent 的工作集 / 私有提交时间线（升序）。

        bucket_sec <= 60 时按原始分钟点返回（供归因事件对齐）；更大值按桶求均值
        （供长时间范围绘图，避免 7 天 1 万个点直接铺满控件）。
        """
        bounds_args, clause = self._bounds(since, until)
        params: List[Any] = [str(rule_id), *bounds_args]
        if int(bucket_sec or 0) > BUCKET_SEC:
            step = int(bucket_sec)
            rows = self._query(
                f"SELECT ts - ts % {step} AS b, MAX(name), AVG(ws_mb), AVG(private_mb) "
                f"FROM agent_sample WHERE rule_id = ? AND {clause[len('WHERE '):]} "
                "GROUP BY b ORDER BY b",
                params,
            )
        else:
            rows = self._query(
                "SELECT ts, name, ws_mb, private_mb FROM agent_sample "
                f"WHERE rule_id = ? AND {clause[len('WHERE '):]} ORDER BY ts",
                params,
            )
        return [
            AgentPoint(int(ts), str(rule_id), str(name or rule_id), float(ws or 0.0), float(priv or 0.0))
            for ts, name, ws, priv in rows
        ]

    def agent_memory_rows(
        self, since: float, until: Optional[float] = None
    ) -> List[Tuple[int, str, str, float]]:
        """返回窗口内全部 Agent 原始分钟采样 (ts, rule_id, name, ws_mb)，供时段基线学习。"""
        args, clause = self._bounds(since, until)
        rows = self._query(
            "SELECT ts, rule_id, name, ws_mb FROM agent_sample "
            f"{clause} ORDER BY ts, rule_id",
            args,
        )
        return [
            (int(ts), str(rule_id), str(name or rule_id), float(ws or 0.0))
            for ts, rule_id, name, ws in rows
        ]

    def agent_previous(self, rule_id: str, before: float) -> Optional[AgentPoint]:
        """取窗口起点之前最近一条采样，作为首点变化的基线；没有则返回 None。"""
        rows = self._query(
            "SELECT ts, name, ws_mb, private_mb FROM agent_sample "
            "WHERE rule_id = ? AND ts < ? ORDER BY ts DESC LIMIT 1",
            [str(rule_id), int(before)],
        )
        if not rows:
            return None
        ts, name, ws, priv = rows[0]
        return AgentPoint(int(ts), str(rule_id), str(name or rule_id), float(ws or 0.0), float(priv or 0.0))

    def llm_series(
        self,
        since: float,
        until: Optional[float] = None,
        provider: Optional[str] = None,
    ) -> List[LlmProviderPoint]:
        """返回本地模型采样（按时间升序）；provider 非空时只取该服务。"""
        args, clause = self._bounds(since, until)
        if provider is not None:
            args.append(str(provider))
            clause += " AND provider = ?"
        rows = self._query(
            "SELECT ts, provider, model_count, memory_mb, vram_mb FROM llm_sample "
            f"{clause} ORDER BY ts, provider",
            args,
        )
        return [
            LlmProviderPoint(
                ts=int(ts),
                provider=str(prov),
                model_count=int(count or 0),
                memory_mb=float(mem or 0.0),
                vram_mb=float(vram or 0.0),
            )
            for ts, prov, count, mem, vram in rows
        ]

    def gpu_series(
        self, since: float, until: Optional[float] = None
    ) -> List[GpuPoint]:
        """返回显卡显存采样（按时间升序）。"""
        args, clause = self._bounds(since, until)
        rows = self._query(
            "SELECT ts, used_mb, total_mb, name FROM gpu_sample "
            f"{clause} ORDER BY ts",
            args,
        )
        return [
            GpuPoint(
                ts=int(ts),
                used_mb=float(used or 0.0),
                total_mb=float(total or 0.0),
                name=str(name or ""),
            )
            for ts, used, total, name in rows
        ]

    def recent_agents(
        self, since: float, until: Optional[float] = None, limit: int = 20
    ) -> List[RecentAgent]:
        """每个 Agent 在窗口里最新一条采样，按工作集降序；用于选择器的候选列表。"""
        bounds_args, clause = self._bounds(since, until)
        sql = (
            "SELECT a.rule_id, a.name, a.ws_mb, a.private_mb, a.ts FROM agent_sample a "
            "JOIN (SELECT rule_id, MAX(ts) AS max_ts FROM agent_sample "
            f"{clause} GROUP BY rule_id) m "
            "ON a.rule_id = m.rule_id AND a.ts = m.max_ts "
            "ORDER BY a.ws_mb DESC, a.rule_id LIMIT ?"
        )
        rows = self._query(sql, [*bounds_args, max(1, int(limit))])
        return [
            RecentAgent(
                rule_id=str(rid),
                name=str(name or rid),
                ws_mb=float(ws or 0.0),
                private_mb=float(priv or 0.0),
                ts=int(ts or 0),
            )
            for rid, name, ws, priv, ts in rows
        ]

    def stats(self) -> TrendStats:
        conn = self._open()
        if conn is None:
            return TrendStats(retention_days=self.retention_days)
        try:
            system_rows, first_ts, last_ts = conn.execute(
                "SELECT COUNT(*), MIN(ts), MAX(ts) FROM system_sample"
            ).fetchone()
            agent_rows = conn.execute("SELECT COUNT(*) FROM agent_sample").fetchone()[0]
            event_rows = conn.execute("SELECT COUNT(*) FROM event_sample").fetchone()[0]
            llm_rows = conn.execute("SELECT COUNT(*) FROM llm_sample").fetchone()[0]
            gpu_rows = conn.execute("SELECT COUNT(*) FROM gpu_sample").fetchone()[0]
            if self.read_only:
                try:
                    db_bytes = int(safe_fs.lstat_no_follow(self.path).st_size)
                except (OSError, ValueError):
                    db_bytes = 0
            else:
                db_bytes = self.path.stat().st_size if self.path.exists() else 0
        except (sqlite3.Error, OSError) as exc:
            self._warn("读取趋势统计失败", exc)
            return TrendStats(retention_days=self.retention_days)
        return TrendStats(
            system_rows=int(system_rows or 0),
            agent_rows=int(agent_rows or 0),
            event_rows=int(event_rows or 0),
            llm_rows=int(llm_rows or 0),
            gpu_rows=int(gpu_rows or 0),
            first_ts=int(first_ts or 0),
            last_ts=int(last_ts or 0),
            retention_days=self.retention_days,
            db_bytes=int(db_bytes),
        )