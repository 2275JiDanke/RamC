"""notifications.py - 应用内通知中心（v0.55.0，批次 AP36）。

为什么需要：
  告警弹卡、静默/暂停、稍后提醒、自动回收、场景避让这些事件现在都只是一闪而过的
  状态条或会自动收起的告警卡；用户当时没看屏幕就彻底错过了。通知中心把最近发生
  的事按时间倒序留一份（最多 N 条，落盘到 `notifications.json`），控制台铃铛显示
  未读数，点开能回看最近哪个 Agent 为什么提醒、什么时候清过。

设计边界：
  - 纯本地 JSON 文件，原子写；坏档 / 权限失败按空列表处理并记日志，不阻断主流程；
  - 只存标题、正文、级别、规则 id 与时间，不存命令行、路径等敏感信息；
  - 未读状态随条目持久化，关闭程序后再打开仍能看到未读角标。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..log import get_logger
from . import i18n
from .safe_json import load_json_file

logger = get_logger("notifications")

KIND_ALERT = "alert"
KIND_CLEAN = "clean"
KIND_SCENE = "scene"
KIND_SYSTEM = "system"
KIND_SCHEDULE = "schedule"

LEVEL_INFO = "info"
LEVEL_OK = "ok"
LEVEL_WARN = "warn"

DEFAULT_MAX_ITEMS = 100
MAX_BODY_CHARS = 400


@dataclass
class Notification:
    id: str
    ts: float
    kind: str = KIND_SYSTEM
    level: str = LEVEL_INFO
    title: str = ""
    body: str = ""
    rule_id: str = ""
    read: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "ts": self.ts,
            "kind": self.kind,
            "level": self.level,
            "title": self.title,
            "body": self.body,
            "rule_id": self.rule_id,
            "read": self.read,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Optional["Notification"]:
        if not isinstance(raw, dict):
            return None
        nid = str(raw.get("id") or "").strip()
        title = str(raw.get("title") or "").strip()
        if not nid or not title:
            return None
        try:
            ts = float(raw.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        return cls(
            id=nid,
            ts=ts,
            kind=str(raw.get("kind") or KIND_SYSTEM),
            level=str(raw.get("level") or LEVEL_INFO),
            title=title[:120],
            body=str(raw.get("body") or "")[:MAX_BODY_CHARS],
            rule_id=str(raw.get("rule_id") or ""),
            read=bool(raw.get("read", False)),
        )


def describe_time(ts: float, now: Optional[float] = None) -> str:
    """把时间戳转成列表里好读的相对时间。"""
    if ts <= 0:
        return i18n.tr("未知时间")
    current = time.time() if now is None else now
    delta = max(0.0, current - ts)
    if delta < 60:
        return i18n.tr("刚刚")
    if delta < 3600:
        return i18n.tr("{n} 分钟前", n=int(delta // 60))
    if delta < 86400:
        return i18n.tr("{n} 小时前", n=int(delta // 3600))
    if delta < 7 * 86400:
        return i18n.tr("{n} 天前", n=int(delta // 86400))
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    except (OSError, OverflowError, ValueError):
        return i18n.tr("较早")


class NotificationStore:
    """通知记录的加载 / 追加 / 标记已读 / 清空，全部容错。"""

    def __init__(self, path: Path, max_items: int = DEFAULT_MAX_ITEMS) -> None:
        self.path = Path(path)
        self.max_items = max(10, min(500, int(max_items)))
        self._items: List[Notification] = []
        self._loaded = False
        self._counter = 0

    # ---------- 持久化 ----------
    def load(self) -> List[Notification]:
        self._items = []
        self._loaded = True
        if not self.path.exists():
            return []
        raw, error = load_json_file(
            self.path,
            max_bytes=2 * 1024 * 1024,
            max_depth=8,
            prefix="notifications.json 读取失败：",
        )
        if error:
            logger.warning("notifications.json 读取失败（按空处理）: %s", error)
            return []
        entries = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            return []
        parsed: List[Notification] = []
        for entry in entries:
            item = Notification.from_dict(entry) if isinstance(entry, dict) else None
            if item is not None:
                parsed.append(item)
        parsed.sort(key=lambda n: n.ts, reverse=True)
        self._items = parsed[: self.max_items]
        return list(self._items)

    def _ensure(self) -> None:
        if not self._loaded:
            self.load()

    def _save(self) -> bool:
        payload = {
            "version": 1,
            "items": [item.to_dict() for item in self._items[: self.max_items]],
        }
        tmp_name = ""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix="notifications_", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
            return True
        except OSError as exc:
            logger.warning("notifications.json 写入失败: %s", exc)
            if tmp_name:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
            return False

    # ---------- 查询 ----------
    @property
    def items(self) -> List[Notification]:
        self._ensure()
        return list(self._items)

    def unread_count(self) -> int:
        self._ensure()
        return sum(1 for item in self._items if not item.read)

    def has_unread(self) -> bool:
        return self.unread_count() > 0

    # ---------- 写入 ----------
    def add(
        self,
        kind: str,
        title: str,
        body: str = "",
        level: str = LEVEL_INFO,
        rule_id: str = "",
        ts: Optional[float] = None,
    ) -> Optional[Notification]:
        """追加一条通知（新的在前）；标题为空时忽略。"""
        title = str(title or "").strip()
        if not title:
            return None
        self._ensure()
        self._counter += 1
        now = time.time() if ts is None else float(ts)
        item = Notification(
            id=f"n_{int(now * 1000)}_{self._counter}",
            ts=now,
            kind=kind,
            level=level,
            title=title[:120],
            body=str(body or "")[:MAX_BODY_CHARS],
            rule_id=str(rule_id or ""),
            read=False,
        )
        self._items.insert(0, item)
        if len(self._items) > self.max_items:
            del self._items[self.max_items :]
        self._save()
        return item

    def mark_all_read(self) -> int:
        """把全部未读标成已读，返回本次变更条数。"""
        self._ensure()
        changed = 0
        for item in self._items:
            if not item.read:
                item.read = True
                changed += 1
        if changed:
            self._save()
        return changed

    def mark_read(self, notification_id: str) -> bool:
        self._ensure()
        for item in self._items:
            if item.id == notification_id and not item.read:
                item.read = True
                self._save()
                return True
        return False

    def remove(self, notification_id: str) -> bool:
        """删除指定通知并落盘；找不到返回 False。"""
        self._ensure()
        for index, item in enumerate(self._items):
            if item.id == notification_id:
                del self._items[index]
                self._save()
                return True
        return False

    def remove_many(self, notification_ids: Iterable[str]) -> int:
        """批量删除指定通知，返回实际删除条数。"""
        self._ensure()
        wanted = {str(item) for item in notification_ids}
        if not wanted:
            return 0
        before = len(self._items)
        self._items = [item for item in self._items if item.id not in wanted]
        removed = before - len(self._items)
        if removed:
            self._save()
        return removed

    def clear(self) -> None:
        self._ensure()
        if not self._items:
            return
        self._items.clear()
        self._save()
