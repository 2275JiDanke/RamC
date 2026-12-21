"""ignore_template_io.py - 未识别进程忽略名单的导入 / 导出。

规则模板能分享，忽略名单却只能手改配置，团队排障时「把这几类宿主都忽略掉」
只能口头描述。这里给它同一套可分享的 JSON 契约：

    {
      "schema": "ramc/ignore-template",
      "version": 1,
      "exported_at": "...",
      "entries": ["path:c:\\work\\venv\\python.exe", "name:node.exe"]
    }

与规则模板的区别：
  - 忽略名单没有 id，天然可合并；导入时按「范围 + 值」去重；
  - 路径级条目是**本机路径**，换机器后多半失效，导出时在注释里写明；
  - 上限沿用 MAX_IGNORE_ENTRIES(100)，超出部分明确报告，不静默截断。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .ignore_rules import (
    KIND_CMDLINE,
    KIND_NAME,
    KIND_PATH,
    MAX_IGNORE_ENTRIES,
    normalize_entries,
    normalize_entry,
    split_entry,
)
from .safe_json import load_json_file

SCHEMA = "ramc/ignore-template"
VERSION = 1
MAX_IMPORT_ENTRIES = 400          # 单文件最多读这么多条，防止超大文件拖死 UI
MAX_TEMPLATE_BYTES = 1024 * 1024  # 导入文件大小上限：1 MB
MAX_JSON_DEPTH = 32               # JSON 嵌套深度上限，防止递归/深层结构

_COMMENT = (
    "RamC 忽略名单模板：条目形如 name:/path:/cmdline:。"
    "path: 条目是本机绝对路径，换机器后通常失效，分享前建议只留 name: 或 cmdline:。"
)


def export_entries(entries: Sequence[str], path: Path, title: str = "") -> Tuple[Optional[Path], str]:
    """把忽略条目写成模板；返回 (写出的路径, 错误说明)。"""
    normalized = normalize_entries(entries)
    target = Path(path).expanduser()
    payload: Dict[str, Any] = {
        "schema": SCHEMA,
        "version": VERSION,
        "_comment": _COMMENT,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "title": title or "RamC 忽略名单",
        "count": len(normalized),
        "entries": normalized,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return target, ""
    except OSError as exc:
        return None, str(exc)


def _as_list(value: object) -> List[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def _normalize_unique(items: Iterable[object]) -> List[str]:
    """逐条规范化并按「范围 + 值」去重，不套用 100 条配置上限。

    导入文件可能包含超过 100 条的条目，需要全部返回给 merge_entries，
    才能准确统计因 MAX_IGNORE_ENTRIES 上限被丢弃的 overflow 数量。
    """
    result: List[str] = []
    seen = set()
    for item in items:
        entry = normalize_entry(str(item))
        if entry is None:
            continue
        key = entry.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def load_entries(path: Path) -> Tuple[List[str], str]:
    """读取模板；结构不对时返回空列表与可显示的错误。"""
    raw, error = load_json_file(
        path,
        max_bytes=MAX_TEMPLATE_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    if error:
        return [], error
    if isinstance(raw, list):
        items = _as_list(raw)
    elif isinstance(raw, dict):
        items = _as_list(raw.get("entries")) or _as_list(raw.get("ignore"))
    else:
        return [], "结构不对：需要 entries 数组，或直接给一个字符串数组"
    if not items:
        return [], "文件里没有可导入的忽略条目"
    if len(items) > MAX_IMPORT_ENTRIES:
        return [], (
            f"文件条目过多：共 {len(items)} 条，超过单次导入上限 "
            f"{MAX_IMPORT_ENTRIES} 条，请拆分后再导入"
        )
    normalized = _normalize_unique(items)
    if not normalized:
        return [], "条目都是空值，无法导入"
    return normalized, ""


def merge_entries(
    existing: Iterable[str], imported: Sequence[str]
) -> Tuple[List[str], int, int, int]:
    """合并忽略名单，返回 (合并结果, 新增条数, 跳过条数, 因上限丢弃条数)。

    先判断重复并计入 skipped，再判断 100 条上限并计入 overflow：
    名单已满时，重复条目仍然只是「跳过」，不能被错算成「因上限丢弃」。
    """
    base = normalize_entries(existing)
    merged = list(base)
    seen = {entry.casefold() for entry in merged}
    added = 0
    skipped = 0
    overflow = 0
    for entry in _normalize_unique(imported):
        key = entry.casefold()
        if key in seen:
            skipped += 1
            continue
        if len(merged) >= MAX_IGNORE_ENTRIES:
            overflow += 1
            continue
        merged.append(entry)
        seen.add(key)
        added += 1
    return merged, added, skipped, overflow


def describe_entries(entries: Sequence[str]) -> List[str]:
    """给预览列表用的简短标签（保持与 UI 一致）。"""
    labels: List[str] = []
    for entry in entries:
        kind, value = split_entry(entry)
        if kind == KIND_PATH:
            labels.append(f"路径 · {value}")
        elif kind == KIND_CMDLINE:
            labels.append(f"命令行 · {value}")
        else:
            labels.append(f"进程名 · {value}")
    return labels


# ----------------------------------------------------------------------
# 冲突检查（换机器后 path: 条目多半失效）
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class TemplateAudit:
    """一份忽略模板在本机的可用性检查结果。

    只有 `path:` 条目会失效：它记的是导出那台机器的绝对路径。
    这里不猜「同一个程序装到了别处」，只如实报告本机找不到文件的条目，
    由用户决定是跳过还是照导入（照导入也不会报错，只是永远不会命中）。
    """

    total: int = 0
    names: int = 0
    cmdlines: int = 0
    paths: int = 0
    missing: Tuple[str, ...] = ()

    @property
    def stale_count(self) -> int:
        return len(self.missing)

    @property
    def usable_count(self) -> int:
        return self.total - self.stale_count

    def summary(self) -> str:
        """一行摘要，给 CLI 与对话框共用。"""
        if not self.stale_count:
            return f"{self.total} 条：进程名 {self.names} · 路径 {self.paths} · 命令行 {self.cmdlines}"
        return (
            f"{self.total} 条，其中 {self.stale_count} 条路径级条目在本机找不到文件"
            f"（进程名 {self.names} · 路径 {self.paths} · 命令行 {self.cmdlines}）"
        )


def _is_local_probe_path(value: str) -> bool:
    """只允许探测本地盘符路径，拒绝 UNC / 设备路径 / 相对路径。

    Windows 上对 \\\\server\\share 调用 os.path.exists() 会发起 SMB 连接并
    发送 NetNTLM 认证，导入不可信模板时必须在探测前拦截网络路径。
    """
    text = str(value or "").strip()
    if not text:
        return False
    if text.startswith(("\\\\", "//", "\\/", "/\\")):
        return False
    if os.name == "nt":
        return (
            len(text) >= 3
            and text[0].isalpha()
            and text[1] == ":"
            and text[2] in "\\/"
        )
    return os.path.isabs(text) and not text.startswith("//")


def audit_entries(
    entries: Sequence[str],
    exists: Optional[Callable[[str], bool]] = None,
) -> TemplateAudit:
    """检查模板条目在本机是否可用；`exists` 可注入，便于测试。"""
    probe = exists or os.path.exists
    names = cmdlines = paths = 0
    missing: List[str] = []
    seen = set()
    for raw in entries:
        entry = normalize_entry(str(raw))
        if entry is None:
            continue
        key = entry.casefold()
        if key in seen:
            continue
        seen.add(key)
        kind, value = split_entry(entry)
        if kind == KIND_PATH:
            paths += 1
            found = False
            if _is_local_probe_path(value):
                try:
                    found = bool(probe(value))
                except OSError:
                    found = False
            if not found:
                missing.append(entry)
        elif kind == KIND_CMDLINE:
            cmdlines += 1
        elif kind == KIND_NAME:
            names += 1
    return TemplateAudit(
        total=names + paths + cmdlines,
        names=names,
        cmdlines=cmdlines,
        paths=paths,
        missing=tuple(missing),
    )


def drop_stale_entries(entries: Sequence[str], audit: TemplateAudit) -> List[str]:
    """去掉审计判定失效的路径条目，其余原样保留（顺序不变）。"""
    stale = {entry.casefold() for entry in audit.missing}
    kept: List[str] = []
    for entry in normalize_entries(entries):
        if entry.casefold() in stale:
            continue
        kept.append(entry)
    return kept


def default_path(base_dir: Optional[Path] = None) -> Path:
    """默认导出位置：数据目录下的 ignore-template-YYYYMMDD.json。"""
    stamp = time.strftime("%Y%m%d", time.localtime())
    folder = Path(base_dir) if base_dir else Path.cwd()
    return folder / f"ignore-template-{stamp}.json"
