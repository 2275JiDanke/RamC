"""settings_policy.py - 设置页「企业策略」卡片文案（AP87）。

从 settings.py 拆出以守住 900 行预算，并集中展示策略来源、版本、签名、
忽略原因与「需重启生效」变更提示。
"""

from __future__ import annotations

from typing import Any, Tuple

from ..core import i18n
from ..core.admin_view import build_admin_view


def policy_card_text(config: Any, token: Any) -> Tuple[str, str, str]:
    """返回 (状态区文本, 状态颜色, 详情区文本)。"""
    pol = config.policy
    lines: list[str] = []
    if pol.error or pol.trust_error:
        lines.append(f"⚠ {pol.error or pol.trust_error}")
        color = getattr(token, "warning", token.text_dim)
    elif not pol.active:
        lines.append(i18n.tr("· 未配置企业策略：当前完全按本机 config.json 运行"))
        color = token.text_dim
    else:
        source_label = {
            "file+registry": "策略文件 + 组策略注册表",
            "file": "policy.json",
            "registry": "组策略注册表",
        }.get(pol.source, pol.source)
        head = f"✓ 企业策略已生效：{len(pol.settings)} 项（来源：{source_label}"
        if pol.organization:
            head += f"；组织：{pol.organization}"
        if pol.updated_at:
            head += f"；更新：{pol.updated_at}"
        if pol.revision:
            head += f"；版本：{pol.revision}"
        lines.append(head + "）")
        if pol.signature_status == "valid_trusted":
            lines.append(f"  · 签名：已验签（{pol.signer_key_id}）")
        elif pol.signature_status == "unsigned":
            lines.append("  · 签名：未签名（尚未配置管理员公钥，兼容模式）")
        for key in sorted(pol.settings)[:8]:
            lines.append(
                f"  · {key} = {config.get(key, pol.settings[key])!r}"
                f"（{pol.origin_label(key) or '策略'}）"
            )
        if len(pol.settings) > 8:
            lines.append(f"  … 其余 {len(pol.settings) - 8} 项见 --policy-status")
        if pol.description:
            lines.append(f"说明：{pol.description}")
        color = token.text_dim
    pending = getattr(config, "policy_pending_change", None)
    if pending is not None and pending.changed:
        lines.append(f"⏳ {pending.message}")
        color = getattr(token, "warning", color)
    state_text = "\n".join(lines)

    details = [
        i18n.tr("策略文件：{path}（不存在）", path=pol.path)
        if not pol.exists and not pol.access_denied
        else i18n.tr("策略文件：{path}", path=pol.path)
    ]
    if pol.revision:
        details.append(f"策略版本：{pol.revision}")
    if pol.signature_status != "none":
        details.append(f"策略签名：{pol.signature_detail or pol.signature_status}")
    if pol.ignored:
        reasons = "；".join(str(item.get("reason") or "") for item in pol.ignored[:3])
        extra = f" 等 {len(pol.ignored)} 条" if len(pol.ignored) > 3 else ""
        details.append(f"忽略原因：{reasons}{extra}")
    if pol.warnings:
        details.append("警告：" + "；".join(pol.warnings))
    if pol.registry_error:
        details.append(f"注册表警告：{pol.registry_error}")
    if pol.settings:
        details.append(
            "受管配置项在下方已锁定（灰显）；"
            "展开查看全部：命令行运行 RamC --policy-status"
        )
    if pending is not None and pending.changed:
        details.append(f"检测到策略变更：{pending.message}")
    return state_text, color, "\n".join(details)


def admin_summary_text(config: Any) -> str:
    """设置页「企业管理视图」摘要：与 --admin-view / --policy-status --json 同源。"""
    snapshot = build_admin_view(config)
    pol = snapshot["policy"]
    lines = [i18n.tr("管理视图（只读，不上传）")]
    lines.append(i18n.tr("程序版本：{version}", version=snapshot["app"]["version"]))
    if pol["error"] or pol.get("trust_error"):
        lines.append(
            i18n.tr(
                "企业策略：校验失败（{error}）",
                error=pol["error"] or pol.get("trust_error"),
            )
        )
    elif not pol["active"]:
        lines.append(i18n.tr("企业策略：未配置（按本机 config.json 运行）"))
    else:
        lines.append(
            i18n.tr(
                "企业策略：{count} 项受管（来源：{source}；最后策略时间：{time}）",
                count=pol["managed_count"],
                source=pol["source"],
                time=pol["last_policy_time"] or "-",
            )
        )
    managed = pol["managed_keys"]
    for item in managed[:8]:
        lines.append(
            f"  · {item['key']} = {item['value']!r}（{i18n.tr(item['origin_label'])}）"
        )
    if len(managed) > 8:
        lines.append(i18n.tr("  … 其余 {n} 项见 --admin-view", n=len(managed) - 8))
    lines.append(
        i18n.tr("计划任务：{status}", status=i18n.tr(snapshot["schedule"]["status_text"]))
    )
    team = snapshot["team"]
    org = team["organization_rule_pack_trust"]
    if org["enforced"]:
        if org.get("error"):
            lines.append(
                i18n.tr(
                    "团队规则包：强制验签（{count} 个受信公钥，信任表异常）",
                    count=len(org["keys"]),
                )
            )
        else:
            lines.append(
                i18n.tr(
                    "团队规则包：强制验签（{count} 个受信公钥）",
                    count=len(org["keys"]),
                )
            )
    else:
        lines.append(i18n.tr("团队规则包：未强制验签"))
    lines.append(i18n.tr("自定义规则：{count} 条", count=team["custom_rule_count"]))
    audit = team["audit"]
    if audit.get("error"):
        lines.append(i18n.tr("分发审计：读取失败（{count} 条）", count=audit["count"]))
    elif audit.get("last_event"):
        lines.append(
            i18n.tr(
                "分发审计：{count} 条，最近：{action}",
                count=audit["count"],
                action=audit["last_event"]["action"],
            )
        )
    else:
        lines.append(i18n.tr("分发审计：{count} 条", count=audit["count"]))
    lines.append(
        i18n.tr(
            "诊断入口（仅本机，不上传）：RamC --admin-view --json / "
            "--policy-status --json / --diag-pack"
        )
    )
    return "\n".join(lines)