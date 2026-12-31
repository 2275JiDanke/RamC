"""rule_pack.py - 规则包（阶段 C3 / v0.58.0）。

规则包与旧「规则模板」的区别：
  - 模板只面向手动导入，结构是 `{schema, rules}`；
  - 规则包在模板之上增加包元信息（名称 / 版本 / 发布者）、整包 SHA-256 校验、
    可选的 RSA-PKCS#1 v1.5 SHA-256 签名，以及本机可信公钥表。

安全边界：
  - 结构、格式版本、必填字段、包版本任一不合法都拒绝；
  - 校验和覆盖除 `checksum` / `signature` 外的全部字段（规范化 JSON），不一致拒绝；
  - 带签名的包若签名无效直接拒绝；签名有效但公钥未在本机信任表里时仅标记
    「未受信任」，由用户在预览页显式确认后才可导入；
  - 未签名包仍可预览并手动确认导入，但本程序不做任何自动导入 / 热更新。

本模块零 Qt 依赖，CLI 与界面共用同一套校验逻辑。
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import hmac
import json
import os
import platform
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import datadir, i18n
from . import policy as policy_module
from .constants import APP_VERSION
from .rule_template_io import MAX_IMPORT_RULES, _normalize_imported, _to_template
from .safe_json import load_json_file

SCHEMA = "ramc/rule-pack"
FORMAT_VERSION = 2
SUPPORTED_FORMAT_VERSIONS = (1, 2)
CHECKSUM_ALG = "sha256"
SIGN_ALG = "rsa-pkcs1v15-sha256"
MIN_RSA_BITS = 2048
MAX_RSA_BITS = 8192
MAX_RSA_E_BITS = 64
MAX_PACK_RULES = MAX_IMPORT_RULES
MAX_PACK_BYTES = 2 * 1024 * 1024
MAX_PACK_NAME_CHARS = 100
MAX_PACK_VERSION_CHARS = 32
MAX_PACK_PUBLISHER_CHARS = 100
MAX_PACK_DESCRIPTION_CHARS = 512
MAX_PACK_ID_CHARS = 64
MAX_PACK_CREATED_AT_CHARS = 64
MAX_TRUST_BYTES = 1024 * 1024
MAX_ORG_TRUST_BYTES = 256 * 1024
MAX_AUDIT_BYTES = 1024 * 1024
MAX_AUDIT_ENTRIES = 200
MAX_JSON_DEPTH = 32
ORG_TRUST_SCHEMA = "ramc/rule-pack-trust"
ORG_TRUST_VERSION = 1
AUDIT_SCHEMA = "ramc/rule-pack-audit"
AUDIT_VERSION = 1
REPORT_SCHEMA = "ramc/rule-pack-compliance-report"
REPORT_VERSION = 1
MAX_ORG_TRUST_KEYS = 32
SUPPORTED_PLATFORMS = frozenset(
    {
        "windows",
        "windows-x64",
        "windows-arm64",
        "linux",
        "linux-x64",
        "linux-arm64",
        "darwin",
        "darwin-x64",
        "darwin-arm64",
    }
)

# DER 编码的 DigestInfo 前缀（SHA-256），后接 32 字节摘要
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_RSA_PAD_BYTES = 11 + len(_SHA256_DIGEST_INFO) + 32


class RulePackError(ValueError):
    """规则包格式 / 校验 / 签名错误。"""


def _canonical_bytes(payload: Dict[str, Any]) -> bytes:
    """校验与签名覆盖的规范化字节：剔除 checksum 与 signature。"""
    core = {key: value for key, value in payload.items() if key not in ("checksum", "signature")}
    return json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8", "surrogatepass"
    )


def digest_payload(payload: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_bytes(payload)).hexdigest()


def _bounded_meta_text(meta: Dict[str, Any], field: str, limit: int, label: str) -> str:
    raw = meta.get(field)
    if raw is not None and not isinstance(raw, str):
        raise RulePackError(f"{label}必须是字符串")
    text = str(raw or "").strip()
    if len(text) > limit:
        raise RulePackError(f"{label}超过 {limit} 字符上限")
    return text


def _normalize_pack_meta(meta: Dict[str, Any]) -> Dict[str, str]:
    name = _bounded_meta_text(meta, "name", MAX_PACK_NAME_CHARS, "规则包名称（pack.name）")
    version = _bounded_meta_text(
        meta, "version", MAX_PACK_VERSION_CHARS, "规则包版本号（pack.version）"
    )
    if not name:
        raise RulePackError("规则包缺少名称（pack.name）")
    if not version:
        raise RulePackError("规则包缺少版本号（pack.version）")
    pack_id = _bounded_meta_text(meta, "id", MAX_PACK_ID_CHARS, "规则包标识（pack.id）")
    if not pack_id:
        pack_id = (
            "pack_"
            + hashlib.sha256(name.casefold().encode("utf-8", "surrogatepass")).hexdigest()[:12]
        )
    publisher = _bounded_meta_text(
        meta, "publisher", MAX_PACK_PUBLISHER_CHARS, "规则包发布者（pack.publisher）"
    )
    description = _bounded_meta_text(
        meta, "description", MAX_PACK_DESCRIPTION_CHARS, "规则包描述（pack.description）"
    )
    created_at = _bounded_meta_text(
        meta, "created_at", MAX_PACK_CREATED_AT_CHARS, "规则包创建时间（pack.created_at）"
    )
    return {
        "id": pack_id,
        "name": name,
        "version": version,
        "publisher": publisher,
        "description": description,
        "created_at": created_at,
    }


def _rules_from_templates(rules: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for rule in rules:
        normalized = _normalize_imported(_to_template(rule))
        if normalized is not None:
            result.append(normalized)
    return result


def parse_version_key(value: str, label: str = "版本号") -> Tuple[int, int, int, int]:
    """解析 1~4 段数字版本号（可带 v 前缀）为可比较四元组；非法时抛 RulePackError。"""
    text = str(value or "").strip()
    if text.lower().startswith("beta"):
        text = text[4:]
    if text[:1] in ("v", "V"):
        text = text[1:]
    parts = text.split(".")
    if not (1 <= len(parts) <= 4):
        raise RulePackError(f"{label}格式不合法：{value!r}（需要 1~4 段数字，如 0.68.0）")
    numbers: List[int] = []
    for part in parts:
        if not part.isdigit() or len(part) > 6:
            raise RulePackError(f"{label}格式不合法：{value!r}（需要 1~4 段数字，如 0.68.0）")
        numbers.append(int(part))
    while len(numbers) < 4:
        numbers.append(0)
    return (numbers[0], numbers[1], numbers[2], numbers[3])


def current_platform() -> str:
    """当前运行平台标识（windows-x64 / windows-arm64 / linux-x64 / darwin-arm64 等）。"""
    if sys.platform.startswith("win"):
        base = "windows"
    elif sys.platform.startswith("linux"):
        base = "linux"
    elif sys.platform == "darwin":
        base = "darwin"
    else:
        base = sys.platform.split("-", 1)[0].lower() or "unknown"
    raw_machine = platform.machine().strip().lower()
    arch = {
        "amd64": "x64",
        "x86_64": "x64",
        "x64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(raw_machine, raw_machine)
    return f"{base}-{arch}" if arch else base


def _normalize_requirements(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RulePackError("requirements 必须是对象")
    allowed = {"min_app_version", "max_app_version", "platforms"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise RulePackError(f"requirements 含未知字段：{', '.join(str(x) for x in unknown)}")
    result: Dict[str, Any] = {}
    min_ver = str(raw.get("min_app_version") or "").strip()
    max_ver = str(raw.get("max_app_version") or "").strip()
    if min_ver:
        parse_version_key(min_ver, "requirements.min_app_version")
        result["min_app_version"] = min_ver.lstrip("vV")
    if max_ver:
        parse_version_key(max_ver, "requirements.max_app_version")
        result["max_app_version"] = max_ver.lstrip("vV")
    if (
        "min_app_version" in result
        and "max_app_version" in result
        and parse_version_key(result["min_app_version"])
        > parse_version_key(result["max_app_version"])
    ):
        raise RulePackError("requirements.min_app_version 不能高于 max_app_version")
    platforms_raw = raw.get("platforms")
    if platforms_raw is not None:
        if not isinstance(platforms_raw, list) or not platforms_raw:
            raise RulePackError("requirements.platforms 必须是非空字符串数组")
        if len(platforms_raw) > 16:
            raise RulePackError("requirements.platforms 最多 16 项")
        seen: List[str] = []
        normalized_platforms: List[str] = []
        for item in platforms_raw:
            if not isinstance(item, str) or not item.strip():
                raise RulePackError("requirements.platforms 每项必须是非空字符串")
            name = item.strip().lower()
            if name not in SUPPORTED_PLATFORMS:
                raise RulePackError(
                    f"requirements.platforms 含不支持的平台：{name}（支持：{', '.join(sorted(SUPPORTED_PLATFORMS))}）"
                )
            if name not in seen:
                seen.append(name)
                normalized_platforms.append(name)
        result["platforms"] = normalized_platforms
    return result


def _parse_iso_timestamp(value: str, label: str) -> datetime:
    text = str(value or "").strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise RulePackError(f"{label}不是合法 ISO-8601 时间：{value!r}") from exc
    if parsed.tzinfo is None:
        raise RulePackError(f"{label}必须带时区（例如 2027-01-01T00:00:00+00:00）")
    return parsed


def _normalize_deprecation(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise RulePackError("deprecation 必须是对象")
    allowed = {"deprecated", "reason", "expires_at", "replaced_by"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise RulePackError(f"deprecation 含未知字段：{', '.join(str(x) for x in unknown)}")
    expires_raw = raw.get("expires_at")
    expires_at = ""
    if expires_raw not in (None, ""):
        if not isinstance(expires_raw, str):
            raise RulePackError("deprecation.expires_at 必须是 ISO-8601 字符串")
        expires_at = _parse_iso_timestamp(expires_raw, "deprecation.expires_at").isoformat(
            timespec="seconds"
        )
    deprecated_raw = raw.get("deprecated")
    if deprecated_raw is None:
        deprecated = bool(expires_at)
    elif isinstance(deprecated_raw, bool):
        deprecated = deprecated_raw
    else:
        raise RulePackError("deprecation.deprecated 必须是布尔值")
    reason = raw.get("reason") or ""
    replaced_by = raw.get("replaced_by") or ""
    if not isinstance(reason, str) or len(reason.strip()) > 300:
        raise RulePackError("deprecation.reason 必须是不超过 300 字的字符串")
    if not isinstance(replaced_by, str) or len(replaced_by.strip()) > 200:
        raise RulePackError("deprecation.replaced_by 必须是不超过 200 字符的字符串")
    reason = reason.strip()
    replaced_by = replaced_by.strip()
    if not deprecated and (reason or replaced_by or expires_at):
        raise RulePackError(
            "deprecation 填写了 reason / expires_at / replaced_by 时需设置 deprecated=true"
        )
    if not deprecated:
        return {}
    result: Dict[str, Any] = {"deprecated": True}
    if reason:
        result["reason"] = reason
    if expires_at:
        result["expires_at"] = expires_at
    if replaced_by:
        result["replaced_by"] = replaced_by
    return result


def evaluate_requirements(
    requirements: Mapping[str, Any],
    *,
    app_version: str = APP_VERSION,
    platform_name: Optional[str] = None,
) -> Tuple[bool, str]:
    """检查规则包最低 / 最高版本与平台要求；返回 (是否兼容, 原因)。"""
    if not requirements:
        return True, ""
    current_version = app_version or APP_VERSION
    current_key = parse_version_key(current_version, "当前程序版本")
    min_ver = str(requirements.get("min_app_version") or "").strip()
    if min_ver and current_key < parse_version_key(min_ver):
        return False, f"规则包要求 RamC >= {min_ver}（当前 {current_version}）"
    max_ver = str(requirements.get("max_app_version") or "").strip()
    if max_ver and current_key > parse_version_key(max_ver):
        return False, f"规则包要求 RamC <= {max_ver}（当前 {current_version}）"
    platforms = [str(x).lower() for x in (requirements.get("platforms") or [])]
    if platforms:
        actual = (platform_name or current_platform()).strip().lower()
        base = actual.split("-", 1)[0]
        if actual not in platforms and base not in platforms:
            return False, f"规则包不支持当前平台 {actual}（支持：{', '.join(platforms)}）"
    return True, ""


def evaluate_deprecation(
    deprecation: Mapping[str, Any], *, now: Optional[datetime] = None
) -> Tuple[bool, bool, str]:
    """返回 (是否已弃用, 是否已过期, 提示)。过期包必须拒绝导入。"""
    if not deprecation or not deprecation.get("deprecated"):
        return False, False, ""
    reason = str(deprecation.get("reason") or "").strip()
    replaced = str(deprecation.get("replaced_by") or "").strip()
    expires_at = str(deprecation.get("expires_at") or "").strip()
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    if expires_at:
        deadline = _parse_iso_timestamp(expires_at, "deprecation.expires_at")
        if current >= deadline:
            return True, True, f"规则包已过期（有效期至 {expires_at}）"
    bits = ["规则包已弃用"]
    if reason:
        bits.append(reason)
    if replaced:
        bits.append(f"请改用：{replaced}")
    if expires_at:
        bits.append(f"有效期至 {expires_at}")
    return True, False, "；".join(bits)


def build_pack(
    rules: Sequence[Dict[str, Any]],
    *,
    name: str = "RamC 规则包",
    version: str = "1.0.0",
    publisher: str = "",
    description: str = "",
    pack_id: str = "",
    created_at: str = "",
    requirements: Optional[Mapping[str, Any]] = None,
    deprecation: Optional[Mapping[str, Any]] = None,
    format_version: int = FORMAT_VERSION,
) -> Dict[str, Any]:
    """构建规则包 dict（尚未签名；checksum 已生成）。

    schema v2 支持在包内声明 requirements（最低 / 最高程序版本、平台）与
    deprecation（弃用原因、失效时间、替代包）；format_version=1 仅用于兼容测试。
    """
    if isinstance(format_version, bool) or format_version not in SUPPORTED_FORMAT_VERSIONS:
        raise RulePackError(f"不支持的规则包格式版本：{format_version!r}")
    templates = _rules_from_templates(rules)
    if not templates:
        raise RulePackError("没有可打包的规则（至少需要一条带匹配条件的规则）")
    if len(templates) > MAX_PACK_RULES:
        raise RulePackError(f"规则包最多容纳 {MAX_PACK_RULES} 条规则")
    req = _normalize_requirements(requirements)
    dep = _normalize_deprecation(deprecation)
    if format_version == 1 and (req or dep):
        raise RulePackError("规则包格式 v1 不支持 requirements / deprecation，请使用 v2")
    meta = _normalize_pack_meta(
        {
            "id": pack_id,
            "name": name,
            "version": version,
            "publisher": publisher,
            "description": description,
            "created_at": created_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        }
    )
    payload: Dict[str, Any] = {
        "schema": SCHEMA,
        "version": format_version,
        "pack": meta,
        "_comment": (
            "RamC 规则包：只含匹配条件与包元信息；导入前会校验 checksum，"
            "带 signature 时还会验证 RSA 签名；v2 可声明最低版本 / 平台 / 弃用策略。"
            "导入生成新 id，不覆盖内置规则。"
        ),
    }
    if format_version >= 2:
        payload["requirements"] = req
        payload["deprecation"] = dep
    payload["rules"] = templates
    payload["checksum"] = {"algorithm": CHECKSUM_ALG, "value": digest_payload(payload)}
    return payload


def write_pack(pack: Dict[str, Any], path: Path) -> Tuple[Optional[Path], str]:
    """把已构建/已签名的规则包原子写盘。"""
    try:
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_pack_", suffix=".json", dir=str(path.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(pack, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
        return path, ""
    except (OSError, TypeError, ValueError) as exc:
        return None, str(exc)


# ----------------------------------------------------------------------
# RSA-PKCS#1 v1.5 SHA-256（纯 Python 验证；不引入额外运行依赖）
# ----------------------------------------------------------------------
def _int_from_hex(value: Any, label: str, *, max_hex_chars: int) -> int:
    if not isinstance(value, str):
        raise RulePackError(f"公钥字段 {label} 必须是十六进制字符串")
    text = value.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not text or any(ch not in "0123456789abcdef" for ch in text):
        raise RulePackError(f"公钥字段 {label} 不是合法十六进制")
    if len(text) > max_hex_chars:
        raise RulePackError("RSA 公钥长度超出限制（n ≤ 8192 位，e ≤ 64 位）")
    return int(text, 16)


def normalize_public_key(raw: Dict[str, Any]) -> Dict[str, Any]:
    """校验并规范化 RSA 公钥，返回 {n, e, bits, key_id}。"""
    if not isinstance(raw, dict):
        raise RulePackError("签名的 public_key 必须是对象")
    n = _int_from_hex(raw.get("n"), "n", max_hex_chars=MAX_RSA_BITS // 4)
    e = _int_from_hex(raw.get("e"), "e", max_hex_chars=MAX_RSA_E_BITS // 4)
    bits = n.bit_length()
    if bits < MIN_RSA_BITS:
        raise RulePackError(f"RSA 公钥长度不足 {MIN_RSA_BITS} 位")
    if bits > MAX_RSA_BITS or e.bit_length() > MAX_RSA_E_BITS:
        raise RulePackError("RSA 公钥长度超出限制（n ≤ 8192 位，e ≤ 64 位）")
    if n % 2 == 0 or e < 3 or e % 2 == 0 or e >= n:
        raise RulePackError("RSA 公钥参数不合法")
    n_hex = format(n, "x")
    e_hex = format(e, "x")
    key_id = hashlib.sha256(f"{n_hex}:{e_hex}".encode("ascii")).hexdigest()[:16]
    return {"n": n_hex, "e": e_hex, "bits": bits, "key_id": key_id}


def _emsa_pkcs1_v15(message: bytes, key_bytes: int) -> bytes:
    digest = hashlib.sha256(message).digest()
    tail = _SHA256_DIGEST_INFO + digest
    pad_len = key_bytes - len(tail) - 3
    if pad_len < 8:
        raise RulePackError("RSA 密钥长度不足，无法容纳 SHA-256 签名")
    return b"\x00\x01" + b"\xff" * pad_len + b"\x00" + tail


def verify_rsa_signature(message: bytes, signature: bytes, public_key: Dict[str, Any]) -> bool:
    """验证 RSASSA-PKCS1-v1_5 + SHA-256 签名。"""
    try:
        key = normalize_public_key(public_key)
    except RulePackError:
        return False
    n = int(key["n"], 16)
    e = int(key["e"], 16)
    key_bytes = (n.bit_length() + 7) // 8
    if len(signature) != key_bytes:
        return False
    sig_int = int.from_bytes(signature, "big")
    if sig_int >= n:
        return False
    try:
        expected = _emsa_pkcs1_v15(message, key_bytes)
    except RulePackError:
        return False
    actual = pow(sig_int, e, n).to_bytes(key_bytes, "big")
    return hmac.compare_digest(actual, expected)


def sign_pack_with_private_key(pack: Dict[str, Any], private_key: Dict[str, Any]) -> Dict[str, Any]:
    """给规则包追加签名（供测试与本地签名工具使用；私钥不落盘到包内）。

    private_key 需要包含 n / e / d（十六进制字符串或整数）。
    """
    n = (
        int(str(private_key.get("n")), 16)
        if isinstance(private_key.get("n"), str)
        else int(private_key["n"])
    )
    e = (
        int(str(private_key.get("e")), 16)
        if isinstance(private_key.get("e"), str)
        else int(private_key["e"])
    )
    d = (
        int(str(private_key.get("d")), 16)
        if isinstance(private_key.get("d"), str)
        else int(private_key["d"])
    )
    public_key = normalize_public_key({"n": format(n, "x"), "e": format(e, "x")})
    key_bytes = (n.bit_length() + 7) // 8
    em = _emsa_pkcs1_v15(_canonical_bytes(pack), key_bytes)
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    signature = sig_int.to_bytes(key_bytes, "big")
    signed = copy.deepcopy(pack)
    signed.pop("signature", None)
    signed["checksum"] = {"algorithm": CHECKSUM_ALG, "value": digest_payload(signed)}
    signed["signature"] = {
        "algorithm": SIGN_ALG,
        "key_id": public_key["key_id"],
        "public_key": {"n": public_key["n"], "e": public_key["e"]},
        "value": base64.b64encode(signature).decode("ascii"),
    }
    return signed


# ----------------------------------------------------------------------
# 本机可信公钥表
# ----------------------------------------------------------------------
def trusted_keys_path() -> Path:
    return datadir.roaming_root() / "rule_pack_trust.json"


def load_trusted_keys(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    target = path or trusted_keys_path()
    if not target.exists():
        return []
    raw, _error = load_json_file(
        target,
        max_bytes=MAX_TRUST_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    entries = raw.get("keys") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    result: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            key = normalize_public_key(entry)
        except RulePackError:
            continue
        key["label"] = str(entry.get("label") or "")
        key["added_at"] = str(entry.get("added_at") or "")
        result.append(key)
    return result


def is_key_trusted(key_id: str, path: Optional[Path] = None) -> bool:
    return any(entry.get("key_id") == key_id for entry in load_trusted_keys(path))


def trust_key(
    public_key: Dict[str, Any], label: str = "", path: Optional[Path] = None
) -> Tuple[str, str]:
    """把公钥记入本机信任表；返回 (key_id, 错误说明)。"""
    try:
        key = normalize_public_key(public_key)
    except RulePackError as exc:
        return "", str(exc)
    target = path or trusted_keys_path()
    entries = load_trusted_keys(target)
    if not any(entry.get("key_id") == key["key_id"] for entry in entries):
        entries.append(
            {
                "key_id": key["key_id"],
                "n": key["n"],
                "e": key["e"],
                "label": label.strip(),
                "added_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        )
    payload = {"_comment": "ramc 规则包信任公钥（删除条目即取消信任）", "keys": entries}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_trust_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, target)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
    except OSError as exc:
        return "", f"写入信任公钥失败：{exc}"
    record_audit_event(
        {
            "action": "trust_user",
            "key_id": key["key_id"],
            "label": label.strip(),
            "store": str(target),
        }
    )
    return key["key_id"], ""


# ----------------------------------------------------------------------
# 组织级规则包受信公钥（AP89，v0.68.0）
# ----------------------------------------------------------------------
@dataclass
class OrgTrustStore:
    """组织级规则包信任表读取结果；文件存在即进入强制验签模式（含损坏失败关闭）。"""

    path: Path = field(default_factory=Path)
    exists: bool = False
    keys: List[Dict[str, Any]] = field(default_factory=list)
    error: str = ""

    @property
    def enforced(self) -> bool:
        return self.exists

    @property
    def ok(self) -> bool:
        return not bool(self.error)

    @property
    def key_ids(self) -> Tuple[str, ...]:
        return tuple(str(item.get("key_id") or "") for item in self.keys)

    def public_dict(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "exists": self.exists,
            "enforced": self.enforced,
            "keys": [
                {"key_id": item.get("key_id", ""), "label": item.get("label", "")}
                for item in self.keys
            ],
            "error": self.error,
        }


def organization_trust_path() -> Path:
    return datadir.organization_rule_pack_trust_path()


def load_organization_trust(path: Optional[Path] = None) -> OrgTrustStore:
    """读取组织级规则包信任表；存在、损坏或越权时保持 enforced 并返回错误。"""
    target = Path(path).expanduser() if path is not None else organization_trust_path()
    try:
        if policy_module.probe_path_access(target) == "missing":
            return OrgTrustStore(path=target)
    except policy_module.PolicyError as exc:
        return OrgTrustStore(
            path=target,
            exists=True,
            error=f"组织级规则包信任表无效：{exc}",
        )
    try:
        policy_module.verify_machine_file(target, label="组织级规则包信任表")
        info = os.lstat(target)
        reparse = stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)
        if reparse or not stat.S_ISREG(info.st_mode):
            raise RulePackError("组织级规则包信任表是符号链接 / 重解析点或不是普通文件")
        raw, error = load_json_file(
            target,
            max_bytes=MAX_ORG_TRUST_BYTES,
            max_depth=MAX_JSON_DEPTH,
            prefix="读取失败：",
        )
        if error:
            raise RulePackError(error)
        if not isinstance(raw, dict):
            raise RulePackError("组织级规则包信任表根节点必须是 JSON 对象")
        if raw.get("schema") != ORG_TRUST_SCHEMA:
            raise RulePackError(f"schema 必须是 {ORG_TRUST_SCHEMA!r}")
        version = raw.get("version")
        if isinstance(version, bool) or version != ORG_TRUST_VERSION:
            raise RulePackError(f"不支持的版本：{version!r}")
        entries = raw.get("keys")
        if not isinstance(entries, list) or not entries:
            raise RulePackError("必须包含至少一个受信公钥")
        if len(entries) > MAX_ORG_TRUST_KEYS:
            raise RulePackError(f"受信公钥数量超过上限（最多 {MAX_ORG_TRUST_KEYS} 个）")
        keys: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise RulePackError("keys 条目必须是对象")
            nested = entry.get("public_key")
            raw_key = dict(nested) if isinstance(nested, dict) else dict(entry)
            key = normalize_public_key(raw_key)
            declared = str(entry.get("key_id") or "").strip()
            if declared and declared != key["key_id"]:
                raise RulePackError("条目 key_id 与公钥指纹不一致")
            label = str(entry.get("label") or "").strip()
            if len(label) > 100:
                raise RulePackError("条目 label 过长（最多 100 字符）")
            if key["key_id"] in seen:
                continue
            seen.add(key["key_id"])
            keys.append(
                {
                    "key_id": key["key_id"],
                    "n": key["n"],
                    "e": key["e"],
                    "label": label,
                    "added_at": str(entry.get("added_at") or "")[:64],
                }
            )
        return OrgTrustStore(path=target, exists=True, keys=keys)
    except (OSError, UnicodeError, ValueError, RulePackError, RecursionError) as exc:
        return OrgTrustStore(
            path=target,
            exists=True,
            error=f"组织级规则包信任表无效：{exc}",
        )


def trust_organization_key(
    public_key: Dict[str, Any], label: str = "", path: Optional[Path] = None
) -> Tuple[Optional[Path], str, str]:
    """把公钥加入组织级规则包信任表；返回 (路径, key_id, 错误)。"""
    target = Path(path).expanduser() if path is not None else organization_trust_path()
    try:
        parent_status = policy_module.probe_path_access(target.parent)
        if parent_status == "missing":
            if os.path.normcase(os.path.abspath(str(target.parent))) == os.path.normcase(
                os.path.abspath(str(organization_trust_path().parent))
            ):
                raise RulePackError(
                    f"组织级程序数据目录不存在：{target.parent}；请先由管理员预建并加固"
                )
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        policy_module.verify_machine_file(
            target,
            allow_missing=True,
            label="组织级规则包信任表",
            require_users_read=True,
        )
        existing = load_organization_trust(target)
        if existing.error:
            raise RulePackError(existing.error)
        nested = public_key.get("public_key")
        raw_key = dict(nested) if isinstance(nested, dict) else dict(public_key)
        key = normalize_public_key(raw_key)
        clean_label = str(label or public_key.get("label") or "").strip()[:100]
        entry = {
            "key_id": key["key_id"],
            "public_key": {"n": key["n"], "e": key["e"]},
            "label": clean_label,
            "added_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        merged = [
            {
                "key_id": item["key_id"],
                "public_key": {"n": item["n"], "e": item["e"]},
                "label": item.get("label", ""),
                "added_at": item.get("added_at", ""),
            }
            for item in existing.keys
            if item.get("key_id") != key["key_id"]
        ]
        merged.append(entry)
        if len(merged) > MAX_ORG_TRUST_KEYS:
            raise RulePackError(f"受信公钥数量超过上限（最多 {MAX_ORG_TRUST_KEYS} 个）")
        payload = {
            "schema": ORG_TRUST_SCHEMA,
            "version": ORG_TRUST_VERSION,
            "keys": merged,
        }
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_org_rule_trust_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            policy_module.harden_machine_temp(Path(tmp_name), target)
            os.replace(tmp_name, target)
            policy_module.verify_machine_file(
                target, label="组织级规则包信任表", require_users_read=True
            )
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
    except (OSError, ValueError, RulePackError) as exc:
        return None, "", f"写入组织级规则包信任表失败：{exc}"
    record_audit_event(
        {
            "action": "trust_organization",
            "key_id": key["key_id"],
            "label": clean_label,
            "store": str(target),
        }
    )
    return target, key["key_id"], ""


# ----------------------------------------------------------------------
# 读取 / 校验 / 预览
# ----------------------------------------------------------------------
@dataclass
class PackPreview:
    ok: bool = False
    error: str = ""
    path: str = ""
    pack_id: str = ""
    name: str = ""
    version: str = ""
    publisher: str = ""
    description: str = ""
    format_version: int = FORMAT_VERSION
    rules: List[Dict[str, Any]] = field(default_factory=list)
    fresh: List[Dict[str, Any]] = field(default_factory=list)
    skipped: int = 0
    checksum_ok: bool = False
    checksum: str = ""
    signature_status: str = "unsigned"  # unsigned / valid_trusted / valid_untrusted / invalid
    signature_detail: str = "未签名"
    signer_key_id: str = ""
    signer_public_key: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)
    requirements: Dict[str, Any] = field(default_factory=dict)
    deprecation: Dict[str, Any] = field(default_factory=dict)
    compatible: bool = True
    platform_supported: bool = True
    deprecated: bool = False
    expired: bool = False
    trust_source: str = "none"  # organization / user / none
    organization_enforced: bool = False

    @property
    def can_import(self) -> bool:
        return self.ok and self.signature_status != "invalid" and bool(self.fresh)

    @property
    def is_trusted_signer(self) -> bool:
        return self.signature_status == "valid_trusted"


def _verify_signature(
    payload: Dict[str, Any],
    *,
    org_trust: Optional[OrgTrustStore] = None,
    trust_path: Optional[Path] = None,
) -> Tuple[str, str, str, Dict[str, Any]]:
    """返回 (status, detail, key_id, public_key)。status 不含 unsigned。"""
    sig = payload.get("signature")
    if sig is None:
        return "unsigned", "未签名（需手动确认导入，不参与自动更新）", "", {}
    if not isinstance(sig, dict):
        return "invalid", "signature 字段结构不对", "", {}
    alg = str(sig.get("algorithm") or "").lower()
    if alg != SIGN_ALG:
        return "invalid", f"不支持的签名算法：{alg or '未填写'}", "", {}
    try:
        key = normalize_public_key(sig.get("public_key") or {})
    except RulePackError as exc:
        return "invalid", str(exc), "", {}
    key_id = str(sig.get("key_id") or "").strip()
    if key_id and key_id != key["key_id"]:
        return "invalid", "signature.key_id 与公钥指纹不一致", key["key_id"], key
    try:
        signature = base64.b64decode(str(sig.get("value") or ""), validate=True)
    except (ValueError, TypeError):
        return "invalid", "签名不是合法 base64", key["key_id"], key
    if not verify_rsa_signature(_canonical_bytes(payload), signature, key):
        return "invalid", "RSA 签名校验失败（内容可能被篡改或私钥不匹配）", key["key_id"], key
    org = org_trust if org_trust is not None else load_organization_trust()
    if org.exists:
        if org.error:
            return (
                "valid_untrusted",
                f"签名有效，但组织级信任表无效，已按失败关闭拒绝（{org.error}）",
                key["key_id"],
                key,
            )
        if key["key_id"] in org.key_ids:
            return (
                "valid_trusted",
                f"签名有效，公钥已受组织级信任表信任（{key['key_id']}）",
                key["key_id"],
                key,
            )
        return (
            "valid_untrusted",
            f"签名有效，但公钥不在组织级信任表中（{key['key_id']}）",
            key["key_id"],
            key,
        )
    if is_key_trusted(key["key_id"], trust_path):
        return "valid_trusted", f"签名有效，公钥已受信任（{key['key_id']}）", key["key_id"], key
    return (
        "valid_untrusted",
        f"签名有效，但公钥尚未受信任（{key['key_id']}）",
        key["key_id"],
        key,
    )


def _read_pack_dict(path: Path) -> Dict[str, Any]:
    target = Path(path).expanduser()
    raw, error = load_json_file(
        target,
        max_bytes=MAX_PACK_BYTES,
        max_depth=MAX_JSON_DEPTH,
        prefix="读取失败：",
    )
    if error:
        raise RulePackError(error)
    if not isinstance(raw, dict):
        raise RulePackError("结构不对：规则包必须是 JSON 对象")
    return raw


def _validate_checksum_map(raw: Dict[str, Any]) -> str:
    checksum = raw.get("checksum")
    if not isinstance(checksum, dict):
        raise RulePackError("缺少 checksum 校验块")
    alg = str(checksum.get("algorithm") or "").strip().lower()
    if alg != CHECKSUM_ALG:
        raise RulePackError(f"不支持的校验算法：{alg or '未填写'}（仅支持 sha256）")
    value = str(checksum.get("value") or "").strip().lower()
    if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise RulePackError("checksum.value 不是 64 位 SHA-256 十六进制")
    actual = digest_payload(raw)
    if not hmac.compare_digest(value, actual):
        raise RulePackError("SHA-256 校验失败：规则包内容与 checksum 不一致（可能被修改）")
    return value


def load_pack(
    path: Path,
    existing_rules: Sequence[Dict[str, Any]] = (),
    *,
    app_version: Optional[str] = None,
    platform_name: Optional[str] = None,
    now: Optional[datetime] = None,
    org_trust_path: Optional[Path] = None,
    trust_path: Optional[Path] = None,
) -> PackPreview:
    """读取并完整校验规则包，与现有规则去重后返回预览。永不写盘。

    v1 包保持原有行为；v2 额外强制执行最低 / 最高版本、平台、弃用与过期策略。
    组织级信任表存在时进入强制验签模式：未签名 / 未受组织信任 / 信任表损坏均拒绝。
    """
    preview = PackPreview(path=str(path))
    try:
        raw = _read_pack_dict(path)
        schema = str(raw.get("schema") or "")
        if schema != SCHEMA:
            raise RulePackError(f"不是规则包：schema 应为 {SCHEMA}，实际为 {schema or '空'}")
        fmt = raw.get("version")
        if not isinstance(fmt, int) or isinstance(fmt, bool):
            raise RulePackError("规则包缺少数字格式版本（version）")
        if fmt not in SUPPORTED_FORMAT_VERSIONS:
            supported = "、".join(str(item) for item in SUPPORTED_FORMAT_VERSIONS)
            raise RulePackError(f"规则包格式版本 {fmt} 不受支持（支持：{supported}）")
        meta_raw = raw.get("pack")
        if not isinstance(meta_raw, dict):
            raise RulePackError("缺少 pack 元信息对象")
        meta = _normalize_pack_meta(meta_raw)
        entries = raw.get("rules")
        if not isinstance(entries, list):
            raise RulePackError("rules 必须是数组")
        if not entries:
            raise RulePackError("规则包里没有规则")
        if len(entries) > MAX_PACK_RULES:
            raise RulePackError(f"规则包超过上限 {MAX_PACK_RULES} 条")
        rules: List[Dict[str, Any]] = []
        invalid = 0
        for entry in entries:
            if not isinstance(entry, dict):
                invalid += 1
                continue
            normalized = _normalize_imported(entry)
            if normalized is None:
                invalid += 1
                continue
            rules.append(normalized)
        if not rules:
            raise RulePackError(
                "规则包里没有可导入的规则（至少需要进程名、路径、命令行、父进程、发布者或 MCP 条件）"
            )
        checksum = _validate_checksum_map(raw)
    except (RulePackError, UnicodeError, RecursionError) as exc:
        preview.error = str(exc) or "规则包处理失败"
        return preview

    preview.checksum_ok = True
    preview.checksum = checksum
    preview.format_version = int(fmt)
    preview.pack_id = meta["id"]
    preview.name = meta["name"]
    preview.version = meta["version"]
    preview.publisher = meta["publisher"]
    preview.description = meta["description"]
    preview.rules = rules
    preview.raw = raw

    try:
        if fmt >= 2:
            requirements = _normalize_requirements(raw.get("requirements"))
            deprecation = _normalize_deprecation(raw.get("deprecation"))
        else:
            requirements = {}
            deprecation = {}
    except RulePackError as exc:
        preview.error = str(exc)
        return preview
    preview.requirements = requirements
    preview.deprecation = deprecation

    from .rule_template_io import prepare_import

    fresh, skipped = prepare_import(existing_rules, rules)
    preview.fresh = fresh
    preview.skipped = skipped + invalid
    if invalid:
        preview.warnings.append(f"{invalid} 条规则缺少匹配条件，已跳过")

    effective_version = app_version or APP_VERSION
    effective_platform = platform_name or current_platform()
    compatible, req_reason = evaluate_requirements(
        requirements, app_version=effective_version, platform_name=effective_platform
    )
    preview.compatible = compatible
    preview.platform_supported = "不支持当前平台" not in req_reason
    deprecated, expired, dep_notice = evaluate_deprecation(deprecation, now=now)
    preview.deprecated = deprecated
    preview.expired = expired

    org = load_organization_trust(org_trust_path)
    preview.organization_enforced = org.exists

    status, detail, key_id, public_key = _verify_signature(
        raw, org_trust=org, trust_path=trust_path
    )
    preview.signature_status = status
    preview.signature_detail = detail
    preview.signer_key_id = key_id
    preview.signer_public_key = public_key
    if status == "valid_trusted":
        preview.trust_source = "organization" if org.exists else "user"

    if status == "invalid":
        preview.error = f"签名校验失败：{detail}"
        preview.ok = False
        return preview

    if org.exists:
        if org.error:
            preview.error = f"规则包被拒绝：{org.error}"
            preview.ok = False
            return preview
        if status == "unsigned":
            preview.error = "组织已配置受信公钥，未签名规则包被拒绝"
            preview.ok = False
            return preview
        if status == "valid_untrusted":
            preview.error = f"规则包签名未受组织信任：{detail}"
            preview.ok = False
            return preview
    else:
        if status == "unsigned":
            preview.warnings.append("未签名规则包：不会自动更新，必须手动确认后才会导入")
        elif status == "valid_untrusted":
            preview.warnings.append(
                "签名公钥未受信任：确认导入时可勾选信任该公钥，之后同一发布者会显示为已受信任"
            )

    if deprecated:
        preview.warnings.append(dep_notice)
    if not compatible:
        preview.error = f"规则包不兼容：{req_reason}"
        preview.ok = False
        return preview
    if expired:
        preview.error = dep_notice or "规则包已过期"
        preview.ok = False
        return preview

    preview.ok = True
    return preview


def preview_from_source(
    source: str,
    existing_rules: Sequence[Dict[str, Any]] = (),
    *,
    app_version: Optional[str] = None,
    platform_name: Optional[str] = None,
    now: Optional[datetime] = None,
    org_trust_path: Optional[Path] = None,
    trust_path: Optional[Path] = None,
) -> PackPreview:
    """接受本地文件路径或 ramc:// 导入链接，统一走只读预览。"""
    text = str(source or "").strip()
    if text.lower().startswith("ramc://"):
        from .url_protocol import parse_import_url

        path, error = parse_import_url(text)
        if path is None:
            return PackPreview(error=error)
        return load_pack(
            path,
            existing_rules,
            app_version=app_version,
            platform_name=platform_name,
            now=now,
            org_trust_path=org_trust_path,
            trust_path=trust_path,
        )
    if not text:
        return PackPreview(error="缺少规则包路径或 ramc:// 链接")
    return load_pack(
        Path(text),
        existing_rules,
        app_version=app_version,
        platform_name=platform_name,
        now=now,
        org_trust_path=org_trust_path,
        trust_path=trust_path,
    )


