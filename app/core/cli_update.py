"""cli_update.py - C5 更新验证 / 暂存 / 应用 / 回滚 / 信任公钥的 CLI 处理。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import update as upd
from . import update_audit, winpath
from .cli import _emit_json, _out
from .config import APP_NAME, APP_VERSION


def _normalize_cli_file(raw: Any, label: str) -> Tuple[Optional[Path], str]:
    text = winpath.normalize_local_file_path(str(raw)) if raw is not None else ""
    if not text:
        return (
            None,
            f"{label}必须是本地绝对路径的普通文件（拒绝 UNC、设备路径、相对路径、ADS 与重解析点）：{raw}",
        )
    target = Path(text)
    if not winpath.is_plain_regular_file(target):
        return None, f"{label}不存在、不是普通文件或路径包含重解析点：{target}"
    return target, ""


def _normalize_cli_exe(raw: Any, label: str = "目标程序") -> Tuple[Optional[Path], str]:
    text = winpath.normalize_local_exe_path(str(raw)) if raw is not None else ""
    if not text:
        return (
            None,
            f"{label}必须是本地绝对路径的 .exe（拒绝 UNC、设备路径、相对路径、ADS 与重解析点）：{raw}",
        )
    target = Path(text)
    if not winpath.is_plain_regular_file(target):
        return None, f"{label}不存在、不是普通文件或路径包含重解析点：{target}"
    return target, ""


def _preview_payload(preview: upd.UpdatePreview) -> Dict[str, Any]:
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "ok": preview.ok,
        "can_apply": preview.can_apply,
        "is_newer": preview.is_newer,
        "error": preview.error,
        "path": preview.path,
        "manifest_version": preview.version,
        "channel": preview.channel,
        "published_at": preview.published_at,
        "notes": preview.notes,
        "signature_status": preview.signature_status,
        "signature_detail": preview.signature_detail,
        "signer_key_id": preview.signer_key_id,
        "assets": preview.assets,
        "warnings": preview.warnings,
    }


def _resolve_target(values: Dict[str, Any]) -> Tuple[Optional[Path], str]:
    raw = values.get("target_exe")
    if raw:
        return _normalize_cli_exe(raw, "--target-exe")
    try:
        default = upd.default_target_exe()
    except Exception as exc:  # noqa: BLE001
        return None, f"无法定位当前程序路径：{exc}"
    if default is None:
        return None, "未指定 --target-exe，且当前不是打包 exe"
    return _normalize_cli_exe(default, "当前程序路径")


def _print_preview(preview: upd.UpdatePreview, check: Optional[upd.AssetCheck] = None) -> None:
    _out(f"更新清单：{preview.path}")
    if preview.version:
        _out(f"目标版本：{preview.version}（当前 {APP_VERSION}）")
    _out(f"签名状态：{preview.signature_status} - {preview.signature_detail}")
    if preview.signer_key_id:
        _out(f"公钥指纹：{preview.signer_key_id}")
    for item in preview.assets:
        _out(
            f"  - {item['name']}  {item['size']} B  sha256={item['sha256'][:16]}…  [{item['kind']}]"
        )
    if check is not None:
        if check.ok:
            _out(f"资产校验通过：{check.name}（{check.size} B，SHA-256 一致）")
        else:
            _out(f"资产校验失败：{check.error}")
    for warning in preview.warnings:
        _out(f"注意：{warning}")
    if preview.error:
        _out(f"结论：{preview.error}")
    elif preview.can_apply and preview.is_newer:
        _out("结论：清单与签名有效，可手动确认后暂存 / 应用")
    else:
        _out("结论：清单签名有效，但当前无需更新")


def _verify(
    manifest: str, asset: str, json_out: bool
) -> tuple[Optional[upd.UpdatePreview], Optional[upd.AssetCheck], int]:
    if not manifest:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少 --manifest 或清单位置"})
        else:
            _out("参数错误：需要一个更新清单路径")
        return None, None, 2
    manifest_path, manifest_error = _normalize_cli_file(manifest, "--manifest 更新清单")
    if manifest_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": manifest_error})
        else:
            _out(f"参数错误：{manifest_error}")
        return None, None, 2
    asset_path: Optional[Path] = None
    if asset:
        asset_path, asset_error = _normalize_cli_file(asset, "--asset 资产文件")
        if asset_path is None:
            if json_out:
                _emit_json({"app": APP_NAME, "ok": False, "error": asset_error})
            else:
                _out(f"参数错误：{asset_error}")
            return None, None, 2
    preview = upd.load_manifest(manifest_path)
    check: Optional[upd.AssetCheck] = None
    if asset_path is not None:
        check = upd.verify_asset(preview, asset_path) if preview.ok else None
    ok = preview.ok and preview.can_apply and preview.is_newer and (check is None or check.ok)
    code = 0 if ok else 1
    if json_out:
        payload = _preview_payload(preview)
        payload["applicable"] = ok
        if check is not None:
            payload["asset_check"] = {
                "ok": check.ok,
                "error": check.error,
                "name": check.name,
                "path": check.path,
                "sha256": check.sha256,
                "size": check.size,
                "kind": check.kind,
            }
        _emit_json(payload)
    else:
        _print_preview(preview, check)
    return preview, check, code


def run_verify_update(manifest: str, asset: str = "", json_out: bool = False) -> int:
    _, _, code = _verify(manifest, asset, json_out)
    return code


def run_stage_update(manifest: str, asset: str, target: str, json_out: bool = False) -> int:
    if not manifest:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少更新清单路径"})
        else:
            _out("参数错误：需要一个更新清单路径")
        return 2
    if not asset:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少 --asset 资产文件"})
        else:
            _out("参数错误：暂存更新需要 --asset 指定资产文件")
        return 2
    manifest_path, manifest_error = _normalize_cli_file(manifest, "--manifest 更新清单")
    if manifest_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": manifest_error})
        else:
            _out(f"参数错误：{manifest_error}")
        return 2
    asset_path, asset_error = _normalize_cli_file(asset, "--asset 资产文件")
    if asset_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": asset_error})
        else:
            _out(f"参数错误：{asset_error}")
        return 2
    preview = upd.load_manifest(manifest_path)
    check = upd.verify_asset(preview, asset_path) if preview.ok else None
    ok = preview.ok and preview.can_apply and preview.is_newer and check is not None and check.ok
    if not ok:
        if json_out:
            payload = _preview_payload(preview)
            payload["applicable"] = False
            if check is not None:
                payload["asset_check"] = {"ok": check.ok, "error": check.error}
            _emit_json(payload)
        else:
            _print_preview(preview, check)
        return 1
    target_path, target_error = _resolve_target({"target_exe": target} if target else {})
    if target_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": target_error})
        else:
            _out(f"参数错误：{target_error}")
        return 2
    staged, error = upd.stage_update(preview, asset_path, target_path)
    if staged is None:
        update_audit.record_update_event(
            "stage",
            channel=preview.channel,
            status="failed",
            version=preview.version,
            target=str(target_path),
            trigger="cli",
            detail=error or "unknown",
        )
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": error})
        else:
            _out(f"暂存失败：{error}")
        return 1
    update_audit.record_update_event(
        "stage",
        channel=preview.channel,
        status="ok",
        version=staged.version,
        target=str(staged.target),
        trigger="cli",
        detail=str(staged.stage_dir),
    )
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "ok": True,
                "command": "stage_update",
                "version": staged.version,
                "stage_dir": staged.stage_dir,
                "script": staged.script_path,
                "target": staged.target,
                "backup_dir": staged.backup_dir,
                "log_file": staged.log_file,
            }
        )
    else:
        _out(f"已暂存 v{staged.version}：{staged.stage_dir}")
        _out(f"更新脚本：{staged.script_path}")
        _out(f"备份目录：{staged.backup_dir}")
        _out(
            "尚未替换任何文件；确认无误后可用 --apply-update 应用，失败时用 --rollback-update 回滚"
        )
    return 0


def run_apply_update(
    manifest: str, asset: str, target: str, json_out: bool = False, restart: bool = False
) -> int:
    if not asset:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少 --asset 资产文件"})
        else:
            _out("参数错误：应用更新需要 --asset 指定资产文件")
        return 2
    if not manifest:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少更新清单路径"})
        else:
            _out("参数错误：应用更新需要提供更新清单路径")
        return 2
    manifest_path, manifest_error = _normalize_cli_file(manifest, "--manifest 更新清单")
    if manifest_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": manifest_error})
        else:
            _out(f"参数错误：{manifest_error}")
        return 2
    asset_path, asset_error = _normalize_cli_file(asset, "--asset 资产文件")
    if asset_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": asset_error})
        else:
            _out(f"参数错误：{asset_error}")
        return 2
    preview = upd.load_manifest(manifest_path)
    check = upd.verify_asset(preview, asset_path) if preview.ok else None
    ok = preview.ok and preview.can_apply and preview.is_newer and check is not None and check.ok
    if not ok:
        if json_out:
            payload = _preview_payload(preview)
            payload["applicable"] = False
            payload["error"] = preview.error or (check.error if check else "更新不适用")
            _emit_json(payload)
        else:
            _print_preview(preview, check)
        return 1
    target_path, target_error = _resolve_target({"target_exe": target} if target else {})
    if target_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": target_error})
        else:
            _out(f"参数错误：{target_error}")
        return 2
    staged, error = upd.stage_update(preview, asset_path, target_path)
    if staged is None:
        update_audit.record_update_event(
            "stage",
            channel=preview.channel,
            status="failed",
            version=preview.version,
            target=str(target_path),
            trigger="cli",
            detail=error or "unknown",
        )
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": error})
        else:
            _out(f"暂存失败：{error}")
        return 1
    update_audit.record_update_event(
        "stage",
        channel=preview.channel,
        status="ok",
        version=staged.version,
        target=str(staged.target),
        trigger="cli",
        detail=str(staged.stage_dir),
    )
    pid, error = upd.launch_apply(
        staged, wait_pid=os.getpid(), restart_args="--recover" if restart else ""
    )
    if pid is None:
        update_audit.record_update_event(
            "apply",
            channel=staged.channel or preview.channel,
            status="failed",
            version=staged.version,
            target=str(staged.target),
            trigger="cli",
            detail=error or "unknown",
        )
        if json_out:
            _emit_json(
                {"app": APP_NAME, "ok": False, "error": error, "stage_dir": staged.stage_dir}
            )
        else:
            _out(f"启动更新脚本失败：{error}")
            _out(f"已暂存的文件仍在：{staged.stage_dir}")
        return 1
    update_audit.record_update_event(
        "apply",
        channel=staged.channel or preview.channel,
        status="launched",
        version=staged.version,
        target=str(staged.target),
        trigger="cli",
        pid=pid,
    )
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "ok": True,
                "command": "apply_update",
                "version": staged.version,
                "stage_dir": staged.stage_dir,
                "helper_pid": pid,
                "target": staged.target,
                "backup_dir": staged.backup_dir,
                "message": "更新脚本已启动；当前进程退出后替换目标并保留备份",
            }
        )
    else:
        _out(f"已启动更新脚本（PID {pid}）：当前进程退出后替换 {staged.target}")
        _out(f"备份与日志：{staged.backup_dir}")
        _out("更新失败会自动还原；也可手动执行 --rollback-update 恢复上一版")
    return 0


def run_rollback_update(backup: str = "", target: str = "", json_out: bool = False) -> int:
    target_path, target_error = _resolve_target({"target_exe": target} if target else {})
    if target_path is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": target_error})
        else:
            _out(f"参数错误：{target_error}")
        return 2
    backup_path: Optional[Path] = None
    if backup:
        backup_path, backup_error = _normalize_cli_file(backup, "--backup 备份文件")
        if backup_path is None:
            if json_out:
                _emit_json({"app": APP_NAME, "ok": False, "error": backup_error})
            else:
                _out(f"参数错误：{backup_error}")
            return 2
    used, error = upd.rollback_update(target_path, backup_path)
    if used is None:
        update_audit.record_update_event(
            "rollback",
            status="failed",
            target=str(target_path),
            backup=str(backup or ""),
            trigger="cli",
            detail=error or "unknown",
        )
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": error, "target": str(target_path)})
        else:
            _out(f"回滚失败：{error}")
        return 1
    update_audit.record_update_event(
        "rollback",
        status="ok",
        target=str(target_path),
        backup=str(used),
        trigger="cli",
    )
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "ok": True,
                "command": "rollback_update",
                "target": str(target_path),
                "backup_used": str(used),
            }
        )
    else:
        _out(f"已回滚：{used} → {target_path}")
    return 0


def run_check_update(feed: str = "", channel: str = "stable", json_out: bool = False) -> int:
    """AP95：只读检查本地更新源，按通道筛选并验证签名 / 资产；不安装。"""
    from . import update_channel

    result = update_channel.check_feed(feed, channel)
    update_audit.record_check_result(result, trigger="cli")
    ok = result.ok and result.status in {"update_available", "up_to_date"}
    if json_out:
        payload = result.to_payload()
        payload.update(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "check_update",
            }
        )
        _emit_json(payload)
    else:
        _out(f"更新通道：{result.channel}；本地更新源：{result.feed_dir or '未配置'}")
        _out(f"检查结果：{result.status}" + (f"（{result.error}）" if result.error else ""))
        _out(
            f"资源消耗：已校验 {result.bytes_verified} B，耗时 {result.elapsed_ms} ms"
            + ("（已超出资源预算并停止）" if result.budget_exceeded else "")
        )
        if result.preview is not None:
            _out(
                f"候选版本：{result.preview.version}（清单通道 {result.preview.channel}，"
                f"当前 {APP_VERSION}）"
            )
            _out(f"签名状态：{result.preview.signature_status} - {result.preview.signature_detail}")
            if result.preview.notes:
                _out(f"更新说明：{result.preview.notes}")
            if result.asset_path:
                _out(f"资产：{result.asset_path}")
        if result.budget_exceeded:
            _out("结论：更新检查超出资源预算，已停止并拒绝安装")
        elif result.can_install:
            _out("结论：已通过验签与资产校验，可用 --stage-update / --apply-update 明确确认后安装")
        elif result.status == "update_available":
            _out("结论：候选未通过完整校验，拒绝安装")
        for item in result.rejections:
            _out(f"  - 拒绝 {item['manifest']} [{item['status']}]：{item['detail']}")
    return 0 if ok else 1


def run_trust_update_key(key_path: str, json_out: bool = False) -> int:
    if not key_path:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": "缺少公钥文件路径"})
        else:
            _out("参数错误：--trust-update-key 需要一个公钥 JSON 文件路径")
        return 2
    key_file, key_file_error = _normalize_cli_file(key_path, "--trust-update-key 公钥文件")
    if key_file is None:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": key_file_error})
        else:
            _out(f"参数错误：{key_file_error}")
        return 2
    try:
        key = upd.import_public_key_file(key_file)
    except upd.UpdateError as exc:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": str(exc)})
        else:
            _out(f"读取公钥失败：{exc}")
        return 1
    key_id, error = upd.trust_key(key, str(key.get("label") or ""))
    if error or not key_id:
        if json_out:
            _emit_json({"app": APP_NAME, "ok": False, "error": error or "写入失败"})
        else:
            _out(f"信任公钥失败：{error}")
        return 1
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "ok": True,
                "command": "trust_update_key",
                "key_id": key_id,
                "label": key.get("label") or "",
                "trust_file": str(upd.trusted_keys_path()),
            }
        )
    else:
        _out(f"已信任更新公钥：{key_id}")
        _out(f"信任表：{upd.trusted_keys_path()}")
    return 0
