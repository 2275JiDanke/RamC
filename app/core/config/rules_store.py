"""rules_store.py - 规则外置：用 rules.json 覆盖内置规则。

为什么需要：
  内置规则写死在 `rules.py`，用户想「给豆包加一个子进程名字」「把 Cursor 的
  子进程合并关掉」只能开设置页一条条点，还没法版本化。外置成文件后，规则可以随
  仓库走、可以贴给别人、也可以被脚本生成。

优先级（后者覆盖前者）：
  DEFAULT_RULES（内置）  <  config.json 的 agents.rules（UI 改的）  <  rules.json

为什么 rules.json 放在最后：
  它是「显式的手工配置」，语义最明确。用户在 UI 里点来点去时，不该被一个几周前
  写的文件悄悄盖掉——所以字段级覆盖只针对 rules.json 里出现过的键，其余字段
  仍按 config.json 的值走。

文件格式：
  {"rules": [{"id": "doubao", "enabled": false},
             {"id": "my-agent", "name": "自建 Agent", "process_names": ["my.exe"]}]}
  - id 已存在 → 字段级覆盖（不允许改 id / builtin）
  - id 不存在 → 追加为新规则（builtin 强制 false）
  - 顶层不是对象、rules 不是数组、单条不是对象 → 整份文件作废并记日志，
    不会让程序起不来。
"""

from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ...log import get_logger
from .. import safe_fs
from ..rule_template_io import (
    MAX_LIST_FIELD_ITEMS,
    MAX_LIST_ITEM_CHARS,
    MAX_RULE_SCALAR_CHARS,
)
from ..safe_json import load_json_file
from .app_profile_data import CATEGORY_ORDER, PROFILE_SCHEMA_VERSION

logger = get_logger("rules")

MAX_RULES_FILE_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_RULE_ENTRIES = 512
MAX_RULE_ID_CHARS = 128
LIST_RULE_FIELDS = (
    "process_names",
    "exe_keywords",
    "cmdline_keywords",
    "cmdline_patterns",
    "exclude_keywords",
    "parent_names",
    "publishers",
    "signature_publishers",
    "protected_children",
)

RULE_ID_KEYS = ("id", "name")
# 单 Agent 限值的统一上限（MB）：rules.json 归一化、规则对话框、规则表内联编辑、
# 控制台右键阈值与设置页全局阈值共用同一个值，避免表格允许 65536 而重载被截成 32768。
ALERT_MB_MAX = 32768
# 允许被 rules.json 覆盖的字段（id/builtin 是身份，不许改）
OVERRIDABLE_FIELDS = (
    "name",
    "vendor",
    "color",
    "process_names",
    "exe_keywords",
    "cmdline_keywords",
    "cmdline_patterns",
    "exclude_keywords",
    "parent_names",
    "publishers",
    "signature_publishers",
    "protected_children",
    "mcp",
    "include_children",
    "enabled",
    # v0.37.0 的单 Agent 限值（MB，0 = 跟随全局默认）；导出 rules.json 会带上它，
    # 重载时也要能读回来，否则导出 → 改 → 重载会悄悄丢掉每条规则的限值。
    "alert_mb",
    # beta0.0.3：通用受管应用字段。
    "category",
    "priority",
    "auto_trim",
    "trim_skip_foreground",
    "trim_idle_sustain_sec",
    # beta0.0.8：应用档案 v1 元数据。
    "auto_trim_allowed",
    "suggested_scene",
    "profile_source",
    "profile_version",
)

VALID_CATEGORIES = CATEGORY_ORDER


def default_path(config_path: Optional[Path] = None) -> Path:
    """rules.json 的位置：自定义配置时与配置同目录，否则跟随数据目录。"""
    if config_path is not None:
        return Path(config_path).with_name("rules.json")
    from ..datadir import rules_path

    return rules_path()


def _bounded_rule_list(value: Any) -> List[str]:
    """有界归一化 rules.json 列表字段：限条数、单项长度并 O(n) 去重。"""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    result: List[str] = []
    seen: set[str] = set()
    for item in value[:MAX_LIST_FIELD_ITEMS]:
        if isinstance(item, (dict, list, tuple, set)):
            continue
        text = str(item).strip()[:MAX_LIST_ITEM_CHARS]
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _bounded_scalar(value: Any, *, limit: int = MAX_RULE_SCALAR_CHARS) -> str:
    return str(value).strip()[:limit]