# ----------------------------------------------------------------------
# 规则包分发审计与团队合规报告（AP89，v0.68.0）
# ----------------------------------------------------------------------
def audit_path() -> Path:
    return datadir.rule_pack_audit_path()


def _empty_audit_log() -> Dict[str, Any]:
    return {
        "schema": AUDIT_SCHEMA,
        "version": AUDIT_VERSION,
        "entries": [],
        "integrity_status": "missing",
    }


AUDIT_INTEGRITY_ALG = "sha256-chain-v1"
_AUDIT_GENESIS = "0" * 64


def _audit_hash(prev_hash: str, entry_without_hash: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        entry_without_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode()).hexdigest()


def _chain_audit_entries(
    entries: Sequence[Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], str]:
    """为审计条目生成 sha256 哈希链（seq / prev_hash / hash），返回条目与链头。"""
    prev = _AUDIT_GENESIS
    chained: List[Dict[str, Any]] = []
    for index, raw in enumerate(entries, start=1):
        body = {
            key: value
            for key, value in dict(raw).items()
            if key not in ("seq", "prev_hash", "hash")
        }
        body["seq"] = index
        body["prev_hash"] = prev
        digest = _audit_hash(prev, body)
        body["hash"] = digest
        chained.append(body)
        prev = digest
    return chained, prev


