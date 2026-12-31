"""app_profiles.py - 受管应用（Managed App Profile）视图与规则辅助。

RamC 早期围绕 AI Agent 构建，持久化键沿用 `agents.rules`。本模块在不破坏
旧配置的前提下，把规则抽象为「受管应用」：分类、优先级、展示标签与从运行
进程创建规则的预填逻辑都集中在这里，供扫描器、设置页、规则对话框与 CLI 使用。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List

from .config.app_profile_data import (
    CATEGORY_DEFAULT,
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    HEAVY_APP_RULES,
    PROFILE_SCHEMA_VERSION,
)

__all__ = [
    "CATEGORY_DEFAULT",
    "CATEGORY_LABELS",
    "CATEGORY_ORDER",
    "HEAVY_APP_RULES",
    "category_label",
    "category_options",
    "ensure_rule_defaults",
    "normalize_category",
    "ordered_rules",
    "rule_category",
    "rule_priority",
    "suggest_rule_from_process",
    "unique_rule_id",
]

_ID_RE = re.compile(r"[^a-z0-9._-]+")
_PALETTE = ("#0EA5E9", "#8B5CF6", "#10B981", "#F59E0B", "#EF4444", "#14B8A6", "#6366F1")


def normalize_category(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in CATEGORY_ORDER else CATEGORY_DEFAULT


def rule_category(rule: Dict[str, Any]) -> str:
    return normalize_category(rule.get("category", CATEGORY_DEFAULT))


def category_label(category: Any) -> str:
    key = normalize_category(category)
    return CATEGORY_LABELS.get(key, CATEGORY_LABELS[CATEGORY_DEFAULT])


def category_options() -> tuple[tuple[str, str], ...]:
    """返回 (分类键, 展示标签) 列表，供筛选器与规则对话框复用。"""
    return tuple((key, CATEGORY_LABELS[key]) for key in CATEGORY_ORDER)


def rule_priority(rule: Dict[str, Any]) -> int:
    value = rule.get("priority", 0)
    if isinstance(value, bool):
        return 0
    try:
        return max(-100, min(100, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def ordered_rules(rules: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 priority 从高到低稳定排序；同优先级保持规则表原顺序。"""
    return sorted(rules, key=lambda rule: -rule_priority(rule))


def ensure_rule_defaults(rule: Dict[str, Any]) -> bool:
    """为旧规则补齐分类与优先级字段；返回是否有改动。"""
    changed = False
    if "category" not in rule:
        rule["category"] = CATEGORY_DEFAULT
        changed = True
    elif normalize_category(rule.get("category")) != rule.get("category"):
        rule["category"] = normalize_category(rule.get("category"))
        changed = True
    if "priority" not in rule:
        rule["priority"] = 0
        changed = True
    if "protected_children" not in rule:
        rule["protected_children"] = []
        changed = True
    if "auto_trim_allowed" not in rule:
        rule["auto_trim_allowed"] = True
        changed = True
    if "signature_publishers" not in rule:
        rule["signature_publishers"] = []
        changed = True
    if "profile_source" not in rule:
        rule["profile_source"] = "builtin" if rule.get("builtin") else "custom"
        changed = True
    if "profile_version" not in rule:
        rule["profile_version"] = str(PROFILE_SCHEMA_VERSION)
        changed = True
    if "suggested_scene" not in rule:
        rule["suggested_scene"] = ""
    return changed


def unique_rule_id(base: str, existing_ids: Iterable[str]) -> str:
    raw = _ID_RE.sub("-", str(base or "").strip().lower()).strip("-") or "managed-app"
    raw = raw[:64]
    taken = {str(item) for item in existing_ids}
    if raw not in taken:
        return raw
    index = 2
    while f"{raw}-{index}" in taken:
        index += 1
    return f"{raw}-{index}"


def suggest_rule_from_process(
    process_name: str,
    exe_path: str = "",
    *,
    existing_ids: Iterable[str] = (),
    name: str = "",
    category: str = "other",
) -> Dict[str, Any]:
    """由未识别进程预填一条可编辑的受管应用规则。

    进程名小写精确匹配；提供 exe 路径时追加安装路径关键字；默认继承子进程树，
    这样 Electron/Chromium 类应用的辅助进程可归入同一档案。
    """
    exe_name = os.path.basename(str(process_name or exe_path or "").strip().strip('"')).lower()
    if not exe_name and exe_path:
        exe_name = os.path.basename(exe_path.strip().strip('"')).lower()
    stem = os.path.splitext(exe_name)[0] if exe_name else "app"
    display = str(name or "").strip() or (stem[:1].upper() + stem[1:] if stem else "受管应用")
    exe_keyword = ""
    if exe_path:
        normalized = exe_path.strip().strip('"').replace("/", "\\").lower()
        # 去掉盘符和文件名，保留安装目录作为较稳妥的路径关键字；目录层级太短时不生成
        directory = os.path.dirname(normalized)
        parts = [part for part in directory.split("\\") if part]
        if len(parts) >= 2:
            exe_keyword = "\\" + "\\".join(parts[:3])
    rule_id = unique_rule_id(stem, existing_ids)
    color = _PALETTE[sum(ord(ch) for ch in rule_id) % len(_PALETTE)]
    return {
        "id": rule_id,
        "name": display,
        "vendor": "自定义",
        "category": normalize_category(category),
        "priority": 0,
        "process_names": [exe_name] if exe_name else [],
        "exe_keywords": [exe_keyword] if exe_keyword else [],
        "cmdline_keywords": [],
        "exclude_keywords": [],
        "publishers": [],
        "signature_publishers": [],
        "protected_children": [],
        "include_children": True,
        "enabled": True,
        "builtin": False,
        "color": color,
        "alert_mb": 0,
        "auto_trim": False,
        "auto_trim_allowed": True,
        "trim_skip_foreground": True,
        "trim_idle_sustain_sec": 60,
        "suggested_scene": "",
        "profile_source": "custom",
        "profile_version": str(PROFILE_SCHEMA_VERSION),
    }
