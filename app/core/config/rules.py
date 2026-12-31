"""rules.py - 内置 Agent 识别规则（纯数据，不含任何逻辑与 UI 依赖）。

匹配语义（按列表顺序，命中第一条即归属）：
  - process_names：进程名精确匹配（不区分大小写）
  - exe_keywords：可执行文件路径包含任一关键字（适合装在任意目录的应用）
  - cmdline_keywords：启动命令行包含任一关键字
三者是「或」关系。对于 node/python 等通用宿主，只放 cmdline_keywords，
避免把所有 node 进程误判为 Agent。
  - exclude_keywords：命令行命中即整条规则失效
  - include_children：默认 true，把主进程派生的子进程并入同一 Agent
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List

from .app_profile_data import HEAVY_APP_RULES

DEFAULT_RULES: List[Dict[str, Any]] = [
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "vendor": "Tencent",
        "process_names": ["workbuddy-app.exe", "workbuddy-cua.exe", "workbuddy-cu.exe"],
        "cmdline_keywords": [".workbuddy", "workbuddy"],
        "enabled": True,
        "builtin": True,
        "color": "#3E8BFF",
    },
    {
        "id": "claude-code",
        "name": "Claude Code",
        "vendor": "Anthropic",
        "process_names": ["claude-code.exe"],
        "cmdline_keywords": ["@anthropic-ai/claude-code", "claude-code", "claude code"],
        "enabled": True,
        "builtin": True,
        "color": "#D97757",
    },
    {
        "id": "claude-desktop",
        "name": "Claude Desktop",
        "vendor": "Anthropic",
        "process_names": ["claude.exe", "claude desktop.exe"],
        "cmdline_keywords": ["claude desktop"],
        "enabled": True,
        "builtin": True,
        "color": "#E8A87C",
    },
    {
        "id": "chatgpt",
        "name": "ChatGPT Desktop",
        "vendor": "OpenAI",
        "process_names": ["chatgpt.exe"],
        "cmdline_keywords": ["chatgpt"],
        "enabled": True,
        "builtin": True,
        "color": "#10A37F",
    },
    {
        "id": "codex-cli",
        "name": "OpenAI Codex CLI",
        "vendor": "OpenAI",
        "process_names": ["codex.exe", "codex-windows-sandbox-service.exe"],
        "cmdline_keywords": ["@openai/codex", "codex-cli", "codex exec", "codex-windows-sandbox"],
        "enabled": True,
        "builtin": True,
        "color": "#2DD4BF",
    },
    {
        "id": "cursor",
        "name": "Cursor IDE",
        "vendor": "Anysphere",
        "process_names": ["cursor.exe"],
        "cmdline_keywords": ["cursor"],
        "enabled": True,
        "builtin": True,
        "color": "#7C9CFF",
    },
    {
        "id": "windsurf",
        "name": "Windsurf IDE",
        "vendor": "Codeium",
        "process_names": ["windsurf.exe", "codeium.exe"],
        "cmdline_keywords": ["windsurf"],
        "enabled": True,
        "builtin": True,
        "color": "#5EEAD4",
    },
    {
        "id": "trae",
        "name": "Trae IDE",
        "vendor": "ByteDance",
        "process_names": ["trae.exe", "trae cn.exe"],
        "cmdline_keywords": ["trae"],
        "enabled": True,
        "builtin": True,
        "color": "#6EE7F9",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "vendor": "OpenCode",
        "process_names": ["opencode.exe", "opencode.cmd"],
        "cmdline_keywords": ["opencode"],
        "enabled": True,
        "builtin": True,
        "color": "#22C55E",
    },
    {
        "id": "cline",
        "name": "Cline / Roo Code",
        "vendor": "Community",
        "process_names": [],
        # VS Code 系里的 Cline 家族跑在扩展宿主（node/Code）里，命令行通常没写
        # "cline" 这个独立词，而是扩展目录：saoudrizwan.claude-dev（Cline）、
        # RooVeterinaryInc.roo-cline（Roo Code）、kilocode.kilo-code（Kilo Code）。
        "cmdline_keywords": [
            "cline",
            "roo-code",
            "roo code",
            "saoudrizwan.claude-dev",
            "rooveterinaryinc.roo-cline",
            "kilocode.kilo-code",
        ],
        "enabled": True,
        "builtin": True,
        "color": "#A78BFA",
    },
    {
        "id": "aider",
        "name": "Aider",
        "vendor": "Community",
        "process_names": ["aider.exe"],
        "cmdline_keywords": ["aider --", "python -m aider", "aider/"],
        "enabled": True,
        "builtin": True,
        "color": "#FBBF24",
    },
    {
        "id": "gemini-cli",
        "name": "Gemini CLI",
        "vendor": "Google",
        "process_names": ["gemini.exe"],
        "cmdline_keywords": ["@google/gemini-cli", "gemini-cli"],
        "enabled": True,
        "builtin": True,
        "color": "#60A5FA",
    },
    {
        "id": "copilot",
        "name": "GitHub Copilot CLI",
        "vendor": "GitHub",
        "process_names": ["ghcopilot.exe", "copilot.exe"],
        "cmdline_keywords": ["ghcopilot", "copilot-cli", "@github/copilot"],
        "enabled": True,
        "builtin": True,
        "color": "#A3A3A3",
    },
    {
        "id": "qwen-code",
        "name": "Qwen Code",
        "vendor": "Alibaba",
        "process_names": ["qwen.exe"],
        "cmdline_keywords": ["qwen-code", "@qwen-code"],
        "enabled": True,
        "builtin": True,
        "color": "#8B5CF6",
    },
    {
        "id": "kimi-cli",
        "name": "Kimi CLI",
        "vendor": "Moonshot",
        "process_names": ["kimi.exe"],
        "cmdline_keywords": ["kimi-cli", "kimi code"],
        "enabled": True,
        "builtin": True,
        "color": "#EC4899",
    },
    {
        "id": "lingma",
        "name": "通义灵码",
        "vendor": "Alibaba",
        "process_names": ["lingma.exe"],
        "cmdline_keywords": ["lingma", "tongyi lingma"],
        "enabled": True,
        "builtin": True,
        "color": "#FF9C6E",
    },
    {
        "id": "comate",
        "name": "文心快码 Comate",
        "vendor": "Baidu",
        "process_names": ["comate.exe"],
        "cmdline_keywords": ["comate"],
        "enabled": True,
        "builtin": True,
        "color": "#8B9CFF",
    },
    {
        "id": "codegeex",
        "name": "CodeGeeX",
        "vendor": "Zhipu",
        "process_names": ["codegeex.exe"],
        "cmdline_keywords": ["codegeex"],
        "enabled": True,
        "builtin": True,
        "color": "#34D399",
    },
    {
        # 2026 年新增的 AI 编辑器 / 桌面 Agent：按进程名或专属关键字识别，
        # 不引用 warp / crush 这类日常词，避免误伤同名工具。
        "id": "qoder",
        "name": "Qoder",
        "vendor": "Alibaba",
        "process_names": ["qoder.exe"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#6D5EFC",
    },
    {
        "id": "kiro",
        "name": "Kiro",
        "vendor": "AWS",
        "process_names": ["kiro.exe"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#8B7CFF",
    },
    {
        "id": "antigravity",
        "name": "Antigravity",
        "vendor": "Google",
        "process_names": ["antigravity.exe"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#60A5FA",
    },
    {
        "id": "zed",
        "name": "Zed",
        "vendor": "Zed Industries",
        "process_names": ["zed.exe", "zed-editor.exe"],
        "cmdline_keywords": ["zed-editor"],
        "enabled": True,
        "builtin": True,
        "color": "#4F8CFF",
    },
    {
        "id": "codebuddy",
        "name": "CodeBuddy",
        "vendor": "Tencent",
        "process_names": ["codebuddy.exe", "codebuddy-cn.exe"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#3B82F6",
    },
    {
        "id": "marscode",
        "name": "MarsCode",
        "vendor": "ByteDance",
        "process_names": ["marscode.exe"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#4E7CFF",
    },
    {
        # 桌面端安装目录带 yuanbao，进程子项名字不固定，参照豆包按路径识别
        "id": "yuanbao",
        "name": "腾讯元宝",
        "vendor": "Tencent",
        "process_names": ["yuanbao.exe"],
        "exe_keywords": ["yuanbao"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#2F6BFF",
    },
    {
        "id": "goose",
        "name": "Goose",
        "vendor": "Block",
        "process_names": ["goose.exe"],
        "cmdline_keywords": ["block/goose", "goose-cli"],
        "enabled": True,
        "builtin": True,
        "color": "#F97316",
    },
    {
        # 豆包桌面端：Chromium 多进程，主进程 Doubao.exe，子进程名字五花八门
        # （file_utils_host.exe、aha_doctor.exe…），所以按安装路径 + 进程树识别。
        "id": "doubao",
        "name": "豆包",
        "vendor": "ByteDance",
        "process_names": ["doubao.exe"],
        "exe_keywords": ["doubao"],
        "cmdline_keywords": [],
        "enabled": True,
        "builtin": True,
        "color": "#4E7CFF",
    },
    *copy.deepcopy(HEAVY_APP_RULES),
]

# 旧规则默认归为 AI Agent 分类、优先级 0；具体扩展宿主规则（Cline/Roo）需要
# 排在通用 IDE 档案之前，否则 VS Code 的 code.exe 进程名会先把它吞掉。
for _rule in DEFAULT_RULES:
    _rule.setdefault("category", "agent")
    _rule.setdefault("priority", 0)
    _rule.setdefault("auto_trim", False)
    _rule.setdefault("trim_skip_foreground", True)
    _rule.setdefault("trim_idle_sustain_sec", 60)
for _rule in DEFAULT_RULES:
    if _rule.get("id") == "cline":
        _rule["priority"] = 10
        break
del _rule