def _verify_audit_chain(entries: Sequence[Mapping[str, Any]], integrity: Any) -> str:
    """校验完整性元数据与哈希链；返回错误说明，空字符串表示通过。"""
    if integrity is None:
        # 兼容旧版无链文件；调用方会显式标记 legacy（本机边界已在报告中注明）。
        if any("hash" in item or "seq" in item or "prev_hash" in item for item in entries):
            return "审计日志条目带链字段但缺少 integrity 元数据"
        return ""
    if not isinstance(integrity, dict):
        return "integrity 必须是对象"
    if integrity.get("algorithm") != AUDIT_INTEGRITY_ALG:
        return "不支持的审计完整性算法"
    expected_count = integrity.get("count")
    expected_head = integrity.get("head")
    if (
        not isinstance(expected_count, int)
        or isinstance(expected_count, bool)
        or expected_count != len(entries)
    ):
        return "审计日志完整性计数不匹配（可能被截断或删除条目）"
    if not isinstance(expected_head, str) or len(expected_head) != 64:
        return "审计日志链头格式无效"
    prev = _AUDIT_GENESIS
    for index, raw in enumerate(entries, start=1):
        if raw.get("seq") != index or isinstance(raw.get("seq"), bool):
            return f"第 {index} 条审计记录序号不连续"
        if raw.get("prev_hash") != prev:
            return f"第 {index} 条审计记录前序哈希不匹配"
        body = {key: value for key, value in raw.items() if key != "hash"}
        digest = _audit_hash(prev, body)
        if raw.get("hash") != digest:
            return f"第 {index} 条审计记录哈希校验失败（内容被篡改）"
        prev = digest
    if prev != expected_head:
        return "审计日志链头不匹配（尾部可能被截断）"
    return ""


