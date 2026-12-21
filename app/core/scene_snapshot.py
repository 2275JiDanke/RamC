"""scene_snapshot.py - 统一「问题现场快照」（v0.68.0 / AP78）。

与旧诊断包的区别：
  - 诊断包面向维护者，保留脱敏后的配置与规则原文；
  - 现场快照面向「一次问题发生时的现场」，把扫描、趋势、最近清理 / 回读、
    规则命中、自身占用、关键日志与用户备注合成一份结构化 JSON；
  - 支持直接导出单个 .json 或包含 JSON / scan.csv / 日志尾部的 .zip；
  - 外发前强脱敏：不保留任何本机路径、用户名、计算机名与敏感命令行参数。

原则：
  - 只读，不改配置、不清进程；
  - 任一子项失败都降级为该子项 `available: false`，不阻断整份快照；
  - 真正写盘失败才抛 `SnapshotError`，由 UI 原样显示，不静默成功。
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import secrets
import stat
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..log import get_logger
from . import datadir, i18n, safe_fs
from .config import APP_NAME, APP_VERSION, CONFIG_VERSION, Config
from .diagnostic import redact
from .scan_export import csv_text, rows_from_statuses

logger = get_logger("scene_snapshot")

SNAPSHOT_SCHEMA = 1
SNAPSHOT_KIND = "ramc_scene_snapshot"
DEFAULT_LOG_TAIL = 160
MAX_NOTE_CHARS = 2000
MAX_LOG_CHARS = 200_000
MAX_LOG_READ_BYTES = 64 * 1024
MAX_LOG_SOURCE_BYTES = 16 * 1024 * 1024
MAX_HISTORY_RECORDS = 20
MAX_EVENT_RECORDS = 50
MAX_RECENT_AGENTS = 12
MAX_CMD_CHARS = 300

# 提权实例导出时只允许写入受信任主体拥有且普通用户无写权限的目录
_ADMIN_OWNER_SIDS = frozenset(
    {
        "S-1-5-32-544",  # Administrators
        "S-1-5-18",  # SYSTEM
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
    }
)
_ADMIN_WRITE_SIDS = _ADMIN_OWNER_SIDS
_WRITE_ACCESS_MASK = (
    0x00000002
    | 0x00000004
    | 0x00000010
    | 0x00000040
    | 0x00000100
    | 0x00010000
    | 0x00040000
    | 0x00080000
    | 0x02000000
    | 0x10000000
    | 0x40000000
)
_SNAPSHOT_DIR_MODE = 0o700

# 带引号且含路径分隔符的整段字符串（例如 "C:\Program Files\App\app.exe"）
_QUOTED_PATH_RE = re.compile(r'"[^"\r\n]*[\\/][^"\r\n]*"|\'[^\'\r\n]*[\\/][^\'\r\n]*\'')
# Windows 盘符路径与 UNC 路径。
# 允许紧跟在短选项字母后（如 -IC:\Users\alice\file.txt），同时仍排除 URL 协议头。
_WIN_ABS_PATH_RE = re.compile(
    r'(?i)(?:(?<![A-Za-z0-9_])|(?<=-[A-Za-z0-9]))'
    r'(?:[a-z]:[\\/]|\\\\)[^\s"\'<>|,;)\]]*'
)
# 相对的反斜杠路径（如 Users\alice\secret.txt）
_WIN_REL_PATH_RE = re.compile(
    r'(?i)(?<![A-Za-z0-9_])[A-Za-z0-9_.-]+(?:\\[^\s"\'<>|,;)\]]+)+'
)
# POSIX 绝对路径；负向前瞻排除 URL 里的 ://（协议头后紧跟 // 不匹配这里）
_POSIX_ABS_PATH_RE = re.compile(
    r'(?:(?<![A-Za-z0-9_:/])|(?<=-[A-Za-z0-9]))/(?![/\\])(?:[^\s"\'<>|,;)\]]*/)?[^\s"\'<>|,;)\]]*'
)
# 邮箱与 URL 凭据同样不应出现在外发快照里
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_URL_USERINFO_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@]+@")
# 长选项 --name=value / --name；短选项仅保留单字符开关名
_LONG_ASSIGN_RE = re.compile(r"^(--[A-Za-z0-9][A-Za-z0-9_.-]{0,63})=(.*)$")
_LONG_NAME_RE = re.compile(r"^--[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SHORT_SWITCH_CHARS = frozenset("hvVqfsSLkny")


class SnapshotError(Exception):
    """收集或写盘失败。"""


def default_name(ext: str = "zip") -> str:
    suffix = "json" if ext.lower().lstrip(".") == "json" else "zip"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"RamC-snapshot-{stamp}-{secrets.token_hex(4)}.{suffix}"


def sanitize_text(text: Any) -> str:
    """去掉路径、用户名、计算机名、凭据与邮箱；可空。"""
    if text is None:
        return ""
    value = str(text)
    if not value:
        return ""
    value = redact(value)
    value = _URL_USERINFO_RE.sub(r"\1<CREDENTIALS>@", value)
    value = _EMAIL_RE.sub("<EMAIL>", value)
    value = _QUOTED_PATH_RE.sub("<PATH>", value)
    value = _WIN_ABS_PATH_RE.sub("<PATH>", value)
    value = _WIN_REL_PATH_RE.sub("<PATH>", value)
    value = _POSIX_ABS_PATH_RE.sub("<PATH>", value)
    return value


def _split_command_line(text: str) -> List[str]:
    """按空白分词并识别单 / 双引号；引号只用于分组，不保留在 token 中。"""
    tokens: List[str] = []
    buf: List[str] = []
    quote: Optional[str] = None
    for ch in text:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
            continue
        buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _short_token_safe(token: str) -> str:
    """短选项只保留开关字符，丢弃内联值与后续字符。"""
    body = token[1:]
    if not body:
        return "-"
    if len(body) == 1:
        return token if body.isalnum() else "-"
    if all(ch in _SHORT_SWITCH_CHARS for ch in body):
        return "-" + body
    first = body[0]
    if first.isalnum():
        return "-" + first
    return "<ARG>"


def sanitize_command_line(text: Any) -> str:
    """命令行按引号分词后仅保留开关名与占位符，所有参数值 / 位置参数一律不保留。"""
    cleaned = sanitize_text(text).strip()
    if not cleaned:
        return ""
    safe: List[str] = []
    for token in _split_command_line(cleaned):
        if not token:
            continue
        if token.startswith("--"):
            if token == "--":
                safe.append("--")
                continue
            match = _LONG_ASSIGN_RE.match(token)
            if match:
                safe.append(f"{match.group(1)}=<ARG>")
                continue
            if _LONG_NAME_RE.match(token):
                safe.append(token)
                continue
            safe.append("<ARG>")
            continue
        if token.startswith("-"):
            safe.append(_short_token_safe(token))
            continue
        if token.startswith("<") and token.endswith(">") and len(token) > 2:
            safe.append(token)
            continue
        safe.append("<ARG>")
    return " ".join(safe)[:MAX_CMD_CHARS]


def sanitize_obj(value: Any) -> Any:
    """递归清洗 JSON 结构；字段名保持原样，所有字符串值走同一套规则。"""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(key): sanitize_obj(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [sanitize_obj(item) for item in value]
    return sanitize_text(value)


def _iso_now(ts: Optional[float] = None) -> str:
    moment = datetime.fromtimestamp(ts if ts is not None else time.time())
    return moment.astimezone().isoformat(timespec="seconds")


def _self_usage() -> Dict[str, Any]:
    """当前进程自身占用，便于判断「卡顿是不是清理器自己造成的」。"""
    try:
        import psutil

        proc = psutil.Process()
        info = proc.memory_info()
        private = getattr(info, "private", None)
        if private is None:
            private = getattr(info, "vms", 0)
        uptime = max(0.0, time.time() - float(proc.create_time()))
        return {
            "available": True,
            "rss_mb": round(float(getattr(info, "rss", 0.0)) / 1048576, 1),
            "private_mb": round(float(private or 0.0) / 1048576, 1),
            "cpu_percent": round(float(proc.cpu_percent(interval=None)), 1),
            "threads": int(proc.num_threads()),
            "uptime_sec": round(uptime, 1),
        }
    except Exception as exc:  # noqa: BLE001 - 自身占用拿不到不阻断快照
        logger.warning("采集自身占用失败: %s", exc)
        return {"available": False, "error": sanitize_text(str(exc))}


def _memory_snapshot() -> Dict[str, Any]:
    try:
        from .memory import MemorySnapshot

        snap = MemorySnapshot.capture()
        return {
            "total_mb": round(float(snap.total_mb), 1),
            "available_mb": round(float(snap.available_mb), 1),
            "percent": round(float(snap.percent), 1),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("采集系统内存失败: %s", exc)
        return {"available": False, "error": sanitize_text(str(exc))}


def _safe_rows(statuses: List[Any]) -> List[Dict[str, Any]]:
    rows = rows_from_statuses(statuses)
    safe: List[Dict[str, Any]] = []
    for row in rows:
        clean: Dict[str, Any] = {}
        for key, value in row.items():
            if key == "cmdline":
                clean[key] = sanitize_command_line(value)
            elif isinstance(value, str):
                clean[key] = sanitize_text(value)
            else:
                clean[key] = value
        safe.append(clean)
    return safe


def _scan_section(config: Config, do_scan: bool) -> Tuple[Dict[str, Any], List[Any]]:
    statuses: List[Any] = []
    if not do_scan:
        return {
            "performed": False,
            "ok": False,
            "duration_ms": 0.0,
            "scanned_at": "",
            "memory": _memory_snapshot(),
            "agents": [],
            "processes": [],
            "error": "",
        }, statuses
    from .scanner import AgentScanner

    scan_ms = 0.0
    scan_ok = True
    error = ""
    try:
        scanner = AgentScanner(config)
        statuses = scanner.scan(config.enabled_rules())
        scan_ms = float(getattr(scanner, "last_scan_ms", 0.0) or 0.0)
    except Exception as exc:  # noqa: BLE001 - 扫描失败也要出快照
        logger.warning("现场快照扫描失败: %s", exc)
        scan_ok = False
        error = sanitize_text(str(exc))
    rows = _safe_rows(statuses) if statuses else []
    # 未运行 Agent 也可能出现在 rows 里；按 status 更准确地保留一行一个 Agent 汇总
    summary_by_agent: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        rid = str(row.get("agent_id", ""))
        if rid and rid not in summary_by_agent:
            summary_by_agent[rid] = {
                "agent_id": rid,
                "agent_name": row.get("agent_name", ""),
                "running": row.get("running", ""),
                "process_count": row.get("process_count", 0),
                "total_mb": row.get("total_mb", ""),
                "private_mb": row.get("private_mb", ""),
                "cpu_percent": row.get("cpu_percent", ""),
                "idle_sec": row.get("idle_sec", ""),
            }
    section = {
        "performed": True,
        "ok": scan_ok,
        "duration_ms": round(scan_ms, 1),
        "scanned_at": _iso_now(),
        "memory": _memory_snapshot(),
        "agents": list(summary_by_agent.values()),
        "processes": [row for row in rows if row.get("pid")],
        "error": error,
    }
    return section, statuses


def _rules_section(config: Config, statuses: List[Any]) -> Dict[str, Any]:
    status_by_id = {str(getattr(item, "rule_id", "")): item for item in statuses}
    hits: List[Dict[str, Any]] = []
    enabled_count = 0
    for rule in config.rules:
        if not isinstance(rule, dict):
            continue
        rid = str(rule.get("id") or "")
        if not rid:
            continue
        enabled = bool(rule.get("enabled", True))
        if enabled:
            enabled_count += 1
        status = status_by_id.get(rid)
        running = bool(getattr(status, "running", False)) if status is not None else False
        total_mb = float(getattr(status, "total_memory_mb", 0.0) or 0.0) if status else 0.0
        processes = int(getattr(status, "process_count", 0) or 0) if status else 0
        limit = 0.0
        if status is not None and hasattr(status, "limit_mb"):
            try:
                default_limit = float(config.get("monitor.alert_mb", 0) or 0)
                limit = float(status.limit_mb(default_limit))
            except Exception:  # noqa: BLE001
                limit = 0.0
        hits.append(
            {
                "rule_id": rid,
                "name": sanitize_text(rule.get("name") or rid),
                "enabled": enabled,
                "running": running,
                "hit": bool(running and processes > 0),
                "process_count": processes,
                "total_mb": round(total_mb, 1),
                "limit_mb": round(limit, 1),
                "over_limit": bool(limit > 0 and running and total_mb >= limit),
            }
        )
    hit_rows = [item for item in hits if item["hit"]]
    return {
        "total": len(hits),
        "enabled": enabled_count,
        "hit_count": len(hit_rows),
        "hits": hit_rows,
        "rules": hits,
    }


def _trend_section(config: Config) -> Dict[str, Any]:
    raw = str(getattr(config, "trend_path", "") or "")
    if not raw:
        return {"available": False, "error": ""}
    try:
        path = safe_fs.absolute_local_path(raw)
        info = safe_fs.lstat_no_follow(path)
    except FileNotFoundError:
        return {"available": False, "error": ""}
    except (OSError, ValueError) as exc:
        return {"available": False, "error": f"趋势库不可读：{sanitize_text(str(exc))}"}
    if (
        stat.S_ISLNK(info.st_mode)
        or bool(getattr(info, "st_file_attributes", 0) & 0x400)
        or not stat.S_ISREG(info.st_mode)
        or not safe_fs.is_plain_file_no_reparse(path)
    ):
        return {"available": False, "error": "趋势库不可读：不是普通文件或包含链接 / 重解析点"}
    from . import insights
    from .trend_store import TrendStore, clamp_retention

    store: Optional[TrendStore] = None
    try:
        store = TrendStore(
            str(path),
            retention_days=clamp_retention(config.get("monitor.trend_retention_days", 14)),
            read_only=True,
        )
        stats = store.stats().as_dict()
        if store.read_error:
            return {"available": False, "error": sanitize_text(store.read_error)}
        now = time.time()
        suspects = insights.detect_leaks(
            store.agent_buckets(now - insights.LEAK_WINDOW_SEC, insights.LEAK_BUCKET_SEC),
            now,
        )
        events = store.events(now - 7 * 86400, now, limit=MAX_EVENT_RECORDS)
        recent = store.recent_agents(now - 7 * 86400, now, limit=MAX_RECENT_AGENTS)
        return {
            "available": True,
            "enabled": bool(config.get("monitor.trend_enabled", True)),
            "stats": stats,
            "leak_suspects": sanitize_obj([item.as_dict() for item in suspects]),
            "recent_events": sanitize_obj(
                [
                    {
                        "ts": item.ts,
                        "kind": item.kind,
                        "rule_id": item.rule_id,
                        "label": item.label,
                        "detail": item.detail,
                        "value": item.value,
                    }
                    for item in events
                ]
            ),
            "recent_agents": sanitize_obj(
                [
                    {
                        "rule_id": item.rule_id,
                        "name": item.name,
                        "ws_mb": item.ws_mb,
                        "private_mb": item.private_mb,
                        "ts": item.ts,
                    }
                    for item in recent
                ]
            ),
        }
    except Exception as exc:  # noqa: BLE001 - 趋势库损坏不阻断快照
        logger.warning("现场快照读取趋势库失败: %s", exc)
        return {"available": False, "error": sanitize_text(str(exc) or "趋势库不可读")}
    finally:
        if store is not None:
            store.close()


def _recent_history(config: Config) -> Dict[str, Any]:
    try:
        records = list(config.history())
    except Exception as exc:  # noqa: BLE001
        logger.warning("现场快照读取清理历史失败: %s", exc)
        return {"count": 0, "available": False, "recent": [], "error": sanitize_text(str(exc))}
    # config.history() 按时间倒序返回，前 N 条即最近 N 条
    return {
        "available": True,
        "count": len(records),
        "recent": sanitize_obj(records[:MAX_HISTORY_RECORDS]),
        "error": "",
    }


def _recent_readback(config: Config) -> Dict[str, Any]:
    try:
        records = list(config.settle_store.load())
    except Exception as exc:  # noqa: BLE001
        logger.warning("现场快照读取回读记录失败: %s", exc)
        return {"count": 0, "available": False, "recent": [], "error": sanitize_text(str(exc))}
    return {
        "available": True,
        "count": len(records),
        "recent": sanitize_obj(records[-MAX_HISTORY_RECORDS:]),
        "error": "",
    }


def _read_log_tail_no_follow(path: Path) -> bytes:
    """不跟随链接 / 重解析点，仅读普通日志文件末尾固定字节；超限源文件拒绝。"""
    fd = safe_fs.open_no_follow(path, os.O_RDONLY)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("日志路径不是普通文件")
        if info.st_size > MAX_LOG_SOURCE_BYTES:
            raise OSError(
                f"日志文件过大（{info.st_size} B，上限 {MAX_LOG_SOURCE_BYTES} B）"
            )
        offset = max(0, int(info.st_size) - MAX_LOG_READ_BYTES)
        os.lseek(fd, offset, os.SEEK_SET)
        chunks: List[bytes] = []
        remaining = MAX_LOG_READ_BYTES
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _log_section(log_tail: int = DEFAULT_LOG_TAIL) -> Dict[str, Any]:
    count = max(0, int(log_tail))
    path = datadir.log_dir() / "ramc.log"
    if count == 0:
        return {"available": False, "tail": "", "lines": 0}
    try:
        safe_path = safe_fs.absolute_local_path(path)
        info = safe_fs.lstat_no_follow(safe_path)
    except FileNotFoundError:
        return {"available": False, "tail": "", "lines": 0}
    except (OSError, ValueError) as exc:
        logger.warning("现场快照检查日志失败: %s", exc)
        return {
            "available": False,
            "tail": "",
            "lines": 0,
            "error": sanitize_text(str(exc)),
        }
    if (
        stat.S_ISLNK(info.st_mode)
        or bool(getattr(info, "st_file_attributes", 0) & 0x400)
        or not stat.S_ISREG(info.st_mode)
    ):
        return {
            "available": False,
            "tail": "",
            "lines": 0,
            "error": "日志文件不是可安全读取的普通文件",
        }
    try:
        raw = _read_log_tail_no_follow(safe_path)
    except (OSError, ValueError) as exc:
        logger.warning("现场快照读取日志失败: %s", exc)
        return {
            "available": False,
            "tail": "",
            "lines": 0,
            "error": sanitize_text(str(exc)),
        }
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()[-count:]
    tail = sanitize_text("\n".join(lines))[-MAX_LOG_CHARS:]
    return {"available": True, "tail": tail, "lines": len(lines)}


def collect_snapshot(
    config: Config,
    *,
    scan: bool = True,
    note: str = "",
    log_tail: int = DEFAULT_LOG_TAIL,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """收集一份完整的问题现场快照（结构化 dict，已脱敏）。"""
    timestamp = time.time() if now is None else float(now)
    scan_section, statuses = _scan_section(config, scan)
    snapshot: Dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "kind": SNAPSHOT_KIND,
        "created_at": _iso_now(timestamp),
        "created_ts": int(timestamp),
        "app": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "config_version": CONFIG_VERSION,
            "python": platform.python_version(),
            "platform": sanitize_text(platform.platform()),
        },
        "note": sanitize_text(note)[:MAX_NOTE_CHARS],
        "self": _self_usage(),
        "scan": scan_section,
        "rules": _rules_section(config, statuses),
        "trend": _trend_section(config),
        "history": _recent_history(config),
        "readback": _recent_readback(config),
        "logs": _log_section(log_tail),
    }
    return sanitize_obj(snapshot)


def _snapshot_json(snapshot: Dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=2)


def _resolve_target(target: Optional[Path], fallback_ext: str = "zip") -> Path:
    if target is None:
        try:
            return safe_fs.absolute_local_path(
                datadir.local_root() / default_name(fallback_ext)
            )
        except (OSError, ValueError) as exc:
            raise SnapshotError(f"写问题现场快照失败：{exc}") from exc
    raw = str(target)
    if not raw.strip():
        raise SnapshotError("写问题现场快照失败：写入路径为空")
    try:
        absolute = os.path.abspath(os.path.expanduser(raw))
        path = safe_fs.absolute_local_path(absolute)
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"写问题现场快照失败：{exc}") from exc
    if path.suffix.lower() in (".zip", ".json"):
        return path
    try:
        return safe_fs.absolute_local_path(path / default_name(fallback_ext))
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"写问题现场快照失败：{exc}") from exc


def _is_reparse_info(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & 0x400
    )


def _validate_target_path(target: Path) -> None:
    """输出目标及所有已存在祖先不得是链接 / 重解析点；目标不得是硬链接。"""
    current = target
    while True:
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            parent = current.parent
            if parent == current:
                raise SnapshotError(f"写问题现场快照失败：无法定位输出路径根目录：{target}") from None
            current = parent
            continue
        except OSError as exc:
            raise SnapshotError(f"写问题现场快照失败：无法检查输出路径：{exc}") from exc
        if _is_reparse_info(info):
            raise SnapshotError(
                f"写问题现场快照失败：输出路径包含符号链接 / 重解析点：{current}"
            )
        if current == target:
            if not stat.S_ISREG(info.st_mode):
                raise SnapshotError(
                    f"写问题现场快照失败：输出目标不是普通文件：{target}"
                )
            nlink = int(getattr(info, "st_nlink", 1) or 1)
            if nlink > 1:
                raise SnapshotError(
                    f"写问题现场快照失败：输出目标是硬链接，已拒绝覆盖：{target}"
                )
        elif not stat.S_ISDIR(info.st_mode):
            raise SnapshotError(
                f"写问题现场快照失败：输出路径父级不是目录：{current}"
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def _is_elevated() -> bool:
    """当前是否为提权实例；探测失败按提权处理（失败关闭）。"""
    try:
        from .memory import is_admin

        return bool(is_admin())
    except Exception:  # noqa: BLE001
        return True


def _admin_only_dir_error(directory: Path) -> str:
    try:
        owner, _protected, aces = safe_fs.query_windows_dacl(directory)
    except Exception as exc:  # noqa: BLE001 - ACL 查询失败按拒绝处理
        return f"无法读取目录 ACL（{exc}）"
    if owner not in _ADMIN_OWNER_SIDS:
        return f"目录属主不是 Administrators/SYSTEM/TrustedInstaller（{owner}）"
    for ace in aces:
        if len(ace) < 4:
            return "目录 ACL 条目格式无法校验"
        ace_type, _flags, sid, mask = ace
        if ace_type == 1:  # ACCESS_DENIED_ACE_TYPE
            continue
        if ace_type != 0:
            return f"目录 ACL 含无法校验的 ACE 类型 {ace_type}"
        if sid not in _ADMIN_WRITE_SIDS and int(mask) & _WRITE_ACCESS_MASK:
            return f"目录允许普通用户写入（{sid}）"
    return ""


def _check_elevated_target_access(target: Path) -> None:
    """提权实例只允许写入管理员 / SYSTEM 控制的目录，防止覆盖用户可写路径。"""
    if not _is_elevated():
        return
    if os.name != "nt":
        raise SnapshotError("写问题现场快照失败：提权实例导出需要 Windows ACL 校验")
    current = target.parent
    while True:
        try:
            os.lstat(current)
            break
        except FileNotFoundError:
            parent = current.parent
            if parent == current:
                raise SnapshotError(
                    f"写问题现场快照失败：无法定位输出路径父目录：{target.parent}"
                ) from None
            current = parent
        except OSError as exc:
            raise SnapshotError(
                f"写问题现场快照失败：无法检查输出目录：{exc}"
            ) from exc
    while True:
        try:
            info = os.lstat(current)
        except OSError as exc:
            raise SnapshotError(
                f"写问题现场快照失败：无法检查输出目录：{exc}"
            ) from exc
        if _is_reparse_info(info) or not stat.S_ISDIR(info.st_mode):
            raise SnapshotError(
                f"写问题现场快照失败：输出父级不是普通目录或包含重解析点：{current}"
            )
        reason = _admin_only_dir_error(current)
        if reason:
            raise SnapshotError(
                "写问题现场快照失败：提权实例拒绝写入普通用户可写目录："
                f"{current}（{reason}）；请改用非提权实例导出或选择管理员专用目录"
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def build_snapshot(
    config: Config,
    target: Optional[Path] = None,
    scan: bool = True,
    note: str = "",
    log_tail: int = DEFAULT_LOG_TAIL,
) -> Path:
    """收集并写出问题现场快照；按后缀输出 .json 或 .zip，返回最终路径。"""
    wanted_ext = "json" if target is not None and Path(target).suffix.lower() == ".json" else "zip"
    out = _resolve_target(target, wanted_ext)
    _validate_target_path(out)
    _check_elevated_target_access(out)
    snapshot = collect_snapshot(config, scan=scan, note=note, log_tail=log_tail)
    payload = _snapshot_json(snapshot)
    try:
        safe_fs.ensure_plain_dir(out.parent)
        _validate_target_path(out)
        _check_elevated_target_access(out)
        if out.suffix.lower() == ".json":
            data = (payload + "\n").encode("utf-8")
        else:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
                bundle.writestr("snapshot.json", payload + "\n")
                processes = snapshot.get("scan", {}).get("processes") or []
                if processes:
                    safe_rows: List[Dict[str, Any]] = []
                    for row in processes:
                        clean = dict(row)
                        clean["cmdline"] = sanitize_command_line(clean.get("cmdline", ""))
                        safe_rows.append(clean)
                    bundle.writestr("scan.csv", csv_text(safe_rows))
                logs = snapshot.get("logs", {})
                if logs.get("available"):
                    bundle.writestr("logs/ramc.log", str(logs.get("tail", "")))
                bundle.writestr(
                    "README.txt",
                    i18n.tr("本包是 RamC 问题现场快照：")
                    + "\n"
                    + i18n.tr(
                        "- snapshot.json：扫描、趋势、最近清理 / 回读、规则命中、自身占用、"
                        "关键日志尾部与用户备注；"
                    )
                    + "\n"
                    + i18n.tr("- scan.csv：本次扫描结果（如执行了扫描）；")
                    + "\n"
                    + i18n.tr("- logs/ramc.log：最近日志尾部。")
                    + "\n"
                    + i18n.tr(
                        "所有内容均按外发标准脱敏：不包含本机路径、用户名、计算机名、"
                        "邮箱、凭据或命令行参数值；敏感参数统一替换为 <REDACTED> / <ARG>，"
                    )
                    + "\n"
                    + i18n.tr("路径统一替换为 <PATH>。脱敏为尽力而为，外发前请再确认一次。")
                    + "\n",
                )
            data = buffer.getvalue()
        safe_fs.write_new_atomic_no_follow(out, data, mode=0o600)
    except SnapshotError:
        raise
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        raise SnapshotError(f"写问题现场快照失败：{exc}") from exc
    return out


def snapshot_members(path: Path) -> List[str]:
    """测试与排查用：列出 ZIP 成员；JSON 返回自身文件名。"""
    target = Path(path)
    if target.suffix.lower() == ".json":
        return [target.name]
    with zipfile.ZipFile(target) as bundle:
        return bundle.namelist()