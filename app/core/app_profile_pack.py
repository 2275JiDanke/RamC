"""app_profile_pack.py - 应用档案包 schema v1 的生成、加载与校验。

档案包是「应用档案」的可交换格式，不是规则包：它只包含识别条件与安全默认
策略，不包含本机路径、用户名、密钥或用户配置。加载后由调用方决定是否转为
受管应用规则（`to_rule`），不会自动写入 config.json。

签名格式先落盘设计，不强制社区生态：
  "signature": {"algorithm": "ed25519" | "rsa-pss-sha256",
                "key_id": "...", "signature": "<base64>"}
本模块只校验签名块结构并标注 `present_unverified`，不声称已验证签名；
真正验签应复用更新清单 / 策略信任链的离线公钥机制。
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import safe_fs
from .config.app_profile_data import (
    CATEGORY_DEFAULT,
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    PROFILE_SCHEMA_VERSION,
    SUGGESTED_SCENES,
)
from .rule_template_io import MAX_LIST_FIELD_ITEMS, MAX_LIST_ITEM_CHARS, MAX_RULE_SCALAR_CHARS
from .safe_json import load_json_file

PACK_SCHEMA = "ramc.app_profile_pack"
PACK_SCHEMA_VERSION = PROFILE_SCHEMA_VERSION
MAX_PACK_BYTES = 1024 * 1024
MAX_PACK_PROFILES = 256
MAX_JSON_DEPTH = 24
MAX_ID_CHARS = 64
_PACK_TEXT_LIMIT = 256

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_PRIVATE_PATH_RE = re.compile(
    r"(?i)(^[a-z]:[\\/]|\\\\users\\|/users/|/home/|%userprofile%|\$home|\buserprofile\b)"
)
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|secret[_-]?key|password|passwd|private[_-]?key|\bsk-[a-z0-9])"
)

PROFILE_LIST_FIELDS: Tuple[str, ...] = (
    "process_names",
    "parent_names",
    "publishers",
    "signature_publishers",
    "exe_keywords",
    "cmdline_keywords",
    "cmdline_patterns",
    "exclude_keywords",
    "protected_children",
)
_MATCH_FIELDS: Tuple[str, ...] = (
    "process_names",
    "parent_names",
    "publishers",
    "signature_publishers",
    "exe_keywords",
    "cmdline_keywords",
    "cmdline_patterns",
)
_BOOL_FIELDS: Tuple[str, ...] = (
    "include_children",
    "auto_trim_allowed",
    "trim_skip_foreground",
    "enabled",
)


def _scalar(value: Any, limit: int = MAX_RULE_SCALAR_CHARS) -> str:
    if isinstance(value, (dict, list, tuple, set)):
        return ""
    text = str(value or "").strip()
    return text[:limit]


def _bounded_list(value: Any) -> List[str]:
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


def _walk_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _walk_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_strings(item)


def privacy_issues(profile: Dict[str, Any]) -> List[str]:
    """档案里不允许出现用户目录、盘符绝对路径或密钥类字段值。"""
    issues: List[str] = []
    for text in _walk_strings(profile):
        if _PRIVATE_PATH_RE.search(text):
            issues.append("包含本机绝对路径或用户目录")
            break
    for text in _walk_strings(profile):
        if _SECRET_RE.search(text):
            issues.append("包含疑似密钥或口令字段")
            break
    return issues


def _normalize_profile(raw: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("档案必须是 JSON 对象")
    profile_id = _scalar(raw.get("id"), MAX_ID_CHARS).lower()
    if not profile_id or not _ID_RE.match(profile_id):
        raise ValueError("档案 id 必须是 1-64 位小写字母、数字或 ._-")
    name = _scalar(raw.get("name"), _PACK_TEXT_LIMIT)
    if not name:
        raise ValueError(f"档案 {profile_id} 缺少 name")
    vendor = _scalar(raw.get("vendor"), _PACK_TEXT_LIMIT) or "自定义"
    category = _scalar(raw.get("category"), 32).lower()
    if category not in CATEGORY_ORDER:
        category = CATEGORY_DEFAULT
    scene = _scalar(raw.get("suggested_scene"), 32).lower()
    if scene not in SUGGESTED_SCENES:
        scene = ""
    profile: Dict[str, Any] = {
        "id": profile_id,
        "name": name,
        "vendor": vendor,
        "category": category,
        "priority": max(-100, min(100, _safe_int(raw.get("priority"), 0))),
        "suggested_scene": scene,
        "profile_version": str(PACK_SCHEMA_VERSION),
        "profile_source": _scalar(raw.get("profile_source"), 32) or "community",
    }
    for field in PROFILE_LIST_FIELDS:
        profile[field] = _bounded_list(raw.get(field))
    for field in _BOOL_FIELDS:
        profile[field] = bool(raw.get(field, field == "include_children"))
    if not any(profile.get(field) for field in _MATCH_FIELDS):
        raise ValueError(f"档案 {profile_id} 至少需要一个匹配条件")
    issues = privacy_issues(profile)
    if issues:
        raise ValueError(f"档案 {profile_id} {'；'.join(issues)}")
    return profile


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _canonical_payload(pack: Dict[str, Any]) -> Dict[str, Any]:
    payload = {
        key: copy.deepcopy(value)
        for key, value in pack.items()
        if key not in ("integrity", "signature")
    }
    return payload


def pack_digest(pack: Dict[str, Any]) -> str:
    canonical = json.dumps(
        _canonical_payload(pack),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_pack(
    profiles: Sequence[Dict[str, Any]],
    *,
    name: str = "RamC 内置应用档案",
    version: str = "1.0.0",
    source: str = "builtin",
) -> Dict[str, Any]:
    normalized: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw in profiles:
        profile = _normalize_profile(raw)
        if profile["id"] in seen:
            raise ValueError(f"档案 id 重复：{profile['id']}")
        seen.add(profile["id"])
        normalized.append(profile)
    if not normalized:
        raise ValueError("档案包不能为空")
    pack: Dict[str, Any] = {
        "schema": PACK_SCHEMA,
        "schema_version": PACK_SCHEMA_VERSION,
        "name": _scalar(name, 128) or "RamC 应用档案包",
        "version": _scalar(version, 32) or "1.0.0",
        "source": _scalar(source, 64) or "community",
        "profiles": normalized,
    }
    pack["integrity"] = {"algorithm": "sha256", "digest": pack_digest(pack)}
    return pack


def validate_signature_block(raw: Any) -> Tuple[Optional[Dict[str, str]], str]:
    """校验可选签名块的结构；只做结构校验，不声称已完成密码学验证。"""
    if raw is None:
        return None, "unsigned"
    if not isinstance(raw, dict):
        raise ValueError("signature 必须是对象")
    algorithm = _scalar(raw.get("algorithm"), 32).lower()
    if algorithm not in ("ed25519", "rsa-pss-sha256"):
        raise ValueError("signature.algorithm 仅支持 ed25519 / rsa-pss-sha256")
    key_id = _scalar(raw.get("key_id"), 128)
    signature = _scalar(raw.get("signature"), 4096)
    if not key_id or not signature:
        raise ValueError("signature 需要 key_id 与 signature")
    return {"algorithm": algorithm, "key_id": key_id, "signature": signature}, "present_unverified"


def validate_pack(raw: Any) -> Tuple[Dict[str, Any], str]:
    """校验档案包并返回 (规范化档案包, 签名状态)；不合法时抛 ValueError。"""
    if not isinstance(raw, dict):
        raise ValueError("档案包顶层必须是 JSON 对象")
    if raw.get("schema") != PACK_SCHEMA:
        raise ValueError("schema 不是 ramc.app_profile_pack")
    if raw.get("schema_version") != PACK_SCHEMA_VERSION:
        raise ValueError(f"不支持的 schema_version：{raw.get('schema_version')!r}")
    entries = raw.get("profiles")
    if not isinstance(entries, list) or not entries:
        raise ValueError("profiles 必须是非空数组")
    if len(entries) > MAX_PACK_PROFILES:
        raise ValueError(f"档案数量超过上限 {MAX_PACK_PROFILES}")
    profiles: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        profile = _normalize_profile(entry)
        if profile["id"] in seen:
            raise ValueError(f"档案 id 重复：{profile['id']}")
        seen.add(profile["id"])
        profiles.append(profile)
    pack: Dict[str, Any] = {
        "schema": PACK_SCHEMA,
        "schema_version": PACK_SCHEMA_VERSION,
        "name": _scalar(raw.get("name"), 128) or "RamC 应用档案包",
        "version": _scalar(raw.get("version"), 32) or "1.0.0",
        "source": _scalar(raw.get("source"), 64) or "community",
        "profiles": profiles,
    }
    integrity = raw.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != "sha256":
        raise ValueError("缺少 sha256 integrity 校验块")
    expected = _scalar(integrity.get("digest"), 64).lower()
    actual = pack_digest(pack)
    if expected != actual:
        raise ValueError("integrity 校验失败：档案包内容被修改")
    signature, signature_status = validate_signature_block(raw.get("signature"))
    if signature is not None:
        pack["signature"] = signature
    pack["integrity"] = {"algorithm": "sha256", "digest": actual}
    return pack, signature_status


def load_pack(path: Path) -> Tuple[Optional[Dict[str, Any]], str, str]:
    """读取并校验档案包，返回 (pack, signature_status, error)。"""
    target = Path(path)
    if not safe_fs.is_plain_file_no_reparse(target):
        try:
            safe_fs.lstat_no_follow(target)
        except FileNotFoundError:
            return None, "", "档案包不存在"
        except (OSError, ValueError) as exc:
            return None, "", f"档案包路径不可信：{exc}"
        return None, "", "档案包不是普通文件或包含链接"
    raw, error = load_json_file(
        target,
        max_bytes=MAX_PACK_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    if error:
        return None, "", error
    try:
        pack, signature_status = validate_pack(raw)
    except ValueError as exc:
        return None, "", str(exc)
    return pack, signature_status, ""


def write_pack(pack: Dict[str, Any], path: Path) -> Tuple[Optional[Path], str]:
    """原子写盘一个已校验的档案包。"""
    validated, _status = validate_pack(pack)
    target = Path(path).expanduser()
    tmp_name = ""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="ramc_profile_pack_", suffix=".json", dir=str(target.parent)
        )
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(validated, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, target)
        return target, ""
    except (OSError, TypeError, ValueError) as exc:
        if tmp_name:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
        return None, str(exc)


def to_rule(profile: Dict[str, Any]) -> Dict[str, Any]:
    """把档案转换为可写入 config 的受管应用规则（不自动保存）。"""
    normalized = _normalize_profile(profile)
    category = normalized["category"]
    color = "#0EA5E9"
    return {
        "id": normalized["id"],
        "name": normalized["name"],
        "vendor": normalized["vendor"],
        "category": category,
        "priority": normalized["priority"],
        "process_names": list(normalized["process_names"]),
        "parent_names": list(normalized["parent_names"]),
        "publishers": list(normalized["publishers"]),
        "signature_publishers": list(normalized["signature_publishers"]),
        "exe_keywords": list(normalized["exe_keywords"]),
        "cmdline_keywords": list(normalized["cmdline_keywords"]),
        "cmdline_patterns": list(normalized["cmdline_patterns"]),
        "exclude_keywords": list(normalized["exclude_keywords"]),
        "include_children": normalized["include_children"],
        "enabled": True,
        "builtin": False,
        "color": color,
        "alert_mb": 0,
        "auto_trim": False,
        "auto_trim_allowed": normalized["auto_trim_allowed"],
        "trim_skip_foreground": normalized["trim_skip_foreground"],
        "trim_idle_sustain_sec": 60,
        "protected_children": list(normalized["protected_children"]),
        "suggested_scene": normalized["suggested_scene"],
        "profile_source": normalized["profile_source"],
        "profile_version": normalized["profile_version"],
    }


def category_labels() -> Dict[str, str]:
    return dict(CATEGORY_LABELS)