def load_audit_log(path: Optional[Path] = None) -> Tuple[Dict[str, Any], str]:
    """读取规则包分发审计日志；损坏 / 越界时返回空日志与错误原因（不覆盖原文件）。"""
    target = Path(path).expanduser() if path is not None else audit_path()
    try:
        if policy_module.probe_path_access(target) == "missing":
            return _empty_audit_log(), ""
        info = os.lstat(target)
        reparse = stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)
        if reparse or not stat.S_ISREG(info.st_mode):
            raise RulePackError("审计日志是符号链接 / 重解析点或不是普通文件")
        raw, error = load_json_file(
            target,
            max_bytes=MAX_AUDIT_BYTES,
            max_depth=MAX_JSON_DEPTH,
            prefix="读取失败：",
        )
        if error:
            raise RulePackError(error)
        if not isinstance(raw, dict) or raw.get("schema") != AUDIT_SCHEMA:
            raise RulePackError(f"schema 应为 {AUDIT_SCHEMA}")
        if raw.get("version") != AUDIT_VERSION or isinstance(raw.get("version"), bool):
            raise RulePackError("不支持的审计日志版本")
        entries_raw = raw.get("entries")
        if not isinstance(entries_raw, list):
            raise RulePackError("entries 必须是数组")
        entries = [dict(item) for item in entries_raw if isinstance(item, dict)]
        chain_error = _verify_audit_chain(entries, raw.get("integrity"))
        if chain_error:
            raise RulePackError(chain_error)
        integrity_status = "legacy" if raw.get("integrity") is None else "verified"
        return {
            "schema": AUDIT_SCHEMA,
            "version": AUDIT_VERSION,
            "entries": entries[-MAX_AUDIT_ENTRIES:],
            "integrity_status": integrity_status,
        }, ""
    except (OSError, UnicodeError, ValueError, RulePackError, RecursionError) as exc:
        return _empty_audit_log(), f"读取规则包审计日志失败：{exc}"


