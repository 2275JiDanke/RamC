"""rule_condition_text.py - 规则条件文案统一入口（AP-179）。

「识别 MCP 服务器」只描述**规则匹配条件**（命令行里常见的 MCP 客户端/服务
标记），与设置页「Agent 集成（MCP）」里 RamC 自己提供的本地 stdio MCP Server
是两件事。这里集中提供同一份文案，避免规则编辑弹窗与规则向导各自维护一份
措辞不一致的说明。
"""

from __future__ import annotations

from ..core import i18n


def mcp_toggle_label() -> str:
    return i18n.tr("识别 MCP 服务器")


def mcp_toggle_hint() -> str:
    return i18n.tr("命令行带 @modelcontextprotocol/、mcp-server、mcp_server、fastmcp 等标记时归属")
