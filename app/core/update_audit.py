"""update_audit.py - 本地有界更新审计日志（AP99，F-10）。

记录更新检查、暂存、应用（启动替换脚本）与回滚操作的摘要，写入
``%LOCALAPPDATA%\\RamC\\update_audit.jsonl``。日志只包含操作类型、
时间、通道、结果、版本、目标路径与错误摘要，不记录清单/安装包内容、
公钥正文或用户文件内容；不联网，也不参与任何自动安装决策。
"""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import datadir
from .safe_json import parse_json_text

AUDIT_SCHEMA = "ramc/update-audit"
AUDIT_VERSION = 1
AUDIT_FILENAME = "update_audit.jsonl"
AUDIT_MAX_BYTES = 512 * 1024
AUDIT_MAX_LINE_BYTES = 4096
AUDIT_MAX_ENTRIES = 200
AUDIT_MAX_DETAIL_CHARS = 300
AUDIT_MAX_PATH_CHARS = 600
ALLOWED_ACTIONS = frozenset({"check", "stage", "apply", "rollback"})

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)
_REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def audit_path() -> Path:
    """更新审计日志路径（位于本地数据目录，不随漫游配置迁移）。"""
    return datadir.local_root() / AUDIT_FILENAME


def _is_link_like(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = int(getattr(info, "st_file_attributes", 0) or 0)
    return bool(attrs & _REPARSE_FLAG)


def _clip(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _truncate_no_follow(path: Path) -> bool:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _BINARY | _NOFOLLOW
    try:
        fd = os.open(str(path), flags, 0o600)
        os.close(fd)
    except OSError:
        return False
    return True


def _rotate_if_needed(path: Path, incoming: int, max_bytes: int) -> bool:
    if _is_link_like(path):
        return False
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_size + incoming <= max_bytes:
        return True
    backup = path.with_name(path.name + ".1")
    if _is_link_like(backup):
        return False
    try:
        if backup.exists() or backup.is_symlink():
            if backup.is_dir() and not backup.is_symlink():
                return False
            backup.unlink()
        os.replace(path, backup)
        return True
    except OSError:
        return _truncate_no_follow(path)


def _encode_line(record: Dict[str, Any]) -> bytes:
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _append_record(record: Dict[str, Any], path: Optional[Path], max_bytes: int) -> bool:
    target = Path(path) if path is not None else audit_path()
    if target.name == "" or max_bytes <= 0:
        return False
    limit = min(AUDIT_MAX_LINE_BYTES, max_bytes)
    stored = dict(record)
    line = _encode_line(stored)
    if len(line) > limit:
        stored["detail"] = _clip(stored.get("detail"), 60)
        line = _encode_line(stored)
    if len(line) > limit:
        stored["detail"] = ""
        line = _encode_line(stored)
    if len(line) > limit:
        return False
    if _is_link_like(target) or _is_link_like(target.parent):
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    if not _rotate_if_needed(target, len(line), max_bytes):
        return False
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | _BINARY | _NOFOLLOW
    try:
        fd = os.open(str(target), flags, 0o600)
    except OSError:
        return False
    try:
        view = memoryview(line)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                return False
            view = view[written:]
    except OSError:
        return False
    finally:
        os.close(fd)
    return True


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def record_update_event(
    action: str,
    *,
    feed: str = "",
    channel: str = "",
    status: str = "",
    version: str = "",
    can_install: bool = False,
    bytes_verified: int = 0,
    elapsed_ms: int = 0,
    trigger: str = "",
    target: str = "",
    backup: str = "",
    detail: str = "",
    pid: Optional[int] = None,
    path: Optional[Path] = None,
    max_bytes: int = AUDIT_MAX_BYTES,
) -> Optional[Dict[str, Any]]:
    """追加一条更新审计记录；成功返回写入的记录，失败返回 ``None``。"""
    if action not in ALLOWED_ACTIONS:
        return None
    record: Dict[str, Any] = {
        "schema": AUDIT_SCHEMA,
        "audit_version": AUDIT_VERSION,
        "ts": now_iso(),
        "action": action,
        "status": _clip(status, 48),
        "feed": _clip(feed, AUDIT_MAX_PATH_CHARS),
        "channel": _clip(channel, 32),
        "version": _clip(version, 64),
        "can_install": bool(can_install),
        "bytes_verified": max(0, int(bytes_verified or 0)),
        "elapsed_ms": max(0, int(elapsed_ms or 0)),
        "trigger": _clip(trigger, 32),
        "target": _clip(target, AUDIT_MAX_PATH_CHARS),
        "backup": _clip(backup, AUDIT_MAX_PATH_CHARS),
        "detail": _clip(detail, AUDIT_MAX_DETAIL_CHARS),
    }
    if pid is not None:
        record["pid"] = max(0, int(pid))
    if not _append_record(record, path, max_bytes):
        return None
    return record


def record_check_result(
    result: Any,
    *,
    trigger: str = "manual",
    path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """把一次 UpdateFeedResult 摘要写入审计日志（不记录资产内容）。"""
    preview = getattr(result, "preview", None)
    version = str(getattr(preview, "version", "") or "") if preview is not None else ""
    return record_update_event(
        "check",
        feed=str(getattr(result, "feed_dir", "") or ""),
        channel=str(getattr(result, "channel", "") or ""),
        status=str(getattr(result, "status", "") or ""),
        version=version,
        can_install=bool(getattr(result, "can_install", False)),
        bytes_verified=int(getattr(result, "bytes_verified", 0) or 0),
        elapsed_ms=int(getattr(result, "elapsed_ms", 0) or 0),
        trigger=trigger,
        detail=str(getattr(result, "error", "") or ""),
        path=path,
    )


def load_update_audit(
    path: Optional[Path] = None,
    *,
    max_bytes: int = AUDIT_MAX_BYTES,
    limit: int = AUDIT_MAX_ENTRIES,
) -> List[Dict[str, Any]]:
    """有界读取最近的审计记录；坏行 / 截断行 / 链接文件全部安全跳过。"""
    target = Path(path) if path is not None else audit_path()
    if limit <= 0 or max_bytes <= 0:
        return []
    if _is_link_like(target):
        return []
    try:
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return []
            size = int(info.st_size)
            if size > max_bytes:
                stream.seek(size - max_bytes)
            data = stream.read(max_bytes)
    except (OSError, ValueError):
        return []
    text = data.decode("utf-8", errors="replace")
    records: List[Dict[str, Any]] = []
    for raw_line in reversed(text.splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        parsed, error = parse_json_text(
            line,
            max_bytes=AUDIT_MAX_LINE_BYTES,
            max_depth=4,
            prefix="更新审计日志解析失败：",
        )
        if error or not isinstance(parsed, dict):
            continue
        if parsed.get("schema") != AUDIT_SCHEMA:
            continue
        if parsed.get("action") not in ALLOWED_ACTIONS:
            continue
        records.append(parsed)
        if len(records) >= limit:
            break
    records.reverse()
    return records


def latest_check(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """返回最近一条检查记录（用于设置卡片展示上次检查时间与结论）。"""
    for record in reversed(load_update_audit(path, limit=AUDIT_MAX_ENTRIES)):
        if record.get("action") == "check":
            return record
    return None


def format_timestamp(value: object) -> str:
    """把 UTC ISO 时间戳转成本地时间文本；无法解析时原样有界返回。"""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text[:32]
