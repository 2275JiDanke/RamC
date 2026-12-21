"""update_channel.py - 离线更新通道、自动检查开关与验签后暂存（AP95）。

边界：
  - 不联网下载、不静默安装；「自动更新」开启后只扫描用户指定的本地更新源目录
    并提示可用更新，安装 / 暂存仍需用户明确操作；
  - 只有签名有效且公钥在本机信任表（`valid_trusted`）的清单才可能成为可安装候选；
    未签名、签名无效、公钥未受信任、通道不匹配、版本不更高、资产哈希不一致的包
    一律拒绝，`can_install` 保持 False；
  - 更新源目录只扫描顶层 `.json` 清单（有界数量，拒绝链接 / 重解析点）。
"""

from __future__ import annotations

import math
import os
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import update as upd

CHANNELS = ("stable", "beta")
MAX_FEED_MANIFESTS = 32
MAX_FEED_ENTRIES = 256
DEFAULT_MAX_CANDIDATES_VERIFIED = 1
DEFAULT_MAX_BYTES_VERIFIED = 1024 * 1024 * 1024
DEFAULT_DEADLINE_S = 10.0
BUDGET_ERROR = "更新检查超出资源预算，已停止并拒绝安装"
CHANNEL_ERROR = "更新通道不受支持（仅支持 stable / beta）"


def normalize_channel(value: Any) -> str:
    text = str(value or "stable").strip().lower()
    if text not in CHANNELS:
        raise upd.UpdateError(CHANNEL_ERROR)
    return text


def channel_allows(selected: str, manifest_channel: str) -> bool:
    """stable 只接收 stable；beta 同时接收 stable 与 beta。"""
    try:
        chosen = normalize_channel(selected)
    except upd.UpdateError:
        return False
    manifest = str(manifest_channel or "").strip().lower()
    if chosen == "stable":
        return manifest == "stable"
    return manifest in CHANNELS