def record_audit_event(entry: Mapping[str, Any], *, path: Optional[Path] = None) -> str:
    """追加一条分发审计事件（原子写入，最多保留最近 MAX_AUDIT_ENTRIES 条）。"""
    target = Path(path).expanduser() if path is not None else audit_path()
    try:
        existing, error = load_audit_log(target)
        if error:
            return error
        item: Dict[str, Any] = {
            key: value
            for key, value in dict(entry).items()
            if isinstance(key, str) and isinstance(value, (str, int, float, bool, type(None)))
        }
        item.setdefault("timestamp", datetime.now().astimezone().isoformat(timespec="seconds"))
        entries = list(existing.get("entries") or [])
        entries.append(item)
        if len(entries) > MAX_AUDIT_ENTRIES:
            entries = entries[-MAX_AUDIT_ENTRIES:]
        chained, head = _chain_audit_entries(entries)
        payload = {
            "schema": AUDIT_SCHEMA,
            "version": AUDIT_VERSION,
            "integrity": {
                "algorithm": AUDIT_INTEGRITY_ALG,
                "count": len(chained),
                "head": head,
                "scope": "local-best-effort",
            },
            "entries": chained,
        }
        if policy_module.probe_path_access(target) == "present":
            info = os.lstat(target)
            reparse = stat.S_ISLNK(info.st_mode) or bool(
                getattr(info, "st_file_attributes", 0) & 0x400
            )
            if reparse or not stat.S_ISREG(info.st_mode):
                raise RulePackError("审计日志是符号链接 / 重解析点或不是普通文件")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_pack_audit_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, target)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
        return ""
    except (OSError, UnicodeError, ValueError, RulePackError, RecursionError) as exc:
        return f"写入规则包审计日志失败：{exc}"


