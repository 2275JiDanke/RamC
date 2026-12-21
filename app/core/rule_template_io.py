"""rule_template_io.py - 规则模板文件的导入 / 导出。

和 rules.json 的区别：
  rules.json 是「本机覆盖层」，可以按 id 改内置规则、也可以追加规则；
  模板文件面向分享，只带匹配条件和显示信息，不带 id / builtin，导入时
  重新生成 id。这样别人导入不会悄悄改掉你的同名内置规则。

文件格式：
  {"schema": "ramc/rules-template", "version": 1, "rules": [...]}

导入策略：
  - 没有进程名 / 路径关键字 / 命令行关键字的条目直接跳过；
  - 与现有规则匹配条件完全相同的条目跳过，避免重复导入；
  - 其余条目生成 custom_tpl_* id，批量写盘，只提示新增与跳过数量。
"""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .safe_json import load_json_file

SCHEMA = "ramc/rules-template"
VERSION = 1
MAX_IMPORT_RULES = 100
MAX_RULE_TEMPLATE_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 32
# L-5：外部模板单个字段 / 总预算限制，避免超大或重复列表拖慢归一化与去重。
MAX_LIST_FIELD_ITEMS = 64
MAX_LIST_ITEM_CHARS = 256
MAX_LIST_TOTAL_ITEMS = 192
MAX_LIST_TOTAL_CHARS = 32 * 1024
MAX_RULE_SCALAR_CHARS = 160
MAX_RULE_NAME_CHARS = 120
MAX_RULE_VENDOR_CHARS = 120
MAX_EXPORT_TITLE_CHARS = 160
_LIST_FIELDS = (
    "process_names",
    "exe_keywords",
    "cmdline_keywords",
    "cmdline_patterns",
    "exclude_keywords",
    "parent_names",
    "publishers",
)


def _has_condition(rule: Dict[str, Any]) -> bool:
    """是否至少有一个可用的匹配条件（v0.55.0 起包含父进程 / 发布者 / 通配符 / MCP）。"""
    if bool(rule.get("mcp", False)):
        return True
    return any(_as_list(rule.get(field)) for field in _LIST_FIELDS)


def _as_list(
    value: Any,
    *,
    max_items: int = MAX_LIST_FIELD_ITEMS,
    max_chars: int = MAX_LIST_ITEM_CHARS,
) -> List[str]:
    if max_items <= 0:
        return []
    if isinstance(value, str):
        # 限制 split 次数，避免超长逗号串一次性产生海量切分段。
        parts = value.replace("，", ",").split(",", max_items)
        source: Sequence[Any] = parts
    elif isinstance(value, (list, tuple)):
        source = value[:max_items]
    else:
        return []
    result: List[str] = []
    seen: set[str] = set()
    for item in source:
        if len(result) >= max_items:
            break
        if isinstance(item, (dict, list, tuple, set)):
            continue
        text = str(item).strip().lower()[:max_chars]
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _bounded_fields(raw: Dict[str, Any]) -> Dict[str, List[str]]:
    """跨字段共享条数与字符总预算，保证归一化工作量有界。"""
    fields: Dict[str, List[str]] = {}
    total_items = 0
    total_chars = 0
    for field in _LIST_FIELDS:
        remaining_items = min(MAX_LIST_FIELD_ITEMS, MAX_LIST_TOTAL_ITEMS - total_items)
        remaining_chars = MAX_LIST_TOTAL_CHARS - total_chars
        if remaining_items <= 0 or remaining_chars <= 0:
            fields[field] = []
            continue
        items = _as_list(raw.get(field), max_items=remaining_items)
        bounded: List[str] = []
        for text in items:
            if len(bounded) >= remaining_items:
                break
            if len(text) > remaining_chars:
                if not bounded and remaining_chars > 0:
                    bounded.append(text[:remaining_chars])
                break
            bounded.append(text)
            remaining_chars -= len(text)
        total_items += len(bounded)
        total_chars += sum(len(text) for text in bounded)
        fields[field] = bounded
    return fields