def _is_link_like(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _is_local_absolute(root: Path) -> bool:
    """只接受本机绝对路径；拒绝 UNC、设备命名空间与依赖当前目录的相对路径。"""
    text = str(root)
    if text.startswith(("\\\\", "//")):
        return False
    return root.is_absolute()


def _pick_asset(preview: upd.UpdatePreview) -> Optional[Dict[str, Any]]:
    """优先选 exe，其次 portable / setup；同一清单里所有资产都已在 load 时校验结构。"""
    priority = {"exe": 0, "portable": 1, "setup": 2, "source": 3, "other": 4}
    ordered = sorted(
        preview.assets,
        key=lambda item: (priority.get(str(item.get("kind") or ""), 9), str(item.get("name") or "")),
    )
    return ordered[0] if ordered else None


@dataclass
class UpdateFeedResult:
    ok: bool = False
    status: str = ""
    channel: str = "stable"
    feed_dir: str = ""
    error: str = ""
    preview: Optional[upd.UpdatePreview] = None
    manifest_path: str = ""
    asset_path: str = ""
    asset_check: Optional[upd.AssetCheck] = None
    checked: int = 0
    rejections: List[Dict[str, str]] = field(default_factory=list)
    bytes_verified: int = 0
    elapsed_ms: int = 0
    budget_exceeded: bool = False

    @property
    def can_install(self) -> bool:
        return (
            self.ok
            and not self.budget_exceeded
            and self.status == "update_available"
            and self.preview is not None
            and self.preview.can_apply
            and self.preview.is_newer
            and channel_allows(self.channel, self.preview.channel)
            and self.asset_check is not None
            and self.asset_check.ok
        )

    def to_payload(self) -> Dict[str, Any]:
        preview = self.preview
        return {
            "ok": self.ok,
            "status": self.status,
            "channel": self.channel,
            "feed_dir": self.feed_dir,
            "error": self.error,
            "can_install": self.can_install,
            "checked": self.checked,
            "bytes_verified": int(self.bytes_verified),
            "elapsed_ms": int(self.elapsed_ms),
            "budget_exceeded": bool(self.budget_exceeded),
            "manifest_path": self.manifest_path,
            "asset_path": self.asset_path,
            "manifest_version": preview.version if preview else "",
            "manifest_channel": preview.channel if preview else "",
            "published_at": preview.published_at if preview else "",
            "notes": preview.notes if preview else "",
            "signature_status": preview.signature_status if preview else "",
            "signature_detail": preview.signature_detail if preview else "",
            "signer_key_id": preview.signer_key_id if preview else "",
            "asset_ok": bool(self.asset_check and self.asset_check.ok),
            "rejections": list(self.rejections),
        }


def _rejection_status(preview: upd.UpdatePreview) -> str:
    if preview.signature_status == "unsigned":
        return "unsigned"
    if preview.signature_status == "invalid":
        return "invalid_signature"
    if preview.signature_status == "valid_untrusted":
        return "untrusted_signer"
    if not preview.error:
        return "not_applicable"
    if "不存在" in preview.error:
        return "missing_manifest"
    return "invalid_manifest"


def _budget_int(value: Any, default: int, upper: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(0, min(number, upper))


def _budget_seconds(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    return max(0.0, number)


def _elapsed(result: UpdateFeedResult, started: float) -> UpdateFeedResult:
    result.elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
    return result


def check_feed(
    feed_dir: Any,
    channel: str = "stable",
    *,
    trust_path: Optional[Path] = None,
    max_candidates_verified: int = DEFAULT_MAX_CANDIDATES_VERIFIED,
    max_bytes_verified: int = DEFAULT_MAX_BYTES_VERIFIED,
    deadline_s: float = DEFAULT_DEADLINE_S,
) -> UpdateFeedResult:
    """只读检查本地更新源；绝不写盘、绝不暂存或安装。

    AP96 资源预算：
      - 只解析 / 验签筛选候选，按版本号降序排列后再校验资产；
      - 默认只校验最高版本候选，且累计字节 / 总耗时 / 候选验证数均有硬上限；
      - 超预算时返回 budget_exceeded，不产生可安装的部分结果。
    """
    started = time.monotonic()
    candidates_limit = _budget_int(
        max_candidates_verified, DEFAULT_MAX_CANDIDATES_VERIFIED, MAX_FEED_MANIFESTS
    )
    bytes_limit = _budget_int(
        max_bytes_verified, DEFAULT_MAX_BYTES_VERIFIED, upd.MAX_ASSET_BYTES
    )
    deadline = _budget_seconds(deadline_s, DEFAULT_DEADLINE_S)
    result = UpdateFeedResult(channel=str(channel or "stable"), feed_dir=str(feed_dir or ""))
    try:
        result.channel = normalize_channel(channel)
    except upd.UpdateError as exc:
        result.status = "invalid_channel"
        result.error = str(exc)
        return _elapsed(result, started)
    raw_dir = str(feed_dir or "").strip()
    if not raw_dir:
        result.status = "disabled"
        result.error = "未配置本地更新源目录"
        return _elapsed(result, started)
    root = Path(raw_dir).expanduser()
    result.feed_dir = str(root)
    if not _is_local_absolute(root):
        result.status = "invalid_feed"
        result.error = "更新源必须是本地绝对路径（不支持网络共享、设备路径或相对路径）"
        return _elapsed(result, started)
    elevated_error = upd.validate_elevated_feed_dir(root)
    if elevated_error:
        result.status = "invalid_feed"
        result.error = elevated_error
        return _elapsed(result, started)
    if _is_link_like(root):
        result.status = "no_feed"
        result.error = "更新源目录是链接或重解析点，已拒绝"
        return _elapsed(result, started)
    if not root.is_dir():
        result.status = "no_feed"
        result.error = f"更新源目录不存在：{root}"
        return _elapsed(result, started)

    entries: List[Path] = []
    try:
        with os.scandir(root) as iterator:
            for entry in iterator:
                entries.append(Path(entry.path))
                if len(entries) > MAX_FEED_ENTRIES:
                    result.status = "invalid_feed"
                    result.error = f"更新源目录条目过多（上限 {MAX_FEED_ENTRIES}）"
                    return _elapsed(result, started)
    except OSError as exc:
        result.status = "no_feed"
        result.error = f"无法读取更新源目录：{exc}"
        return _elapsed(result, started)
    manifests = sorted(
        (
            item
            for item in entries
            if item.suffix.lower() == ".json"
            and not _is_link_like(item)
            and item.is_file()
        ),
        key=lambda item: item.name,
    )
    if len(manifests) > MAX_FEED_MANIFESTS:
        result.status = "invalid_feed"
        result.error = f"更新清单过多（上限 {MAX_FEED_MANIFESTS}）"
        return _elapsed(result, started)
    if not manifests:
        result.status = "no_feed"
        result.error = "更新源目录里没有签名清单（*.json）"
        return _elapsed(result, started)

    # 第一阶段：只读解析、验签、通道与版本筛选，不读取任何资产内容。
    candidates: List[Tuple[Tuple[int, int, int], str, upd.UpdatePreview, Path, Dict[str, Any]]] = []
    for manifest in manifests:
        result.checked += 1
        preview = upd.load_manifest(manifest, trust_path)
        if not preview.ok:
            result.rejections.append(
                {
                    "manifest": manifest.name,
                    "status": _rejection_status(preview),
                    "detail": preview.error or preview.signature_detail,
                }
            )
            continue
        if not preview.can_apply:
            result.rejections.append(
                {
                    "manifest": manifest.name,
                    "status": "untrusted_signer",
                    "detail": preview.signature_detail or "签名公钥未受信任",
                }
            )
            continue
        if not channel_allows(result.channel, preview.channel):
            result.rejections.append(
                {
                    "manifest": manifest.name,
                    "status": "channel_mismatch",
                    "detail": f"清单通道 {preview.channel} 不在所选通道 {result.channel} 的接收范围",
                }
            )
            continue
        if not preview.is_newer:
            result.rejections.append(
                {
                    "manifest": manifest.name,
                    "status": "not_newer",
                    "detail": f"清单版本 {preview.version} 不高于当前版本 {upd.APP_VERSION}",
                }
            )
            continue
        asset = _pick_asset(preview)
        if asset is None:
            result.rejections.append(
                {"manifest": manifest.name, "status": "asset_invalid", "detail": "清单没有可用资产"}
            )
            continue
        try:
            key = upd.parse_version(preview.version)
        except upd.UpdateError as exc:
            result.rejections.append(
                {"manifest": manifest.name, "status": "invalid_manifest", "detail": str(exc)}
            )
            continue
        candidates.append((key, manifest.name, preview, root / str(asset["name"]), asset))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

    def mark_budget(manifest_name: str, detail: str) -> UpdateFeedResult:
        result.budget_exceeded = True
        result.ok = False
        result.status = "budget_exceeded"
        result.error = BUDGET_ERROR
        result.preview = None
        result.asset_path = ""
        result.asset_check = None
        result.rejections.append(
            {"manifest": manifest_name, "status": "budget_exceeded", "detail": detail}
        )
        return _elapsed(result, started)

    # 第二阶段：只对按版本号降序排列的候选校验资产，并严格记账预算。
    verified_candidates = 0
    for _key, manifest_name, preview, asset_path, asset in candidates:
        if time.monotonic() - started >= deadline:
            return mark_budget(
                manifest_name, f"更新检查超出总耗时预算（{deadline:g} 秒）"
            )
        if verified_candidates >= candidates_limit:
            return mark_budget(
                manifest_name,
                f"已达到验证候选数上限（{candidates_limit}），未继续验证剩余候选",
            )
        if _is_link_like(asset_path):
            result.rejections.append(
                {
                    "manifest": manifest_name,
                    "status": "asset_invalid",
                    "detail": f"资产 {asset['name']} 是链接或重解析点",
                }
            )
            continue
        expected_size = int(asset["size"])
        if result.bytes_verified + expected_size > bytes_limit:
            return mark_budget(
                manifest_name, f"累计校验字节超出预算（上限 {bytes_limit} B）"
            )
        verified_candidates += 1
        try:
            with upd.verify_deadline(started + deadline):
                check = upd.verify_asset(preview, asset_path, str(asset["name"]))
        except Exception as exc:  # noqa: BLE001 - 单候选校验异常不影响预算结论
            result.rejections.append(
                {
                    "manifest": manifest_name,
                    "status": "asset_invalid",
                    "detail": f"资产校验异常：{exc}",
                }
            )
            continue
        read_bytes = int(getattr(check, "bytes_read", 0) or 0)
        result.bytes_verified += max(expected_size if read_bytes <= 0 else read_bytes, 0)
        if getattr(check, "budget_exceeded", False):
            return mark_budget(manifest_name, "资产校验超出总耗时预算，已中止")
        if time.monotonic() - started >= deadline:
            return mark_budget(
                manifest_name, f"更新检查超出总耗时预算（{deadline:g} 秒）"
            )
        if not check.ok:
            result.rejections.append(
                {
                    "manifest": manifest_name,
                    "status": "asset_invalid",
                    "detail": check.error or "资产校验失败",
                }
            )
            continue
        result.ok = True
        result.status = "update_available"
        result.preview = preview
        result.manifest_path = str(root / manifest_name)
        result.asset_path = str(asset_path)
        result.asset_check = check
        return _elapsed(result, started)

    statuses = [item["status"] for item in result.rejections]
    if not statuses or all(status == "not_newer" for status in statuses):
        result.status = "up_to_date"
        result.ok = True
        result.error = ""
    elif any(status in {"unsigned", "invalid_signature"} for status in statuses):
        result.status = "invalid_signature"
        result.error = "更新源里的清单未签名或验签失败，拒绝安装"
    elif "untrusted_signer" in statuses:
        result.status = "untrusted_signer"
        result.error = "清单签名公钥未受信任，拒绝安装"
    elif "asset_invalid" in statuses:
        result.status = "asset_invalid"
        result.error = "更新资产缺失、过大或哈希不一致，拒绝安装"
    elif "channel_mismatch" in statuses:
        result.status = "channel_mismatch"
        result.error = "更新源没有匹配当前通道的版本"
    else:
        result.status = "invalid_manifest"
        result.error = "更新源没有可用的签名清单"
    return _elapsed(result, started)


def stage_from_result(
    result: UpdateFeedResult,
    target_exe: Path,
    *,
    updates_dir: Optional[Path] = None,
) -> Tuple[Optional[upd.StagedUpdate], str]:
    """把已验签的更新候选暂存到磁盘（仍不替换 exe）。"""
    if result.preview is None or not result.can_install:
        return None, result.error or "更新源没有通过验签且可安装的包"
    return upd.stage_update(
        result.preview,
        Path(result.asset_path),
        Path(target_exe),
        updates_dir=updates_dir,
        asset_name=Path(result.asset_path).name,
    )


def auto_check_enabled(config: Any) -> bool:
    """开启自动检查且存在可用更新来源（本地更新源或已配置 GitHub 仓库）。"""
    try:
        if not bool(config.get("update.auto_update", False)):
            return False
        if str(config.get("update.feed_dir", "") or "").strip():
            return True
    except Exception:
        return False
    try:
        from . import project_links

        return project_links.repo_configured()
    except Exception:
        return False


def rollback_from_backup(
    target_exe: Path, backup_dir: Optional[Path] = None
) -> Tuple[Optional[Path], str]:
    """回滚入口：复用 update.rollback_update 的最新备份替换。"""
    return upd.rollback_update(Path(target_exe), backup_dir=backup_dir)