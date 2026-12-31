"""trust_center.py - 「关于与信任」页面的只读信息采集。

所有数据都来自本机运行环境与已加载配置，不联网、不上传、不写盘：
  - 版本、构建类型、运行平台与可执行文件；
  - Windows Authenticode 签名真实检测（WinVerifyTrust，离线缓存校验）；
  - 在线更新源、本地签名更新源与本机受信更新公钥数量；
  - 当前生效策略来源与策略签名状态；
  - 用户数据目录、诊断包内容与隐私边界说明。
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Tuple

from . import datadir, install_info, project_links
from . import update as upd
from .constants import APP_NAME, APP_VERSION

# 诊断包组成（与 app/core/diagnostic.py 保持一致；UI 负责翻译成可读说明）。
DIAGNOSTIC_MEMBERS: Tuple[str, ...] = (
    "summary",
    "doctor",
    "config_redacted",
    "scan_csv",
    "history_csv",
    "trend",
    "logs_tail",
)
PRIVACY_TOPICS: Tuple[str, ...] = (
    "no_telemetry",
    "local_data",
    "no_conversation_access",
    "explicit_network",
    "diagnostic_redaction",
)

_SIG_OK = 0
_TRUST_E_NOSIGNATURE = 0x800B0100
_TRUST_E_SUBJECT_NOT_TRUSTED = 0x800B0004
_TRUST_E_BAD_DIGEST = 0x80096010
_TRUST_E_PROVIDER_UNKNOWN = 0x800B0001
_CERT_E_EXPIRED = 0x800B0101
_CERT_E_CHAINING = 0x800B010A


@dataclass(frozen=True)
class TrustCenterSnapshot:
    app_name: str
    app_version: str
    build_kind: str
    executable: str
    platform: str
    signature_status: str
    signature_detail: str
    repository: str
    update_channel: str
    feed_dir: str
    online_updates_allowed: bool
    trusted_update_keys: int
    trust_table_path: str
    policy_active: bool
    policy_source: str
    policy_signature_status: str
    policy_revision: str
    user_data_dir: str
    local_data_dir: str
    privacy_topics: Tuple[str, ...] = PRIVACY_TOPICS
    diagnostics: Tuple[str, ...] = DIAGNOSTIC_MEMBERS


def _win_verify_trust(path: Path) -> Tuple[int, str]:
    """调用 WinVerifyTrust 对文件做 Authenticode 离线校验；仅 Windows 可用。"""
    if sys.platform != "win32":
        return _SIG_OK, "non-windows"

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class WINTRUST_FILE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbStruct", ctypes.c_ulong),
            ("pcwszFilePath", ctypes.c_wchar_p),
            ("hFile", ctypes.c_void_p),
            ("pgKnownSubject", ctypes.c_void_p),
        ]

    class WINTRUST_DATA(ctypes.Structure):
        _fields_ = [
            ("cbStruct", ctypes.c_ulong),
            ("pPolicyCallbackData", ctypes.c_void_p),
            ("pSIPClientData", ctypes.c_void_p),
            ("dwUIChoice", ctypes.c_ulong),
            ("fdwRevocationChecks", ctypes.c_ulong),
            ("dwUnionChoice", ctypes.c_ulong),
            ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
            ("dwStateAction", ctypes.c_ulong),
            ("hWVTStateData", ctypes.c_void_p),
            ("pwszURLReference", ctypes.c_wchar_p),
            ("dwProvFlags", ctypes.c_ulong),
            ("dwUIContext", ctypes.c_ulong),
            ("pSignatureSettings", ctypes.c_void_p),
        ]

    action = GUID(
        0x00AAC56B,
        0xCD44,
        0x11D0,
        (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
    )
    file_info = WINTRUST_FILE_INFO()
    file_info.cbStruct = ctypes.sizeof(WINTRUST_FILE_INFO)
    file_info.pcwszFilePath = str(path)

    data = WINTRUST_DATA()
    data.cbStruct = ctypes.sizeof(WINTRUST_DATA)
    data.dwUIChoice = 2  # WTD_UI_NONE
    data.fdwRevocationChecks = 0  # WTD_REVOKE_NONE
    data.dwUnionChoice = 1  # WTD_CHOICE_FILE
    data.pFile = ctypes.pointer(file_info)
    data.dwStateAction = 1  # WTD_STATEACTION_VERIFY
    # 仅用本机缓存，不在打开「关于」时发起外网吊销检查。
    data.dwProvFlags = 0x1000 | 0x10  # WTD_CACHE_ONLY_URL_RETRIEVAL | WTD_REVOCATION_CHECK_NONE

    try:
        wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
        verify = wintrust.WinVerifyTrust
        verify.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        verify.restype = ctypes.c_long
        result = int(verify(None, ctypes.byref(action), ctypes.byref(data))) & 0xFFFFFFFF
    except (OSError, AttributeError) as exc:
        return -1, f"WinVerifyTrust unavailable: {exc}"
    finally:
        try:
            data.dwStateAction = 2  # WTD_STATEACTION_CLOSE
            wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
            verify = wintrust.WinVerifyTrust
            verify.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            verify.restype = ctypes.c_long
            verify(None, ctypes.byref(action), ctypes.byref(data))
        except (OSError, AttributeError, NameError):
            pass
    return result, ""


def _classify_verify_result(result: int, detail: str) -> Tuple[str, str]:
    if result == _SIG_OK:
        return "valid", ""
    if result == -1:
        return "unknown", detail or "winverifytrust_unavailable"
    if result == _TRUST_E_NOSIGNATURE:
        return "not_signed", f"0x{result:08X}"
    if result == _TRUST_E_SUBJECT_NOT_TRUSTED:
        return "untrusted", f"0x{result:08X}"
    if result == _TRUST_E_BAD_DIGEST:
        return "bad_digest", f"0x{result:08X}"
    if result in (_TRUST_E_PROVIDER_UNKNOWN, _CERT_E_CHAINING):
        return "invalid", f"0x{result:08X}"
    if result == _CERT_E_EXPIRED:
        return "expired", f"0x{result:08X}"
    return "invalid", f"0x{result:08X}"


def detect_authenticode_signature(exe: Path | None = None) -> Tuple[str, str]:
    """返回 (status_code, detail)。

    status_code ∈ {valid, not_signed, untrusted, expired, bad_digest, invalid,
    source, unknown}；源码运行明确返回 source，未签名 exe 明确返回 not_signed。
    """
    if exe is None:
        if not getattr(sys, "frozen", False):
            return "source", "python-source"
        exe = Path(sys.executable)
    target = Path(exe)
    if not target.is_file():
        return "unknown", "file_missing"
    if sys.platform != "win32":
        return "unknown", "non_windows"
    if target.suffix.lower() in (".py", ".pyw"):
        return "not_signed", "script"
    result, detail = _win_verify_trust(target)
    return _classify_verify_result(result, detail)


def _safe_build_kind() -> str:
    try:
        if not getattr(sys, "frozen", False):
            return install_info.BUILD_SOURCE
        return install_info.detect_build_kind(Path(sys.executable))
    except Exception:  # noqa: BLE001
        return install_info.BUILD_SOURCE


def _safe_executable() -> str:
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable))
    return "python-source"


def _safe_update_info() -> Tuple[int, str]:
    try:
        return len(upd.load_trusted_keys()), str(upd.trusted_keys_path())
    except Exception:  # noqa: BLE001
        return 0, ""


def _safe_policy(config: Any) -> Tuple[bool, str, str, str]:
    pol = getattr(config, "policy", None)
    if pol is None:
        return False, "none", "none", ""
    try:
        return (
            bool(getattr(pol, "active", False)),
            str(getattr(pol, "source", "") or "none"),
            str(getattr(pol, "signature_status", "") or "none"),
            str(getattr(pol, "revision", "") or ""),
        )
    except Exception:  # noqa: BLE001
        return False, "none", "none", ""


def collect(config: Any = None) -> TrustCenterSnapshot:
    """采集信任中心快照；任何单项失败都不会阻塞其他信息展示。"""
    status, detail = detect_authenticode_signature()
    trusted_keys, trust_path = _safe_update_info()
    policy_active, policy_source, policy_signature, policy_revision = _safe_policy(config)
    try:
        override = datadir.override()
        roam = str(override) if override is not None else str(datadir.roaming_root())
        local = str(override) if override is not None else str(datadir.local_root())
    except Exception:  # noqa: BLE001
        roam, local = "", ""
    channel = "stable"
    feed_dir = ""
    if config is not None:
        try:
            channel = str(config.get("update.channel", "stable") or "stable")
            feed_dir = str(config.get("update.feed_dir", "") or "")
        except Exception:  # noqa: BLE001
            pass
    try:
        repo = project_links.github_repo()
    except Exception:  # noqa: BLE001
        repo = ""
    try:
        online_allowed = bool(project_links.repo_configured(repo)) and not bool(upd.is_elevated())
    except Exception:  # noqa: BLE001
        online_allowed = False
    return TrustCenterSnapshot(
        app_name=APP_NAME,
        app_version=APP_VERSION,
        build_kind=_safe_build_kind(),
        executable=_safe_executable(),
        platform=f"{platform.system()} {platform.release()} ({os.name})",
        signature_status=status,
        signature_detail=detail,
        repository=repo,
        update_channel=channel,
        feed_dir=feed_dir,
        online_updates_allowed=online_allowed,
        trusted_update_keys=trusted_keys,
        trust_table_path=trust_path,
        policy_active=policy_active,
        policy_source=policy_source,
        policy_signature_status=policy_signature,
        policy_revision=policy_revision,
        user_data_dir=roam,
        local_data_dir=local,
    )
