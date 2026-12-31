"""policy.py - 企业策略只读层（阶段 C4，v0.59.0）。

企业 / 组织可以通过两个只读来源约束本程序的运行参数：

1. ``%ProgramData%\\RamC\\policy.json``（机器级 JSON，支持全部
   ``general`` / ``monitor`` / ``cleanup`` / ``eco`` / ``llm`` / ``scene`` 配置项）；
2. ``HKLM\\SOFTWARE\\Policies\\RamC``（ADMX / 组策略写入的注册表值，
   覆盖常用策略项；同一键存在时优先于 policy.json）。

优先级：默认值 < 用户 config.json < policy.json < GPO 注册表。

设计边界：
  - 策略层只读：程序从不写 policy.json，也不把策略值写回用户 config.json；
  - 策略管理的键在 ``Config.set`` 中被拒绝，界面控件显示为「企业策略管理」；
  - 策略文件结构不合法时整份文件不生效并给出明确错误，不做半套强制；
  - GPO 单项类型/取值不合法时只忽略该项并记录警告，不拖垮其他策略；
  - 不联网、不常驻 SYSTEM 服务、不自动提权写 ProgramData；部署由管理员通过
    部署脚本完成（见 installer/admx 与 tools/deploy_policy.ps1）。

本模块零 Qt 依赖，CLI / GUI / 测试共用同一套校验逻辑。
"""

from __future__ import annotations

import base64
import contextlib
import copy
import ctypes
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from . import datadir, i18n, safe_fs, winpath
from .config.schema import DEFAULTS, SPECS, coerce_value
from .update import (
    UPDATE_SIGN_ALG,
    UpdateError,
    _emsa_pkcs1_v15,
    _normalize_public_key,
    _verify_rsa,
)

POLICY_SCHEMA = "ramc/policy"
POLICY_VERSION = 1
POLICY_TRUST_SCHEMA = "ramc/policy-trust"
POLICY_TRUST_VERSION = 1
POLICY_SIGN_ALG = UPDATE_SIGN_ALG
POLICY_REVISION_DEFAULT = 1
POLICY_MAX_REVISION = 2_147_483_647
MAX_POLICY_BYTES = 256 * 1024
MAX_TRUST_BYTES = 256 * 1024
REGISTRY_POLICY_PATH = r"SOFTWARE\Policies\RamC"

# 允许由企业策略控制的分组：界面外观（ui）、运行时内部账本（meta）与规则表不归策略管。
POLICY_SECTIONS: Tuple[str, ...] = (
    "general",
    "monitor",
    "cleanup",
    "eco",
    "llm",
    "scene",
    "guard",
)

_TOP_LEVEL_KEYS = frozenset(
    {
        "schema",
        "version",
        "revision",
        "organization",
        "description",
        "updated_at",
        "_comment",
        "settings",
        "signature",
    }
)
_MAX_ORG_LEN = 200
_MAX_DESC_LEN = 1000
_MAX_STAMP_LEN = 64


class PolicyError(ValueError):
    """策略文件结构或取值错误。"""


@dataclass(frozen=True)
class RegistryPolicySpec:
    """ADMX 模板里的一个策略项与配置键的对应关系。"""

    key: str
    value_name: str
    kind: str  # bool / int / str / list


# 与 installer/admx/RamC.admx 一一对应；tests/test_ap40_policy.py 会核对两边一致。
REGISTRY_SETTINGS: Tuple[RegistryPolicySpec, ...] = (
    RegistryPolicySpec("general.run_at_startup", "RunAtStartup", "bool"),
    RegistryPolicySpec("general.minimize_to_tray_on_close", "MinimizeToTray", "bool"),
    RegistryPolicySpec("monitor.auto_scan", "AutoScan", "bool"),
    RegistryPolicySpec("monitor.scan_interval_sec", "ScanIntervalSec", "int"),
    RegistryPolicySpec("monitor.alert_enabled", "AlertEnabled", "bool"),
    RegistryPolicySpec("monitor.alert_threshold_mb", "AlertThresholdMb", "int"),
    RegistryPolicySpec("monitor.silent_mode", "SilentMode", "bool"),
    RegistryPolicySpec("monitor.agent_limit_enabled", "AgentLimitEnabled", "bool"),
    RegistryPolicySpec("monitor.agent_limit_mb", "AgentLimitMb", "int"),
    RegistryPolicySpec("monitor.agent_limit_auto_clean", "AgentLimitAutoClean", "bool"),
    RegistryPolicySpec("monitor.system_alert_enabled", "SystemAlertEnabled", "bool"),
    RegistryPolicySpec("monitor.system_alert_threshold_pct", "SystemAlertThresholdPct", "int"),
    RegistryPolicySpec("monitor.baseline_alert_enabled", "BaselineAlertEnabled", "bool"),
    RegistryPolicySpec("monitor.baseline_cooldown_sec", "BaselineCooldownSec", "int"),
    RegistryPolicySpec("cleanup.schedule_enabled", "ScheduleEnabled", "bool"),
    RegistryPolicySpec("cleanup.schedule_task_backup", "ScheduleTaskBackup", "bool"),
    RegistryPolicySpec("cleanup.schedule_times", "ScheduleTimes", "list"),
    RegistryPolicySpec("eco.enabled", "EcoEnabled", "bool"),
    RegistryPolicySpec("llm.enabled", "LlmEnabled", "bool"),
    RegistryPolicySpec("scene.notifications_enabled", "NotificationsEnabled", "bool"),
)

REGISTRY_BY_KEY: Dict[str, RegistryPolicySpec] = {spec.key: spec for spec in REGISTRY_SETTINGS}


