"""admin_view.py - 只读的管理视图摘要（AP90，v0.68.0）。

汇总本机与团队配置，供设置页「企业管理视图」和命令行 ``--admin-view`` /
``--policy-status --json`` 共用同一份数据结构，保证界面与 CLI 口径一致：

- 程序版本；
- 企业策略：来源、组织、最后策略时间、版本、签名 / 信任、受管键及有效值；
- 计划任务兜底：只读探查任务状态（不创建 / 修改 / 删除任务）；
- 团队配置：组织级规则包信任表、规则包分发审计摘要、自定义规则数量；
- 诊断入口：仅本机只读、不上传任何数据。

本模块不发起网络请求、不写任何文件。
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import datadir, rule_pack, schedule_task
from .constants import APP_NAME, APP_VERSION

ADMIN_VIEW_SCHEMA = "ramc/admin-view"
ADMIN_VIEW_VERSION = 1


def _policy_summary(config: Any, pending_change: Any) -> Dict[str, Any]:
    pol = config.policy
    managed: List[Dict[str, Any]] = []
    for key in sorted(pol.settings):
        try:
            effective = config.get(key)
        except Exception:  # noqa: BLE001 - 管理视图不能因单键读取失败整体崩掉
            effective = pol.settings.get(key)
        managed.append(
            {
                "key": key,
                "value": copy.deepcopy(effective),
                "policy_value": copy.deepcopy(pol.settings.get(key)),
                "origin": pol.origins.get(key, ""),
                "origin_label": pol.origin_label(key) or "策略",
            }
        )
    return {
        "path": str(pol.path),
        "configured": bool(pol.exists),
        "active": bool(pol.active),
        "ok": bool(pol.ok),
        "source": pol.source,
        "organization": pol.organization,
        "last_policy_time": pol.updated_at,
        "revision": pol.revision,
        "signature_status": pol.signature_status,
        "signature_detail": pol.signature_detail,
        "signer_key_id": pol.signer_key_id,
        "signature_trusted": bool(pol.signature_trusted),
        "trust_path": str(pol.trust_path),
        "trusted_key_ids": list(pol.trusted_key_ids),
        "trust_error": pol.trust_error,
        "access_denied": bool(pol.access_denied),
        "error": pol.error,
        "warnings": list(pol.warnings),
        "ignored_count": len(pol.ignored),
        "managed_count": len(managed),
        "managed_keys": managed,
        "pending_change": (
            pending_change.public_dict()
            if pending_change is not None and getattr(pending_change, "changed", True)
            else None
        ),
    }


def _schedule_summary(config: Any) -> Dict[str, Any]:
    raw_times = config.get("cleanup.schedule_times", ["09:00"])
    times = list(raw_times) if isinstance(raw_times, (list, tuple)) else []
    return schedule_task.inspect(
        bool(config.get("cleanup.schedule_task_backup", False)),
        times,
        bool(config.get("cleanup.schedule_weekdays_only", False)),
        bool(config.get("cleanup.schedule_enabled", False)),
        bool(config.get("cleanup.schedule_task_backup", False)),
    )


def _team_summary(config: Any) -> Dict[str, Any]:
    org = rule_pack.load_organization_trust()
    log, audit_error = rule_pack.load_audit_log()
    entries = [item for item in (log.get("entries") or []) if isinstance(item, dict)]
    last = entries[-1] if entries else {}
    last_summary: Optional[Dict[str, Any]] = None
    if last:
        last_summary = {
            "timestamp": str(last.get("timestamp") or ""),
            "action": str(last.get("action") or ""),
            "ok": bool(last.get("ok", False)),
            "pack_id": str(last.get("pack_id") or ""),
        }
    try:
        custom_rule_count = len(config.rules)
    except Exception:  # noqa: BLE001
        custom_rule_count = 0
    return {
        "organization_rule_pack_trust": org.public_dict(),
        "audit": {
            "path": str(rule_pack.audit_path()),
            "count": len(entries),
            "error": audit_error,
            "last_event": last_summary,
        },
        "custom_rule_count": custom_rule_count,
    }


def build_admin_view(
    config: Any,
    *,
    app_version: str = APP_VERSION,
    pending_change: Any = None,
) -> Dict[str, Any]:
    """生成只读管理视图快照（不写盘、不联网、不上传）。"""
    if pending_change is None:
        try:
            pending_change = config.check_policy_change()
        except Exception:  # noqa: BLE001 - 变更检测失败时仍输出当前快照
            pending_change = None
    diagnostics = {
        "local_only": True,
        "uploaded": False,
        "diag_pack_command": "RamC --diag-pack",
        "policy_status_command": "RamC --policy-status --json",
        "admin_view_command": "RamC --admin-view --json",
        "data_dir": str(datadir.roaming_root()),
        "log_dir": str(datadir.log_dir()),
        "diag_pack_dir": str(datadir.local_root()),
    }
    return {
        "schema": ADMIN_VIEW_SCHEMA,
        "version": ADMIN_VIEW_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "app": {"name": APP_NAME, "version": app_version},
        "readonly": True,
        "uploaded": False,
        "policy": _policy_summary(config, pending_change),
        "schedule": _schedule_summary(config),
        "team": _team_summary(config),
        "diagnostics": diagnostics,
    }


__all__ = ["ADMIN_VIEW_SCHEMA", "ADMIN_VIEW_VERSION", "build_admin_view"]
