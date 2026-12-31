"""update.py - 签名更新清单、资产校验与手动确认后的暂存 / 回滚。

设计边界（路线图阶段 C5）：
  - 不做自动静默更新、不做后台联网检查；只处理用户显式提供的本地清单与资产文件；
  - 清单必须带 RSA-PKCS#1 v1.5 SHA-256 签名，且公钥必须在本机 `update_trust.json`
    信任表里，否则只能验证不能应用；
  - 资产校验同时核对大小与 SHA-256；版本号不高于当前版本时拒绝应用；
  - 「应用」通过独立的 PowerShell 脚本等待当前进程退出后替换 exe，替换前留备份，
    失败自动还原；用户可随时用备份回滚。
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import datadir, safe_fs
from .constants import APP_VERSION
from .winpath import (
    is_plain_regular_file,
    normalize_local_exe_path,
    normalize_local_file_path,
    trusted_powershell_path,
)

MANIFEST_SCHEMA = "ramc/update"
MANIFEST_VERSION = 1
BACKUP_META_SCHEMA = "ramc/update-backup"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_TRUST_BYTES = 256 * 1024
MAX_PUBLIC_KEY_BYTES = 256 * 1024
MAX_BACKUP_META_BYTES = 64 * 1024
MAX_STAGE_META_BYTES = 64 * 1024
MAX_ASSET_BYTES = 4 * 1024 * 1024 * 1024
MAX_ASSETS = 12
UPDATE_SIGN_ALG = "rsa-pkcs1v15-sha256"
ASSET_KINDS = ("exe", "portable", "setup", "source", "other")
_VERSION_RE = re.compile(r"^(?:beta)?([0-9]+)\.([0-9]+)\.([0-9]+)$")
_CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_VERSION_MAX_DIGITS = 9
MIN_RSA_BITS = 2048
MAX_RSA_BITS = 8192
MAX_RSA_E_BITS = 64
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_KEY_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _stage_meta_display_valid(meta: Dict[str, Any]) -> bool:
    """stage_meta 展示字段格式白名单：拒绝 HTML / 控制字符 / 超长/异常类型。"""
    fields = (
        (meta.get("version"), _VERSION_RE),
        (meta.get("channel"), _CHANNEL_RE),
        (meta.get("signer_key_id"), _KEY_ID_RE),
    )
    for value, pattern in fields:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            return False
    return True


class UpdateError(ValueError):
    """更新清单 / 签名 / 资产 / 暂存错误。"""


def is_elevated() -> bool:
    """AP103：当前进程是否处于提权（管理员）实例；测试可 monkeypatch 本函数。"""
    try:
        from .memory import is_admin  # noqa: PLC0415 - 延迟导入避免模块环

        return bool(is_admin())
    except Exception:  # noqa: BLE001 - 判断失败按非提权处理，但后续仍走失败关闭
        return False


def _normalize_local_abs(value: Any, *, exe: bool = False) -> str:
    """把路径规范化为本地绝对路径；Windows 下拒绝 UNC/设备/相对/ADS。"""
    try:
        raw = str(Path(value).expanduser()) if value is not None else ""
    except (TypeError, ValueError):
        return ""
    normalized = normalize_local_exe_path(raw) if exe else normalize_local_file_path(raw)
    if normalized:
        return normalized
    if os.name != "nt":
        candidate = Path(raw)
        if (
            candidate.is_absolute()
            and ":" not in raw
            and (not exe or candidate.suffix.lower() == ".exe")
        ):
            return str(candidate)
    return ""


def _path_within(path: Any, root: Any) -> bool:
    try:
        left = os.path.normcase(os.path.abspath(str(path)))
        right = os.path.normcase(os.path.abspath(str(root)))
        return os.path.commonpath([left, right]) == right
    except (OSError, ValueError):
        return False


def _machine_path_safety_error(
    path: Path,
    *,
    is_dir: bool,
    allow_missing: bool = False,
    label: str = "机器级更新路径",
) -> str:
    """提权实例下校验机器级路径属主 / ACL / 重解析点；空串表示通过。"""
    if not is_elevated():
        return ""
    try:
        from . import policy  # noqa: PLC0415 - policy 顶层导入 update

        policy.verify_machine_subpath(
            Path(path),
            is_dir=is_dir,
            allow_missing=allow_missing,
            require_users_read=True,
            label=label,
        )
    except Exception as exc:  # noqa: BLE001 - 安全校验失败一律关闭
        return str(exc)
    return ""


def _validate_elevated_update_root(updates_root: Path, *, allow_missing: bool) -> str:
    if not is_elevated():
        return ""
    expected = datadir.machine_update_root()
    if not _same_path(updates_root, expected):
        return (
            f"提权实例拒绝使用用户可写或非机器级更新目录：{updates_root}；"
            f"仅允许受保护的机器级目录 {expected}"
        )
    return _machine_path_safety_error(
        expected, is_dir=True, allow_missing=allow_missing, label="机器级更新目录"
    )


def validate_elevated_feed_dir(feed_dir: Path) -> str:
    """提权实例检查更新源目录是否位于受保护机器更新根下；空串表示通过。"""
    if not is_elevated():
        return ""
    candidate = Path(feed_dir).expanduser()
    root = datadir.machine_update_root()
    if not _normalize_local_abs(candidate):
        return f"更新源必须是本地绝对路径：{candidate}"
    if not _path_within(candidate, root):
        return (
            f"提权实例拒绝使用用户可写或非机器级更新源：{candidate}；"
            f"仅允许位于 {root} 下的受保护目录"
        )
    if _is_link_or_reparse(candidate):
        return f"更新源目录是链接或重解析点，已拒绝：{candidate}"
    error = _machine_path_safety_error(
        candidate, is_dir=True, allow_missing=False, label="机器级更新源"
    )
    if error:
        return f"机器级更新源目录不安全：{error}"
    return ""


def _trust_path_safety_error(target: Path) -> str:
    if not is_elevated():
        return ""
    expected = datadir.machine_update_trust_path()
    if not _same_path(target, expected):
        return (
            f"提权实例拒绝使用用户可写更新信任表：{target}；仅允许受保护的机器级信任表 {expected}"
        )
    error = _machine_path_safety_error(
        expected, is_dir=False, allow_missing=True, label="机器级更新信任表"
    )
    if error:
        return f"机器级更新信任表不安全：{error}"
    return ""


def _elevated_update_file_error(path: Path, *, label: str = "更新文件") -> str:
    if not is_elevated():
        return ""
    candidate = Path(path).expanduser()
    root = datadir.machine_update_root()
    if not _path_within(candidate, root):
        return (
            f"提权实例拒绝使用用户可写或非机器级{label}：{candidate}；"
            f"仅允许位于 {root} 下的受保护文件"
        )
    error = _machine_path_safety_error(
        candidate, is_dir=False, allow_missing=False, label=f"机器级{label}"
    )
    if error:
        return f"机器级{label}不安全：{error}"
    return ""


def _elevated_target_error(target: Path) -> str:
    if not is_elevated():
        return ""
    try:
        from . import policy  # noqa: PLC0415

        policy.verify_elevated_update_target(Path(target))
    except Exception as exc:  # noqa: BLE001
        return f"提权更新目标不安全：{exc}"
    return ""


def _harden_machine_update_file(tmp_path: Path, final_target: Path) -> None:
    """机器级 update_trust.json 替换前加固 ACL；独立包装便于测试注入。"""
    if not is_elevated():
        return
    from . import policy  # noqa: PLC0415

    policy.harden_machine_temp(Path(tmp_path), Path(final_target))


def _resolve_updates_root(
    updates_dir: Optional[Path], *, allow_missing: bool, label: str = "更新目录"
) -> Tuple[Optional[Path], str]:
    if is_elevated():
        expected = datadir.machine_update_root()
        candidate = Path(updates_dir).expanduser() if updates_dir is not None else expected
        if not _same_path(candidate, expected):
            return None, (
                f"提权实例拒绝使用用户可写{label}：{candidate}；仅允许受保护的机器级目录 {expected}"
            )
        error = _validate_elevated_update_root(expected, allow_missing=allow_missing)
        if error:
            return None, error
        return expected, ""
    root = (
        Path(updates_dir).expanduser()
        if updates_dir is not None
        else datadir.local_root() / "updates"
    )
    if _is_link_or_reparse(root):
        return None, f"{label}是链接或重解析点，已拒绝：{root}"
    return root, ""


def _read_file_equals(path: Path, expected: bytes) -> bool:
    """单句柄比较文件内容是否与内置常量逐字节一致。"""
    if _is_link_or_reparse(path):
        return False
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or int(info.st_size) != len(expected):
                return False
            data = stream.read(len(expected) + 1)
    except OSError:
        return False
    return data == expected


def _read_bounded_json(path: Path, *, max_bytes: int, label: str) -> Any:
    """打开后先用 fstat 限大小，再读取上限 + 1 字节；不把超大文件整个读入内存。"""
    target = Path(path).expanduser()
    try:
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise UpdateError(f"{label}不是普通文件：{target}")
            if info.st_size > max_bytes:
                raise UpdateError(f"{label}过大（上限 {max_bytes // 1024} KB）")
            data = stream.read(max_bytes + 1)
    except UpdateError:
        raise
    except OSError as exc:
        raise UpdateError(f"读取{label}失败：{exc}") from exc
    if len(data) > max_bytes:
        raise UpdateError(f"{label}过大（上限 {max_bytes // 1024} KB）")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UpdateError(f"{label}不是合法 UTF-8 JSON：{exc}") from exc
    try:
        return json.loads(text)
    except RecursionError as exc:
        raise UpdateError(f"{label} JSON 嵌套过深，已拒绝") from exc
    except ValueError as exc:
        raise UpdateError(f"{label}不是合法 UTF-8 JSON：{exc}") from exc


def canonical_bytes(payload: Dict[str, Any]) -> bytes:
    """签名覆盖的规范化字节：剔除 signature 字段。

    保持 ensure_ascii=False 以兼容历史签名的 UTF-8 字节；遇到孤立代理项等
    无法编码的字符串时转成 UpdateError，调用方按签名无效处理而非崩溃。
    """
    core = {key: value for key, value in payload.items() if key != "signature"}
    try:
        text = json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return text.encode("utf-8")
    except (UnicodeEncodeError, ValueError) as exc:
        raise UpdateError("更新清单包含无法编码的字符（孤立代理项或非法文本）") from exc


def parse_version(value: str) -> Tuple[int, int, int]:
    match = _VERSION_RE.match(str(value or "").strip())
    if not match:
        raise UpdateError(f"版本号不合法：{value!r}（需要 x.y.z）")
    parts = match.groups()
    if any(len(part) > _VERSION_MAX_DIGITS for part in parts):
        raise UpdateError(f"版本号数字过长（每段最多 {_VERSION_MAX_DIGITS} 位）：{value!r}")
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except (ValueError, OverflowError) as exc:
        raise UpdateError(f"版本号不合法：{value!r}（需要 x.y.z）") from exc


# ----------------------------------------------------------------------
# RSA 签名 / 验签（纯 Python，与规则包使用同一算法族）
# ----------------------------------------------------------------------
def _emsa_pkcs1_v15(message: bytes, key_bytes: int) -> bytes:
    digest = hashlib.sha256(message).digest()
    tail = _SHA256_DIGEST_INFO + digest
    pad_len = key_bytes - len(tail) - 3
    if pad_len < 8:
        raise UpdateError("RSA 密钥长度不足，无法容纳 SHA-256 签名")
    return b"\x00\x01" + b"\xff" * pad_len + b"\x00" + tail


def _normalize_public_key(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise UpdateError("public_key 必须是对象")
    n_text = str(raw.get("n") or "").strip()
    e_text = str(raw.get("e") or "").strip()
    if not n_text or not e_text:
        raise UpdateError("public_key 的 n / e 必须是十六进制字符串")
    # 先按十六进制字符数拦截，避免超长 n/e 进入 int() / 验签幂运算占满 CPU。
    if len(n_text) > MAX_RSA_BITS // 4 or len(e_text) > MAX_RSA_E_BITS // 4:
        raise UpdateError("RSA 公钥长度超出限制（n ≤ 8192 位，e ≤ 64 位）")
    try:
        n = int(n_text, 16)
        e = int(e_text, 16)
    except (TypeError, ValueError) as exc:
        raise UpdateError("public_key 的 n / e 必须是十六进制字符串") from exc
    bits = n.bit_length()
    if bits < MIN_RSA_BITS:
        raise UpdateError("RSA 公钥长度不足 2048 位")
    if bits > MAX_RSA_BITS:
        raise UpdateError("RSA 公钥长度超出限制（n ≤ 8192 位，e ≤ 64 位）")
    if e.bit_length() > MAX_RSA_E_BITS:
        raise UpdateError("RSA 公钥长度超出限制（n ≤ 8192 位，e ≤ 64 位）")
    if n % 2 == 0 or e < 3 or e % 2 == 0 or e >= n:
        raise UpdateError("RSA 公钥参数不合法")
    n_hex = format(n, "x")
    e_hex = format(e, "x")
    key_id = hashlib.sha256(f"{n_hex}:{e_hex}".encode("ascii")).hexdigest()[:16]
    return {"n": n_hex, "e": e_hex, "bits": bits, "key_id": key_id}


def _verify_rsa(message: bytes, signature: bytes, key: Dict[str, Any]) -> bool:
    try:
        n = int(key["n"], 16)
        e = int(key["e"], 16)
    except (KeyError, TypeError, ValueError):
        return False
    bits = n.bit_length()
    if bits < MIN_RSA_BITS or bits > MAX_RSA_BITS or e.bit_length() > MAX_RSA_E_BITS:
        return False
    if n % 2 == 0 or e < 3 or e % 2 == 0 or e >= n:
        return False
    key_bytes = (bits + 7) // 8
    if len(signature) != key_bytes:
        return False
    sig_int = int.from_bytes(signature, "big")
    if sig_int >= n:
        return False
    try:
        em = pow(sig_int, e, n).to_bytes(key_bytes, "big")
        expected = _emsa_pkcs1_v15(message, key_bytes)
    except (ValueError, UpdateError):
        return False
    return em == expected


def sign_manifest(manifest: Dict[str, Any], private_key: Dict[str, Any]) -> Dict[str, Any]:
    """给更新清单追加签名（供 tools/update_sign.py 与测试使用）。"""
    try:
        n = int(str(private_key["n"]), 16)
        e = int(str(private_key["e"]), 16)
        d = int(str(private_key["d"]), 16)
    except (KeyError, TypeError, ValueError) as exc:
        raise UpdateError("private_key 需要十六进制 n / e / d") from exc
    public = _normalize_public_key({"n": format(n, "x"), "e": format(e, "x")})
    key_bytes = (n.bit_length() + 7) // 8
    signed = copy.deepcopy(manifest)
    signed.pop("signature", None)
    em = _emsa_pkcs1_v15(canonical_bytes(signed), key_bytes)
    sig_int = pow(int.from_bytes(em, "big"), d, n)
    signed["signature"] = {
        "algorithm": UPDATE_SIGN_ALG,
        "key_id": public["key_id"],
        "public_key": {"n": public["n"], "e": public["e"]},
        "value": base64.b64encode(sig_int.to_bytes(key_bytes, "big")).decode("ascii"),
    }
    return signed


# ----------------------------------------------------------------------
# 本机更新公钥信任表
# ----------------------------------------------------------------------
def trusted_keys_path() -> Path:
    if is_elevated():
        return datadir.machine_update_trust_path()
    return datadir.roaming_root() / "update_trust.json"


def load_trusted_keys(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    target = Path(path).expanduser() if path is not None else trusted_keys_path()
    trust_error = _trust_path_safety_error(target)
    if trust_error:
        return []
    if _is_link_or_reparse(target):
        return []
    try:
        os.lstat(target)
    except OSError:
        return []
    try:
        raw = _read_bounded_json(target, max_bytes=MAX_TRUST_BYTES, label="更新信任表")
    except (UpdateError, OSError):
        return []
    entries = raw.get("keys") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    result: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            key = _normalize_public_key(entry)
        except UpdateError:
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
    """把更新验签公钥写入本机信任表；返回 (key_id, 错误说明)。"""
    try:
        key = _normalize_public_key(public_key)
    except UpdateError as exc:
        return "", str(exc)
    target = Path(path).expanduser() if path is not None else trusted_keys_path()
    trust_error = _trust_path_safety_error(target)
    if trust_error:
        return "", trust_error
    if is_elevated():
        existing_path = datadir.machine_update_trust_path()
        if not existing_path.parent.is_dir():
            return "", f"机器级更新目录不存在：{existing_path.parent}；请先由管理员部署受保护目录"
        precheck = _machine_path_safety_error(
            existing_path, is_dir=False, allow_missing=True, label="机器级更新信任表"
        )
        if precheck:
            return "", f"机器级更新信任表路径不安全：{precheck}"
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
    payload = {"_comment": "RamC 更新验签公钥（删除条目即取消信任）", "keys": entries}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            prefix="res_update_trust_", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            _harden_machine_update_file(Path(tmp_name), target)
            if _is_link_or_reparse(target):
                raise OSError(f"信任表目标是链接或重解析点：{target}")
            os.replace(tmp_name, target)
            if is_elevated():
                verify_error = _machine_path_safety_error(
                    target, is_dir=False, allow_missing=False, label="机器级更新信任表"
                )
                if verify_error:
                    raise OSError(f"机器级更新信任表替换后校验失败：{verify_error}")
        except Exception:
            with contextlib.suppress(OSError):
                os.remove(tmp_name)
            raise
    except OSError as exc:
        return "", f"写入更新信任公钥失败：{exc}"
    return key["key_id"], ""


def import_public_key_file(path: Path) -> Dict[str, Any]:
    """读取公钥 JSON（支持裸 {n,e} 或 {public_key:{n,e}}）。"""
    try:
        raw = _read_bounded_json(Path(path), max_bytes=MAX_PUBLIC_KEY_BYTES, label="公钥文件")
    except UpdateError as exc:
        raise UpdateError(f"读取公钥文件失败：{exc}") from exc
    if not isinstance(raw, dict):
        raise UpdateError("公钥文件必须是 JSON 对象")
    key = raw.get("public_key") if isinstance(raw.get("public_key"), dict) else raw
    normalized = _normalize_public_key(key)
    normalized["label"] = str(raw.get("label") or "")
    return normalized


# ----------------------------------------------------------------------
# 清单构建 / 校验 / 资产核验
# ----------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(
    version: str,
    assets: List[Dict[str, Any]],
    *,
    channel: str = "stable",
    published_at: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """构建未签名清单；调用方再用 sign_manifest 签名。"""
    parse_version(version)
    if not assets:
        raise UpdateError("更新清单至少需要一个资产")
    if len(assets) > MAX_ASSETS:
        raise UpdateError(f"更新清单最多 {MAX_ASSETS} 个资产")
    clean_assets: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in assets:
        if not isinstance(item, dict):
            raise UpdateError("assets 每项必须是对象")
        name = str(item.get("name") or "").strip()
        if not name or Path(name).name != name or "/" in name or "\\" in name:
            raise UpdateError(f"资产文件名不合法：{name!r}")
        if name in seen:
            raise UpdateError(f"资产文件名重复：{name}")
        seen.add(name)
        sha = str(item.get("sha256") or "").strip().lower()
        if not _SHA256_RE.match(sha):
            raise UpdateError(f"资产 {name} 的 sha256 不合法")
        try:
            size = int(str(item.get("size")))
        except (TypeError, ValueError) as exc:
            raise UpdateError(f"资产 {name} 的 size 必须是整数") from exc
        if size <= 0 or size > MAX_ASSET_BYTES:
            raise UpdateError(f"资产 {name} 的 size 超出范围")
        kind = str(item.get("kind") or "exe").strip().lower()
        if kind not in ASSET_KINDS:
            raise UpdateError(f"资产 {name} 的 kind 不支持：{kind}")
        clean_assets.append({"name": name, "sha256": sha, "size": size, "kind": kind})
    return {
        "schema": MANIFEST_SCHEMA,
        "format_version": MANIFEST_VERSION,
        "version": str(version).strip(),
        "channel": str(channel or "stable").strip()[:32] or "stable",
        "published_at": str(
            published_at or datetime.now().astimezone().isoformat(timespec="seconds")
        )[:64],
        "notes": str(notes or "")[:4000],
        "assets": clean_assets,
    }


def assets_from_paths(paths: List[Path], kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for index, raw in enumerate(paths):
        path = Path(raw)
        if not path.is_file():
            raise UpdateError(f"资产文件不存在：{path}")
        kind = kinds[index] if kinds and index < len(kinds) else "exe"
        result.append(
            {
                "name": path.name,
                "sha256": sha256_file(path),
                "size": path.stat().st_size,
                "kind": kind,
            }
        )
    return result


def write_manifest(manifest: Dict[str, Any], path: Path) -> Path:
    try:
        target = safe_fs.absolute_local_path(Path(path).expanduser())
        safe_fs.ensure_plain_dir(target.parent)
        payload = json.dumps(manifest, ensure_ascii=False, indent=2)
        safe_fs.write_new_atomic_no_follow(target, payload, mode=0o644)
    except (safe_fs.SafePathError, OSError, ValueError) as exc:
        raise UpdateError(f"写入更新清单失败：{exc}") from exc
    return target


@dataclass
class UpdatePreview:
    ok: bool = False
    error: str = ""
    path: str = ""
    version: str = ""
    channel: str = "stable"
    published_at: str = ""
    notes: str = ""
    assets: List[Dict[str, Any]] = field(default_factory=list)
    signature_status: str = "unsigned"  # unsigned / valid_trusted / valid_untrusted / invalid
    signature_detail: str = "未签名"
    signer_key_id: str = ""
    signer_public_key: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def can_apply(self) -> bool:
        return self.ok and self.signature_status == "valid_trusted"

    @property
    def is_newer(self) -> bool:
        try:
            return parse_version(self.version) > parse_version(APP_VERSION)
        except UpdateError:
            return False

    def asset_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        return next((item for item in self.assets if item.get("name") == name), None)


def _normalize_assets(raw_assets: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_assets, list) or not raw_assets:
        raise UpdateError("assets 必须是非空数组")
    if len(raw_assets) > MAX_ASSETS:
        raise UpdateError(f"assets 最多 {MAX_ASSETS} 项")
    result: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_assets:
        if not isinstance(item, dict):
            raise UpdateError("assets 每项必须是对象")
        name = str(item.get("name") or "").strip()
        if not name or Path(name).name != name or "/" in name or "\\" in name:
            raise UpdateError(f"资产文件名不合法：{name!r}")
        if name in seen:
            raise UpdateError(f"资产文件名重复：{name}")
        seen.add(name)
        sha = str(item.get("sha256") or "").strip().lower()
        if not _SHA256_RE.match(sha):
            raise UpdateError(f"资产 {name} 的 sha256 不合法")
        size = item.get("size")
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or size <= 0
            or size > MAX_ASSET_BYTES
        ):
            raise UpdateError(f"资产 {name} 的 size 必须是 1 到 {MAX_ASSET_BYTES} 的整数")
        kind = str(item.get("kind") or "exe").strip().lower()
        if kind not in ASSET_KINDS:
            raise UpdateError(f"资产 {name} 的 kind 不支持：{kind}")
        result.append({"name": name, "sha256": sha, "size": size, "kind": kind})
    return result


def _verify_manifest_signature(raw: Dict[str, Any]) -> Tuple[str, str, str, Dict[str, Any]]:
    sig = raw.get("signature")
    if sig is None:
        return "unsigned", "未签名（不能用于更新）", "", {}
    if not isinstance(sig, dict):
        return "invalid", "signature 字段结构不对", "", {}
    alg = str(sig.get("algorithm") or "").lower()
    if alg != UPDATE_SIGN_ALG:
        return "invalid", f"不支持的签名算法：{alg or '未填写'}", "", {}
    try:
        key = _normalize_public_key(sig.get("public_key"))
    except UpdateError as exc:
        return "invalid", str(exc), "", {}
    if str(sig.get("key_id") or "") != key["key_id"]:
        return "invalid", "signature.key_id 与公钥指纹不一致", key["key_id"], key
    try:
        signature = base64.b64decode(str(sig.get("value") or ""), validate=True)
    except (ValueError, TypeError):
        return "invalid", "签名不是合法 base64", key["key_id"], key
    try:
        message = canonical_bytes(raw)
    except (UpdateError, UnicodeError) as exc:
        return "invalid", f"清单文本无法规范化：{exc}", key["key_id"], key
    if not _verify_rsa(message, signature, key):
        return "invalid", "RSA 签名校验失败（清单可能被篡改或私钥不匹配）", key["key_id"], key
    return "valid", "签名有效", key["key_id"], key


def load_manifest(path: Path, trust_path: Optional[Path] = None) -> UpdatePreview:
    """读取并校验更新清单；只读，不写盘。"""
    target = Path(path).expanduser()
    preview = UpdatePreview(path=str(target))
    if is_elevated():
        path_error = _elevated_update_file_error(target, label="更新清单")
        if path_error:
            preview.error = path_error
            return preview
    if _is_link_or_reparse(target):
        preview.error = f"更新清单是链接或重解析点，已拒绝：{target}"
        return preview
    if not target.is_file():
        preview.error = f"更新清单不存在：{target}"
        return preview
    try:
        raw = _read_bounded_json(target, max_bytes=MAX_MANIFEST_BYTES, label="更新清单")
    except UpdateError as exc:
        preview.error = str(exc)
        return preview
    if not isinstance(raw, dict):
        preview.error = "更新清单顶层必须是对象"
        return preview
    if raw.get("schema") != MANIFEST_SCHEMA:
        preview.error = f"schema 必须为 {MANIFEST_SCHEMA}"
        return preview
    fmt = raw.get("format_version")
    if isinstance(fmt, bool) or fmt != MANIFEST_VERSION:
        preview.error = f"format_version 必须为 {MANIFEST_VERSION}"
        return preview
    version = str(raw.get("version") or "").strip()
    try:
        parse_version(version)
    except UpdateError as exc:
        preview.error = str(exc)
        return preview
    channel = str(raw.get("channel") or "stable").strip()
    if not _CHANNEL_RE.match(channel):
        preview.error = "channel 只允许小写字母、数字、点、下划线与连字符，1~32 个字符"
        return preview
    published_at = raw.get("published_at") or ""
    notes = raw.get("notes") or ""
    if not isinstance(published_at, str) or len(published_at) > 64:
        preview.error = "published_at 必须是不超过 64 字符的字符串"
        return preview
    if not isinstance(notes, str) or len(notes) > 4000:
        preview.error = "notes 必须是不超过 4000 字符的字符串"
        return preview
    try:
        assets = _normalize_assets(raw.get("assets"))
    except UpdateError as exc:
        preview.error = str(exc)
        return preview

    preview.raw = raw
    preview.version = version
    preview.channel = channel
    preview.published_at = published_at
    preview.notes = notes
    preview.assets = assets

    status, detail, key_id, key = _verify_manifest_signature(raw)
    preview.signer_key_id = key_id
    preview.signer_public_key = key
    if status == "invalid":
        preview.signature_status = "invalid"
        preview.signature_detail = detail
        preview.error = f"签名校验失败：{detail}"
        return preview
    if status == "unsigned":
        preview.signature_status = "unsigned"
        preview.signature_detail = detail
        preview.error = "更新清单未签名，拒绝用于更新"
        return preview
    effective_trust = (
        Path(trust_path).expanduser() if trust_path is not None else trusted_keys_path()
    )
    trust_error = _trust_path_safety_error(effective_trust)
    if trust_error:
        preview.signature_status = "invalid"
        preview.signature_detail = trust_error
        preview.error = f"更新信任表路径不安全：{trust_error}"
        return preview
    if is_key_trusted(key_id, trust_path):
        preview.signature_status = "valid_trusted"
        preview.signature_detail = f"签名有效，公钥已受信任（{key_id}）"
    else:
        preview.signature_status = "valid_untrusted"
        preview.signature_detail = f"签名有效，但公钥未受信任（{key_id}）"
        preview.warnings.append(
            "签名公钥未在本机信任表中：请先核实指纹并用 --trust-update-key 信任"
        )
    preview.ok = True
    if not preview.is_newer:
        preview.warnings.append(f"清单版本 {version} 不高于当前版本 {APP_VERSION}，无需更新")
    return preview


@dataclass
class AssetCheck:
    ok: bool = False
    error: str = ""
    name: str = ""
    path: str = ""
    sha256: str = ""
    size: int = 0
    kind: str = ""
    bytes_read: int = 0
    budget_exceeded: bool = False


_VERIFY_DEADLINE: ContextVar[Optional[float]] = ContextVar("ramc_verify_deadline", default=None)


@contextlib.contextmanager
def verify_deadline(deadline: Optional[float]):
    """在当前上下文给 verify_asset 设置单调时钟截止时间（AP96）。"""
    token = _VERIFY_DEADLINE.set(deadline)
    try:
        yield
    finally:
        _VERIFY_DEADLINE.reset(token)


def _is_link_or_reparse(path: Path) -> bool:
    """lstat 层面检查符号链接 / Windows 重解析点，不跟随目标。"""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def verify_asset(
    preview: UpdatePreview, asset_path: Path, asset_name: Optional[str] = None
) -> AssetCheck:
    """核对资产大小与 SHA-256；不执行、不解压。"""
    path = Path(asset_path).expanduser()
    check = AssetCheck(path=str(path))
    if is_elevated():
        asset_error = _elevated_update_file_error(path, label="更新资产")
        if asset_error:
            check.error = asset_error
            return check
    if not preview.ok:
        check.error = preview.error or "更新清单未通过校验"
        return check
    name = asset_name or path.name
    asset = preview.asset_by_name(name)
    if asset is None:
        check.error = f"更新清单里没有名为 {name} 的资产"
        return check
    if _is_link_or_reparse(path):
        check.error = f"资产是链接或重解析点：{path}"
        return check
    if not path.is_file():
        check.error = f"资产文件不存在：{path}"
        return check
    expected_size = int(asset["size"])
    try:
        # 大小与哈希必须基于同一个打开的文件句柄，避免 stat 后文件被替换。
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                check.error = f"资产不是普通文件：{path}"
                return check
            size = int(info.st_size)
            if size != expected_size:
                check.error = f"资产大小不一致：期望 {expected_size} B，实际 {size} B"
                return check
            digest = hashlib.sha256()
            read_total = 0
            deadline = _VERIFY_DEADLINE.get()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                if deadline is not None and time.monotonic() >= deadline:
                    check.bytes_read = read_total
                    check.budget_exceeded = True
                    check.error = "资产校验超出时间预算"
                    return check
                read_total += len(chunk)
                if read_total > expected_size:
                    check.bytes_read = read_total
                    check.error = f"资产大小不一致：期望 {expected_size} B，实际超过上限"
                    return check
                digest.update(chunk)
    except OSError as exc:
        check.error = f"读取资产失败：{exc}"
        return check
    check.bytes_read = read_total
    if read_total != expected_size:
        check.error = f"资产大小不一致：期望 {expected_size} B，实际 {read_total} B"
        return check
    if deadline is not None and time.monotonic() >= deadline:
        check.budget_exceeded = True
        check.error = "资产校验超出时间预算"
        return check
    actual = digest.hexdigest()
    if actual != asset["sha256"]:
        check.error = "资产 SHA-256 不一致（文件损坏或被替换）"
        return check
    check.ok = True
    check.name = name
    check.sha256 = actual
    check.size = read_total
    check.kind = str(asset.get("kind") or "")
    return check


def _write_new_staging_text(path: Path, text: str, encoding: str) -> None:
    """在独占新建的暂存文件中写入文本，拒绝跟随任何预置链接。"""
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open(str(path), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise


def _ensure_safe_directory(path: Path, label: str) -> str:
    """确保目录存在且为普通目录；拒绝链接 / 重解析点与同名文件。"""
    if _is_link_or_reparse(path):
        return f"{label}是链接或重解析点，已拒绝：{path}"
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        try:
            path.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            pass
        except OSError as exc:
            return f"无法创建{label}：{exc}"
        if _is_link_or_reparse(path):
            return f"{label}是链接或重解析点，已拒绝：{path}"
        try:
            info = os.lstat(path)
        except OSError as exc:
            return f"无法检查{label}：{exc}"
    except OSError as exc:
        return f"无法检查{label}：{exc}"
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return f"{label}不是普通目录：{path}"
    return ""


def _remove_stage_tree(path: Path, *, label: str = "暂存目录") -> str:
    """只删除确认无链接 / 重解析点的普通目录树；失败返回明确错误。"""
    if _is_link_or_reparse(path):
        return f"{label}是链接或重解析点，已拒绝删除：{path}"
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return ""
    except OSError as exc:
        return f"无法检查{label}：{exc}"
    if not stat.S_ISDIR(info.st_mode):
        return f"{label}不是普通目录，已拒绝删除：{path}"
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                children = [Path(entry.path) for entry in iterator]
        except OSError as exc:
            return f"无法读取{label}：{exc}"
        for child in children:
            if _is_link_or_reparse(child):
                return f"{label}包含链接或重解析点，已拒绝删除：{child}"
            try:
                child_info = os.lstat(child)
            except OSError as exc:
                return f"无法检查{label}内的条目：{exc}"
            if stat.S_ISDIR(child_info.st_mode):
                stack.append(child)
    try:
        shutil.rmtree(path)
    except OSError as exc:
        return f"删除已有{label}失败：{exc}"
    return ""


def _replace_file_atomic(source: Path, target: Path) -> None:
    """把已有普通文件复制到同目录独占临时文件后原子替换，不跟随链接。"""
    source = Path(source)
    target = Path(target)
    if _is_link_or_reparse(source):
        raise OSError(f"源文件是链接或重解析点：{source}")
    if _is_link_or_reparse(target):
        raise OSError(f"目标文件是链接或重解析点：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"源文件不是普通文件：{source}")
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if _is_link_or_reparse(target):
                raise OSError(f"目标文件是链接或重解析点：{target}")
            os.replace(temp_path, target)
        finally:
            with contextlib.suppress(OSError):
                temp_path.unlink()


def _copy_asset_verified(
    source: Path, destination: Path, asset: Dict[str, Any]
) -> Tuple[bool, str]:
    """单句柄复制并同时计算大小 / SHA-256，校验通过后原子改名到目标。

    复制的是已读取并哈希的同一批字节，不再按路径二次打开源文件，
    因此校验与暂存之间不存在 TOCTOU 窗口。
    """
    expected_size = int(asset["size"])
    expected_sha = str(asset["sha256"])
    temp_path: Optional[Path] = None
    if _is_link_or_reparse(source):
        return False, f"资产是链接或重解析点：{source}"
    try:
        with source.open("rb") as src:
            info = os.fstat(src.fileno())
            if not stat.S_ISREG(info.st_mode):
                return False, f"资产不是普通文件：{source}"
            size = int(info.st_size)
            if size != expected_size:
                return False, f"资产大小不一致：期望 {expected_size} B，实际 {size} B"
            fd, temp_name = tempfile.mkstemp(
                prefix=".asset-", suffix=".tmp", dir=str(destination.parent)
            )
            temp_path = Path(temp_name)
            digest = hashlib.sha256()
            written = 0
            with os.fdopen(fd, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > expected_size:
                        return False, (f"资产大小不一致：期望 {expected_size} B，实际超过上限")
                    digest.update(chunk)
                    dst.write(chunk)
                dst.flush()
                with contextlib.suppress(OSError):
                    os.fsync(dst.fileno())
        if written != expected_size:
            return False, f"资产大小不一致：期望 {expected_size} B，实际 {written} B"
        if digest.hexdigest() != expected_sha:
            return False, "资产 SHA-256 不一致（文件损坏或被替换）"
        if _is_link_or_reparse(destination):
            return False, f"暂存目标是链接或重解析点：{destination}"
        os.replace(temp_path, destination)
        temp_path = None
        return True, ""
    except OSError as exc:
        return False, f"暂存资产失败：{exc}"
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                temp_path.unlink()


def default_target_exe() -> Optional[Path]:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return None


# ----------------------------------------------------------------------
# 暂存、应用脚本与回滚
# ----------------------------------------------------------------------
_APPLY_SCRIPT = r"""param(
    [int]$WaitPid = 0,
    [string]$Target = "",
    [string]$NewFile = "",
    [string]$BackupDir = "",
    [string]$LogFile = "",
    [string]$Restart = "",
    [string]$Version = "",
    [string]$Channel = "",
    [string]$SignerKeyId = "",
    [string]$ExpectedNewSha256 = ""
)
$ErrorActionPreference = "Stop"
function Write-Log([string]$Message) {
    if ($LogFile) {
        $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    }
}
if ($WaitPid -gt 0) {
    try {
        $p = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
        if ($p) { $p.WaitForExit(60000) | Out-Null }
    } catch { }
    Start-Sleep -Milliseconds 600
}
if (-not (Test-Path -LiteralPath $Target -PathType Leaf)) { Write-Log "target missing: $Target"; exit 2 }
if (-not (Test-Path -LiteralPath $NewFile -PathType Leaf)) { Write-Log "new file missing: $NewFile"; exit 2 }
if ($ExpectedNewSha256) {
    $actualNew = (Get-FileHash -LiteralPath $NewFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualNew -ne $ExpectedNewSha256.ToLowerInvariant()) {
        Write-Log "new file hash mismatch: $NewFile"
        exit 2
    }
}
New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backup = Join-Path $BackupDir ((Split-Path -Leaf $Target) + "." + $stamp + ".bak")
Copy-Item -LiteralPath $Target -Destination $backup -Force
if ($Version) {
    try {
        $backupHash = (Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash.ToLowerInvariant()
        $backupSize = (Get-Item -LiteralPath $backup).Length
        $meta = [ordered]@{
            schema = "ramc/update-backup"
            schema_version = 1
            version = $Version
            channel = $Channel
            signer_key_id = $SignerKeyId
            sha256 = $backupHash
            size = $backupSize
            target = $Target
            created_at = (Get-Date).ToString("o")
        }
        $metaPath = $backup + ".meta.json"
        $metaJson = $meta | ConvertTo-Json -Depth 4
        [System.IO.File]::WriteAllText($metaPath, $metaJson, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        Write-Log ("backup metadata failed: " + $_.Exception.Message)
        exit 1
    }
}
$tmp = $Target + ".new"
try {
    Copy-Item -LiteralPath $NewFile -Destination $tmp -Force
    Move-Item -LiteralPath $tmp -Destination $Target -Force
    Write-Log "update applied: $Target (backup: $backup)"
} catch {
    Write-Log ("update failed: " + $_.Exception.Message)
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $backup) { Copy-Item -LiteralPath $backup -Destination $Target -Force }
    exit 1
}
if ($Restart) {
    try { Start-Process -FilePath $Target -ArgumentList $Restart | Out-Null } catch { Write-Log ("restart failed: " + $_.Exception.Message) }
}
exit 0
"""


def _apply_script_bytes() -> bytes:
    return _APPLY_SCRIPT.encode("utf-8")


@dataclass
class StagedUpdate:
    stage_dir: str
    script_path: str
    cmd_path: str
    target: str
    new_file: str
    backup_dir: str
    log_file: str
    version: str
    channel: str = ""
    signer_key_id: str = ""
    sha256: str = ""
    meta_path: str = ""
    staged_at: str = ""


def _safe_version_dir(version: str) -> str:
    return "".join(ch for ch in version if ch.isalnum() or ch in "._-") or "unknown"


def _same_path(left: Any, right: Any) -> bool:
    try:
        a = os.path.normcase(os.path.abspath(str(left)))
        b = os.path.normcase(os.path.abspath(str(right)))
    except (OSError, ValueError):
        return False
    return a == b


def _replace_file_verified(
    source: Path, target: Path, *, expected_sha256: str, expected_size: int
) -> None:
    """复制备份到目标并同时计算大小 / SHA-256，只有与元数据一致才原子替换。"""
    source = Path(source)
    target = Path(target)
    if _is_link_or_reparse(source):
        raise OSError(f"源文件是链接或重解析点：{source}")
    if _is_link_or_reparse(target):
        raise OSError(f"目标文件是链接或重解析点：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Optional[Path] = None
    try:
        with source.open("rb") as src:
            info = os.fstat(src.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise OSError(f"源文件不是普通文件：{source}")
            actual_size = int(info.st_size)
            if actual_size != int(expected_size):
                raise OSError(
                    f"备份大小与元数据不一致：期望 {expected_size} B，实际 {actual_size} B"
                )
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
            )
            temp_path = Path(temp_name)
            digest = hashlib.sha256()
            written = 0
            with os.fdopen(fd, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > int(expected_size):
                        raise OSError("备份大小超过元数据声明上限")
                    digest.update(chunk)
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
        if written != int(expected_size):
            raise OSError(f"备份大小与元数据不一致：期望 {expected_size} B，实际 {written} B")
        if digest.hexdigest() != str(expected_sha256).lower():
            raise OSError("备份 SHA-256 与元数据不一致，已拒绝回滚")
        if _is_link_or_reparse(target):
            raise OSError(f"目标文件是链接或重解析点：{target}")
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                temp_path.unlink()


def stage_update(
    preview: UpdatePreview,
    asset_path: Path,
    target_exe: Path,
    *,
    updates_dir: Optional[Path] = None,
    asset_name: Optional[str] = None,
) -> Tuple[Optional[StagedUpdate], str]:
    """验证并暂存新 exe 与更新脚本；不替换目标文件。返回 (结果, 错误说明)。"""
    if not preview.can_apply:
        return None, preview.error or "更新清单未通过受信任签名校验"
    if not preview.is_newer:
        return None, f"清单版本 {preview.version} 不高于当前版本 {APP_VERSION}，拒绝更新"
    source_text = _normalize_local_abs(asset_path)
    if not source_text:
        return (
            None,
            "资产必须是本地绝对路径的普通文件（拒绝 UNC、设备路径、相对路径、ADS 或重解析点）",
        )
    source = Path(source_text)
    name = asset_name or source.name
    if not preview.ok:
        return None, preview.error or "更新清单未通过校验"
    asset = preview.asset_by_name(name)
    if asset is None:
        return None, f"更新清单里没有名为 {name} 的资产"
    if is_elevated():
        asset_error = _elevated_update_file_error(source, label="更新资产")
        if asset_error:
            return None, asset_error
    if _is_link_or_reparse(source):
        return None, f"资产是链接或重解析点：{source}"
    if not source.is_file():
        return None, f"资产文件不存在：{source}"
    if not is_plain_regular_file(source):
        return None, f"资产不是本地普通文件或路径包含重解析点：{source}"
    target_text = _normalize_local_abs(target_exe, exe=True)
    if not target_text:
        return (
            None,
            "更新目标必须是本地绝对路径的 .exe（拒绝 UNC、设备路径、相对路径、ADS 或重解析点）",
        )
    target = Path(target_text)
    if _is_link_or_reparse(target):
        return None, f"目标程序是链接或重解析点，已拒绝：{target}"
    if not target.is_file():
        return None, f"目标程序不存在：{target}"
    if not is_plain_regular_file(target):
        return None, f"目标程序不是本地普通文件或路径包含重解析点：{target}"
    target_error = _elevated_target_error(target)
    if target_error:
        return None, target_error
    updates_root, root_error = _resolve_updates_root(updates_dir, allow_missing=True)
    if root_error or updates_root is None:
        return None, root_error or "更新目录不可用"
    stage_dir = updates_root / f"pending-{_safe_version_dir(preview.version)}"
    backup_dir = updates_root / "backups"
    try:
        powershell = str(trusted_powershell_path())
    except OSError as exc:
        return None, f"暂存更新失败：{exc}"

    root_error = _ensure_safe_directory(updates_root, "更新目录")
    if root_error:
        return None, root_error
    if is_elevated():
        verify_root = _machine_path_safety_error(
            updates_root, is_dir=True, allow_missing=False, label="机器级更新目录"
        )
        if verify_root:
            return None, verify_root

    # 已有同名暂存目录：只有确认是普通目录且内部没有链接 / 重解析点时才删除；
    # 删除失败或发现可疑条目时保留现场并返回明确错误，不静默忽略。
    if _is_link_or_reparse(stage_dir):
        return None, f"暂存目录是链接或重解析点，已拒绝：{stage_dir}"
    try:
        existing_stage = os.lstat(stage_dir)
    except FileNotFoundError:
        existing_stage = None
    except OSError as exc:
        return None, f"无法检查暂存目录：{exc}"
    if existing_stage is not None:
        if not stat.S_ISDIR(existing_stage.st_mode):
            return None, f"暂存路径不是普通目录，已拒绝：{stage_dir}"
        remove_error = _remove_stage_tree(stage_dir)
        if remove_error:
            return None, remove_error

    backup_error = _ensure_safe_directory(backup_dir, "备份目录")
    if backup_error:
        return None, backup_error
    if is_elevated():
        verify_backup = _machine_path_safety_error(
            backup_dir, is_dir=True, allow_missing=False, label="机器级备份目录"
        )
        if verify_backup:
            return None, verify_backup
    log_file = updates_root / "update.log"
    if _is_link_or_reparse(log_file):
        return None, f"更新日志是链接或重解析点，已拒绝：{log_file}"

    try:
        stage_dir.mkdir(parents=False, exist_ok=False)
        stage_error = _ensure_safe_directory(stage_dir, "暂存目录")
        if stage_error:
            return None, stage_error
        if is_elevated():
            verify_stage = _machine_path_safety_error(
                stage_dir, is_dir=True, allow_missing=False, label="机器级暂存目录"
            )
            if verify_stage:
                _remove_stage_tree(stage_dir)
                return None, verify_stage
        new_file = stage_dir / target.name
        copied, copy_error = _copy_asset_verified(source, new_file, asset)
        if not copied:
            _remove_stage_tree(stage_dir)
            return None, copy_error
        write_manifest(preview.raw, stage_dir / "manifest.json")
        script = stage_dir / "apply_update.ps1"
        _write_new_staging_text(script, _APPLY_SCRIPT, "utf-8")
        cmd = stage_dir / "apply_update.cmd"
        _write_new_staging_text(
            cmd,
            "@echo off\r\n"
            f'"{powershell}" -NoProfile -ExecutionPolicy Bypass '
            f'-File "%~dp0apply_update.ps1" %*\r\n',
            "mbcs" if os.name == "nt" else "utf-8",
        )
        staged_at = datetime.now(UTC).isoformat(timespec="seconds")
        channel = str(getattr(preview, "channel", "") or "")
        signer_key_id = str(getattr(preview, "signer_key_id", "") or "")
        # 兼容真实 Dict 资产与测试用的轻量对象（SimpleNamespace）
        asset_sha = str(
            asset.get("sha256", "") if isinstance(asset, dict) else getattr(asset, "sha256", "")
        )
        asset_size = int(
            asset.get("size", 0) if isinstance(asset, dict) else getattr(asset, "size", 0)
        )
        meta = {
            "schema": "ramc/update-stage",
            "schema_version": 1,
            "version": preview.version,
            "channel": channel,
            "signer_key_id": signer_key_id,
            "sha256": asset_sha,
            "size": asset_size,
            "asset_name": target.name,
            "manifest_asset_name": name,
            "target": str(target),
            "staged_at": staged_at,
        }
        meta_path = stage_dir / "stage_meta.json"
        _write_new_staging_text(
            meta_path,
            json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            "utf-8",
        )
    except OSError as exc:
        _remove_stage_tree(stage_dir)
        return None, f"暂存更新失败：{exc}"
    return (
        StagedUpdate(
            stage_dir=str(stage_dir),
            script_path=str(script),
            cmd_path=str(cmd),
            target=str(target),
            new_file=str(new_file),
            backup_dir=str(backup_dir),
            log_file=str(log_file),
            version=preview.version,
            channel=channel,
            signer_key_id=signer_key_id,
            sha256=asset_sha,
            meta_path=str(meta_path),
            staged_at=staged_at,
        ),
        "",
    )


def _load_staged_update_checked(
    target_exe: Path, updates_dir: Optional[Path] = None
) -> Tuple[Optional[StagedUpdate], str]:
    """AP103：重新验签清单、重算暂存 exe 哈希并校验脚本后返回暂存更新。"""
    target_text = _normalize_local_abs(target_exe, exe=True)
    if not target_text:
        return None, "目标程序必须是本地绝对路径的 .exe"
    target = Path(target_text)
    if _is_link_or_reparse(target) or not is_plain_regular_file(target):
        return None, f"目标程序不是受信任的普通文件：{target}"
    root, root_error = _resolve_updates_root(updates_dir, allow_missing=False)
    if root_error or root is None:
        return None, root_error or "更新目录不可用"
    if _is_link_or_reparse(root) or not root.is_dir():
        return None, f"更新目录不存在或是链接/重解析点：{root}"
    stage_dirs: List[Tuple[Path, float]] = []
    try:
        with os.scandir(root) as iterator:
            for entry in iterator:
                item = Path(entry.path)
                if not entry.name.startswith("pending-"):
                    continue
                if _is_link_or_reparse(item):
                    continue
                try:
                    info = os.lstat(item)
                    if not stat.S_ISDIR(info.st_mode):
                        continue
                    stage_dirs.append((item, info.st_mtime))
                except OSError:
                    continue
    except OSError:
        return None, "无法读取更新目录"
    stage_dirs.sort(key=lambda pair: pair[1], reverse=True)
    expected_script = _apply_script_bytes()
    for stage_dir, _mtime in stage_dirs[:32]:
        if _is_link_or_reparse(stage_dir):
            continue
        if is_elevated():
            stage_safety = _machine_path_safety_error(
                stage_dir, is_dir=True, allow_missing=False, label="机器级暂存目录"
            )
            if stage_safety:
                continue
        meta_file = stage_dir / "stage_meta.json"
        if _is_link_or_reparse(meta_file) or not meta_file.is_file():
            continue
        try:
            meta = _read_bounded_json(
                meta_file, max_bytes=MAX_STAGE_META_BYTES, label="暂存更新清单"
            )
        except (UpdateError, OSError):
            continue
        if not isinstance(meta, dict):
            continue
        if meta.get("schema") != "ramc/update-stage":
            continue
        # 展示字段白名单：stage_meta 位于用户可写目录，必须限制为受控格式后再参与 UI / 校验。
        if not _stage_meta_display_valid(meta):
            continue
        if not _same_path(meta.get("target"), target):
            continue
        asset_name = str(meta.get("asset_name") or target.name)
        if (
            not asset_name
            or Path(asset_name).name != asset_name
            or not _same_path(stage_dir / asset_name, stage_dir / target.name)
        ):
            continue
        manifest_path = stage_dir / "manifest.json"
        if _is_link_or_reparse(manifest_path) or not is_plain_regular_file(manifest_path):
            continue
        preview = load_manifest(manifest_path)
        if not preview.ok or not preview.can_apply or not preview.is_newer:
            continue
        if str(meta.get("version") or "").strip() != preview.version:
            continue
        if meta.get("channel") and str(meta.get("channel")) != preview.channel:
            continue
        if meta.get("signer_key_id") and str(meta.get("signer_key_id")) != preview.signer_key_id:
            continue
        manifest_asset_name = str(meta.get("manifest_asset_name") or "").strip()
        if manifest_asset_name:
            if (
                Path(manifest_asset_name).name != manifest_asset_name
                or preview.asset_by_name(manifest_asset_name) is None
            ):
                continue
            asset = preview.asset_by_name(manifest_asset_name)
        else:
            asset = preview.asset_by_name(target.name)
            if asset is None:
                if len(preview.assets) != 1:
                    continue
                asset = preview.assets[0]
                manifest_asset_name = str(asset.get("name") or "")
        if asset is None:
            continue
        if (
            meta.get("sha256")
            and str(meta.get("sha256")).lower() != str(asset.get("sha256") or "").lower()
        ):
            continue
        if meta.get("size") is not None and str(meta.get("size")) != str(asset.get("size")):
            continue
        new_file = stage_dir / target.name
        if _is_link_or_reparse(new_file) or not is_plain_regular_file(new_file):
            continue
        check = verify_asset(preview, new_file, manifest_asset_name)
        if not check.ok or not check.sha256:
            continue
        script = stage_dir / "apply_update.ps1"
        cmd = stage_dir / "apply_update.cmd"
        if (
            _is_link_or_reparse(script)
            or _is_link_or_reparse(cmd)
            or not is_plain_regular_file(script)
            or not is_plain_regular_file(cmd)
        ):
            continue
        if not _read_file_equals(script, expected_script):
            continue
        return (
            StagedUpdate(
                stage_dir=str(stage_dir),
                script_path=str(script),
                cmd_path=str(cmd),
                target=str(target),
                new_file=str(new_file),
                backup_dir=str(root / "backups"),
                log_file=str(root / "update.log"),
                version=preview.version,
                channel=preview.channel,
                signer_key_id=preview.signer_key_id,
                sha256=check.sha256,
                meta_path=str(meta_file),
                staged_at=str(meta.get("staged_at") or ""),
            ),
            "",
        )
    return None, "没有找到通过重新验签、哈希与脚本完整性校验的暂存更新"


def load_staged_update(
    target_exe: Path, updates_dir: Optional[Path] = None
) -> Optional[StagedUpdate]:
    """读取并重新校验最近一次暂存更新；任何校验失败均失败关闭返回 None。"""
    staged, _error = _load_staged_update_checked(target_exe, updates_dir)
    return staged


def launch_apply(
    staged: StagedUpdate,
    *,
    wait_pid: int,
    restart_args: str = "",
) -> Tuple[Optional[int], str]:
    """启动独立 PowerShell 更新脚本；返回 (脚本进程 PID, 错误说明)。

    AP103：启动前必须重新验签 / 重算哈希 / 校验脚本，且执行的是从内置
    ``_APPLY_SCRIPT`` 常量新写入受保护运行目录的脚本，不执行暂存目录中的任意脚本。
    """
    if os.name != "nt":
        return None, "自动替换 exe 仅支持 Windows；请手动替换目标程序"
    target_text = _normalize_local_abs(staged.target, exe=True)
    if not target_text:
        return None, "更新目标必须是本地绝对路径的 .exe，已拒绝启动更新脚本"
    target = Path(target_text)
    stage_text = _normalize_local_abs(staged.stage_dir)
    if not stage_text:
        return None, "暂存目录必须是本地绝对路径，已拒绝启动更新脚本"
    stage_dir = Path(stage_text)
    if not stage_dir.name.startswith("pending-"):
        return None, "暂存目录名称不合法，已拒绝启动更新脚本"
    updates_root = stage_dir.parent
    loaded, error = _load_staged_update_checked(target, updates_root)
    if loaded is None:
        return None, error or "暂存更新未通过重新验签 / 哈希 / 脚本完整性校验，已拒绝启动更新脚本"
    if not (
        _same_path(loaded.stage_dir, stage_dir)
        and _same_path(loaded.target, target)
        and _same_path(loaded.new_file, staged.new_file)
        and loaded.sha256 == staged.sha256
        and loaded.version == staged.version
        and loaded.signer_key_id == staged.signer_key_id
    ):
        return None, "暂存更新对象与重新校验结果不一致，已拒绝启动更新脚本"
    target_error = _elevated_target_error(target)
    if target_error:
        return None, target_error
    try:
        powershell = str(trusted_powershell_path())
    except OSError as exc:
        return None, f"无法启动更新脚本：{exc}"

    if is_elevated():
        runtime_dir = datadir.machine_update_root() / "runtime"
        runtime_error = _ensure_safe_directory(runtime_dir, "更新运行目录")
        if runtime_error:
            return None, runtime_error
        runtime_safety = _machine_path_safety_error(
            runtime_dir, is_dir=True, allow_missing=False, label="机器级更新运行目录"
        )
        if runtime_safety:
            return None, runtime_safety
    else:
        runtime_dir = updates_root / "runtime"
        runtime_error = _ensure_safe_directory(runtime_dir, "更新运行目录")
        if runtime_error:
            return None, runtime_error
    runtime_script: Optional[Path] = None
    try:
        handle, temp_name = tempfile.mkstemp(
            prefix="apply_runtime_", suffix=".ps1", dir=str(runtime_dir)
        )
        runtime_script = Path(temp_name)
        with os.fdopen(handle, "wb") as stream:
            stream.write(_apply_script_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        if not _read_file_equals(runtime_script, _apply_script_bytes()):
            raise OSError("内置更新脚本写入后完整性校验失败")
        if is_elevated():
            script_safety = _machine_path_safety_error(
                runtime_script, is_dir=False, allow_missing=False, label="机器级更新运行脚本"
            )
            if script_safety:
                raise OSError(script_safety)
    except OSError as exc:
        if runtime_script is not None:
            with contextlib.suppress(OSError):
                runtime_script.unlink()
        return None, f"写入受保护更新运行脚本失败：{exc}"

    args = [
        powershell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(runtime_script),
        "-WaitPid",
        str(int(wait_pid)),
        "-Target",
        loaded.target,
        "-NewFile",
        loaded.new_file,
        "-BackupDir",
        loaded.backup_dir,
        "-LogFile",
        loaded.log_file,
        "-Version",
        loaded.version,
        "-Channel",
        loaded.channel,
        "-SignerKeyId",
        loaded.signer_key_id,
        "-ExpectedNewSha256",
        loaded.sha256,
    ]
    if restart_args:
        args.extend(["-Restart", restart_args])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(args, creationflags=creationflags, close_fds=True)
    except OSError as exc:
        with contextlib.suppress(OSError):
            runtime_script.unlink()
        return None, f"启动更新脚本失败：{exc}"
    return proc.pid, ""


BACKUP_META_MISSING = "备份缺少元数据（SHA-256/版本/签名指纹/来源/时间），拒绝使用"


def _backup_meta_path(backup_file: Path) -> Path:
    return Path(str(backup_file) + ".meta.json")


def _validate_backup_metadata(
    backup_file: Path,
    *,
    target_name: Optional[str] = None,
    expected_target: Optional[Path] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """校验备份元数据与备份文件的基本属性；不执行替换。"""
    backup_path = Path(backup_file)
    if _is_link_or_reparse(backup_path):
        return None, f"备份文件是链接或重解析点，已拒绝：{backup_path}"
    try:
        info = os.lstat(backup_path)
    except OSError:
        return None, "没有找到可用的更新备份"
    if not stat.S_ISREG(info.st_mode):
        return None, f"备份不是普通文件：{backup_path}"
    meta_path = _backup_meta_path(backup_path)
    if _is_link_or_reparse(meta_path):
        return None, f"备份元数据是链接或重解析点，已拒绝：{meta_path}"
    try:
        os.lstat(meta_path)
    except FileNotFoundError:
        return None, BACKUP_META_MISSING
    except OSError as exc:
        return None, f"无法读取备份元数据：{exc}"
    try:
        raw = _read_bounded_json(meta_path, max_bytes=MAX_BACKUP_META_BYTES, label="备份元数据")
    except (UpdateError, OSError) as exc:
        return None, f"备份元数据无效：{exc}"
    if not isinstance(raw, dict) or raw.get("schema") != BACKUP_META_SCHEMA:
        return None, "备份元数据 schema 不匹配"
    version = str(raw.get("version") or "").strip()
    try:
        parse_version(version)
    except UpdateError:
        return None, "备份元数据缺少有效版本号"
    channel = str(raw.get("channel") or "").strip()
    if channel not in ("stable", "beta"):
        return None, "备份元数据缺少有效通道"
    signer = str(raw.get("signer_key_id") or "").strip().lower()
    if not _KEY_ID_RE.match(signer):
        return None, "备份元数据缺少有效签名公钥指纹"
    sha256 = str(raw.get("sha256") or "").strip().lower()
    if not _SHA256_RE.match(sha256):
        return None, "备份元数据缺少有效 SHA-256"
    size = raw.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0 or size > MAX_ASSET_BYTES:
        return None, "备份元数据 size 无效"
    target_value = str(raw.get("target") or "").strip()
    if not target_value:
        return None, "备份元数据缺少来源目标路径"
    if expected_target is not None and not _same_path(target_value, expected_target):
        return None, "备份元数据来源目标与当前程序不一致，已拒绝回滚"
    if (
        target_name is not None
        and Path(target_value).name.lower() != Path(target_name).name.lower()
    ):
        return None, "备份元数据来源目标文件名不匹配，已拒绝回滚"
    if not str(raw.get("created_at") or "").strip():
        return None, "备份元数据缺少创建时间"
    if int(info.st_size) != int(size):
        return None, "备份大小与元数据不一致，已拒绝回滚"
    return raw, ""


def latest_backup(backup_dir: Path, target_name: str) -> Optional[Path]:
    root = Path(backup_dir).expanduser()
    if is_elevated():
        expected = datadir.machine_update_root() / "backups"
        if not _same_path(root, expected):
            return None
        if _machine_path_safety_error(
            root, is_dir=True, allow_missing=True, label="机器级备份目录"
        ):
            return None
    if _is_link_or_reparse(root) or not root.is_dir():
        return None

    candidates: List[Tuple[Path, float]] = []
    try:
        matched = list(root.glob(f"{Path(target_name).name}.*.bak"))
    except OSError:
        return None
    for item in matched:
        try:
            # 只接受无链接 / 重解析点的普通备份文件；同名目录 / 坏链接 /
            # 权限不足条目跳过，不让一条坏数据把真正可用的备份挡住。
            if _is_link_or_reparse(item):
                continue
            info = os.lstat(item)
            if not stat.S_ISREG(info.st_mode):
                continue
            meta_path = _backup_meta_path(item)
            if is_elevated() or os.path.lexists(meta_path):
                _meta, meta_error = _validate_backup_metadata(item, target_name=target_name)
                if meta_error:
                    continue
            candidates.append((item, info.st_mtime))
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda entry: entry[1], reverse=True)
    return candidates[0][0]


def rollback_update(
    target_exe: Path, backup_file: Optional[Path] = None, backup_dir: Optional[Path] = None
) -> Tuple[Optional[Path], str]:
    """把备份复制回目标 exe；不改动备份文件。返回 (使用的备份, 错误说明)。"""
    target_text = _normalize_local_abs(target_exe, exe=True)
    if not target_text:
        return (
            None,
            "更新目标必须是本地绝对路径的 .exe（拒绝 UNC、设备路径、相对路径、ADS 或重解析点）",
        )
    target = Path(target_text)
    if _is_link_or_reparse(target):
        return None, f"目标文件是链接或重解析点，已拒绝：{target}"
    if not target.parent.is_dir():
        return None, f"目标目录不存在：{target.parent}"
    if target.exists() and not is_plain_regular_file(target):
        return None, f"目标程序不是受信任的普通文件：{target}"
    target_error = _elevated_target_error(target)
    if target_error:
        return None, target_error
    elevated = is_elevated()
    backup_path: Optional[Path] = None
    if backup_file is not None:
        backup_text = _normalize_local_abs(backup_file)
        if not backup_text:
            return None, "备份文件必须是本地绝对路径的普通文件"
        backup_path = Path(backup_text)
        if elevated:
            expected_root = datadir.machine_update_root() / "backups"
            if not _same_path(backup_path.parent, expected_root):
                return None, (
                    f"提权实例拒绝使用用户可写备份路径：{backup_path}；仅允许 {expected_root}"
                )
            backup_safety = _machine_path_safety_error(
                backup_path, is_dir=False, allow_missing=False, label="机器级回滚备份"
            )
            if backup_safety:
                return None, backup_safety
    else:
        if backup_dir is None:
            root = (
                datadir.machine_update_root() / "backups"
                if elevated
                else datadir.local_root() / "updates" / "backups"
            )
        else:
            root = Path(backup_dir).expanduser()
        if elevated:
            expected_root = datadir.machine_update_root() / "backups"
            if not _same_path(root, expected_root):
                return None, (f"提权实例拒绝使用用户可写备份目录：{root}；仅允许 {expected_root}")
            root_safety = _machine_path_safety_error(
                root, is_dir=True, allow_missing=False, label="机器级备份目录"
            )
            if root_safety:
                return None, root_safety
        if _is_link_or_reparse(root):
            return None, f"备份目录是链接或重解析点，已拒绝：{root}"
        backup_path = latest_backup(root, target.name)
    if backup_path is None:
        return None, "没有找到可用的更新备份"
    if _is_link_or_reparse(backup_path):
        return None, f"备份文件是链接或重解析点，已拒绝：{backup_path}"
    meta, meta_error = _validate_backup_metadata(backup_path, expected_target=target)
    if meta is None:
        if elevated or meta_error != BACKUP_META_MISSING:
            return None, meta_error or BACKUP_META_MISSING
        try:
            _replace_file_atomic(backup_path, target)
        except OSError as exc:
            return None, f"回滚失败：{exc}"
        return backup_path, ""
    try:
        _replace_file_verified(
            backup_path,
            target,
            expected_sha256=str(meta["sha256"]).lower(),
            expected_size=int(meta["size"]),
        )
    except OSError as exc:
        return None, f"回滚失败：{exc}"
    return backup_path, ""
