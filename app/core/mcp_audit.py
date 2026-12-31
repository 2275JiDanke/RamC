"""mcp_audit.py - 本地有界 MCP 工具调用审计日志（beta0.0.15 AP-180）。

记录工具名、是否放行、结果码与简短摘要，写入
``%LOCALAPPDATA%\\RamC\\mcp_audit.jsonl``。日志不记录进程命令行、可执行文件路径、
用户文件内容或清理目标明细之外的信息；只保留最近 200 行供设置页只读展示。
"""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import datadir

AUDIT_SCHEMA = "ramc/mcp-audit"
AUDIT_VERSION = 1
AUDIT_FILENAME = "mcp_audit.jsonl"
AUDIT_MAX_BYTES = 512 * 1024
AUDIT_MAX_LINE_BYTES = 4096
AUDIT_MAX_DETAIL_CHARS = 240
AUDIT_DEFAULT_LIMIT = 200

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)
_REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def audit_path() -> Path:
    """审计日志路径（位于本地数据目录，不随漫游配置迁移）。"""
    return datadir.local_root() / AUDIT_FILENAME


def audit_path_for(config: Any) -> Path:
    """按 Config 所在目录定位审计日志（自定义路径/测试不会污染真实目录）。"""
    path = getattr(config, "path", None)
    if path:
        return Path(path).with_name(AUDIT_FILENAME)
    return audit_path()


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


def record_mcp_event(
    tool: str,
    *,
    allowed: bool = True,
    status: str = "ok",
    detail: str = "",
    path: Optional[Path] = None,
    max_bytes: int = AUDIT_MAX_BYTES,
) -> Optional[Dict[str, Any]]:
    """追加一条 MCP 审计记录；成功返回写入记录，失败返回 ``None``。"""
    record: Dict[str, Any] = {
        "schema": AUDIT_SCHEMA,
        "audit_version": AUDIT_VERSION,
        "ts": now_iso(),
        "tool": _clip(tool, 64),
        "allowed": bool(allowed),
        "status": _clip(status, 48),
        "detail": _clip(detail, AUDIT_MAX_DETAIL_CHARS),
    }
    if not _append_record(record, path, max_bytes):
        return None
    return record


def recent_entries(
    limit: int = 20,
    *,
    path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """只读返回最近若干条审计记录（按文件顺序，末尾最新）。"""
    target = Path(path) if path is not None else audit_path()
    cap = max(1, min(int(limit or 0), AUDIT_DEFAULT_LIMIT))
    if _is_link_like(target) or _is_link_like(target.parent):
        return []
    try:
        info = os.lstat(target)
    except OSError:
        return []
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > AUDIT_MAX_BYTES:
        return []
    try:
        flags = os.O_RDONLY | _BINARY | _NOFOLLOW
        fd = os.open(str(target), flags)
    except OSError:
        return []
    try:
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(AUDIT_MAX_BYTES + 1)
    except OSError:
        return []
    if len(raw) > AUDIT_MAX_BYTES:
        return []
    entries: List[Dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(item, dict)
            and item.get("schema") == AUDIT_SCHEMA
            and isinstance(item.get("tool"), str)
        ):
            entries.append(item)
    return entries[-cap:]
