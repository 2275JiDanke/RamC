"""github_update.py - GitHub Releases 在线检查、下载校验与安装交接。

安全边界：
  - 只访问 HTTPS；仓库地址来自 ``project_links``（未配置 OWNER/REPO 占位时直接拒绝）；
  - 发布包必须附带 ``SHA256SUMS.txt`` 且下载后重新计算 SHA-256 与清单一致；
  - 只有安装版允许应用内更新；便携版 / 单文件版只检查版本并引导到项目发布页；
  - 安装器不会在本进程内静默执行：下载校验完成后由独立 PowerShell 脚本等待
    当前进程退出，再以静默参数安装并重新启动。所有动作都需要用户确认。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from . import install_info, project_links, safe_fs
from . import update as upd
from .constants import APP_NAME, APP_VERSION

API_MAX_BYTES = 2 * 1024 * 1024
CHECKSUM_MAX_BYTES = 1 * 1024 * 1024
MANIFEST_MAX_BYTES = 512 * 1024
RELEASE_MANIFEST_ASSET = "update-manifest.json"
DOWNLOAD_CHUNK_BYTES = 64 * 1024
MAX_ONLINE_ASSET_BYTES = 512 * 1024 * 1024
API_TIMEOUT_S = 8.0
DOWNLOAD_TIMEOUT_S = 30.0
# AP138（L-7）：单次 socket 超时之外的总时限，防止慢速滴流无限拖住后台线程
CHECK_TOTAL_DEADLINE_S = 120.0
DOWNLOAD_TOTAL_DEADLINE_S = 600.0
ALLOWED_SCHEMES = ("https",)
API_ALLOWED_HOSTS = frozenset({"api.github.com"})
UPDATE_ALLOWED_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
ELEVATED_UPDATE_ERROR = "管理员实例不支持在线更新，请退出管理员实例后重试，或使用本地签名更新通道"

_SETUP_ASSET_RE = re.compile(r"^RamC-.+-Setup\.(exe|zip)$", re.IGNORECASE)
_TAG_RE = re.compile(r"^v?(?:beta)?([0-9]+)\.([0-9]+)\.([0-9]+)$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _urlopen(request: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(request, timeout=timeout)


def _is_elevated() -> bool:
    """当前进程是否提权；探测异常按提权拒绝（失败关闭）。"""
    try:
        return bool(upd.is_elevated())
    except Exception:  # noqa: BLE001
        return True


def online_updates_allowed() -> bool:
    """当前实例是否允许在线检查/下载/应用更新（管理员实例一律拒绝）。"""
    return not _is_elevated()


def _elevated_blocked(info: OnlineUpdateInfo) -> OnlineUpdateInfo:
    info.ok = False
    info.status = "elevated_denied"
    info.error = ELEVATED_UPDATE_ERROR
    return info


@dataclass
class OnlineUpdateInfo:
    ok: bool = False
    status: str = ""
    channel: str = "beta"
    current_version: str = APP_VERSION
    version: str = ""
    tag: str = ""
    release_url: str = ""
    notes: str = ""
    published_at: str = ""
    prerelease: bool = False
    asset_name: str = ""
    asset_url: str = ""
    asset_size: int = 0
    checksum_url: str = ""
    manifest_url: str = ""
    error: str = ""
    elapsed_ms: int = 0

    @property
    def is_newer(self) -> bool:
        if not self.version:
            return False
        try:
            return upd.parse_version(self.version) > upd.parse_version(self.current_version)
        except upd.UpdateError:
            return False

    @property
    def update_available(self) -> bool:
        return self.ok and self.status == "update_available" and self.is_newer

    @property
    def can_install(self) -> bool:
        return bool(self.update_available and self.asset_url)

    @property
    def manifest_available(self) -> bool:
        return bool(self.manifest_url)

    def to_payload(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "channel": self.channel,
            "current_version": self.current_version,
            "version": self.version,
            "tag": self.tag,
            "release_url": self.release_url,
            "notes": self.notes,
            "published_at": self.published_at,
            "prerelease": self.prerelease,
            "asset_name": self.asset_name,
            "asset_url": self.asset_url,
            "asset_size": self.asset_size,
            "checksum_url": self.checksum_url,
            "manifest_url": self.manifest_url,
            "manifest_available": self.manifest_available,
            "error": self.error,
            "elapsed_ms": self.elapsed_ms,
            "update_available": self.update_available,
            "can_install": self.can_install,
        }


@dataclass
class PreparedUpdate:
    ok: bool = False
    installer_path: str = ""
    asset_name: str = ""
    sha256: str = ""
    size: int = 0
    version: str = ""
    release_url: str = ""
    manifest_status: str = "missing"  # verified / missing / invalid
    manifest_detail: str = ""
    signer_key_id: str = ""
    error: str = ""


def _elapsed(info: OnlineUpdateInfo, started: float) -> OnlineUpdateInfo:
    info.elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
    return info


def _check_https(url: str, allowed_hosts: Optional[frozenset[str]] = None) -> Optional[str]:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return "链接格式无效"
    if parsed.scheme.lower() not in ALLOWED_SCHEMES or not parsed.netloc:
        return f"只允许访问 HTTPS 地址：{url}"
    if parsed.username or parsed.password:
        return f"拒绝带凭据的链接：{url}"
    if allowed_hosts is not None:
        host = (parsed.hostname or "").lower()
        if host not in allowed_hosts:
            return f"更新源主机不在白名单内：{host or '(空)'}"
        try:
            port = parsed.port
        except ValueError:
            return f"链接端口无效：{url}"
        if port not in (None, 443):
            return f"更新源端口不受支持：{port}"
    return None


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError("更新任务已取消")


def _remaining_timeout(
    timeout: float,
    deadline: Optional[float],
    cancel_event: Optional[threading.Event] = None,
) -> float:
    _check_cancel(cancel_event)
    if deadline is None:
        return max(0.1, float(timeout))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("更新任务超过总时限，已中止")
    return max(0.1, min(float(timeout), remaining))


def _read_limited(
    response: Any,
    max_bytes: int,
    *,
    deadline: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> bytes:
    chunks = []
    total = 0
    while True:
        _check_cancel(cancel_event)
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("更新任务超过总时限，已中止")
        chunk = response.read(DOWNLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"响应超过大小上限（{max_bytes} B）")
        chunks.append(chunk)
    return b"".join(chunks)


def _request_json(
    url: str,
    timeout: float = API_TIMEOUT_S,
    *,
    deadline: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Any, str]:
    scheme_error = _check_https(url, API_ALLOWED_HOSTS)
    if scheme_error:
        return None, scheme_error
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        },
    )
    try:
        effective_timeout = _remaining_timeout(timeout, deadline, cancel_event)
        with _urlopen(request, timeout=effective_timeout) as response:
            final_url = getattr(response, "geturl", lambda: url)()
            final_error = _check_https(str(final_url), API_ALLOWED_HOSTS)
            if final_error:
                return None, final_error
            raw = _read_limited(
                response,
                API_MAX_BYTES,
                deadline=deadline,
                cancel_event=cancel_event,
            )
    except urllib.error.HTTPError as exc:
        return None, f"GitHub API 返回 HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return None, f"网络不可用或连接超时：{reason}"
    except ValueError as exc:
        return None, str(exc)
    try:
        return json.loads(raw.decode("utf-8", errors="strict")), ""
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"GitHub 返回内容不是合法 JSON：{exc}"


def parse_tag_version(tag: Any) -> Optional[Tuple[int, int, int]]:
    match = _TAG_RE.match(str(tag or "").strip())
    if not match:
        return None
    parts = match.groups()
    if any(len(part) > 6 for part in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def _tag_is_prerelease(tag: str, flag: Any) -> bool:
    text = str(tag or "").lower()
    return bool(flag) or "beta" in text or "alpha" in text or "rc" in text


def _select_release_asset(
    release: Dict[str, Any], version: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    assets = release.get("assets") or []
    if not isinstance(assets, list):
        return None, ""
    setup_candidates: list[Dict[str, Any]] = []
    checksum_url = ""
    for raw in assets:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        url = str(raw.get("browser_download_url") or "")
        if not name or not url:
            continue
        if name.casefold() == "sha256sums.txt":
            checksum_url = url
            continue
        if _SETUP_ASSET_RE.match(name):
            setup_candidates.append(raw)
    if not setup_candidates:
        return None, checksum_url
    exact_marker = f"-{version}-setup"
    setup_candidates.sort(
        key=lambda item: (
            0 if exact_marker in str(item.get("name") or "").casefold() else 1,
            0 if str(item.get("name") or "").casefold().endswith(".exe") else 1,
            str(item.get("name") or ""),
        )
    )
    return setup_candidates[0], checksum_url


def _find_release_manifest_url(release: Dict[str, Any]) -> str:
    """从 GitHub release 资产中查找可选的签名更新清单链接。"""
    assets = release.get("assets") or []
    if not isinstance(assets, list):
        return ""
    for raw in assets:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        url = str(raw.get("browser_download_url") or "")
        if name.casefold() == RELEASE_MANIFEST_ASSET.casefold() and url:
            return url
    return ""


def check_latest(
    channel: str = "beta",
    *,
    repository: Optional[str] = None,
    timeout: float = API_TIMEOUT_S,
    total_deadline: float = CHECK_TOTAL_DEADLINE_S,
    cancel_event: Optional[threading.Event] = None,
) -> OnlineUpdateInfo:
    """查询 GitHub Releases 最新版本；只读，不下载安装包。"""
    started = time.monotonic()
    deadline = started + max(1.0, float(total_deadline))
    repo = (repository or project_links.github_repo()).strip().strip("/")
    info = OnlineUpdateInfo(channel=str(channel or "beta").lower(), current_version=APP_VERSION)
    if _is_elevated():
        return _elevated_blocked(info)
    if info.channel not in ("stable", "beta"):
        info.status = "invalid_channel"
        info.error = "更新通道不受支持（仅支持 stable / beta）"
        return _elapsed(info, started)
    if not project_links.repo_configured(repo):
        info.status = "unconfigured"
        info.error = "尚未配置 GitHub 仓库地址（请在 app/core/project_links.py 填写 OWNER/REPO）"
        return _elapsed(info, started)
    url = f"{project_links.github_repo_url(repo)}/releases?per_page=30"
    # 直接使用 api.github.com，避免 github.com/releases 返回 HTML。
    url = f"https://api.github.com/repos/{repo}/releases?per_page=30"
    payload, error = _request_json(
        url, timeout=timeout, deadline=deadline, cancel_event=cancel_event
    )
    if error:
        info.status = "network_error"
        info.error = error
        return _elapsed(info, started)
    if not isinstance(payload, list):
        info.status = "invalid_response"
        info.error = "GitHub Releases 响应格式不是列表"
        return _elapsed(info, started)

    current_key = upd.parse_version(APP_VERSION)
    best: Optional[Tuple[Tuple[int, int, int], Dict[str, Any], Dict[str, Any], str, str]] = None
    best_prerelease: Optional[
        Tuple[Tuple[int, int, int], Dict[str, Any], Dict[str, Any], str, str]
    ] = None
    saw_usable_release = False
    for raw in payload:
        if not isinstance(raw, dict) or raw.get("draft"):
            continue
        tag = str(raw.get("tag_name") or "").strip()
        key = parse_tag_version(tag)
        if key is None:
            continue
        prerelease = _tag_is_prerelease(tag, raw.get("prerelease"))
        if info.channel == "stable" and prerelease:
            # 稳定通道优先稳定版；只有当前运行的是 beta 构建且没有稳定版时，
            # 才回退接收测试版，避免 beta0.0.1 永远收不到后续 beta 更新。
            version = ".".join(str(part) for part in key)
            asset, checksum_url = _select_release_asset(raw, version)
            if asset is None:
                continue
            saw_usable_release = True
            if key <= current_key:
                continue
            if best_prerelease is None or key > best_prerelease[0]:
                best_prerelease = (key, raw, asset, checksum_url, version)
            continue
        version = ".".join(str(part) for part in key)
        asset, checksum_url = _select_release_asset(raw, version)
        if asset is None:
            continue
        saw_usable_release = True
        if key <= current_key:
            continue
        if best is None or key > best[0]:
            best = (key, raw, asset, checksum_url, version)

    if (
        best is None
        and info.channel == "stable"
        and APP_VERSION.lower().startswith("beta")
        and best_prerelease is not None
    ):
        best = best_prerelease
        saw_usable_release = True

    if best is None:
        info.ok = True
        info.status = "up_to_date" if saw_usable_release else "no_release"
        info.error = "" if saw_usable_release else "GitHub 发布页里没有找到可用的 RamC 安装包"
        return _elapsed(info, started)

    key, release, asset, checksum_url, version = best
    asset_size = 0
    try:
        asset_size = max(0, int(asset.get("size") or 0))
    except (TypeError, ValueError):
        asset_size = 0
    if asset_size > MAX_ONLINE_ASSET_BYTES:
        info.status = "asset_invalid"
        info.error = "发布包体积超过在线更新上限"
        return _elapsed(info, started)
    info.ok = True
    info.status = "update_available"
    info.version = version
    info.tag = str(release.get("tag_name") or "")
    info.release_url = str(release.get("html_url") or project_links.github_releases_url(repo))
    info.notes = str(release.get("body") or "")[:4000]
    info.published_at = str(release.get("published_at") or "")
    info.prerelease = bool(release.get("prerelease")) or "beta" in info.tag.lower()
    info.asset_name = str(asset.get("name") or "")
    info.asset_url = str(asset.get("browser_download_url") or "")
    info.asset_size = asset_size
    info.checksum_url = checksum_url
    info.manifest_url = _find_release_manifest_url(release)
    for label, candidate in (
        ("安装包下载链接", info.asset_url),
        ("校验清单链接", info.checksum_url),
        ("发布页链接", info.release_url),
    ):
        url_error = _check_https(candidate, UPDATE_ALLOWED_HOSTS)
        if url_error:
            info.ok = False
            info.status = "asset_invalid"
            info.error = f"{label}不可信：{url_error}"
            return _elapsed(info, started)
    if info.manifest_url:
        manifest_error = _check_https(info.manifest_url, UPDATE_ALLOWED_HOSTS)
        if manifest_error:
            info.ok = False
            info.status = "asset_invalid"
            info.error = f"签名更新清单链接不可信：{manifest_error}"
            return _elapsed(info, started)
    release_path = urllib.parse.urlparse(info.release_url).path
    if not release_path.startswith(f"/{repo}/releases/"):
        info.ok = False
        info.status = "asset_invalid"
        info.error = "发布页链接与当前仓库不匹配，已拒绝更新"
        return _elapsed(info, started)
    return _elapsed(info, started)


def parse_sha256sums(text: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].lower(), parts[1].strip().lstrip("*").strip()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            continue
        if not name:
            continue
        result[Path(name).name.casefold()] = digest
    return result


def fetch_checksums(
    checksum_url: str,
    *,
    timeout: float = API_TIMEOUT_S,
    deadline: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Dict[str, str], str]:
    if not checksum_url:
        return {}, "发布页缺少 SHA256SUMS.txt，无法校验安装包完整性"
    if _is_elevated():
        return {}, ELEVATED_UPDATE_ERROR
    scheme_error = _check_https(checksum_url, UPDATE_ALLOWED_HOSTS)
    if scheme_error:
        return {}, scheme_error
    request = urllib.request.Request(
        checksum_url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"}
    )
    try:
        effective_timeout = _remaining_timeout(timeout, deadline, cancel_event)
        with _urlopen(request, timeout=effective_timeout) as response:
            final_url = getattr(response, "geturl", lambda: checksum_url)()
            final_error = _check_https(str(final_url), UPDATE_ALLOWED_HOSTS)
            if final_error:
                return {}, final_error
            raw = _read_limited(
                response,
                CHECKSUM_MAX_BYTES,
                deadline=deadline,
                cancel_event=cancel_event,
            )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {}, f"下载校验清单失败：{getattr(exc, 'reason', exc)}"
    checksums = parse_sha256sums(raw.decode("utf-8", errors="replace"))
    if not checksums:
        return {}, "校验清单为空或格式无效"
    return checksums, ""


def fetch_release_manifest(
    manifest_url: str,
    *,
    timeout: float = API_TIMEOUT_S,
    deadline: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Optional[bytes], str]:
    """下载可选的签名更新清单（update-manifest.json）；只允许 HTTPS 白名单主机。"""
    if not manifest_url:
        return None, ""
    if _is_elevated():
        return None, ELEVATED_UPDATE_ERROR
    scheme_error = _check_https(manifest_url, UPDATE_ALLOWED_HOSTS)
    if scheme_error:
        return None, f"签名更新清单链接不可信：{scheme_error}"
    request = urllib.request.Request(
        manifest_url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"}
    )
    try:
        effective_timeout = _remaining_timeout(timeout, deadline, cancel_event)
        with _urlopen(request, timeout=effective_timeout) as response:
            final_url = getattr(response, "geturl", lambda: manifest_url)()
            final_error = _check_https(str(final_url), UPDATE_ALLOWED_HOSTS)
            if final_error:
                return None, final_error
            raw = _read_limited(
                response,
                MANIFEST_MAX_BYTES,
                deadline=deadline,
                cancel_event=cancel_event,
            )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return None, f"下载签名更新清单失败：{getattr(exc, 'reason', exc)}"
    if not raw:
        return None, "签名更新清单为空"
    return raw, ""


def verify_release_manifest(
    manifest_path: Path,
    asset_path: Path,
    *,
    expected_version: str = "",
    asset_name: Optional[str] = None,
    trust_path: Optional[Path] = None,
) -> Tuple[bool, str, str, str]:
    """校验签名更新清单、版本、受信公钥与资产哈希。返回 (ok, status, key_id, error)。"""
    preview = upd.load_manifest(Path(manifest_path), trust_path=trust_path)
    if not preview.ok:
        return False, "invalid", preview.signer_key_id, f"签名更新清单无效：{preview.error}"
    if preview.signature_status == "valid_trusted":
        pass
    elif preview.signature_status == "valid_untrusted":
        key_id = preview.signer_key_id or "未知"
        return (
            False,
            "untrusted",
            preview.signer_key_id,
            "签名更新清单的公钥未加入本机信任表（key_id="
            f"{key_id}）；请先核对公钥指纹，再用 --trust-update-key 导入后再更新",
        )
    else:
        return (
            False,
            "invalid",
            preview.signer_key_id,
            f"签名更新清单校验失败：{preview.signature_detail or preview.signature_status}",
        )
    expected = str(expected_version or "").strip()
    if expected and preview.version != expected:
        return (
            False,
            "invalid",
            preview.signer_key_id,
            f"签名更新清单版本不一致：清单为 {preview.version}，发布页为 {expected}",
        )
    check = upd.verify_asset(preview, asset_path, asset_name)
    if not check.ok:
        return (
            False,
            "invalid",
            preview.signer_key_id,
            f"安装包与签名更新清单不一致：{check.error}",
        )
    return True, "verified", preview.signer_key_id, ""


def _safe_asset_name(name: str) -> str:
    base = Path(str(name or "")).name
    if not base or base in (".", "..") or any(ch in base for ch in '<>:"|?*'):
        raise ValueError("发布包文件名不安全")
    return base


def download_asset(
    url: str,
    destination: Path,
    *,
    expected_size: int = 0,
    timeout: float = DOWNLOAD_TIMEOUT_S,
    progress: Optional[Callable[[int, int], None]] = None,
    deadline: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str, str, int]:
    """流式下载 HTTPS 资产到 destination，返回 (ok, sha256, error, bytes)。"""
    if _is_elevated():
        return False, "", ELEVATED_UPDATE_ERROR, 0
    if deadline is None:
        deadline = time.monotonic() + DOWNLOAD_TOTAL_DEADLINE_S
    scheme_error = _check_https(url, UPDATE_ALLOWED_HOSTS)
    if scheme_error:
        return False, "", scheme_error, 0
    if expected_size > MAX_ONLINE_ASSET_BYTES:
        return False, "", "发布包体积超过在线更新上限", 0
    try:
        root = safe_fs.ensure_plain_dir(Path(destination).parent)
        dest = root / Path(destination).name
        existing = None
        try:
            existing = os.lstat(dest)
        except FileNotFoundError:
            existing = None
        if existing is not None and (
            getattr(existing, "st_file_attributes", 0) & 0x400
            or not os.path.isfile(dest)
            or os.path.islink(dest)
        ):
            return False, "", "下载目标不是可安全写入的普通文件", 0
        part = dest.with_name(f".{dest.name}.{secrets.token_hex(6)}.part")
    except (OSError, ValueError) as exc:
        return False, "", f"无法准备更新目录：{exc}", 0
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    digest = hashlib.sha256()
    total = 0
    fd = -1
    try:
        effective_timeout = _remaining_timeout(timeout, deadline, cancel_event)
        with _urlopen(request, timeout=effective_timeout) as response:
            final_url = getattr(response, "geturl", lambda: url)()
            final_error = _check_https(str(final_url), UPDATE_ALLOWED_HOSTS)
            if final_error:
                return False, "", final_error, 0
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = safe_fs.open_no_follow(part, flags, 0o600)
            with os.fdopen(fd, "wb") as stream:
                fd = -1
                while True:
                    _check_cancel(cancel_event)
                    if time.monotonic() > deadline:
                        raise TimeoutError("下载超过总时限，已中止")
                    chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ONLINE_ASSET_BYTES:
                        raise ValueError("下载内容超过在线更新上限")
                    digest.update(chunk)
                    stream.write(chunk)
                    if progress is not None:
                        progress(total, expected_size)
                stream.flush()
                os.fsync(stream.fileno())
        if expected_size and total != expected_size:
            part.unlink(missing_ok=True)
            return False, "", f"下载大小不一致：期望 {expected_size} B，实际 {total} B", total
        safe_fs._check_parent_chain_no_reparse(dest)
        try:
            again = os.lstat(dest)
        except FileNotFoundError:
            again = None
        if again is not None and (
            getattr(again, "st_file_attributes", 0) & 0x400
            or not os.path.isfile(dest)
            or os.path.islink(dest)
        ):
            part.unlink(missing_ok=True)
            return False, "", "下载目标在写入期间变成链接 / 非普通文件", total
        os.replace(part, dest)
        if not safe_fs.is_plain_file_no_reparse(dest):
            with contextlib.suppress(OSError):
                dest.unlink()
            return False, "", "下载完成后目标不是普通文件", total
        return True, digest.hexdigest(), "", total
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        return False, "", f"下载安装包失败：{getattr(exc, 'reason', exc)}", total


def _extract_setup_exe(archive: Path, dest_dir: Path) -> Tuple[Optional[Path], str]:
    try:
        with zipfile.ZipFile(archive) as zf:
            members = [
                item
                for item in zf.infolist()
                if not item.is_dir() and item.filename.casefold().endswith(".exe")
            ]
            if len(members) != 1:
                return None, "安装包压缩结构异常（应只包含一个 Setup.exe）"
            member = members[0]
            base = _safe_asset_name(member.filename)
            if not base.casefold().startswith("ramc"):
                return None, "压缩包内的安装程序名称异常"
            if member.file_size > MAX_ONLINE_ASSET_BYTES:
                return None, "压缩包内安装程序体积超过上限"
            root = safe_fs.ensure_plain_dir(dest_dir)
            target = root / base
            part = target.with_name(f".{target.name}.{secrets.token_hex(6)}.part")
            total = 0
            fd = -1
            try:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
                fd = safe_fs.open_no_follow(part, flags, 0o600)
                with zf.open(member) as source, os.fdopen(fd, "wb") as sink:
                    fd = -1
                    while True:
                        chunk = source.read(DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_ONLINE_ASSET_BYTES:
                            raise ValueError("解压后的安装程序体积超过上限")
                        sink.write(chunk)
                    sink.flush()
                    os.fsync(sink.fileno())
                safe_fs._check_parent_chain_no_reparse(target)
                try:
                    again = os.lstat(target)
                except FileNotFoundError:
                    again = None
                if again is not None and (
                    getattr(again, "st_file_attributes", 0) & 0x400
                    or not os.path.isfile(target)
                    or os.path.islink(target)
                ):
                    raise ValueError("解压目标不是可安全写入的普通文件")
                os.replace(part, target)
                if not safe_fs.is_plain_file_no_reparse(target):
                    raise ValueError("解压完成后目标不是普通文件")
            except BaseException:
                if fd >= 0:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                with contextlib.suppress(OSError):
                    part.unlink(missing_ok=True)
                raise
            return target, ""
    except (zipfile.BadZipFile, OSError, ValueError, safe_fs.SafePathError) as exc:
        return None, f"解压安装包失败：{exc}"


def download_and_prepare(
    info: OnlineUpdateInfo,
    dest_dir: Path,
    *,
    progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = DOWNLOAD_TIMEOUT_S,
    total_deadline: float = DOWNLOAD_TOTAL_DEADLINE_S,
    cancel_event: Optional[threading.Event] = None,
) -> PreparedUpdate:
    """下载发布包、核对 SHA256SUMS.txt 并解出安装程序；不启动安装。"""
    result = PreparedUpdate(version=info.version, release_url=info.release_url)
    deadline = time.monotonic() + max(1.0, float(total_deadline))
    if _is_elevated():
        result.error = ELEVATED_UPDATE_ERROR
        return result
    if not info.can_install:
        result.error = info.error or "没有可安装的在线更新"
        return result
    try:
        name = _safe_asset_name(info.asset_name)
    except ValueError as exc:
        result.error = str(exc)
        return result
    checksums, error = fetch_checksums(
        info.checksum_url, deadline=deadline, cancel_event=cancel_event
    )
    if error:
        result.error = error
        return result
    expected_sha = checksums.get(name.casefold())
    if not expected_sha:
        result.error = f"SHA256SUMS.txt 里没有 {name} 的校验值，已拒绝安装"
        return result
    root = Path(dest_dir)
    try:
        root = safe_fs.ensure_plain_dir(root)
    except (OSError, ValueError) as exc:
        result.error = f"无法创建更新目录：{exc}"
        return result
    archive = root / name
    ok, digest, error, size = download_asset(
        info.asset_url,
        archive,
        expected_size=info.asset_size,
        progress=progress,
        timeout=timeout,
        deadline=deadline,
        cancel_event=cancel_event,
    )
    if not ok:
        result.error = error
        return result
    if digest.lower() != expected_sha.lower():
        with contextlib.suppress(OSError):
            archive.unlink(missing_ok=True)
        result.error = "安装包 SHA-256 与发布页校验清单不一致，已删除下载文件"
        return result
    if info.manifest_url:
        raw_manifest, manifest_error = fetch_release_manifest(
            info.manifest_url, deadline=deadline, cancel_event=cancel_event
        )
        if raw_manifest is None:
            with contextlib.suppress(OSError):
                archive.unlink(missing_ok=True)
            result.manifest_status = "invalid"
            result.error = manifest_error or "下载签名更新清单失败"
            return result
        manifest_path = root / RELEASE_MANIFEST_ASSET
        try:
            safe_fs.write_new_atomic_no_follow(manifest_path, raw_manifest, mode=0o600)
        except (OSError, ValueError) as exc:
            with contextlib.suppress(OSError):
                archive.unlink(missing_ok=True)
            result.manifest_status = "invalid"
            result.error = f"无法保存签名更新清单：{exc}"
            return result
        verified, status, key_id, verify_error = verify_release_manifest(
            manifest_path,
            archive,
            expected_version=info.version,
            asset_name=name,
        )
        if not verified:
            with contextlib.suppress(OSError):
                archive.unlink(missing_ok=True)
            result.manifest_status = "invalid"
            result.signer_key_id = key_id
            result.error = verify_error
            return result
        result.manifest_status = status or "verified"
        result.signer_key_id = key_id
        result.manifest_detail = f"key_id={key_id}"
    else:
        result.manifest_status = "missing"
        result.manifest_detail = "发布页未提供签名更新清单，仅完成 SHA-256 校验"
    installer: Optional[Path] = archive
    if name.casefold().endswith(".zip"):
        installer, error = _extract_setup_exe(archive, root)
        if installer is None:
            result.error = error
            return result
    result.ok = True
    result.installer_path = str(installer)
    result.asset_name = name
    result.sha256 = digest.lower()
    result.size = size
    return result


def _sha256_file_no_follow(path: Path) -> str:
    candidate = safe_fs.absolute_local_path(path)
    fd = safe_fs.open_no_follow(candidate, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    digest = hashlib.sha256()
    try:
        while True:
            chunk = os.read(fd, DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    finally:
        os.close(fd)
    return digest.hexdigest().lower()


def _ps_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def write_install_helper(
    installer_exe: Path,
    install_dir: Path,
    *,
    wait_pid: int,
    expected_sha256: str,
    restart_exe: Optional[Path] = None,
    helper_dir: Path,
    machine: bool = False,
) -> Path:
    """生成等待当前进程退出后静默覆盖安装并重启的 PowerShell 脚本。

    脚本启动安装器前会复算安装器 SHA-256；机器级安装还会通过提权 PowerShell
    先复制到 Program Files 下的管理员专属目录再复核哈希并运行，避免从用户可写
    目录直接提权执行。
    """
    expected = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        raise ValueError("安装器 SHA-256 校验值无效")
    root = safe_fs.ensure_plain_dir(helper_dir)
    log_path = root / "online_update_install.log"
    script_path = root / "apply_online_update.ps1"
    # 先以安全方式创建/校验日志文件，避免预置符号链接把日志写到别处。
    safe_fs.write_new_atomic_no_follow(log_path, b"", mode=0o600)
    restart = (
        Path(restart_exe) if restart_exe is not None else Path(install_dir) / f"{APP_NAME}.exe"
    )
    installer_text = str(Path(installer_exe))
    install_text = str(Path(install_dir))
    restart_text = str(restart)
    log_text = str(log_path)
    lines = [
        "$ErrorActionPreference = 'Stop'",
        f"$log = {_ps_literal(log_text)}",
        "function Write-Log([string]$msg) {",
        "  try { Add-Content -LiteralPath $log -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $msg) -Encoding UTF8 } catch { }",
        "}",
        "try {",
        f"  $waitPid = {int(wait_pid)}",
        "  if ($waitPid -gt 0) {",
        "    $proc = Get-Process -Id $waitPid -ErrorAction SilentlyContinue",
        "    if ($proc) { $proc.WaitForExit(120000) | Out-Null }",
        "  }",
        "  Start-Sleep -Milliseconds 800",
        f"  $installer = {_ps_literal(installer_text)}",
        f"  $installDir = {_ps_literal(install_text)}",
        f"  $restart = {_ps_literal(restart_text)}",
        f"  $expectedSha = {_ps_literal(expected)}",
        "  Write-Log ('installer=' + $installer)",
        "  if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) { Write-Log 'installer missing'; exit 3 }",
        "  $actualSha = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()",
        "  if ($actualSha -ne $expectedSha) { Write-Log ('sha256 mismatch: ' + $actualSha); exit 2 }",
    ]
    if machine:
        try:
            powershell_path = str(upd.trusted_powershell_path())
        except Exception as exc:  # noqa: BLE001
            raise OSError(f"无法定位系统 PowerShell：{exc}") from exc
        admin_script = "\r\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                f"$src = {_ps_literal(installer_text)}",
                f"$installDir = {_ps_literal(install_text)}",
                f"$expectedSha = {_ps_literal(expected)}",
                "$programFiles = [Environment]::GetFolderPath('ProgramFiles')",
                "if (-not $programFiles) { throw 'ProgramFiles not found' }",
                "$dstRoot = Join-Path $programFiles 'RamC\\update\\runtime'",
                "New-Item -ItemType Directory -Path $dstRoot -Force | Out-Null",
                "$dst = Join-Path $dstRoot ('RamC-Setup-' + [guid]::NewGuid().ToString('N') + '.exe')",
                "Copy-Item -LiteralPath $src -Destination $dst -Force",
                "try {",
                "  $actualSha = (Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash.ToLowerInvariant()",
                "  if ($actualSha -ne $expectedSha) { throw 'sha256 mismatch after copy' }",
                "  $logDir = Join-Path $programFiles 'RamC\\Logs'",
                "  New-Item -ItemType Directory -Path $logDir -Force | Out-Null",
                "  $adminLog = Join-Path $logDir 'online_update_install.log'",
                "  $arguments = @('--silent', '--dir', $installDir, '--no-shortcuts', '--log', $adminLog, '--machine')",
                "  $run = Start-Process -FilePath $dst -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden",
                "  exit $run.ExitCode",
                "} finally {",
                "  Remove-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue",
                "}",
            ]
        )
        encoded = __import__("base64").b64encode(admin_script.encode("utf-16le")).decode("ascii")
        lines.extend(
            [
                f"  $elevatedPowerShell = {_ps_literal(powershell_path)}",
                f"  $encoded = {_ps_literal(encoded)}",
                "  $proc = Start-Process -FilePath $elevatedPowerShell -ArgumentList @('-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded) -Verb RunAs -Wait -PassThru -WindowStyle Hidden",
                "  $code = $proc.ExitCode",
                "  Write-Log ('elevated installer exit=' + $code)",
                "  if ($code -ne 0) { exit $code }",
            ]
        )
    else:
        lines.extend(
            [
                "  $arguments = @('--silent', '--dir', $installDir, '--no-shortcuts', '--log', $log)",
                "  $run = Start-Process -FilePath $installer -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden",
                "  Write-Log ('installer exit=' + $run.ExitCode)",
                "  if ($run.ExitCode -ne 0) { exit $run.ExitCode }",
            ]
        )
    lines.extend(
        [
            "  if (Test-Path -LiteralPath $restart -PathType Leaf) {",
            "    Start-Process -FilePath $restart | Out-Null",
            "  }",
            "  exit 0",
            "} catch {",
            "  Write-Log ('error=' + $_.Exception.Message)",
            "  exit 1",
            "}",
        ]
    )
    payload = b"\xef\xbb\xbf" + ("\r\n".join(lines) + "\r\n").encode("utf-8")
    safe_fs.write_new_atomic_no_follow(script_path, payload, mode=0o600)
    return script_path


def launch_install_helper(helper_path: Path) -> Tuple[Optional[int], str]:
    """以隐藏窗口启动安装交接脚本；返回 (pid, error)。"""
    script = Path(helper_path)
    if not safe_fs.is_plain_file_no_reparse(script):
        return None, "安装交接脚本不存在或不是安全普通文件"
    try:
        powershell = str(upd.trusted_powershell_path())
    except Exception as exc:  # noqa: BLE001
        return None, f"无法定位系统 PowerShell：{exc}"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    try:
        proc = subprocess.Popen(
            [
                powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script),
            ],
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        return None, f"启动安装脚本失败：{exc}"
    return int(proc.pid), ""


def apply_prepared_update(
    prepared: PreparedUpdate,
    target_exe: Optional[Path] = None,
    *,
    wait_pid: Optional[int] = None,
    helper_dir: Optional[Path] = None,
    launch: bool = True,
) -> Tuple[Optional[int], str]:
    """校验当前是安装版后，生成并（可选）启动安装交接脚本。

    便携版 / 单文件版 / 源码运行一律拒绝；安装目录必须来自当前 exe。
    """
    if _is_elevated():
        return None, ELEVATED_UPDATE_ERROR
    if not prepared.ok or not prepared.installer_path:
        return None, prepared.error or "没有准备完成的更新"
    expected = str(prepared.sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        return None, "更新安装包缺少有效 SHA-256 校验值，已拒绝安装"
    if target_exe is None:
        target_exe = upd.default_target_exe()
    if target_exe is None:
        return None, "当前为源码运行，请前往 GitHub 发布页下载新版本"
    target = Path(target_exe).expanduser()
    if install_info.detect_build_kind(target) != install_info.BUILD_INSTALLED:
        return None, "便携版 / 单文件版不支持应用内更新，请前往 GitHub 发布页下载新版本"
    install_dir = install_info.install_dir_for(target)
    if install_dir is None:
        return None, "无法定位当前安装目录，请前往 GitHub 发布页下载新版本"
    installer = Path(prepared.installer_path)
    if not safe_fs.is_plain_file_no_reparse(installer):
        return None, "下载的安装程序不存在或不是安全普通文件，请重新下载"
    try:
        actual_sha = _sha256_file_no_follow(installer)
    except (OSError, ValueError) as exc:
        return None, f"无法校验安装程序哈希：{exc}"
    if actual_sha != expected:
        return None, "安装程序 SHA-256 与预期不一致，已拒绝安装，请重新下载"
    root = Path(helper_dir) if helper_dir is not None else installer.parent
    try:
        helper = write_install_helper(
            installer,
            install_dir,
            wait_pid=int(wait_pid if wait_pid is not None else os.getpid()),
            expected_sha256=expected,
            restart_exe=target,
            helper_dir=root,
            machine=install_info.is_machine_install(target),
        )
    except (OSError, ValueError) as exc:
        return None, f"生成安装脚本失败：{exc}"
    if not launch:
        return None, ""
    return launch_install_helper(helper)