def rule_signature(rule: Dict[str, Any]) -> Tuple[Any, ...]:
    """匹配条件指纹：用于导入去重，不看名称与颜色。"""
    parts: List[Tuple[str, Any]] = [
        (field, tuple(sorted(_as_list(rule.get(field))))) for field in _LIST_FIELDS
    ]
    parts.append(("mcp", bool(rule.get("mcp", False))))
    return tuple(parts)


def _to_template(rule: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "name": str(rule.get("name") or rule.get("id") or "未命名规则")[:MAX_RULE_NAME_CHARS],
        "vendor": str(rule.get("vendor") or "")[:MAX_RULE_VENDOR_CHARS],
        "include_children": bool(rule.get("include_children", True)),
        "mcp": bool(rule.get("mcp", False)),
    }
    for field in _LIST_FIELDS:
        payload[field] = _as_list(rule.get(field))
    return payload


def export_rules(
    rules: Sequence[Dict[str, Any]], path: Path, title: str = ""
) -> Tuple[Optional[Path], str]:
    """把规则写成模板文件；返回 (路径, 错误说明)。"""
    payload = {
        "schema": SCHEMA,
        "version": VERSION,
        "_comment": (
            "RamC 规则模板：只含匹配条件，不含 id。"
            "导入时会生成新 id，不会覆盖本机内置规则。"
        ),
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "title": str(title or "").strip()[:MAX_EXPORT_TITLE_CHARS],
        "rules": [_to_template(rule) for rule in rules[:MAX_IMPORT_RULES]],
    }
    try:
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path, ""
    except OSError as exc:
        return None, str(exc)


def _normalize_imported(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = str(raw.get("name") or "").strip()[:MAX_RULE_NAME_CHARS]
    fields = _bounded_fields(raw)
    result: Dict[str, Any] = {
        "name": name or "导入的规则",
        "vendor": str(raw.get("vendor") or "导入").strip()[:MAX_RULE_VENDOR_CHARS] or "导入",
        **fields,
        "mcp": bool(raw.get("mcp", False)),
        "include_children": bool(raw.get("include_children", True)),
        "enabled": True,
    }
    if not _has_condition(result):
        return None
    return result


def load_rules(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """读取模板文件；结构不对时返回空列表与可显示的错误。"""
    raw, error = load_json_file(
        Path(path),
        max_bytes=MAX_RULE_TEMPLATE_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    if error:
        return [], error
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict) and isinstance(raw.get("rules"), list):
        entries = raw["rules"]
    else:
        return [], "结构不对：需要包含 rules 数组的 JSON 对象"
    result: List[Dict[str, Any]] = []
    for entry in entries[:MAX_IMPORT_RULES]:
        if not isinstance(entry, dict):
            continue
        normalized = _normalize_imported(entry)
        if normalized is not None:
            result.append(normalized)
    if not result:
        return [], "文件里没有可导入的规则（至少需要进程名、路径、命令行、父进程、发布者或 MCP 条件）"
    return result, ""


def prepare_import(
    existing: Iterable[Dict[str, Any]], imported: Sequence[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], int]:
    """生成带新 id 的待写入规则，返回 (新规则, 跳过的重复条数)。"""
    seen = {rule_signature(rule) for rule in existing}
    fresh: List[Dict[str, Any]] = []
    skipped = 0
    for item in imported:
        if not _has_condition(item):
            skipped += 1
            continue
        signature = rule_signature(item)
        if signature in seen:
            skipped += 1
            continue
        seen.add(signature)
        rule = copy.deepcopy(item)
        rule["id"] = f"custom_tpl_{uuid.uuid4().hex[:10]}"
        rule["builtin"] = False
        rule.setdefault("color", "#00E5CC")
        fresh.append(rule)
    return fresh, skipped