def _normalize_rule(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """把一条外部规则洗成内部结构；缺 id 或缺匹配条件时返回 None。"""
    rule_id = _bounded_scalar(raw.get("id") or "", limit=MAX_RULE_ID_CHARS)
    if not rule_id:
        return None
    rule: Dict[str, Any] = {"id": rule_id}
    for field in OVERRIDABLE_FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if field in LIST_RULE_FIELDS:
            rule[field] = _bounded_rule_list(value)
        elif field in (
            "include_children",
            "enabled",
            "mcp",
            "auto_trim",
            "auto_trim_allowed",
            "trim_skip_foreground",
        ):
            rule[field] = bool(value)
        elif field == "category":
            text = _bounded_scalar(value).lower()
            if text in VALID_CATEGORIES:
                rule[field] = text
        elif field in ("priority", "trim_idle_sustain_sec", "alert_mb"):
            if isinstance(value, bool):
                continue
            if isinstance(value, float) and not math.isfinite(value):
                continue
            try:
                numeric = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if field == "priority":
                rule[field] = max(-100, min(100, numeric))
            elif field == "trim_idle_sustain_sec":
                rule[field] = max(0, min(3600, numeric))
            else:
                rule[field] = min(ALERT_MB_MAX, max(0, numeric))
        elif field == "profile_version":
            text = _bounded_scalar(value, limit=16)
            rule[field] = text or str(PROFILE_SCHEMA_VERSION)
        else:
            rule[field] = _bounded_scalar(value)
    return rule


def load(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """读取 rules.json。返回 (规则列表, 错误说明)；文件不存在返回空列表且不报错。"""
    if not safe_fs.is_plain_file_no_reparse(path):
        try:
            safe_fs.lstat_no_follow(path)
        except FileNotFoundError:
            return [], ""
        except (OSError, ValueError) as exc:
            error = f"读取失败：规则文件路径不可信（{exc}）"
        else:
            error = "读取失败：rules.json 不是普通文件或包含符号链接 / 重解析点 / 硬链接"
        logger.warning("rules.json 读取失败（已忽略）: %s", error)
        return [], error
    raw, error = load_json_file(
        path,
        max_bytes=MAX_RULES_FILE_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    if error:
        # 坏文件 / 过大 / 嵌套过深整份忽略并记日志，绝不能让 Config() 构造把启动打崩。
        logger.warning("rules.json 读取失败（已忽略）: %s", error)
        return [], error

    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        logger.warning('rules.json 结构不对：需要 {"rules": [...]}，已忽略')
        return [], '结构不对：需要 {"rules": [...]}'

    rules: List[Dict[str, Any]] = []
    entries = raw["rules"]
    if isinstance(entries, list):
        if len(entries) > MAX_RULE_ENTRIES:
            logger.warning(
                "rules.json 规则条数超过上限（%d），仅读取前 %d 条",
                len(entries),
                MAX_RULE_ENTRIES,
            )
        for entry in entries[:MAX_RULE_ENTRIES]:
            if not isinstance(entry, dict):
                logger.warning("rules.json 里有非对象条目，已跳过: %r", entry)
                continue
            normalized = _normalize_rule(entry)
            if normalized is None:
                logger.warning("rules.json 里的规则缺少 id，已跳过: %r", entry)
                continue
            rules.append(normalized)
    return rules, ""


def apply(
    base_rules: Sequence[Dict[str, Any]], overrides: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """把覆盖层合进基础规则：同 id 字段级覆盖，新 id 追加。"""
    merged: List[Dict[str, Any]] = [copy.deepcopy(rule) for rule in base_rules]
    index = {str(rule.get("id")): rule for rule in merged}
    for override in overrides:
        rule_id = str(override.get("id"))
        target = index.get(rule_id)
        if target is None:
            new_rule = copy.deepcopy(override)
            new_rule.setdefault("name", rule_id)
            new_rule.setdefault("enabled", True)
            new_rule.setdefault("color", "#00E5CC")
            new_rule["builtin"] = False
            merged.append(new_rule)
            index[rule_id] = new_rule
            continue
        for field, value in override.items():
            if field in ("id", "builtin"):
                continue
            target[field] = copy.deepcopy(value)
    return merged


def export(rules: Sequence[Dict[str, Any]], path: Path) -> Optional[Path]:
    """把当前规则写成 rules.json（含全部字段，方便直接改）。"""
    payload = {
        "_comment": "id 与内置规则相同则字段级覆盖；新 id 直接追加。改完重启 RamC 生效。",
        "rules": [copy.deepcopy(rule) for rule in rules],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_rules_", suffix=".json", dir=str(path.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
        return path
    except OSError as exc:
        logger.error("导出规则失败: %s", exc)
        return None