def record_pack_audit(
    preview: PackPreview,
    *,
    action: str = "import",
    applied: bool = False,
    added: int = 0,
    error: str = "",
    actor: str = "cli",
    source: str = "",
    path: Optional[Path] = None,
) -> str:
    """记录一次规则包分发操作（包括被拒绝的导入尝试），用于后续合规审计。"""
    source_name = ""
    if source:
        with contextlib.suppress(ValueError):
            source_name = Path(str(source)).name[:120]
    return record_audit_event(
        {
            "action": action[:32],
            "actor": actor[:16],
            "applied": bool(applied),
            "added": int(added),
            "ok": bool(preview.ok),
            "pack_id": preview.pack_id[:80],
            "name": preview.name[:120],
            "version": preview.version[:40],
            "publisher": preview.publisher[:80],
            "format_version": int(preview.format_version),
            "checksum": preview.checksum[:64],
            "signature_status": preview.signature_status[:32],
            "signer_key_id": preview.signer_key_id[:32],
            "trust_source": preview.trust_source[:16],
            "organization_enforced": bool(preview.organization_enforced),
            "error": (error or preview.error)[:300],
            "source_name": source_name,
        },
        path=path,
    )


def _sanitize_audit_entry(entry: Mapping[str, Any]) -> Dict[str, Any]:
    allowed = (
        "timestamp",
        "action",
        "actor",
        "applied",
        "added",
        "ok",
        "pack_id",
        "name",
        "version",
        "publisher",
        "format_version",
        "checksum",
        "signature_status",
        "signer_key_id",
        "trust_source",
        "organization_enforced",
        "error",
        "source_name",
        "key_id",
        "label",
    )
    return {key: entry.get(key) for key in allowed if key in entry}