@dataclass(frozen=True)
class Policy:
    """一次加载得到的企业策略快照（不可变，供 Config / CLI / UI 共用）。"""

    path: Path
    exists: bool = False
    file_ok: bool = False
    error: str = ""
    organization: str = ""
    description: str = ""
    updated_at: str = ""
    settings: Dict[str, Any] = field(default_factory=dict)
    origins: Dict[str, str] = field(default_factory=dict)
    warnings: Tuple[str, ...] = ()
    registry_error: str = ""
    revision: int = 0
    signature_status: str = "none"
    signature_detail: str = ""
    signer_key_id: str = ""
    trust_path: Path = field(default_factory=Path)
    trust_scope: str = "machine"
    trusted_key_ids: Tuple[str, ...] = ()
    trust_error: str = ""
    access_denied: bool = False
    ignored: Tuple[Dict[str, Any], ...] = ()

    @property
    def active(self) -> bool:
        return bool(self.settings)

    @property
    def ok(self) -> bool:
        return not self.error and not self.trust_error

    @property
    def source(self) -> str:
        """策略来源摘要：missing / file / registry / file+registry / invalid。"""
        has_file = bool(self.file_ok)
        has_registry = any(origin == "gpo" for origin in self.origins.values())
        if has_file and has_registry:
            return "file+registry"
        if has_registry:
            return "registry"
        if has_file:
            return "file"
        if self.error:
            return "invalid"
        return "missing"

    @property
    def signature_trusted(self) -> bool:
        return self.signature_status == "valid_trusted"

    def fingerprint(self) -> str:
        """当前生效策略内容的稳定摘要；用于变更检测（不包含路径错误细节）。"""
        payload = {
            "source": self.source,
            "revision": self.revision,
            "organization": self.organization,
            "settings": self.settings,
            "origins": self.origins,
            "ok": self.ok,
            "error": self.error,
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def is_managed(self, key_path: str) -> bool:
        return key_path in self.settings

    def origin_label(self, key_path: str) -> str:
        origin = self.origins.get(key_path, "")
        if origin == "gpo":
            return "组策略注册表"
        if origin == "file":
            return "policy.json"
        return ""

    def public_dict(self) -> Dict[str, Any]:
        has_registry = any(origin == "gpo" for origin in self.origins.values())
        return {
            "path": str(self.path),
            "exists": self.exists,
            "file_ok": self.file_ok,
            "ok": self.ok,
            "active": self.active,
            "source": self.source,
            "organization": self.organization,
            "description": self.description,
            "updated_at": self.updated_at,
            "revision": self.revision,
            "settings_count": len(self.settings),
            "settings": copy.deepcopy(self.settings),
            "origins": dict(self.origins),
            "signature_status": self.signature_status,
            "signature_detail": self.signature_detail,
            "signer_key_id": self.signer_key_id,
            "signature_trusted": self.signature_trusted,
            "trust_path": str(self.trust_path),
            "trust_scope": self.trust_scope,
            "trusted_key_ids": list(self.trusted_key_ids),
            "trust_error": self.trust_error,
            "access_denied": self.access_denied,
            "ignored": copy.deepcopy(list(self.ignored)),
            "sources": {
                "file": {
                    "path": str(self.path),
                    "exists": self.exists,
                    "applied": self.file_ok,
                    "revision": self.revision,
                    "signature_status": self.signature_status,
                    "signer_key_id": self.signer_key_id,
                    "access_denied": self.access_denied,
                },
                "registry": {
                    "applied": has_registry,
                    "error": self.registry_error,
                    "ignored_count": sum(1 for item in self.ignored if item.get("source") == "gpo"),
                },
                "trust": {
                    "path": str(self.trust_path),
                    "scope": self.trust_scope,
                    "keys": list(self.trusted_key_ids),
                    "error": self.trust_error,
                    "access_denied": self.access_denied,
                },
            },
            "warnings": list(self.warnings),
            "registry_error": self.registry_error,
            "error": self.error,
            "fingerprint": self.fingerprint(),
        }


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_setting(key: Any, value: Any) -> Tuple[bool, Any, str]:
    """校验单个策略配置项。返回 (是否合法, 规范化后的值, 错误说明)。"""
    if not isinstance(key, str) or not key.strip():
        return False, None, "配置键必须是非空字符串"
    key = key.strip()
    if "." not in key:
        return False, None, f"配置键格式应为 分组.字段：{key}"
    section, _name = key.split(".", 1)
    if section not in POLICY_SECTIONS:
        return False, None, f"配置项 {key} 所在分组不允许由企业策略控制"
    spec = SPECS.get(key)
    if spec is None:
        return False, None, f"未知配置项：{key!r}"
    tp, _meta = spec
    origin = getattr(tp, "__origin__", tp)
    if tp is bool:
        if not isinstance(value, bool):
            return False, None, f"{key} 需要布尔值（true / false）"
    elif tp in (int, float):
        if not _is_number(value):
            return False, None, f"{key} 需要数字"
        if tp is int and isinstance(value, float) and not value.is_integer():
            return False, None, f"{key} 需要整数"
    elif tp is str:
        if not isinstance(value, str):
            return False, None, f"{key} 需要字符串"
    elif origin is list and not isinstance(value, list):
        return False, None, f"{key} 需要数组"
    default = DEFAULTS.get(section, {}).get(key.split(".", 1)[1])
    fixed = coerce_value(key, value, default)
    if fixed != value:
        return False, None, f"{key} 的取值不合法或超出允许范围：{value!r}"
    return True, fixed, ""


def parse_policy_data(data: Any) -> Tuple[Dict[str, Any], str]:
    """校验 policy.json 的 dict；返回 (规范化副本, 错误说明)。错误非空表示整份拒绝。"""
    if not isinstance(data, dict):
        return {}, "策略文件根节点必须是 JSON 对象"
    unknown = sorted(set(data) - _TOP_LEVEL_KEYS)
    if unknown:
        return {}, f"策略文件包含不支持的顶层字段：{', '.join(repr(item) for item in unknown)}"
    if data.get("schema") != POLICY_SCHEMA:
        return {}, f"schema 必须是 {POLICY_SCHEMA!r}"
    version = data.get("version")
    if isinstance(version, bool) or version != POLICY_VERSION:
        return {}, f"不支持的策略格式版本：{version!r}（当前仅支持 {POLICY_VERSION}）"
    revision = data.get("revision", POLICY_REVISION_DEFAULT)
    if (
        isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or revision > POLICY_MAX_REVISION
    ):
        return {}, f"字段 revision 必须是 1..{POLICY_MAX_REVISION} 的整数"
    signature = data.get("signature")
    if signature is not None and not isinstance(signature, dict):
        return {}, "字段 signature 必须是对象"
    for field_name, limit in (
        ("organization", _MAX_ORG_LEN),
        ("description", _MAX_DESC_LEN),
        ("updated_at", _MAX_STAMP_LEN),
        ("_comment", 2000),
    ):
        value = data.get(field_name, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            return {}, f"字段 {field_name} 必须是字符串"
        if len(value) > limit:
            return {}, f"字段 {field_name} 过长（最多 {limit} 字符）"
    if "settings" not in data:
        return {}, "缺少 settings 字段（必须是对象：配置键 → 值）"
    raw_settings = data["settings"]
    if not isinstance(raw_settings, dict):
        return {}, "字段 settings 必须是对象（配置键 → 值）"
    settings: Dict[str, Any] = {}
    for key, value in raw_settings.items():
        ok, fixed, err = validate_setting(key, value)
        if not ok:
            return {}, f"settings 中的配置项不合法：{err}"
        settings[key.strip()] = fixed
    normalized = {
        "schema": POLICY_SCHEMA,
        "version": POLICY_VERSION,
        "revision": revision,
        "organization": _clean_text(data.get("organization"), _MAX_ORG_LEN),
        "description": _clean_text(data.get("description"), _MAX_DESC_LEN),
        "updated_at": _clean_text(data.get("updated_at"), _MAX_STAMP_LEN),
        "settings": settings,
    }
    return normalized, ""


def template_policy() -> Dict[str, Any]:
    """空白策略模板（带说明注释）；供管理员复制后填写。"""
    return {
        "schema": POLICY_SCHEMA,
        "version": POLICY_VERSION,
        "revision": POLICY_REVISION_DEFAULT,
        "organization": "",
        "description": "",
        "updated_at": "",
        "_comment": (
            "RamC 企业策略（只读层）。把它部署到 "
            "%ProgramData%\\RamC\\policy.json（需要管理员权限）。"
            "settings 中出现的配置项将强制生效并锁定，用户改 config.json 或界面均无效；"
            "可用配置键范围：general / monitor / cleanup / eco / llm / scene 分组的 schema 字段。"
            "修改策略内容时请同步递增 revision，并用 tools/policy_sign.py 以管理员私钥签名；"
            "签名公钥需通过 --trust-policy-key 写入机器级信任表。"
        ),
        "settings": {},
    }


def build_policy(
    settings: Mapping[str, Any],
    *,
    organization: str = "",
    description: str = "",
    updated_at: str = "",
    revision: int = POLICY_REVISION_DEFAULT,
) -> Dict[str, Any]:
    """构建并校验一份策略 dict；不合法时抛 PolicyError。"""
    payload = template_policy()
    payload["organization"] = organization
    payload["description"] = description
    payload["updated_at"] = updated_at
    payload["revision"] = revision
    payload["settings"] = dict(settings)
    normalized, error = parse_policy_data(payload)
    if error:
        raise PolicyError(error)
    return normalized


def write_template(path: Path) -> Tuple[Optional[Path], str]:
    """把空白策略模板原子写盘；返回 (路径, 错误)。"""
    try:
        target = safe_fs.absolute_local_path(Path(path).expanduser())
        safe_fs.ensure_plain_dir(target.parent)
        payload = json.dumps(template_policy(), ensure_ascii=False, indent=2)
        safe_fs.write_new_atomic_no_follow(
            target,
            payload,
            mode=0o644,
            harden=_harden_machine_trust_temp,
        )
        verify_machine_file(target, label="策略文件", require_users_read=True)
        return target, ""
    except Exception as exc:  # noqa: BLE001 - CLI 要把失败原因原样给管理员
        return None, f"写入策略模板失败：{exc}"


def _raw_preview(value: Any, limit: int = 80) -> str:
    """把非法注册表值缩略成日志安全长度，避免超长值撑爆警告与界面。"""
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------- 策略签名、管理员公钥信任表与版本（AP87，v0.68.0） ----------------
def _same_path_text(left: Path, right: Path) -> bool:
    return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(
        os.path.abspath(str(right))
    )


def is_machine_policy_path(path: Path) -> bool:
    """目标是否为真实运行期的机器级策略路径（非 --policy-file 本地预览）。"""
    return _same_path_text(Path(path).expanduser(), datadir.machine_policy_path())


def trust_scope_label(scope: str) -> str:
    labels = {
        "machine": "机器信任表（ProgramData，仅管理员可写）",
        "local": "本地同目录信任表（非机器信任，仅用于本地校验）",
        "explicit": "显式指定信任表",
        "none": "未加载信任表",
    }
    return labels.get(scope, scope or "未知")


def resolve_trust_scope(
    target: Path,
    resolved_trust: Path,
    *,
    trust_path: Optional[Path],
    trusted_keys: Optional[List[Mapping[str, Any]]],
    trust_explicit: bool = False,
) -> str:
    """标明本次验签信任表来源：machine / local / explicit / none。"""
    if trusted_keys is not None:
        return "explicit" if trusted_keys else "none"
    if trust_explicit:
        return "explicit"
    machine_trust = datadir.policy_trust_path()
    if is_machine_policy_path(target) and _same_path_text(resolved_trust, machine_trust):
        return "machine"
    if trust_path is not None:
        if _same_path_text(resolved_trust, datadir.policy_trust_path()):
            return "machine"
        if _same_path_text(resolved_trust, default_trust_path(target)):
            return "local" if not is_machine_policy_path(target) else "machine"
        return "explicit"
    return "machine" if is_machine_policy_path(target) else "local"


def _reject_non_finite_json(value: str) -> None:
    raise ValueError(f"不允许非有限 JSON 常量：{value}")


def default_trust_path(policy_path: Optional[Path] = None) -> Path:
    """策略公钥信任表位置：机器级策略使用 ProgramData 同级；自定义路径使用同目录。"""
    if policy_path is None:
        return datadir.policy_trust_path()
    target = Path(policy_path).expanduser()
    machine = datadir.machine_policy_path()
    if os.path.normcase(os.path.abspath(str(target))) == os.path.normcase(
        os.path.abspath(str(machine))
    ):
        return datadir.policy_trust_path()
    return target.with_name("policy_trust.json")


def canonical_policy_bytes(data: Mapping[str, Any]) -> bytes:
    """签名覆盖的规范化字节：剔除 signature，键排序、紧凑 UTF-8。"""
    core = {key: value for key, value in data.items() if key != "signature"}
    try:
        text = json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return text.encode("utf-8")
    except (UnicodeEncodeError, ValueError) as exc:
        raise PolicyError("策略文件包含无法编码的字符（孤立代理项或非法文本）") from exc


def _normalize_policy_key(raw: Any) -> Dict[str, Any]:
    try:
        return _normalize_public_key(raw)
    except UpdateError as exc:
        raise PolicyError(str(exc)) from exc


def sign_policy_data(payload: Mapping[str, Any], private_key: Mapping[str, Any]) -> Dict[str, Any]:
    """用管理员 RSA 私钥为策略内容追加 signature（供 tools/policy_sign.py 与测试使用）。"""
    signed = copy.deepcopy(dict(payload))
    signed.pop("signature", None)
    normalized, error = parse_policy_data(signed)
    if error:
        raise PolicyError(error)
    signed["revision"] = normalized["revision"]
    try:
        n = int(str(private_key["n"]), 16)
        e = int(str(private_key["e"]), 16)
        d = int(str(private_key["d"]), 16)
    except (KeyError, TypeError, ValueError) as exc:
        raise PolicyError("private_key 需要十六进制 n / e / d") from exc
    public = _normalize_policy_key({"n": format(n, "x"), "e": format(e, "x")})
    key_bytes = (n.bit_length() + 7) // 8
    em = _emsa_pkcs1_v15(canonical_policy_bytes(signed), key_bytes)
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    signed["signature"] = {
        "algorithm": POLICY_SIGN_ALG,
        "key_id": public["key_id"],
        "public_key": {"n": public["n"], "e": public["e"]},
        "value": base64.b64encode(sig_int.to_bytes(key_bytes, "big")).decode("ascii"),
    }
    return signed


def verify_policy_signature_data(
    raw: Mapping[str, Any],
) -> Tuple[str, str, str, Dict[str, Any]]:
    """校验策略对象内嵌签名。返回 (状态, 说明, key_id, 规范化公钥)。"""
    sig = raw.get("signature")
    if sig is None:
        return "unsigned", "未签名", "", {}
    if not isinstance(sig, dict):
        return "invalid", "signature 字段结构不对", "", {}
    alg = str(sig.get("algorithm") or "").lower()
    if alg != POLICY_SIGN_ALG:
        return "invalid", f"不支持的签名算法：{alg or '未填写'}", "", {}
    try:
        key = _normalize_policy_key(sig.get("public_key"))
    except PolicyError as exc:
        return "invalid", str(exc), "", {}
    if str(sig.get("key_id") or "") != key["key_id"]:
        return "invalid", "signature.key_id 与公钥指纹不一致", key["key_id"], key
    try:
        signature = base64.b64decode(str(sig.get("value") or ""), validate=True)
    except (ValueError, TypeError):
        return "invalid", "签名不是合法 base64", key["key_id"], key
    try:
        message = canonical_policy_bytes(raw)
    except PolicyError as exc:
        return "invalid", str(exc), key["key_id"], key
    if not _verify_rsa(message, signature, key):
        return "invalid", "RSA 签名校验失败（策略可能被篡改或私钥不匹配）", key["key_id"], key
    return "valid", "签名有效", key["key_id"], key


def _trust_entry_key(entry: Any) -> Dict[str, Any]:
    if not isinstance(entry, dict):
        raise PolicyError("信任表 keys 条目必须是对象")
    raw_key = entry.get("public_key") if isinstance(entry.get("public_key"), dict) else entry
    key = _normalize_policy_key(raw_key)
    declared = str(entry.get("key_id") or "").strip()
    if declared and declared != key["key_id"]:
        raise PolicyError("信任表条目的 key_id 与公钥指纹不一致")
    label = str(entry.get("label") or "").strip()
    if len(label) > 100:
        raise PolicyError("信任表公钥 label 过长（最多 100 字符）")
    return {
        "key_id": key["key_id"],
        "public_key": {"n": key["n"], "e": key["e"]},
        "label": label,
    }


def load_trusted_policy_keys(
    path: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """读取管理员公钥信任表。返回 (公钥列表, 错误说明)；文件不存在返回空列表无错误。

    无权限访问（Access Denied）会返回明确错误并让调用方保持 fail-closed，绝不把
    不可访问的信任表当成“未配置”而关闭强制验签。
    """
    target = Path(path).expanduser() if path is not None else datadir.policy_trust_path()
    try:
        if probe_path_access(target) == "missing":
            return [], ""
        _verify_machine_policy_path(target)
        info_stat, reparse = _lstat_reparse(target)
        if reparse or not stat.S_ISREG(info_stat.st_mode):
            raise PolicyError(f"策略信任表是符号链接 / 重解析点或不是普通文件，已拒绝：{target}")
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if info.st_size > MAX_TRUST_BYTES:
                raise PolicyError(f"信任表超过 {MAX_TRUST_BYTES // 1024} KB 上限")
            raw_bytes = stream.read(MAX_TRUST_BYTES + 1)
        if len(raw_bytes) > MAX_TRUST_BYTES:
            raise PolicyError(f"信任表超过 {MAX_TRUST_BYTES // 1024} KB 上限")
        raw = json.loads(raw_bytes.decode("utf-8-sig"), parse_constant=_reject_non_finite_json)
        if not isinstance(raw, dict):
            raise PolicyError("信任表根节点必须是 JSON 对象")
        if raw.get("schema") != POLICY_TRUST_SCHEMA:
            raise PolicyError(f"信任表 schema 必须是 {POLICY_TRUST_SCHEMA!r}")
        version = raw.get("version")
        if isinstance(version, bool) or version != POLICY_TRUST_VERSION:
            raise PolicyError(f"不支持的信任表版本：{version!r}")
        entries = raw.get("keys")
        if not isinstance(entries, list) or not entries:
            raise PolicyError("信任表必须包含至少一个管理员公钥")
        if len(entries) > 32:
            raise PolicyError("信任表公钥数量超过上限（最多 32 个）")
        keys: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            key = _trust_entry_key(entry)
            if key["key_id"] in seen:
                continue
            seen.add(key["key_id"])
            keys.append(key)
        return keys, ""
    except OSError as exc:
        if _is_access_denied_error(exc):
            return [], (f"策略信任表无效：无权限访问策略信任表（Access Denied）：{target}（{exc}）")
        return [], f"策略信任表无效：{exc}"
    except (UnicodeDecodeError, ValueError, RecursionError, PolicyError) as exc:
        return [], f"策略信任表无效：{exc}"


def _assert_no_reparse_chain(path: Path) -> None:
    """逐级 lstat 目标及其父链，发现符号链接 / 重解析点即拒绝。"""
    current = Path(path)
    while True:
        try:
            _info, reparse = _lstat_reparse(current)
        except OSError as exc:
            raise PolicyError(f"无法访问路径：{current}（{exc}）") from exc
        if reparse:
            raise PolicyError(f"路径包含符号链接 / 重解析点，已拒绝：{current}")
        parent = current.parent
        if parent == current:
            break
        current = parent


def harden_machine_temp(path: Path, final_target: Path) -> None:
    """机器级 ProgramData\\RamC 文件替换前用 icacls 设置属主与受保护 DACL。

    DACL 保留 SYSTEM / Administrators 完全控制，只额外授予 Builtin Users 只读/遍历，
    保证标准用户可读取机器策略与信任表，同时没有任何写、删除、改权限位。
    """
    if os.name != "nt":
        return
    machine_dir = datadir.machine_policy_path().parent
    if os.path.normcase(os.path.abspath(str(final_target.parent))) != os.path.normcase(
        os.path.abspath(str(machine_dir))
    ):
        return
    _assert_no_reparse_chain(Path(path))
    _assert_no_reparse_chain(Path(final_target.parent))
    info = os.lstat(path)
    is_dir = stat.S_ISDIR(info.st_mode)
    users_grant = f"*{_USERS_SID}:(OI)(CI)RX" if is_dir else f"*{_USERS_SID}:R"
    try:
        exe = str(winpath.trusted_system_tool("icacls.exe"))
    except OSError as exc:
        raise OSError(f"无法定位受信 icacls.exe：{exc}") from exc
    commands = (
        ("/setowner", "*S-1-5-32-544"),
        (
            "/inheritance:r",
            "/grant:r",
            "*S-1-5-18:F",
            "*S-1-5-32-544:F",
            users_grant,
        ),
    )
    for args in commands:
        result = subprocess.run(
            [exe, str(path), *args],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise OSError(f"加固机器级文件权限失败（退出码 {result.returncode}）：{detail}")
    owner, aces = _query_security(path)
    error = validate_policy_security_snapshot(
        path=path,
        is_dir=is_dir,
        owner_sid=owner,
        aces=aces,
        reparse=False,
        require_users_read=True,
    )
    if error:
        raise OSError(f"机器级文件安全属性校验失败：{error}")


def _harden_machine_trust_temp(path: Path, final_target: Path) -> None:
    """机器级信任表替换前先用 icacls 设置 Administrators 属主与受保护 DACL。"""
    harden_machine_temp(path, final_target)


def trust_policy_key(
    public_key: Mapping[str, Any],
    *,
    path: Optional[Path] = None,
    label: str = "",
) -> Tuple[Optional[Path], str, str]:
    """把一个管理员公钥加入机器级信任表；返回 (路径, key_id, 错误)。"""
    target = Path(path).expanduser() if path is not None else datadir.policy_trust_path()
    try:
        parent_status = probe_path_access(target.parent)
        if parent_status == "missing":
            machine_trust = datadir.policy_trust_path()
            if os.path.normcase(os.path.abspath(str(target))) == os.path.normcase(
                os.path.abspath(str(machine_trust))
            ):
                raise PolicyError(f"策略目录不存在：{target.parent}；请先由管理员部署策略目录")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _verify_machine_policy_path(target, allow_missing=True, require_users_read=True)
        existing: List[Dict[str, Any]] = []
        if probe_path_access(target) == "present":
            existing, err = load_trusted_policy_keys(target)
            if err:
                return None, "", err
        raw_key = (
            public_key.get("public_key")
            if isinstance(public_key.get("public_key"), dict)
            else public_key
        )
        key = _normalize_policy_key(raw_key)
        entry = {
            "key_id": key["key_id"],
            "public_key": {"n": key["n"], "e": key["e"]},
            "label": str(label or public_key.get("label") or "").strip()[:100],
            "added_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        merged = [item for item in existing if item.get("key_id") != key["key_id"]]
        merged.append(entry)
        if len(merged) > 32:
            raise PolicyError("信任表公钥数量超过上限（最多 32 个）")
        payload = {
            "schema": POLICY_TRUST_SCHEMA,
            "version": POLICY_TRUST_VERSION,
            "keys": merged,
        }
        handle, tmp = tempfile.mkstemp(
            prefix="res_policy_trust_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            harden_machine_temp(Path(tmp), target)
            os.replace(tmp, target)
            verify_machine_file(target, label="策略信任表", require_users_read=True)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp)
            raise
        return target, key["key_id"], ""
    except (OSError, PolicyError) as exc:
        return None, "", f"写入策略信任表失败：{exc}"


@dataclass(frozen=True)
class PolicyChange:
    """运行期策略变更检测结果；变更不会热更新，统一提示重启后生效。"""

    changed: bool = False
    restart_required: bool = False
    ok: bool = True
    previous_revision: int = 0
    new_revision: int = 0
    previous_fingerprint: str = ""
    new_fingerprint: str = ""
    added: Tuple[str, ...] = ()
    removed: Tuple[str, ...] = ()
    changed_keys: Tuple[str, ...] = ()
    message: str = ""

    def public_dict(self) -> Dict[str, Any]:
        return {
            "changed": self.changed,
            "restart_required": self.restart_required,
            "ok": self.ok,
            "previous_revision": self.previous_revision,
            "new_revision": self.new_revision,
            "previous_fingerprint": self.previous_fingerprint,
            "new_fingerprint": self.new_fingerprint,
            "added": list(self.added),
            "removed": list(self.removed),
            "changed_keys": list(self.changed_keys),
            "message": self.message,
        }


def compare_policy_snapshots(applied: Policy, fresh: Policy) -> PolicyChange:
    """比较启动时策略与磁盘最新策略；只报告变化，不自动应用。"""
    old_fp = applied.fingerprint()
    new_fp = fresh.fingerprint()
    if old_fp == new_fp:
        return PolicyChange(
            changed=False,
            previous_revision=applied.revision,
            new_revision=fresh.revision,
            previous_fingerprint=old_fp,
            new_fingerprint=new_fp,
        )
    old_keys = set(applied.settings)
    new_keys = set(fresh.settings)
    added = tuple(sorted(new_keys - old_keys))
    removed = tuple(sorted(old_keys - new_keys))
    changed_keys = tuple(
        sorted(
            key
            for key in old_keys & new_keys
            if applied.settings.get(key) != fresh.settings.get(key)
        )
    )
    if fresh.error:
        return PolicyChange(
            changed=True,
            restart_required=False,
            ok=False,
            previous_revision=applied.revision,
            new_revision=fresh.revision,
            previous_fingerprint=old_fp,
            new_fingerprint=new_fp,
            added=added,
            removed=removed,
            changed_keys=changed_keys,
            message=f"企业策略文件已变更但校验失败，仍沿用启动时策略：{fresh.error}",
        )
    if not fresh.active and fresh.source == "missing":
        message = "企业策略已移除，重启 RamC 后生效"
    elif not applied.active and fresh.active:
        message = f"检测到新的企业策略（版本 {fresh.revision}），重启 RamC 后生效"
    elif applied.revision != fresh.revision:
        message = f"企业策略已更新（版本 {applied.revision} → {fresh.revision}），重启 RamC 后生效"
    else:
        message = f"企业策略内容已变更（版本 {fresh.revision}），重启 RamC 后生效"
    return PolicyChange(
        changed=True,
        restart_required=True,
        ok=True,
        previous_revision=applied.revision,
        new_revision=fresh.revision,
        previous_fingerprint=old_fp,
        new_fingerprint=new_fp,
        added=added,
        removed=removed,
        changed_keys=changed_keys,
        message=message,
    )


def compliance_report(
    snapshot: Policy,
    *,
    effective: Optional[Mapping[str, Any]] = None,
    app_version: str = "",
    pending_change: Optional[PolicyChange] = None,
) -> Dict[str, Any]:
    """生成可导出的企业策略合规结论（只读、只包含策略与生效值，不含用户敏感文件）。"""
    if not snapshot.ok:
        conclusion = "non_compliant"
        label = (
            i18n.tr("不符合：策略或信任表不可访问（Access Denied）")
            if snapshot.access_denied
            else i18n.tr("不符合：策略校验失败")
        )
    elif snapshot.source == "missing":
        conclusion = "no_policy"
        label = i18n.tr("未配置企业策略")
    elif snapshot.ignored or snapshot.registry_error:
        conclusion = "attention"
        label = i18n.tr("基本符合，但有忽略项或注册表告警")
    else:
        conclusion = "compliant"
        label = i18n.tr("符合策略")
    values = dict(effective) if effective is not None else dict(snapshot.settings)
    signature_required = bool(snapshot.trusted_key_ids) or bool(snapshot.trust_error)
    checks = [
        {
            "id": "policy_file_valid",
            "ok": bool(
                snapshot.ok and (snapshot.file_ok or snapshot.source in ("missing", "registry"))
            ),
            "detail": i18n.translate_text(snapshot.error)
            or (
                i18n.tr("策略文件已通过校验")
                if snapshot.file_ok
                else (
                    i18n.tr("使用组策略注册表")
                    if snapshot.source == "registry"
                    else i18n.tr("未配置策略文件")
                )
            ),
        },
        {
            "id": "signature",
            "ok": bool((not signature_required) or snapshot.signature_trusted),
            "detail": i18n.translate_text(snapshot.signature_detail) or i18n.tr("未配置管理员公钥"),
        },
        {
            "id": "registry",
            "ok": not bool(snapshot.registry_error),
            "detail": i18n.translate_text(snapshot.registry_error)
            or i18n.tr("组策略注册表读取正常"),
        },
        {
            "id": "ignored_items",
            "ok": not snapshot.ignored,
            "detail": (
                i18n.tr("存在 {n} 条被忽略项", n=len(snapshot.ignored))
                if snapshot.ignored
                else i18n.tr("没有被忽略项")
            ),
        },
    ]
    if snapshot.access_denied:
        checks.insert(
            0,
            {
                "id": "access",
                "ok": False,
                "detail": (
                    i18n.translate_text(snapshot.error)
                    or i18n.translate_text(snapshot.trust_error)
                    or i18n.tr("无法访问策略或信任表：{path}", path=snapshot.path)
                ),
            },
        )
    return {
        "schema": "ramc/policy-compliance-report",
        "version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "app": "RamC",
        "app_version": app_version,
        "conclusion": conclusion,
        "conclusion_label": label,
        "ok": snapshot.ok,
        "access_denied": snapshot.access_denied,
        "policy_path": str(snapshot.path),
        "trust_path": str(snapshot.trust_path),
        "trust_scope": snapshot.trust_scope,
        "policy": snapshot.public_dict(),
        "effective": values,
        "checks": checks,
        "pending_change": (pending_change.public_dict() if pending_change is not None else None),
    }


def write_compliance_report(path: Path, report: Mapping[str, Any]) -> Tuple[Optional[Path], str]:
    """原子导出合规报告 JSON；拒绝覆盖符号链接 / 重解析点。"""
    try:
        target = Path(path).expanduser()
        if probe_path_access(target) == "present":
            _info, reparse = _lstat_reparse(target)
            if reparse or not target.is_file():
                raise PolicyError("导出目标是符号链接 / 重解析点或不是普通文件，已拒绝")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp = tempfile.mkstemp(
            prefix="res_policy_report_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, target)
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp)
            raise
        return target, ""
    except (OSError, PolicyError) as exc:
        return None, f"导出合规报告失败：{exc}"


# ---------------- 机器级策略文件安全校验（M-3，v0.67.0） ----------------
_ADMIN_SID = "S-1-5-32-544"
_SYSTEM_SID = "S-1-5-18"
_USERS_SID = "S-1-5-32-545"
_TRUSTED_OWNER_SIDS = frozenset({_ADMIN_SID, _SYSTEM_SID})
# SYSTEM、Administrators、TrustedInstaller 之外的主体都不应拥有写入权限
_TRUSTED_WRITE_SIDS = frozenset(
    {
        _ADMIN_SID,
        _SYSTEM_SID,
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    }
)
_WRITE_ACCESS_MASK = (
    0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x00000004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x00000010  # FILE_WRITE_EA
    | 0x00000040  # FILE_DELETE_CHILD
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
    | 0x00010000  # DELETE
    | 0x00040000  # WRITE_DAC
    | 0x00080000  # WRITE_OWNER
    | 0x02000000  # MAXIMUM_ALLOWED
    | 0x10000000  # GENERIC_ALL
    | 0x40000000  # GENERIC_WRITE
)
# Users 只读 / 遍历：文件 FR = 0x120089，目录 FRFX = 0x1200A9。
_FILE_READ_MASK = 0x00000001 | 0x00000008 | 0x00000080 | 0x00020000 | 0x00100000
_DIR_READ_EXECUTE_MASK = _FILE_READ_MASK | 0x00000020
_GENERIC_READ = 0x80000000
_GENERIC_EXECUTE = 0x20000000
_REPARSE_ATTRIBUTE = 0x400


def _is_access_denied_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if not isinstance(exc, OSError):
        return False
    return exc.errno in (errno.EACCES, errno.EPERM) or getattr(exc, "winerror", None) == 5


def probe_path_access(path: Path) -> str:
    """探测路径存在性；仅 ENOENT/ENOTDIR 视为不存在，Access Denied 抛 PolicyError。

    ``os.path.lexists`` / ``Path.exists`` 会吞掉所有 OSError，把无权限误判为不存在，
    从而使机器策略 / 信任表验签静默降级。这里明确区分不存在与访问被拒，供策略、
    信任表、组织规则包信任表等安全关键读取共用。
    """
    try:
        os.lstat(path)
    except FileNotFoundError:
        return "missing"
    except NotADirectoryError:
        return "missing"
    except OSError as exc:
        if _is_access_denied_error(exc):
            raise PolicyError(
                f"无权限访问路径（Access Denied），已拒绝按“不存在”处理：{path}"
            ) from exc
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            return "missing"
        raise PolicyError(f"无法访问路径：{path}（{exc}）") from exc
    return "present"


def validate_policy_security_snapshot(
    *,
    path: Path,
    is_dir: bool,
    owner_sid: str,
    aces: List[Tuple[int, str, int]],
    reparse: bool,
    require_users_read: bool = False,
) -> str:
    """校验策略目录 / 文件的安全属性；返回空串表示通过，否则返回拒绝原因。"""
    label = "策略目录" if is_dir else "策略文件"
    if reparse:
        return f"{label}是符号链接 / 重解析点，已拒绝：{path}"
    if owner_sid not in _TRUSTED_OWNER_SIDS:
        return f"{label}属主不是 Administrators/SYSTEM（{owner_sid}），已拒绝：{path}"
    users_read_mask = 0
    for ace_type, sid, mask in aces:
        if ace_type == 1:  # ACCESS_DENIED_ACE_TYPE 不影响可写性判定
            continue
        if ace_type != 0:
            return f"{label} DACL 含无法校验的 ACE 类型 {ace_type}，已拒绝：{path}"
        if sid not in _TRUSTED_WRITE_SIDS and mask & _WRITE_ACCESS_MASK:
            return f"{label}允许非管理员主体写入（{sid}），已拒绝：{path}"
        if sid == _USERS_SID:
            effective = int(mask)
            if effective & _GENERIC_READ:
                effective |= _FILE_READ_MASK
            if effective & _GENERIC_EXECUTE:
                effective |= 0x00000020
            users_read_mask |= effective
    if require_users_read:
        required = _DIR_READ_EXECUTE_MASK if is_dir else _FILE_READ_MASK
        if (users_read_mask & required) != required:
            return f"{label}未授予 Users 只读{'/遍历' if is_dir else ''}权限，已拒绝：{path}"
    return ""


def _sid_to_string(advapi32: Any, sid_pointer: ctypes.c_void_p) -> str:
    from ctypes import wintypes

    buf = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(buf)):
        raise OSError(f"无法解析安全标识符（Windows 错误 {ctypes.get_last_error()}）")
    try:
        return str(buf.value or "")
    finally:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(buf, ctypes.c_void_p))


def _query_security(path: Path) -> Tuple[str, List[Tuple[int, str, int]]]:
    """返回 (属主 SID, [(ACE 类型, 受托 SID, 访问掩码), ...])。"""
    if os.name != "nt":
        raise OSError("企业策略安全校验仅支持 Windows")
    from ctypes import wintypes

    class _ACL(ctypes.Structure):
        _fields_ = [
            ("AclRevision", ctypes.c_ubyte),
            ("Sbz1", ctypes.c_ubyte),
            ("AclSize", wintypes.WORD),
            ("AceCount", wintypes.WORD),
            ("Sbz2", wintypes.WORD),
        ]

    class _ACE_HEADER(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        ]

    class _ACCESS_ACE(ctypes.Structure):
        _fields_ = [
            ("Header", _ACE_HEADER),
            ("Mask", wintypes.DWORD),
            ("SidStart", wintypes.DWORD),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    owner_ptr = ctypes.c_void_p()
    dacl_ptr = ctypes.c_void_p()
    sd_ptr = ctypes.c_void_p()
    error = advapi32.GetNamedSecurityInfoW(
        str(path),
        1,  # SE_FILE_OBJECT
        0x00000001 | 0x00000004,  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        ctypes.byref(owner_ptr),
        None,
        ctypes.byref(dacl_ptr),
        None,
        ctypes.byref(sd_ptr),
    )
    if error != 0:
        raise OSError(f"读取安全描述符失败（Windows 错误 {error}）：{path}")
    try:
        owner_sid = _sid_to_string(advapi32, ctypes.c_void_p(owner_ptr.value or 0))
        aces: List[Tuple[int, str, int]] = []
        if dacl_ptr.value:
            acl = ctypes.cast(dacl_ptr, ctypes.POINTER(_ACL)).contents
            for index in range(acl.AceCount):
                ace_ptr = ctypes.c_void_p()
                if not advapi32.GetAce(dacl_ptr, index, ctypes.byref(ace_ptr)):
                    raise OSError(
                        f"读取 ACL 条目失败（Windows 错误 {ctypes.get_last_error()}）：{path}"
                    )
                header = ctypes.cast(ace_ptr, ctypes.POINTER(_ACE_HEADER)).contents
                if header.AceType == 1:
                    continue
                if header.AceType != 0:
                    raise OSError(
                        f"策略路径 DACL 含无法校验的 ACE 类型 {header.AceType}，已拒绝：{path}"
                    )
                ace = ctypes.cast(ace_ptr, ctypes.POINTER(_ACCESS_ACE)).contents
                sid_pointer = ctypes.c_void_p(ctypes.addressof(ace) + 8)
                sid = _sid_to_string(advapi32, sid_pointer)
                aces.append((int(header.AceType), sid, int(ace.Mask)))
        return owner_sid, aces
    finally:
        if sd_ptr.value:
            kernel32.LocalFree(sd_ptr)


def _lstat_reparse(path: Path) -> Tuple[os.stat_result, bool]:
    info = os.lstat(path)
    reparse = stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_ATTRIBUTE
    )
    return info, reparse


def verify_machine_file(
    target: Path,
    *,
    allow_missing: bool = False,
    label: str = "机器级文件",
    require_users_read: bool = False,
) -> None:
    r"""校验 ProgramData\RamC 目录下任意机器级文件的属主、ACL 与重解析点。

    自定义路径（父目录不是机器策略目录）直接跳过，供本地测试 / 只读预览使用；
    机器级目录必须已由管理员加固，文件属主为 Administrators / SYSTEM 且无普通用户
    写权限，拒绝符号链接 / 重解析点。
    """
    target = Path(target).expanduser()
    machine_dir = datadir.machine_policy_path().parent
    if os.path.normcase(os.path.abspath(str(target.parent))) != os.path.normcase(
        os.path.abspath(str(machine_dir))
    ):
        return
    if os.name != "nt":
        raise PolicyError("当前平台无法校验机器级文件的安全属性")
    root = datadir.machine_program_data_root()
    try:
        root_info, root_reparse = _lstat_reparse(root)
    except OSError as exc:
        raise PolicyError(f"无法访问 ProgramData 根目录：{exc}") from exc
    if root_reparse or not stat.S_ISDIR(root_info.st_mode):
        raise PolicyError(f"ProgramData 根目录不可用或包含重解析点：{root}")
    try:
        dir_info, dir_reparse = _lstat_reparse(machine_dir)
    except OSError as exc:
        raise PolicyError(f"无法访问程序数据目录：{machine_dir}（{exc}）") from exc
    if dir_reparse or not stat.S_ISDIR(dir_info.st_mode):
        raise PolicyError(f"程序数据目录是符号链接 / 重解析点或不是目录，已拒绝：{machine_dir}")
    dir_owner, dir_aces = _query_security(machine_dir)
    dir_error = validate_policy_security_snapshot(
        path=machine_dir,
        is_dir=True,
        owner_sid=dir_owner,
        aces=dir_aces,
        reparse=dir_reparse,
        require_users_read=require_users_read,
    )
    if dir_error:
        raise PolicyError(dir_error)
    if allow_missing and probe_path_access(target) == "missing":
        return
    try:
        file_info, file_reparse = _lstat_reparse(target)
    except OSError as exc:
        raise PolicyError(f"无法访问{label}：{target}（{exc}）") from exc
    if file_reparse or not stat.S_ISREG(file_info.st_mode):
        raise PolicyError(f"{label}是符号链接 / 重解析点或不是普通文件，已拒绝：{target}")
    file_owner, file_aces = _query_security(target)
    file_error = validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=file_owner,
        aces=file_aces,
        reparse=file_reparse,
        require_users_read=require_users_read,
    )
    if file_error:
        raise PolicyError(file_error)


_TRUSTED_INSTALLER_SID = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
_BROAD_WRITE_SIDS = frozenset(
    {
        _USERS_SID,
        "S-1-5-11",  # Authenticated Users
        "S-1-1-0",  # Everyone
        "S-1-5-32-546",  # Guests
    }
)


def verify_machine_subpath(
    target: Path,
    *,
    is_dir: bool,
    allow_missing: bool = False,
    require_users_read: bool = True,
    label: str = "机器级更新路径",
) -> None:
    """AP103：校验 ProgramData\\RamC 下任意子路径的属主 / ACL / 重解析点。

    与 ``verify_machine_file`` 只覆盖策略目录顶层文件不同，这里逐级校验
    ``%ProgramData%\\RamC`` 及其下已有目录 / 文件，拒绝任何普通用户写权限、
    非受信任属主与符号链接 / 重解析点，供提权更新信任表、更新源、暂存与备份复用。
    """
    if os.name != "nt":
        raise PolicyError("当前平台无法校验机器级更新路径的安全属性")
    candidate = Path(target).expanduser()
    if not candidate.is_absolute():
        raise PolicyError(f"{label}必须是绝对路径：{candidate}")
    machine_dir = datadir.machine_policy_path().parent
    root = datadir.machine_program_data_root()
    try:
        root_info, root_reparse = _lstat_reparse(root)
    except OSError as exc:
        raise PolicyError(f"无法访问 ProgramData 根目录：{exc}") from exc
    if root_reparse or not stat.S_ISDIR(root_info.st_mode):
        raise PolicyError(f"ProgramData 根目录不可用或包含重解析点：{root}")
    try:
        dir_info, dir_reparse = _lstat_reparse(machine_dir)
    except OSError as exc:
        raise PolicyError(f"无法访问程序数据目录：{machine_dir}（{exc}）") from exc
    if dir_reparse or not stat.S_ISDIR(dir_info.st_mode):
        raise PolicyError(f"程序数据目录是符号链接 / 重解析点或不是目录，已拒绝：{machine_dir}")
    dir_owner, dir_aces = _query_security(machine_dir)
    dir_error = validate_policy_security_snapshot(
        path=machine_dir,
        is_dir=True,
        owner_sid=dir_owner,
        aces=dir_aces,
        reparse=dir_reparse,
        require_users_read=require_users_read,
    )
    if dir_error:
        raise PolicyError(dir_error)

    target_abs = Path(os.path.abspath(str(candidate)))
    machine_abs = Path(os.path.abspath(str(machine_dir)))
    try:
        inside = os.path.commonpath(
            [os.path.normcase(str(target_abs)), os.path.normcase(str(machine_abs))]
        ) == os.path.normcase(str(machine_abs))
    except ValueError as exc:
        raise PolicyError(f"{label}不在机器级目录内：{candidate}") from exc
    if not inside:
        raise PolicyError(f"{label}不在机器级目录内，已拒绝：{candidate}")
    relative = os.path.relpath(str(target_abs), str(machine_abs))
    parts = [part for part in relative.split(os.sep) if part and part != "."]
    if not parts:
        if not is_dir:
            raise PolicyError(f"{label}不是普通文件：{candidate}")
        return
    for index, _part in enumerate(parts):
        current = machine_abs.joinpath(*parts[: index + 1])
        status = probe_path_access(current)
        if status == "missing":
            if allow_missing:
                return
            raise PolicyError(f"{label}不存在：{current}")
        info, reparse = _lstat_reparse(current)
        last = index == len(parts) - 1
        expect_dir = True if not last else bool(is_dir)
        if reparse:
            raise PolicyError(f"{label}包含符号链接 / 重解析点，已拒绝：{current}")
        if expect_dir and not stat.S_ISDIR(info.st_mode):
            raise PolicyError(f"{label}不是普通目录，已拒绝：{current}")
        if not expect_dir and not stat.S_ISREG(info.st_mode):
            raise PolicyError(f"{label}不是普通文件，已拒绝：{current}")
        owner, aces = _query_security(current)
        error = validate_policy_security_snapshot(
            path=current,
            is_dir=expect_dir,
            owner_sid=owner,
            aces=aces,
            reparse=False,
            require_users_read=require_users_read,
        )
        if error:
            raise PolicyError(error)


def verify_elevated_update_target(target: Path) -> None:
    """AP103：提权替换 exe 前校验目标与父目录不是普通用户可写位置。"""
    if os.name != "nt":
        raise PolicyError("当前平台无法校验提权更新目标的安全属性")
    candidate = Path(target).expanduser()
    if not candidate.is_absolute():
        raise PolicyError(f"更新目标必须是绝对路径：{candidate}")
    try:
        _assert_no_reparse_chain(candidate)
        info = os.lstat(candidate)
    except OSError as exc:
        raise PolicyError(f"无法访问更新目标：{candidate}（{exc}）") from exc
    if not stat.S_ISREG(info.st_mode):
        raise PolicyError(f"更新目标不是普通文件：{candidate}")
    allowed_owners = set(_TRUSTED_OWNER_SIDS) | {_TRUSTED_INSTALLER_SID}
    for item, _is_dir, label in (
        (candidate.parent, True, "更新目标目录"),
        (candidate, False, "更新目标程序"),
    ):
        try:
            owner, aces = _query_security(item)
        except OSError as exc:
            raise PolicyError(f"无法读取{label}安全属性：{item}（{exc}）") from exc
        if owner not in allowed_owners:
            raise PolicyError(f"{label}属主不是受信任系统主体（{owner}），已拒绝：{item}")
        for ace_type, sid, mask in aces:
            if ace_type == 1:
                continue
            if ace_type != 0:
                raise PolicyError(f"{label} DACL 含无法校验的 ACE 类型，已拒绝：{item}")
            if sid in _BROAD_WRITE_SIDS and mask & _WRITE_ACCESS_MASK:
                raise PolicyError(f"{label}允许普通用户写入（{sid}），已拒绝：{item}")


def _verify_machine_policy_path(
    target: Path, *, allow_missing: bool = False, require_users_read: bool = False
) -> None:
    """机器级 ProgramData 策略 / 信任表读取前校验属主、ACL 与重解析点。"""
    machine = datadir.machine_policy_path()
    trust_path = datadir.policy_trust_path()
    target_norm = os.path.normcase(os.path.abspath(str(target)))
    machine_norm = os.path.normcase(os.path.abspath(str(machine)))
    trust_norm = os.path.normcase(os.path.abspath(str(trust_path)))
    if target_norm not in (machine_norm, trust_norm):
        return
    is_trust = target_norm == trust_norm
    file_label = "策略信任表" if is_trust else "策略文件"
    if os.name != "nt":
        raise PolicyError("当前平台无法校验机器级策略文件的安全属性")
    root = datadir.machine_program_data_root()
    try:
        root_info, root_reparse = _lstat_reparse(root)
    except OSError as exc:
        raise PolicyError(f"无法访问 ProgramData 根目录：{exc}") from exc
    if root_reparse or not stat.S_ISDIR(root_info.st_mode):
        raise PolicyError(f"ProgramData 根目录不可用或包含重解析点：{root}")
    app_dir = machine.parent
    try:
        dir_info, dir_reparse = _lstat_reparse(app_dir)
    except OSError as exc:
        raise PolicyError(f"无法访问策略目录：{app_dir}（{exc}）") from exc
    if dir_reparse or not stat.S_ISDIR(dir_info.st_mode):
        raise PolicyError(f"策略目录是符号链接 / 重解析点或不是目录，已拒绝：{app_dir}")
    dir_owner, dir_aces = _query_security(app_dir)
    dir_error = validate_policy_security_snapshot(
        path=app_dir,
        is_dir=True,
        owner_sid=dir_owner,
        aces=dir_aces,
        reparse=dir_reparse,
        require_users_read=require_users_read,
    )
    if dir_error:
        raise PolicyError(dir_error)
    if allow_missing and probe_path_access(target) == "missing":
        return
    try:
        file_info, file_reparse = _lstat_reparse(target)
    except OSError as exc:
        raise PolicyError(f"无法访问{file_label}：{target}（{exc}）") from exc
    if file_reparse or not stat.S_ISREG(file_info.st_mode):
        raise PolicyError(f"{file_label}是符号链接 / 重解析点或不是普通文件，已拒绝：{target}")
    file_owner, file_aces = _query_security(target)
    file_error = validate_policy_security_snapshot(
        path=target,
        is_dir=False,
        owner_sid=file_owner,
        aces=file_aces,
        reparse=file_reparse,
        require_users_read=require_users_read,
    )
    if file_error:
        raise PolicyError(file_error)


def _coerce_registry_value(spec: RegistryPolicySpec, raw: Any) -> Tuple[bool, Any, str]:
    if spec.kind == "bool":
        if isinstance(raw, bool):
            return True, raw, ""
        if isinstance(raw, int) and raw in (0, 1):
            return True, bool(raw), ""
        if isinstance(raw, str) and raw.strip().lower() in ("0", "1", "true", "false"):
            return True, raw.strip().lower() in ("1", "true"), ""
        return False, None, f"需要 0/1 布尔值，实际为 {raw!r}"
    if spec.kind == "int":
        if isinstance(raw, int) and not isinstance(raw, bool):
            return True, raw, ""
        if isinstance(raw, str):
            text = raw.strip()
            # 只接受 ASCII 十进制整数；"--5"、"²"、超长数字等一律按非法值忽略，
            # 避免 int() 抛 ValueError 让 Config() 启动崩溃。
            if re.fullmatch(r"-?[0-9]{1,32}", text):
                try:
                    return True, int(text), ""
                except (ValueError, OverflowError):
                    pass
        return False, None, f"需要整数，实际为 {_raw_preview(raw)}"
    if spec.kind == "str":
        if isinstance(raw, str):
            return True, raw.strip(), ""
        return False, None, f"需要字符串，实际为 {raw!r}"
    if spec.kind == "list":
        if isinstance(raw, (list, tuple)):
            items = [str(item).strip() for item in raw if str(item).strip()]
            return True, items, ""
        if isinstance(raw, str):
            text = raw.replace("，", ",").replace(";", ",").replace("；", ",")
            items = [part.strip() for part in text.split(",") if part.strip()]
            return True, items, ""
        return False, None, f"需要逗号分隔字符串或数组，实际为 {raw!r}"
    return False, None, f"未知的注册表策略类型：{spec.kind!r}"


def _read_registry_values() -> Dict[str, Any]:
    """读取 HKLM 策略注册表值；键不存在返回空 dict。"""
    if os.name != "nt":
        return {}
    import winreg

    values: Dict[str, Any] = {}
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY_POLICY_PATH)
    except FileNotFoundError:
        # 企业尚未配置 GPO 是正常状态
        return values
    except OSError as exc:
        # AP136（L-3）：权限拒绝 / 注册表损坏必须显式失败，不能当成“未配置”
        raise OSError(f"打开组策略注册表键失败：{exc}") from exc
    with key:
        index = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(key, index)
            except OSError as exc:
                if getattr(exc, "winerror", None) == 259:
                    break
                if isinstance(exc, FileNotFoundError):
                    break
                raise OSError(f"读取组策略注册表值失败：{exc}") from exc
            values[str(name)] = value
            index += 1
    return values


def _registry_settings(
    raw_values: Mapping[str, Any],
    ignored_out: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """把注册表原始值映射成已校验的配置项；单项非法只忽略该项并警告。"""
    settings: Dict[str, Any] = {}
    warnings: List[str] = []

    def ignore(spec: RegistryPolicySpec, reason: str) -> None:
        warnings.append(f"组策略项 {spec.value_name}（{spec.key}）已忽略：{reason}")
        if ignored_out is not None:
            ignored_out.append(
                {
                    "source": "gpo",
                    "value_name": spec.value_name,
                    "key": spec.key,
                    "reason": reason,
                }
            )

    for spec in REGISTRY_SETTINGS:
        if spec.value_name not in raw_values:
            continue
        raw = raw_values[spec.value_name]
        try:
            ok, value, err = _coerce_registry_value(spec, raw)
            if not ok:
                ignore(spec, err)
                continue
            valid, fixed, err = validate_setting(spec.key, value)
        except Exception as exc:  # noqa: BLE001 - 单项异常只忽略该项，绝不拖垮启动
            ignore(spec, f"值无法解析（{exc}）")
            continue
        if not valid:
            ignore(spec, err)
            continue
        settings[spec.key] = fixed
    return settings, warnings


def load_policy(
    path: Optional[Path] = None,
    *,
    registry_reader: Optional[Callable[[], Mapping[str, Any]]] = None,
    use_registry: bool = True,
    trust_path: Optional[Path] = None,
    trusted_keys: Optional[List[Mapping[str, Any]]] = None,
    trust_explicit: bool = False,
) -> Policy:
    """读取并校验策略文件 + GPO 注册表，返回不可变快照。只读，不写任何文件。"""
    target = Path(path).expanduser() if path is not None else datadir.runtime_policy_path()
    resolved_trust = (
        Path(trust_path).expanduser() if trust_path is not None else default_trust_path(target)
    )
    trust_scope = resolve_trust_scope(
        target,
        resolved_trust,
        trust_path=trust_path,
        trusted_keys=trusted_keys,
        trust_explicit=trust_explicit,
    )
    exists = False
    access_denied = False
    access_error = ""
    try:
        exists = target.is_file()
    except OSError as exc:
        if _is_access_denied_error(exc):
            access_denied = True
            access_error = f"无权限访问策略文件（Access Denied）：{target}（{exc}）"
        else:
            access_error = f"无法访问策略文件：{target}（{exc}）"
    if not exists and not access_error:
        try:
            probe_path_access(target)
        except PolicyError as exc:
            access_error = str(exc)
            if "Access Denied" in access_error:
                access_denied = True
    file_ok = False
    error = ""
    organization = ""
    description = ""
    updated_at = ""
    revision = 0
    signature_status = "none"
    signature_detail = ""
    signer_key_id = ""
    settings: Dict[str, Any] = {}
    origins: Dict[str, str] = {}
    warnings: List[str] = []
    ignored: List[Dict[str, Any]] = []

    trusted: List[Dict[str, Any]] = []
    trust_error = ""
    trust_present = False
    trust_access_denied = False
    if trusted_keys is not None:
        try:
            trusted = [_trust_entry_key(entry) for entry in trusted_keys]
        except PolicyError as exc:
            trust_error = f"策略信任表无效：{exc}"
    else:
        try:
            trust_present = probe_path_access(resolved_trust) == "present"
        except PolicyError as exc:
            trust_error = f"策略信任表无效：{exc}"
            if "Access Denied" in str(exc):
                trust_access_denied = True
        if trust_present and not trust_error:
            trusted, trust_error = load_trusted_policy_keys(resolved_trust)
            if trust_error and ("Access Denied" in trust_error or "无权限访问" in trust_error):
                trust_access_denied = True
    access_denied = access_denied or trust_access_denied
    trusted_ids = tuple(item["key_id"] for item in trusted)
    trust_required = (
        bool(trusted_ids) or bool(trust_error) or (trusted_keys is None and trust_present)
    )

    if access_error:
        error = f"策略文件不可访问，已拒绝按未配置降级：{access_error}"
        signature_status = "error"
        signature_detail = access_error
        ignored.append({"source": "file", "key": "", "reason": error})
    elif exists:
        try:
            _info_lstat, target_reparse = _lstat_reparse(target)
            if target_reparse or not stat.S_ISREG(_info_lstat.st_mode):
                raise PolicyError(f"策略文件是符号链接 / 重解析点或不是普通文件，已拒绝：{target}")
            # 机器级 ProgramData 策略必须先通过属主 / ACL / 重解析点校验，
            # 防止普通用户预建目录实施跨用户策略注入。
            _verify_machine_policy_path(target)
            with target.open("rb") as stream:
                info = os.fstat(stream.fileno())
                if info.st_size > MAX_POLICY_BYTES:
                    raise PolicyError(f"策略文件超过 {MAX_POLICY_BYTES // 1024} KB 上限")
                raw_bytes = stream.read(MAX_POLICY_BYTES + 1)
            if len(raw_bytes) > MAX_POLICY_BYTES:
                raise PolicyError(f"策略文件超过 {MAX_POLICY_BYTES // 1024} KB 上限")
            text = raw_bytes.decode("utf-8-sig")
            try:
                raw = json.loads(text, parse_constant=_reject_non_finite_json)
            except json.JSONDecodeError as exc:
                raise PolicyError(
                    f"JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
                ) from exc
            except RecursionError as exc:
                raise PolicyError("JSON 嵌套层级过深，已拒绝") from exc
            normalized, err = parse_policy_data(raw)
            if err:
                raise PolicyError(err)
            if trust_error:
                raise PolicyError(trust_error)
            sig_state, sig_detail, sig_key_id, _sig_key = verify_policy_signature_data(raw)
            if sig_state == "invalid":
                raise PolicyError(f"策略文件签名无效：{sig_detail}")
            if sig_state == "valid":
                if sig_key_id not in trusted_ids:
                    signature_status = "valid_untrusted"
                    raise PolicyError(
                        f"策略文件签名公钥未受管理员信任（key_id={sig_key_id}）；"
                        "请管理员先配置机器级策略信任表"
                    )
                signature_status = "valid_trusted"
                if trust_scope == "machine":
                    signature_detail = f"签名有效，管理员公钥已受信任（{sig_key_id}）"
                elif trust_scope == "local":
                    signature_detail = f"签名有效，使用本地同目录信任表（非机器信任）：{sig_key_id}"
                    warnings.append(
                        "策略签名使用本地同目录信任表（非机器信任表），仅适用于本地校验，"
                        "不可视为企业管理员信任"
                    )
                else:
                    signature_detail = f"签名有效，使用显式指定信任表：{sig_key_id}"
                signer_key_id = sig_key_id
            else:
                if trust_required:
                    signature_status = "invalid"
                    raise PolicyError("策略信任表已配置，但策略文件未签名；已整份忽略")
                signature_status = "unsigned"
                signature_detail = "未签名（尚未配置管理员公钥，按兼容模式接受）"
                warnings.append("策略文件未签名；配置管理员公钥后将强制验签")
            file_ok = True
            organization = normalized["organization"]
            description = normalized["description"]
            updated_at = normalized["updated_at"]
            revision = normalized["revision"]
            settings.update(normalized["settings"])
            origins.update({key: "file" for key in normalized["settings"]})
            if not normalized["settings"]:
                warnings.append("策略文件没有包含任何生效设置")
        except (OSError, UnicodeDecodeError, ValueError, PolicyError, RecursionError) as exc:
            if _is_access_denied_error(exc) or "Access Denied" in str(exc):
                access_denied = True
            error = f"策略文件无效，已整份忽略：{exc}"
            if signature_status not in ("valid_untrusted",):
                if "签名" in str(exc) or "信任表" in str(exc):
                    signature_status = "invalid"
                else:
                    signature_status = "error"
            signature_detail = str(exc)
            file_ok = False
            settings.clear()
            origins.clear()
            ignored.append({"source": "file", "key": "", "reason": error})

    registry_error = ""
    if use_registry:
        raw_registry: Mapping[str, Any] = {}
        try:
            raw_registry = (
                registry_reader() if registry_reader is not None else _read_registry_values()
            )
            if not isinstance(raw_registry, Mapping):
                raise TypeError("注册表策略读取结果不是映射")
        except Exception as exc:  # noqa: BLE001 - 注册表失败只提示，不影响策略文件与启动
            registry_error = f"读取组策略注册表失败：{exc}"
            raw_registry = {}
            ignored.append({"source": "registry", "key": "", "reason": registry_error})
        if raw_registry:
            gpo_settings, gpo_warnings = _registry_settings(raw_registry, ignored)
            warnings.extend(gpo_warnings)
            for key, value in gpo_settings.items():
                settings[key] = value
                origins[key] = "gpo"

    return Policy(
        path=target,
        exists=exists,
        file_ok=file_ok,
        error=error,
        organization=organization,
        description=description,
        updated_at=updated_at,
        settings=settings,
        origins=origins,
        warnings=tuple(warnings),
        registry_error=registry_error,
        revision=revision,
        signature_status=signature_status,
        signature_detail=signature_detail,
        signer_key_id=signer_key_id,
        trust_path=resolved_trust,
        trust_scope=trust_scope,
        trusted_key_ids=trusted_ids,
        trust_error=trust_error,
        access_denied=access_denied,
        ignored=tuple(ignored),
    )


def validate_policy_file(
    path: Path,
    *,
    registry_reader: Optional[Callable[[], Mapping[str, Any]]] = None,
    use_registry: bool = False,
    trust_path: Optional[Path] = None,
    trusted_keys: Optional[List[Mapping[str, Any]]] = None,
    trust_explicit: bool = False,
) -> Tuple[Policy, bool]:
    """校验指定策略文件；返回 (快照, 是否通过)。文件不存在算不通过。"""
    target = Path(path).expanduser()
    try:
        exists = target.is_file()
    except OSError as exc:
        if _is_access_denied_error(exc):
            message = f"无权限访问策略文件（Access Denied）：{target}（{exc}）"
            return Policy(path=target, exists=False, error=message, access_denied=True), False
        return Policy(
            path=target, exists=False, error=f"无法访问策略文件：{target}（{exc}）"
        ), False
    if not exists:
        try:
            probe_path_access(target)
        except PolicyError as exc:
            return (
                Policy(
                    path=target,
                    exists=False,
                    error=str(exc),
                    access_denied="Access Denied" in str(exc),
                ),
                False,
            )
        return Policy(path=target, exists=False, error="策略文件不存在"), False
    snapshot = load_policy(
        target,
        registry_reader=registry_reader,
        use_registry=use_registry,
        trust_path=trust_path,
        trusted_keys=trusted_keys,
        trust_explicit=trust_explicit,
    )
    return snapshot, bool(snapshot.file_ok and not snapshot.error and not snapshot.trust_error)
