"""mcp_service.py - 本地 stdio MCP Server 的只读/写工具实现（beta0.0.15 AP-180）。

安全边界：
- 不联网、不监听端口、不执行任意命令、不读写任意文件、不按裸 PID 结束进程；
- 写工具仅在 ``integrations.mcp_allow_control=true`` 时放行，只做 L1 进程工作集
  整理或把已存在规则/进程设为守护目标，并遵守清理跳过名单、保护进程名单、
  前台进程、场景避让、电池策略与性能守护目标保护；
- 工具返回只包含结构化摘要（进程名、PID、内存与原因码），不回传命令行、
  可执行文件路径或用户文件内容；
- 每次工具调用（包括被拒绝）都尽量写入本地审计日志。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

import psutil

from . import mcp_audit, onboarding, scene_policy
from . import memory as memory_mod
from . import presence as presence_mod
from .config import Config
from .constants import APP_NAME, APP_VERSION
from .eco import foreground_pids as _eco_foreground_pids
from .memory_guard import GuardConfig
from .scanner import AgentScanner, AgentStatus

MAX_TOOL_NAME = 64
MAX_ARG_TEXT = 128
MAX_PLAYLOAD_ERRORS = 10

READ_ONLY_TOOLS = (
    "ramc_get_status",
    "ramc_list_managed_apps",
    "ramc_explain_process",
    "ramc_preview_cleanup",
    "ramc_get_guard_status",
)
CONTROL_TOOLS = (
    "ramc_trim_background",
    "ramc_set_focus_target",
)
ALL_TOOLS = READ_ONLY_TOOLS + CONTROL_TOOLS

_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_CONTROL_ANNOTATIONS = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}


def _clip(value: Any, limit: int = MAX_ARG_TEXT) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _foreground_pids() -> set[int]:
    try:
        return set(_eco_foreground_pids() or ())
    except Exception:  # noqa: BLE001
        return set()


def _audit(config: Config, tool: str, *, allowed: bool, status: str, detail: str = "") -> bool:
    return (
        mcp_audit.record_mcp_event(
            tool,
            allowed=allowed,
            status=status,
            detail=detail,
            path=mcp_audit.audit_path_for(config),
        )
        is not None
    )


def _integration_flags(config: Config) -> Dict[str, bool]:
    try:
        enabled = bool(config.get("integrations.mcp_enabled", False))
    except Exception:  # noqa: BLE001
        enabled = False
    try:
        allow_control = bool(config.get("integrations.mcp_allow_control", False))
    except Exception:  # noqa: BLE001
        allow_control = False
    return {"enabled": enabled, "allow_control": allow_control}


def _guard_config(config: Config) -> GuardConfig:
    try:
        raw = config.section("guard")
    except Exception:  # noqa: BLE001
        raw = {}
    return GuardConfig.from_dict(raw if isinstance(raw, dict) else {})


def _rules_by_id(config: Config) -> Dict[str, Dict[str, Any]]:
    try:
        return {str(rule.get("id", "")): rule for rule in config.rules}
    except Exception:  # noqa: BLE001
        return {}


def _cleanup_options(config: Config) -> Dict[str, Any]:
    try:
        raw = config.section("cleanup")
    except Exception:  # noqa: BLE001
        raw = {}
    return memory_mod.normalize_cleanup_options(raw if isinstance(raw, dict) else {})


def _scan_statuses(config: Config) -> Tuple[AgentScanner, List[AgentStatus]]:
    scanner = AgentScanner(config)
    statuses = scanner.scan(config.enabled_rules())
    return scanner, statuses


def _candidate_plan(config: Config) -> Dict[str, Any]:
    """扫描并计算「若现在执行安全 L1 清理」的候选与跳过原因（不执行清理）。"""
    scanner, statuses = _scan_statuses(config)
    del scanner
    options = _cleanup_options(config)
    min_mb = float(options.get("min_process_memory_mb", 50) or 0)
    skip_ids = {str(item).strip().lower() for item in config.cleanup_skip_ids()}
    blocked_names = memory_mod.protected_names(options.get("protected_process_names", []))
    guard = _guard_config(config)
    guard_targets = {str(item).strip().lower() for item in guard.target_rule_ids}
    fg_pids = _foreground_pids()

    candidates: List[Dict[str, Any]] = []
    skipped: Dict[str, int] = {}
    skipped_memory_mb = 0.0

    def skip(reason: str, mem_mb: float = 0.0) -> None:
        nonlocal skipped_memory_mb
        skipped[reason] = skipped.get(reason, 0) + 1
        skipped_memory_mb += max(0.0, float(mem_mb or 0.0))

    for status in statuses:
        rule_id = str(status.rule_id or "")
        rule_key = rule_id.strip().lower()
        if rule_key in skip_ids:
            skip("cleanup_skip_list", status.total_memory_mb)
            continue
        if rule_key in guard_targets:
            skip("guard_target", status.total_memory_mb)
            continue
        if not status.running:
            continue
        for proc in status.processes or ():
            mem = float(getattr(proc, "memory_mb", 0.0) or 0.0)
            if not bool(getattr(proc, "can_clean", False)):
                skip("keep_hint", mem)
                continue
            name_l = str(getattr(proc, "name", "") or "").strip().lower()
            if name_l in blocked_names:
                skip("protected_process", mem)
                continue
            if int(getattr(proc, "pid", 0) or 0) in fg_pids:
                skip("foreground", mem)
                continue
            if mem < min_mb:
                skip("below_min_memory", mem)
                continue
            if float(getattr(proc, "create_time", 0.0) or 0.0) <= 0:
                skip("missing_identity", mem)
                continue
            candidates.append(
                {
                    "pid": int(proc.pid),
                    "name": _clip(proc.name, 80),
                    "rule_id": _clip(rule_id, 64),
                    "rule_name": _clip(status.name, 80),
                    "memory_mb": round(mem, 1),
                    "create_time": float(proc.create_time),
                }
            )
    candidates.sort(key=lambda item: (-float(item["memory_mb"]), int(item["pid"])))
    return {
        "candidates": candidates,
        "skipped": skipped,
        "skipped_memory_mb": round(skipped_memory_mb, 1),
        "min_memory_mb": int(min_mb),
        "foreground_pids_count": len(fg_pids),
        "guard_target_ids": sorted(guard_targets),
        "skip_rule_ids_count": len(skip_ids),
        "options": options,
    }


def get_status(config: Config) -> Dict[str, Any]:
    """只读：系统内存、RamC 自身占用、守护与 MCP 集成状态（不扫描）。"""
    vm = psutil.virtual_memory()
    ramc_mb = 0.0
    try:
        ramc_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001
        ramc_mb = 0.0
    flags = _integration_flags(config)
    guard = _guard_config(config)
    armed = None
    try:
        armed = scene_policy.armed_state(config)
    except Exception:  # noqa: BLE001
        armed = None
    scene_gaming = isinstance(armed, dict) and str(armed.get("kind", "")) == "gaming"
    effective_guard = bool(
        guard.enabled or (guard.link_gaming_scene and guard.target_rule_ids and scene_gaming)
    )
    return {
        "ok": True,
        "code": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "memory": {
            "total_mb": round(vm.total / (1024 * 1024), 1),
            "available_mb": round(vm.available / (1024 * 1024), 1),
            "used_mb": round((vm.total - vm.available) / (1024 * 1024), 1),
            "used_percent": round(float(vm.percent), 1),
        },
        "ramc": {
            "pid": int(psutil.Process().pid),
            "working_set_mb": ramc_mb,
        },
        "guard": {
            "enabled": effective_guard,
            "mode": guard.mode,
            "target_count": len(guard.target_rule_ids),
            "global_cap_enabled": bool(guard.global_cap_enabled),
            "global_cap_mb": int(guard.global_cap_mb),
        },
        "integration": {
            "mcp_enabled": flags["enabled"],
            "allow_control": flags["allow_control"],
            "mode": "read_write" if flags["allow_control"] else "read_only",
        },
        "capabilities": {
            "read_only_tools": list(READ_ONLY_TOOLS),
            "control_tools": list(CONTROL_TOOLS),
            "control_allowed": bool(flags["enabled"] and flags["allow_control"]),
        },
    }


def list_managed_apps(
    config: Config,
    *,
    running_only: bool = False,
    category: str = "",
) -> Dict[str, Any]:
    """只读：列出受管应用（规则）及当前运行占用。"""
    if not isinstance(running_only, bool):
        return {"ok": False, "code": "invalid_arguments", "message": "running_only must be boolean"}
    if not isinstance(category, str):
        return {"ok": False, "code": "invalid_arguments", "message": "category must be a string"}
    category = category.strip().lower()
    if len(category) > 48:
        return {"ok": False, "code": "invalid_arguments", "message": "category is too long"}
    scanner, statuses = _scan_statuses(config)
    del scanner
    guard = _guard_config(config)
    guard_targets = {str(item).strip().lower() for item in guard.target_rule_ids}
    apps: List[Dict[str, Any]] = []
    for status in statuses:
        if running_only and not status.running:
            continue
        cat = str(status.category or "other")
        if category and cat.lower() != category:
            continue
        apps.append(
            {
                "rule_id": _clip(status.rule_id, 64),
                "name": _clip(status.name, 80),
                "category": _clip(cat, 32),
                "running": bool(status.running),
                "process_count": int(status.process_count),
                "working_set_mb": round(float(status.total_memory_mb), 1),
                "private_mb": round(float(status.total_private_mb), 1),
                "auto_trim": bool(status.auto_trim),
                "auto_trim_allowed": bool(status.auto_trim_allowed),
                "guard_target": str(status.rule_id).strip().lower() in guard_targets,
            }
        )
    apps.sort(key=lambda item: (not item["running"], -float(item["working_set_mb"]), item["name"]))
    return {
        "ok": True,
        "code": "ok",
        "count": len(apps),
        "running_count": sum(1 for item in apps if item["running"]),
        "apps": apps[:200],
    }


def _sample_to_dict(
    config: Config,
    *,
    pid: int = 0,
    name: str = "",
    rule_id: str = "",
    rule_name: str = "",
    category: str = "",
    memory_mb: float = 0.0,
    private_mb: float = 0.0,
    cpu_percent: float = 0.0,
    can_clean: bool = True,
    keep_hint: str = "",
    matched: bool = False,
    exists: bool = True,
) -> Dict[str, Any]:
    options = _cleanup_options(config)
    blocked_names = memory_mod.protected_names(options.get("protected_process_names", []))
    guard = _guard_config(config)
    guard_target = rule_id.strip().lower() in {
        str(item).strip().lower() for item in guard.target_rule_ids
    }
    skip_listed = rule_id.strip().lower() in {
        str(item).strip().lower() for item in config.cleanup_skip_ids()
    }
    protected = name.strip().lower() in blocked_names
    foreground = pid in _foreground_pids() if pid > 0 else False
    reasons: List[str] = []
    if not exists:
        reasons.append("process_not_found")
    elif not matched:
        reasons.append("no_matching_rule")
    else:
        reasons.append("matched_rule")
    if matched and skip_listed:
        reasons.append("cleanup_skip_list")
    if matched and guard_target:
        reasons.append("guard_target")
    if protected:
        reasons.append("protected_process")
    if foreground:
        reasons.append("foreground")
    if exists and not can_clean:
        reasons.append("keep_hint")
    if exists and matched and guard_target and not protected and not foreground and not skip_listed:
        reasons.append("protected_by_guard")
    if not exists:
        summary = "Process not found."
    elif not matched:
        summary = "Process has no matching managed-app rule; RamC will not clean it automatically."
    else:
        summary = "Process belongs to a managed app."
    return {
        "ok": True,
        "code": "ok" if exists else "not_found",
        "found": bool(exists),
        "pid": int(pid),
        "name": _clip(name, 80),
        "managed": bool(matched),
        "rule_id": _clip(rule_id, 64),
        "rule_name": _clip(rule_name, 80),
        "category": _clip(category, 32),
        "memory_mb": round(float(memory_mb), 1),
        "private_mb": round(float(private_mb), 1),
        "cpu_percent": round(float(cpu_percent), 1),
        "can_clean": bool(can_clean),
        "keep_reason": _clip(keep_hint, 120),
        "cleanup_skip_listed": bool(matched and skip_listed),
        "guard_target": bool(matched and guard_target),
        "protected_process": bool(protected),
        "foreground": bool(foreground),
        "reasons": reasons,
        "explanation": summary,
    }


def explain_process(
    config: Config,
    *,
    pid: Optional[int] = None,
    name: str = "",
) -> Dict[str, Any]:
    """只读：解释某个 PID / 进程名为什么归属、是否建议清理或被保护。"""
    has_pid = pid is not None
    if not has_pid and not (isinstance(name, str) and name.strip()):
        return {
            "ok": False,
            "code": "invalid_arguments",
            "message": "Provide either pid or name.",
        }
    if has_pid:
        try:
            pid_value = int(pid)  # type: ignore[arg-type]
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "code": "invalid_arguments", "message": "pid must be an integer"}
        if pid_value <= 0 or pid_value > 4194304:
            return {"ok": False, "code": "invalid_arguments", "message": "pid out of range"}
        target_name = ""
    else:
        if not isinstance(name, str) or len(name.strip()) > MAX_ARG_TEXT:
            return {"ok": False, "code": "invalid_arguments", "message": "name is invalid"}
        target_name = _clip(name, MAX_ARG_TEXT).lower()
        pid_value = 0

    scanner, statuses = _scan_statuses(config)
    matched_by_pid: Dict[int, Tuple[AgentStatus, Any]] = {}
    matched_rule: Optional[AgentStatus] = None
    fallback_rule: Optional[AgentStatus] = None
    for status in statuses:
        proc_names = {str(proc.name).strip().lower() for proc in (status.processes or ())}
        if target_name and target_name in (str(status.rule_id).lower(), str(status.name).lower()):
            matched_rule = status
        elif target_name and target_name in proc_names and fallback_rule is None:
            fallback_rule = status
        for proc in status.processes or ():
            matched_by_pid[int(proc.pid)] = (status, proc)
    if matched_rule is None:
        matched_rule = fallback_rule
    if has_pid:
        item = matched_by_pid.get(pid_value)
        if item is not None:
            status, proc = item
            return _sample_to_dict(
                config,
                pid=proc.pid,
                name=proc.name,
                rule_id=status.rule_id,
                rule_name=status.name,
                category=status.category,
                memory_mb=proc.memory_mb,
                private_mb=proc.private_mb,
                cpu_percent=proc.cpu_percent,
                can_clean=proc.can_clean,
                keep_hint=proc.keep_hint,
                matched=True,
            )
        sample = next(
            (s for s in scanner.last_process_samples if int(s.pid) == pid_value),
            None,
        )
        if sample is not None:
            return _sample_to_dict(
                config,
                pid=sample.pid,
                name=sample.name,
                rule_id=sample.rule_id,
                memory_mb=sample.memory_mb,
                private_mb=sample.private_mb,
                can_clean=sample.can_clean,
                keep_hint=sample.keep_hint,
                matched=bool(sample.rule_id),
                category=sample.category,
                exists=True,
            )
        try:
            live_proc = psutil.Process(pid_value)
            with live_proc.oneshot():
                mem_info = live_proc.memory_info()
                return _sample_to_dict(
                    config,
                    pid=live_proc.pid,
                    name=live_proc.name(),
                    memory_mb=mem_info.rss / (1024 * 1024),
                    private_mb=getattr(mem_info, "private", 0) / (1024 * 1024),
                    can_clean=True,
                    matched=False,
                    exists=True,
                )
        except Exception:  # noqa: BLE001
            return _sample_to_dict(config, pid=pid_value, exists=False)

    # 按名称解释：优先精确规则 id/规则名/进程名，否则取未归属进程样本
    if matched_rule is not None and matched_rule.processes:
        proc = max(matched_rule.processes, key=lambda item: float(item.memory_mb or 0.0))
        return _sample_to_dict(
            config,
            pid=proc.pid,
            name=proc.name,
            rule_id=matched_rule.rule_id,
            rule_name=matched_rule.name,
            category=matched_rule.category,
            memory_mb=proc.memory_mb,
            private_mb=proc.private_mb,
            cpu_percent=proc.cpu_percent,
            can_clean=proc.can_clean,
            keep_hint=proc.keep_hint,
            matched=True,
        )
    if matched_rule is not None:
        return _sample_to_dict(
            config,
            name=matched_rule.name,
            rule_id=matched_rule.rule_id,
            rule_name=matched_rule.name,
            category=matched_rule.category,
            memory_mb=0.0,
            private_mb=0.0,
            can_clean=True,
            matched=True,
            exists=True,
        )
    for sample in scanner.last_process_samples:
        if _clip(sample.name, 80).lower() == target_name:
            return _sample_to_dict(
                config,
                pid=sample.pid,
                name=sample.name,
                rule_id=sample.rule_id,
                memory_mb=sample.memory_mb,
                private_mb=sample.private_mb,
                can_clean=sample.can_clean,
                keep_hint=sample.keep_hint,
                matched=bool(sample.rule_id),
                category=sample.category,
                exists=True,
            )
    # 兜底：仅按进程名查询本机进程（仍不返回路径/命令行）
    for live_proc in psutil.process_iter(["pid", "name"]):
        try:
            info = live_proc.info
            if str(info.get("name") or "").lower() == target_name:
                with live_proc.oneshot():
                    mem = live_proc.memory_info()
                    return _sample_to_dict(
                        config,
                        pid=int(info["pid"]),
                        name=str(info["name"] or ""),
                        memory_mb=mem.rss / (1024 * 1024),
                        private_mb=getattr(mem, "private", 0) / (1024 * 1024),
                        can_clean=True,
                        matched=False,
                        exists=True,
                    )
        except Exception:  # noqa: BLE001 - pid 已退出或无权限
            continue
    return _sample_to_dict(config, name=str(name), exists=False)


def preview_cleanup(config: Config) -> Dict[str, Any]:
    """只读：预览当前执行安全 L1 清理会选中哪些进程与跳过统计（不执行）。"""
    plan = _candidate_plan(config)
    candidates = plan.pop("candidates")
    return {
        "ok": True,
        "code": "ok",
        "would_clean_count": len(candidates),
        "estimated_reclaimable_mb": round(sum(float(c["memory_mb"]) for c in candidates), 1),
        "candidates": [
            {
                "pid": int(item["pid"]),
                "name": item["name"],
                "rule_id": item["rule_id"],
                "rule_name": item["rule_name"],
                "memory_mb": item["memory_mb"],
            }
            for item in candidates[:200]
        ],
        "candidates_truncated": len(candidates) > 200,
        "skipped": plan["skipped"],
        "skipped_memory_mb": plan["skipped_memory_mb"],
        "min_memory_mb": plan["min_memory_mb"],
        "constraints": {
            "foreground_pids": plan["foreground_pids_count"],
            "guard_target_ids": plan["guard_target_ids"],
            "skip_rule_ids_count": plan["skip_rule_ids_count"],
            "layer": "l1_working_set",
            "system_cache": False,
        },
    }


def get_guard_status(config: Config) -> Dict[str, Any]:
    """只读：查看性能守护配置与当前有效状态（不扫描、不清理）。"""
    cfg = _guard_config(config)
    armed = None
    try:
        armed = scene_policy.armed_state(config)
    except Exception:  # noqa: BLE001
        armed = None
    scene_gaming = isinstance(armed, dict) and str(armed.get("kind", "")) == "gaming"
    effective = bool(
        cfg.enabled or (cfg.link_gaming_scene and cfg.target_rule_ids and scene_gaming)
    )
    rules = _rules_by_id(config)
    targets: List[Dict[str, Any]] = []
    for rid in cfg.target_rule_ids:
        rule = rules.get(rid) or {}
        targets.append(
            {
                "id": _clip(rid, 64),
                "name": _clip(rule.get("name") or rid, 80),
                "enabled": bool(rule.get("enabled", True)),
            }
        )
    flags = _integration_flags(config)
    return {
        "ok": True,
        "code": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "enabled": effective,
        "enabled_in_config": bool(cfg.enabled),
        "effective_from_scene": bool(effective and not cfg.enabled),
        "mode": cfg.mode,
        "targets": targets,
        "per_app_cap_enabled": bool(cfg.per_app_cap_enabled),
        "per_app_cap_mb": int(cfg.per_app_cap_mb),
        "global_cap_enabled": bool(cfg.global_cap_enabled),
        "global_cap_mb": int(cfg.global_cap_mb),
        "link_gaming_scene": bool(cfg.link_gaming_scene),
        "pause_on_meeting": bool(cfg.pause_on_meeting),
        "integration": {
            "mcp_enabled": flags["enabled"],
            "allow_control": flags["allow_control"],
        },
    }


def _write_denied(config: Config, tool: str, code: str) -> Dict[str, Any]:
    audit_written = _audit(config, tool, allowed=False, status="denied", detail=code)
    message = (
        "Write tools are disabled. Enable Settings > About & Trust > Agent integration (MCP) "
        "and the second control permission switch first."
        if code == "control_disabled"
        else "MCP integration is disabled."
    )
    return {"ok": False, "code": code, "message": message, "audit_written": audit_written}


def trim_background(config: Config) -> Dict[str, Any]:
    """写工具：安全 L1 清理 —— 仅整理非前台、非保护、非跳过名单中的后台进程工作集。"""
    tool = "ramc_trim_background"
    flags = _integration_flags(config)
    if not flags["enabled"] or not flags["allow_control"]:
        return _write_denied(config, tool, "control_disabled")

    if not bool(config.get("cleanup.process_working_set", True)):
        blocked: Dict[str, Any] = {
            "ok": False,
            "code": "l1_disabled",
            "message": "Process working-set cleanup is disabled in RamC settings.",
        }
        blocked["audit_written"] = _audit(
            config, tool, allowed=True, status="blocked", detail="l1_disabled"
        )
        return blocked

    try:
        pres = presence_mod.detect()
    except Exception:  # noqa: BLE001
        pres = presence_mod.Presence(probe_failed=True)
    if pres.probe_failed:
        blocked = {
            "ok": False,
            "code": "foreground_probe_failed",
            "message": "Foreground/scene probe failed; refusing background cleanup (fail-closed).",
        }
        blocked["audit_written"] = _audit(
            config, tool, allowed=True, status="blocked", detail="foreground_probe_failed"
        )
        return blocked
    avoid = presence_mod.avoid_reason(config, pres)
    if avoid:
        blocked = {
            "ok": False,
            "code": "scene_avoid",
            "message": "A protected scene is active (fullscreen, meeting, presentation or locked).",
        }
        blocked["audit_written"] = _audit(
            config, tool, allowed=True, status="blocked", detail="scene_avoid"
        )
        return blocked
    try:
        from .schedule import is_on_battery

        on_battery = bool(is_on_battery())
    except Exception:  # noqa: BLE001
        on_battery = False
    if on_battery and bool(config.get("cleanup.schedule_skip_on_battery", True)):
        blocked = {
            "ok": False,
            "code": "on_battery",
            "message": "Battery power detected and cleanup.schedule_skip_on_battery is enabled.",
        }
        blocked["audit_written"] = _audit(
            config, tool, allowed=True, status="blocked", detail="on_battery"
        )
        return blocked

    plan = _candidate_plan(config)
    candidates = plan["candidates"]
    options = dict(plan["options"])
    options["process_working_set"] = True
    options["system_cache_enabled"] = False
    if not candidates:
        noop_payload: Dict[str, Any] = {
            "ok": True,
            "code": "nothing_to_trim",
            "message": "No eligible background processes met the safety conditions.",
            "cleaned_processes": 0,
            "skipped_processes": 0,
            "freed_mb": 0.0,
            "reclaimed_mb": 0.0,
            "skipped": plan["skipped"],
        }
        noop_payload["audit_written"] = _audit(
            config, tool, allowed=True, status="noop", detail="nothing_to_trim"
        )
        return noop_payload

    targets = [(int(item["pid"]), float(item["create_time"])) for item in candidates]
    cleanup_result = memory_mod.cleanup(targets, options, respect_min_size=True)
    timestamp = time.time()
    ok = bool(cleanup_result.success)
    payload: Dict[str, Any] = {
        "ok": ok,
        "code": "trimmed" if ok else "cleanup_failed",
        "cleaned_processes": int(cleanup_result.cleaned_processes),
        "skipped_processes": int(cleanup_result.skipped_processes),
        "freed_mb": round(float(cleanup_result.freed_mb), 1),
        "reclaimed_mb": round(float(cleanup_result.reclaimed_mb), 1),
        "errors": [
            _clip(item, 160) for item in list(cleanup_result.errors or [])[:MAX_PLAYLOAD_ERRORS]
        ],
        "skipped": plan["skipped"],
        "layer": "L1",
        "targets_count": len(targets),
    }
    with_audit = "ok" if ok else "error"
    payload["audit_written"] = _audit(
        config,
        tool,
        allowed=True,
        status=with_audit,
        detail=(
            f"targets={len(targets)} cleaned={payload['cleaned_processes']} "
            f"freed_mb={payload['freed_mb']}"
        ),
    )
    try:
        config.set("meta.last_cleanup_ts", timestamp, autosave=False)
        config.set("meta.last_cleanup_freed_mb", float(cleanup_result.freed_mb), autosave=False)
        config.save()
        config.add_history(
            {
                "ts": timestamp,
                "scope": "MCP 工具（ramc_trim_background）",
                "pids": len(targets),
                "cleaned": payload["cleaned_processes"],
                "skipped": payload["skipped_processes"],
                "freed": payload["freed_mb"],
                "reclaimed": payload["reclaimed_mb"],
                "cache": 0.0,
                "level": "L1",
                "system": "",
                "refaults": int(getattr(cleanup_result, "refaults", 0) or 0),
                "io_read": round(float(getattr(cleanup_result, "io_read_mb", 0.0) or 0.0), 1),
                "io_write": round(float(getattr(cleanup_result, "io_write_mb", 0.0) or 0.0), 1),
                "agents": [],
            }
        )
    except Exception:  # noqa: BLE001 - 历史/元数据写入失败不影响清理结果
        pass
    return payload


def _process_name_exists(name: str) -> bool:
    target = name.strip().lower()
    if not target:
        return False
    for proc in psutil.process_iter(["name"]):
        try:
            if str(proc.info.get("name") or "").strip().lower() == target:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def set_focus_target(
    config: Config,
    *,
    rule_id: str = "",
    process_name: str = "",
) -> Dict[str, Any]:
    """写工具：将已存在规则/进程设为守护目标（复用 onboarding.protect_process 口径）。"""
    tool = "ramc_set_focus_target"
    flags = _integration_flags(config)
    if not flags["enabled"] or not flags["allow_control"]:
        return _write_denied(config, tool, "control_disabled")
    rid = rule_id.strip() if isinstance(rule_id, str) else ""
    pname = process_name.strip().lower() if isinstance(process_name, str) else ""
    if bool(rid) == bool(pname):
        payload: Dict[str, Any] = {
            "ok": False,
            "code": "invalid_arguments",
            "message": "Provide exactly one of rule_id or process_name.",
        }
        payload["audit_written"] = _audit(
            config, tool, allowed=True, status="denied", detail="invalid_arguments"
        )
        return payload
    if len(rid) > 64 or len(pname) > MAX_ARG_TEXT:
        payload = {
            "ok": False,
            "code": "invalid_arguments",
            "message": "Argument is too long.",
        }
        payload["audit_written"] = _audit(
            config, tool, allowed=True, status="denied", detail="invalid_arguments"
        )
        return payload

    if rid:
        rule = _rules_by_id(config).get(rid)
        if rule is None:
            payload = {
                "ok": False,
                "code": "unknown_rule",
                "message": "rule_id does not exist in RamC managed-app rules.",
            }
            payload["audit_written"] = _audit(
                config, tool, allowed=True, status="denied", detail="unknown_rule"
            )
            return payload
        names = [
            str(item).strip().lower()
            for item in rule.get("process_names", []) or []
            if str(item).strip()
        ]
        if len(names) == 1:
            target_name = names[0]
        elif names and _process_name_exists(names[0]):
            target_name = next((n for n in names if _process_name_exists(n)), names[0])
        else:
            target_name = ""
        if not target_name:
            # 某些规则（例如纯命令行/发布者匹配）没有唯一进程名，直接写守护目标。
            current = [str(item) for item in config.get("guard.target_rule_ids", []) or []]
            before_targets = list(current)
            before_mode = str(config.get("guard.mode", "guard") or "guard")
            before_enabled = bool(config.get("guard.enabled", False))
            merged = list(dict.fromkeys([*current, rid]))
            ok = True
            ok = config.set("guard.target_rule_ids", merged, autosave=False) and ok
            ok = config.set("guard.mode", "guard", autosave=False) and ok
            ok = config.set("guard.enabled", True, autosave=False) and ok
            if ok:
                ok = bool(config.save())
            if not ok:
                # 写入/落盘失败时把内存里的三个守护键一并回滚，避免调用方拿到失败
                # 却留下已开启的守护目标，之后被其他保存动作意外固化。
                config.set("guard.target_rule_ids", before_targets, autosave=False)
                config.set("guard.mode", before_mode, autosave=False)
                config.set("guard.enabled", before_enabled, autosave=False)
                payload = {
                    "ok": False,
                    "code": "save_failed",
                    "message": "Failed to save guard configuration.",
                }
            else:
                payload = {
                    "ok": True,
                    "code": "focus_target_set",
                    "rule_id": _clip(rid, 64),
                    "rule_name": _clip(rule.get("name") or rid, 80),
                    "guard_enabled": True,
                    "guard_mode": "guard",
                }
            payload["audit_written"] = _audit(
                config,
                tool,
                allowed=True,
                status="ok" if payload.get("ok") else "error",
                detail="rule_id" if payload.get("ok") else "save_failed",
            )
            return payload
        pname = target_name

    rules = _rules_by_id(config)
    rule_matches_name = any(
        pname
        in {
            str(item).strip().lower()
            for item in (rule.get("process_names", []) or [])
            if str(item).strip()
        }
        for rule in rules.values()
    )
    if not rule_matches_name and not _process_name_exists(pname):
        payload = {
            "ok": False,
            "code": "unknown_process",
            "message": "process_name does not match an existing rule or running process.",
        }
        payload["audit_written"] = _audit(
            config, tool, allowed=True, status="denied", detail="unknown_process"
        )
        return payload

    ok, message, protected = onboarding.protect_process(config, process_name=pname, save=True)
    if not ok:
        payload = {
            "ok": False,
            "code": "protect_failed",
            "message": _clip(message, 160) or "Failed to set guard target.",
        }
        payload["audit_written"] = _audit(
            config, tool, allowed=True, status="error", detail="protect_failed"
        )
        return payload
    targets = [str(item) for item in config.get("guard.target_rule_ids", []) or []]
    payload = {
        "ok": True,
        "code": "focus_target_set",
        "process_name": _clip(pname, 80),
        "protected_names": [_clip(item, 80) for item in protected],
        "target_rule_ids": [_clip(item, 64) for item in targets],
        "guard_enabled": bool(config.get("guard.enabled", False)),
        "guard_mode": str(config.get("guard.mode", "guard") or "guard"),
    }
    payload["audit_written"] = _audit(
        config, tool, allowed=True, status="ok", detail=f"targets={len(targets)}"
    )
    return payload