def build_compliance_report(
    pack_paths: Sequence[Path] = (),
    existing_rules: Sequence[Dict[str, Any]] = (),
    *,
    app_version: Optional[str] = None,
    platform_name: Optional[str] = None,
    now: Optional[datetime] = None,
    org_trust_path: Optional[Path] = None,
    trust_path: Optional[Path] = None,
    audit_path_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成团队规则分发合规报告：逐包校验 + 组织信任 + 分发审计摘要。"""
    effective_version = app_version or APP_VERSION
    org = load_organization_trust(org_trust_path)
    audit_file = Path(audit_path_override) if audit_path_override is not None else audit_path()
    audit_log, audit_error = load_audit_log(audit_file)
    audit_exists = policy_module.probe_path_access(audit_file) == "present"
    audit_integrity = (
        "invalid"
        if audit_error
        else ("missing" if not audit_exists else str(audit_log.get("integrity_status") or "legacy"))
    )
    audit_boundary = i18n.tr(
        "本机用户目录中的审计记录仅作本地审计，不是防篡改账本；"
        "哈希链可发现条目篡改/截断，但整文件删除或拥有同账号写权限者可重建链，"
        "不可作为跨用户或法律意义上的防篡改证据。"
    )
    packs: List[Dict[str, Any]] = []
    for raw_path in pack_paths:
        pack_path = Path(raw_path).expanduser()
        preview = load_pack(
            pack_path,
            existing_rules,
            app_version=effective_version,
            platform_name=platform_name,
            now=now,
            org_trust_path=org_trust_path,
            trust_path=trust_path,
        )
        if not preview.ok:
            conclusion = "rejected"
            label = i18n.tr("不符合：规则包被拒绝")
        elif preview.deprecated:
            conclusion = "attention"
            label = i18n.tr("基本符合，但规则包已弃用")
        elif preview.signature_status == "valid_trusted":
            conclusion = "compliant"
            label = i18n.tr("符合：签名可信且兼容")
        else:
            conclusion = "attention"
            label = i18n.tr("提示：未受信任或未签名（组织未强制验签）")
        packs.append(
            {
                "path": str(pack_path),
                "file": pack_path.name,
                "ok": preview.ok,
                "conclusion": conclusion,
                "conclusion_label": label,
                "error": i18n.translate_text(preview.error),
                "pack_id": preview.pack_id,
                "name": preview.name,
                "version": preview.version,
                "publisher": preview.publisher,
                "format_version": preview.format_version,
                "checksum": preview.checksum,
                "total_rules": len(preview.rules),
                "would_add": len(preview.fresh),
                "skipped": preview.skipped,
                "requirements": preview.requirements,
                "deprecation": preview.deprecation,
                "compatible": preview.compatible,
                "platform_supported": preview.platform_supported,
                "deprecated": preview.deprecated,
                "expired": preview.expired,
                "signature_status": preview.signature_status,
                "signature_detail": preview.signature_detail,
                "signer_key_id": preview.signer_key_id,
                "trust_source": preview.trust_source,
                "organization_enforced": preview.organization_enforced,
                "warnings": list(preview.warnings),
            }
        )

    entries = list(audit_log.get("entries") or [])
    import_entries = [item for item in entries if item.get("action") == "import"]
    rejected_count = sum(1 for item in import_entries if item.get("ok") is False)
    not_applied_count = sum(
        1 for item in import_entries if not item.get("applied") and item.get("ok") is not False
    )
    applied_count = sum(1 for item in import_entries if item.get("applied"))

    if org.error:
        conclusion = "non_compliant"
        label = i18n.tr("不符合：组织级规则包信任表无效")
    elif audit_error:
        conclusion = "non_compliant"
        label = i18n.tr("不符合：规则包分发审计日志不可读")
    elif any(item["conclusion"] == "rejected" for item in packs):
        conclusion = "non_compliant"
        label = i18n.tr("不符合：存在被拒绝的规则包")
    elif not packs:
        conclusion = "attention"
        label = i18n.tr("提示：未指定待评估规则包，仅包含信任与分发审计")
    elif any(item["conclusion"] == "attention" for item in packs):
        conclusion = "attention"
        label = i18n.tr("基本符合，有弃用 / 未受信提示项")
    else:
        conclusion = "compliant"
        label = i18n.tr("符合：全部规则包签名可信且兼容")

    checks = [
        {
            "id": "organization_trust_store",
            "ok": not bool(org.error),
            "detail": i18n.translate_text(org.error)
            or (
                i18n.tr("组织强制验签已启用（{n} 个受信公钥）", n=len(org.keys))
                if org.exists
                else i18n.tr("未配置组织级信任表（沿用本机用户信任）")
            ),
        },
        {
            "id": "audit_log",
            "ok": not bool(audit_error),
            "detail": i18n.translate_text(audit_error)
            or i18n.tr(
                "审计日志可读，共 {n} 条记录（完整性：{integrity}；"
                "本机记录仅作本地审计，不作为防篡改证据）",
                n=len(entries),
                integrity=audit_integrity,
            ),
        },
        {
            "id": "audit_log_boundary",
            "ok": True,
            "detail": audit_boundary,
        },
        {
            "id": "packs_evaluated",
            "ok": bool(packs),
            "detail": (
                i18n.tr("已评估 {n} 个规则包", n=len(packs))
                if packs
                else i18n.tr("未通过 --rule-pack 指定待评估规则包")
            ),
        },
        {
            "id": "pack_compliance",
            "ok": bool(packs) and all(item["conclusion"] == "compliant" for item in packs),
            "detail": (
                i18n.tr("全部规则包符合")
                if packs and all(item["conclusion"] == "compliant" for item in packs)
                else i18n.tr("存在被拒绝、弃用或未受信任的规则包")
                if packs
                else i18n.tr("未评估规则包")
            ),
        },
    ]
    return {
        "schema": REPORT_SCHEMA,
        "version": REPORT_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "app": "RamC",
        "app_version": effective_version,
        "platform": platform_name or current_platform(),
        "conclusion": conclusion,
        "conclusion_label": label,
        "ok": conclusion != "non_compliant",
        "organization_trust": org.public_dict(),
        "audit": {
            "path": str(audit_file),
            "count": len(entries),
            "import_total": len(import_entries),
            "applied_count": applied_count,
            "rejected_count": rejected_count,
            "not_applied_count": not_applied_count,
            "error": audit_error,
            "exists": audit_exists,
            "integrity_status": audit_integrity,
            "tamper_evidence": "sha256-chain" if audit_integrity == "verified" else "none",
            "local_record_only": True,
            "boundary": audit_boundary,
            "last_entries": [_sanitize_audit_entry(item) for item in entries[-20:]],
        },
        "installed": {"existing_rule_count": len(existing_rules)},
        "packs": packs,
        "checks": checks,
    }


def write_compliance_report(path: Path, report: Mapping[str, Any]) -> Tuple[Optional[Path], str]:
    """原子导出规则分发合规报告 JSON；拒绝覆盖符号链接 / 重解析点。"""
    try:
        target = Path(path).expanduser()
        if policy_module.probe_path_access(target) == "present":
            info = os.lstat(target)
            reparse = stat.S_ISLNK(info.st_mode) or bool(
                getattr(info, "st_file_attributes", 0) & 0x400
            )
            if reparse or not stat.S_ISREG(info.st_mode):
                raise RulePackError("导出目标是符号链接 / 重解析点或不是普通文件，已拒绝")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_pack_report_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, target)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
        return target, ""
    except (OSError, UnicodeError, ValueError, RulePackError) as exc:
        return None, f"导出规则分发合规报告失败：{exc}"


__all__ = [
    "CHECKSUM_ALG",
    "FORMAT_VERSION",
    "MAX_PACK_RULES",
    "MAX_PACK_BYTES",
    "MAX_RSA_BITS",
    "MAX_RSA_E_BITS",
    "PackPreview",
    "RulePackError",
    "SCHEMA",
    "SIGN_ALG",
    "build_pack",
    "digest_payload",
    "is_key_trusted",
    "load_pack",
    "load_trusted_keys",
    "normalize_public_key",
    "preview_from_source",
    "sign_pack_with_private_key",
    "trust_key",
    "trusted_keys_path",
    "verify_rsa_signature",
    "write_pack",
    "AUDIT_SCHEMA",
    "AUDIT_VERSION",
    "FORMAT_VERSION",
    "ORG_TRUST_SCHEMA",
    "ORG_TRUST_VERSION",
    "REPORT_SCHEMA",
    "REPORT_VERSION",
    "SUPPORTED_FORMAT_VERSIONS",
    "OrgTrustStore",
    "audit_path",
    "build_compliance_report",
    "current_platform",
    "evaluate_deprecation",
    "evaluate_requirements",
    "load_audit_log",
    "load_organization_trust",
    "organization_trust_path",
    "parse_version_key",
    "record_audit_event",
    "record_pack_audit",
    "trust_organization_key",
    "write_compliance_report",
]
