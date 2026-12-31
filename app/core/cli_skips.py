"""cli_skips.py - 「一键优化跳过名单」与 AP83 智能跳过建议的命令行读写。

GUI 里点「一键优化跳过」写的是 `cleanup.skip_rule_ids` / `cleanup.skip_until`；
命令行必须用同一份语义，否则批处理脚本和界面会对不上。这里做五件事：
列出、加入/移出、按时间恢复已到期项、查看基于回读数据的智能建议、清空。

约定：
- 规则 id 不存在：明确报错并返回 1，不静默当作成功；
- 已经在名单里又加入、本来不在名单里又移出：按幂等处理，返回 0 并说明「无变化」；
- `--skip-days N` 加入的是限时跳过，到期后由 `--expire-cleanup-skips` 或任意列表 /
  建议命令自动恢复；不传 `--skip-days` 为永久跳过；
- 写盘失败：返回 1，并带出原因，避免脚本以为已经生效。
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

from .cli import _emit_json, _out
from .config import APP_NAME, APP_VERSION, Config
from .skip_advisor import build_skip_metrics, recommend_skips

MAX_SKIP_DAYS = 3650.0


def _rows(config: Config) -> List[Dict[str, Any]]:
    """把跳过名单展开成稳定结构：id / 名称 / 是否启用（旧 JSON 字段不变）。"""
    rows: List[Dict[str, Any]] = []
    for rule_id in config.cleanup_skip_ids():
        rule = config.get_rule(rule_id) or {}
        rows.append(
            {
                "id": rule_id,
                "name": str(rule.get("name") or rule_id),
                "enabled": bool(rule.get("enabled", True)),
            }
        )
    return rows


def _payload(command: str, **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": command,
    }
    payload.update(extra)
    return payload


def _expiry_text(until: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(until)))
    except (OverflowError, OSError, ValueError):
        return "—"


def _metrics_text(metrics: Any) -> str:
    adoption = "—" if metrics.adoption_pct is None else f"{metrics.adoption_pct:.0f}%"
    effective = "—" if metrics.effective_pct is None else f"{metrics.effective_pct:.0f}%"
    return (
        f"跳过建议采纳 {metrics.adopted}/{metrics.recommended}（{adoption}）"
        f" · 清理有效率 {effective}（{metrics.cleanup_count} 次带回读）"
        f" · 当前跳过 {metrics.skipped_agents} 个"
    )


def _parse_days(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value) or value <= 0 or value > MAX_SKIP_DAYS:
        return None
    return value


def run_list(config: Config, json_out: bool = False) -> int:
    expired = config.expire_cleanup_skips()
    rows = _rows(config)
    active = [row["id"] for row in rows]
    metrics = build_skip_metrics(config.history(), active)
    expires: Dict[str, float] = {}
    for rule_id in active:
        until = config.cleanup_skip_until(rule_id)
        if until is not None:
            expires[rule_id] = until
    if json_out:
        _emit_json(
            _payload(
                "cleanup_skips",
                count=len(rows),
                skips=rows,
                expires=expires,
                expired=expired,
                metrics=metrics.to_dict(),
                error="",
            )
        )
        return 0
    if not rows:
        _out("一键优化跳过名单为空：所有 Agent 仍会出现在预估里。")
        if expired:
            _out(f"本次按时间自动恢复：{len(expired)} 个（{', '.join(expired)}）")
        return 0
    _out(f"一键优化跳过名单（{len(rows)} 个）")
    width = max(len(row["id"]) for row in rows)
    for row in rows:
        state = "" if row["enabled"] else "（规则已禁用）"
        until = expires.get(row["id"])
        expiry = f"  · 限时，{_expiry_text(until)} 自动恢复" if until is not None else ""
        _out(f"  {row['id'].ljust(width)}  {row['name']}{state}{expiry}")
    _out(_metrics_text(metrics))
    if expired:
        _out(f"本次按时间自动恢复：{len(expired)} 个（{', '.join(expired)}）")
    return 0


def run_set_skip(
    config: Config,
    rule_id: str,
    *,
    skipped: bool,
    days: Any = None,
    json_out: bool = False,
) -> int:
    command = "skip_agent" if skipped else "unskip_agent"
    if not skipped and days is not None:
        message = "参数错误：--skip-days 只能配合 --skip-agent 使用"
        if json_out:
            _emit_json(
                _payload(
                    command,
                    rule_id=str(rule_id or ""),
                    name="",
                    changed=False,
                    count=0,
                    error=message,
                )
            )
        else:
            _out(message)
        return 2
    days_value: Optional[float] = None
    if days is not None:
        days_value = _parse_days(days)
        if days_value is None:
            message = f"参数错误：--skip-days 需要 0–{MAX_SKIP_DAYS:g} 之间的正数"
            if json_out:
                _emit_json(
                    _payload(
                        command,
                        rule_id=str(rule_id or ""),
                        name="",
                        changed=False,
                        count=0,
                        error=message,
                    )
                )
            else:
                _out(message)
            return 2
    rule_id = str(rule_id or "").strip()
    rule = config.get_rule(rule_id) if rule_id else None
    if not rule:
        message = f"规则不存在：{rule_id or '（空）'}"
        if json_out:
            _emit_json(
                _payload(command, rule_id=rule_id, name="", changed=False, count=0, error=message)
            )
        else:
            _out(message)
            _out("可用 --scan 查看规则 id，或到设置 → 规则页确认。")
        return 1

    name = str(rule.get("name") or rule_id)
    current = config.cleanup_skip_ids()
    already = (rule_id in current) == skipped
    if already:
        if json_out:
            _emit_json(
                _payload(
                    command,
                    rule_id=rule_id,
                    name=name,
                    changed=False,
                    count=len(current),
                    until=config.cleanup_skip_until(rule_id),
                    error="",
                )
            )
        else:
            where = "已在跳过名单中" if skipped else "本来就不在跳过名单里"
            _out(f"{where}：{name}（{rule_id}）· 当前 {len(current)} 个")
        return 0

    if not config.set_cleanup_skip(rule_id, skipped, days=days_value):
        message = "写入配置失败，名单未改变"
        if json_out:
            _emit_json(
                _payload(
                    command,
                    rule_id=rule_id,
                    name=name,
                    changed=False,
                    count=len(current),
                    error=message,
                )
            )
        else:
            _out(f"{message}：{name}（{rule_id}）")
        return 1

    count = len(config.cleanup_skip_ids())
    until = config.cleanup_skip_until(rule_id)
    if json_out:
        _emit_json(
            _payload(
                command,
                rule_id=rule_id,
                name=name,
                changed=True,
                count=count,
                until=until,
                error="",
            )
        )
    else:
        action = "已加入跳过名单" if skipped else "已移出跳过名单"
        if skipped and days_value is not None:
            _out(
                f"{action}：{name}（{rule_id}）· {days_value:g} 天后自动恢复"
                f"（{_expiry_text(until) if until else '—'}）· 当前 {count} 个"
            )
        else:
            _out(f"{action}：{name}（{rule_id}）· 当前 {count} 个")
    return 0


def run_expire(config: Config, json_out: bool = False) -> int:
    """按时间恢复：把已到期的限时跳过移出名单并落盘。"""
    expired = config.expire_cleanup_skips()
    remaining = config.cleanup_skip_ids()
    if json_out:
        _emit_json(
            _payload(
                "expire_cleanup_skips",
                expired=expired,
                count=len(expired),
                remaining=len(remaining),
                error="",
            )
        )
        return 0
    if not expired:
        _out("没有已到期的限时跳过项。")
        return 0
    _out(f"已按时间恢复 {len(expired)} 个：{', '.join(expired)} · 当前仍跳过 {len(remaining)} 个")
    return 0


def run_advice(config: Config, json_out: bool = False) -> int:
    """列出基于回读数据的智能跳过建议与量化指标（只读，不写名单）。"""
    expired = config.expire_cleanup_skips()
    active = config.cleanup_skip_ids()
    records = config.history()
    items = recommend_skips(records, active)
    metrics = build_skip_metrics(records, active)
    active_set = set(active)
    if json_out:
        recs = [
            {
                "id": item.rule_id,
                "name": item.name,
                "cleanups": item.cleanups,
                "cleaned_mb": item.cleaned_mb,
                "effective_mb": item.effective_mb,
                "wasted_mb": round(item.wasted_mb, 1),
                "drop_pct": item.drop_pct,
                "adopted": item.rule_id in active_set,
                "explain": item.explain_text,
            }
            for item in items
        ]
        _emit_json(
            _payload(
                "cleanup_advice",
                recommendations=recs,
                metrics=metrics.to_dict(),
                skipped=active,
                expired=expired,
                error="",
            )
        )
        return 0
    if not items:
        _out(
            "当前没有「清了也白清」的智能跳过建议"
            "（需要至少 2 次带 60 秒回读、累计释放 ≥ 300 MB 且平均回落 < 40%）。"
        )
    else:
        _out(f"智能跳过建议（{len(items)} 个，平均回落 < 40% 的 hot 项）：")
        for item in items:
            mark = "【已采纳】" if item.rule_id in active_set else "【未采纳】"
            _out(f"  {mark} {item.name}（{item.rule_id}）· {item.explain_text}")
    _out(_metrics_text(metrics))
    _out(
        "用 --skip-agent <规则id> [--skip-days N] 采纳；"
        "--unskip-agent <规则id> 按 Agent 恢复；"
        "--expire-cleanup-skips / 任意列表与建议命令会自动按时间恢复到期项。"
    )
    if expired:
        _out(f"本次按时间自动恢复：{len(expired)} 个（{', '.join(expired)}）")
    return 0


def run_clear(config: Config, json_out: bool = False) -> int:
    current = config.cleanup_skip_ids()
    if not current:
        if json_out:
            _emit_json(_payload("clear_cleanup_skips", cleared=0, count=0, error=""))
        else:
            _out("跳过名单本来就是空的，无需清空。")
        return 0
    if not config.clear_cleanup_skips():
        message = "写入配置失败，名单未改变"
        if json_out:
            _emit_json(
                _payload("clear_cleanup_skips", cleared=0, count=len(current), error=message)
            )
        else:
            _out(f"{message}（仍是 {len(current)} 个）")
        return 1
    if json_out:
        _emit_json(_payload("clear_cleanup_skips", cleared=len(current), count=0, error=""))
    else:
        _out(f"已清空 {len(current)} 个跳过项，所有 Agent 重新参与预估。")
    return 0
