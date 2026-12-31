"""matcher.py - 进程分类与规则匹配（纯函数，零副作用，可直接单测）。

为什么要单独一层：
  匹配逻辑以前埋在 AgentScanner 的私有方法里，既不好单测，也没法让
  「为什么这个进程被归到这个 Agent」变得可解释。这里把它抽成纯函数，
  返回命中的具体原因，UI 可以直接显示，后续要加词边界/排除词也只改这里。

注意：v0.3.1 起关键字匹配改为「边界匹配」并支持 exclude_keywords：
  - 裸子串会把 `trae` 命中 `traefik.exe`、把路径里带 `.workbuddy` 的 python 归到 WorkBuddy；
  - 现在要求关键字命中处的前后不紧邻字母/数字（关键字自身以符号开头/结尾的那一侧不检查），
    并允许规则声明排除词，命中排除词的命令行直接判为不匹配；
  - 进程名仍是精确匹配，优先级高于关键字。

v0.55.0（批次 AP36）新增四类识别通道：
  - 父进程名 `parent_names`：匹配「谁启动了它」（如 cursor.exe 拉起的 python 扩展宿主）；
  - 发布者 `publishers`：匹配 exe 版本资源 CompanyName（大小写不敏感的子串）；
  - MCP `mcp`：布尔开关，命令行含常见 MCP 服务器标记（@modelcontextprotocol/、
    mcp-server、mcp_server、fastmcp 等）时命中；
  - 通配符 `cmdline_patterns`：对整条命令行做 fnmatch 通配（`*` / `?`），
    需要整条匹配，所以模板里写 `*mcp-server*` 这种带星号的形式。
这些通道与原有通道按「进程名 → 父进程 → 发布者 → 安装路径 → 命令行」的顺序依次判断；
只有命令行类通道（MCP / 关键字 / 通配符）受 exclude_keywords 约束。
"""

from __future__ import annotations

import fnmatch
from typing import Any, Dict, Iterable, Optional, Set, Tuple

from . import i18n

# 视为「词内字符」的集合：边界匹配用它判断关键字是否被更长的标识符包住
_WORD_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")

# MCP 服务器命令行的常见标记（全小写）。宁可少列几个，也不要用泛化的 "mcp"
# 把无关进程（例如路径里带 mcp 字样的普通脚本）卷进来。
_MCP_MARKERS: Tuple[str, ...] = (
    "@modelcontextprotocol/",
    "modelcontextprotocol",
    "mcp-server",
    "mcp_server",
    "mcp server",
    "mcp-proxy",
    "mcp_proxy",
    "fastmcp",
    "-m mcp",
    "mcp desktop",
)

# 始终跳过的系统进程名（不会出现在任何 Agent 的子进程列表里）
IGNORED_PROCESS_NAMES: Set[str] = {
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "svchost.exe",
}

# 即使属于某 Agent，也不建议清理的进程（清理收益低或可能影响界面/系统）
KEEP_HINT_NAMES: Dict[str, str] = {
    "msedgewebview2.exe": "WebView 宿主，清理可能造成界面重载",
    "crashpad_handler.exe": "崩溃上报组件，清理收益低",
    "conhost.exe": "控制台宿主，清理无收益",
    "sihost.exe": "系统宿主进程",
    "dwm.exe": "桌面窗口管理器",
    "cmd.exe": "命令解释器，清理可能中断 Agent 任务",
    "powershell.exe": "命令解释器，清理可能中断 Agent 任务",
    "pwsh.exe": "命令解释器，清理可能中断 Agent 任务",
    "bash.exe": "命令解释器，清理可能中断 Agent 任务",
}


def classify_process(name_lower: str) -> Tuple[bool, str]:
    """判断进程是否建议清理，返回 (can_clean, 保留原因)。"""
    hint = KEEP_HINT_NAMES.get(name_lower)
    if hint:
        return False, i18n.tr(hint)
    return True, ""


def keyword_hit(cmdline: str, keyword: str) -> bool:
    """关键字是否以「词边界」形式出现在命令行里。

    规则：关键字若以字母/数字开头，则其左侧不得紧邻字母/数字；结尾同理。
    这样 `trae` 不会命中 `traefik.exe`，但 `aider/`、`@openai/codex` 这类
    自带符号边界的写法仍然成立。
    """
    if not cmdline or not keyword:
        return False
    start = 0
    check_left = keyword[0] in _WORD_CHARS
    check_right = keyword[-1] in _WORD_CHARS
    while True:
        index = cmdline.find(keyword, start)
        if index < 0:
            return False
        left_ok = not check_left or index == 0 or cmdline[index - 1] not in _WORD_CHARS
        end = index + len(keyword)
        right_ok = not check_right or end == len(cmdline) or cmdline[end] not in _WORD_CHARS
        if left_ok and right_ok:
            return True
        start = index + 1


def is_mcp_cmdline(cmdline: str) -> bool:
    """命令行是否带常见 MCP 服务器标记。"""
    if not cmdline:
        return False
    return any(marker in cmdline for marker in _MCP_MARKERS)


def _parent_matches(candidate: str, parent_name_lower: str) -> bool:
    if not candidate or not parent_name_lower:
        return False
    text = candidate.lower()
    if text == parent_name_lower:
        return True
    return text.removesuffix(".exe") == parent_name_lower.removesuffix(".exe")


def match_reason(
    rule: Dict[str, Any],
    process_name_lower: str,
    cmdline: str,
    exe_hint: str = "",
    parent_name_lower: str = "",
    publisher: str = "",
) -> Optional[str]:
    """命中则返回可读原因，未命中返回 None。

    返回值示例：「进程名 claude.exe」「父进程 cursor.exe」「发布者含 Microsoft」
    「MCP 服务器命令行」「通配符 *mcp-server*」「关键字 @anthropic-ai/claude-code」。

    匹配顺序：进程名 → 父进程名 → 发布者 → 安装路径 → 命令行（排除词 → MCP →
    关键字 → 通配符）。exe_hint / parent_name_lower / publisher 均由扫描器低成本提供。
    """
    publisher_lower = (publisher or "").strip().lower()
    # 档案 v1 的签名主体约束：声明后必须命中发布者，无法读取发布者时 fail-closed。
    sig_publishers = rule.get("signature_publishers", []) or []
    if sig_publishers:
        if not publisher_lower:
            return None
        if not any(
            str(candidate).strip().lower() and str(candidate).strip().lower() in publisher_lower
            for candidate in sig_publishers
        ):
            return None

    for candidate in rule.get("process_names", []) or []:
        if str(candidate).lower() == process_name_lower:
            return i18n.tr("进程名 {name}", name=candidate)

    for candidate in rule.get("parent_names", []) or []:
        if _parent_matches(str(candidate), parent_name_lower):
            return i18n.tr("父进程 {name}", name=candidate)

    if publisher_lower:
        for candidate in rule.get("publishers", []) or []:
            text = str(candidate).strip().lower()
            if text and text in publisher_lower:
                return i18n.tr("发布者含 {name}", name=candidate)

    path_hint = (exe_hint or "").lower()
    for keyword in rule.get("exe_keywords", []) or []:
        text = str(keyword).lower()
        if text and text in path_hint:
            return i18n.tr("安装路径含 {name}", name=keyword)

    use_mcp = bool(rule.get("mcp", False))
    keywords = rule.get("cmdline_keywords", []) or []
    patterns = rule.get("cmdline_patterns", []) or []
    if not cmdline or not (use_mcp or keywords or patterns):
        return None

    # 排除词优先：命中即整条规则不成立（例如同一宿主里跑着别的工具）
    for excluded in rule.get("exclude_keywords", []) or []:
        text = str(excluded).lower()
        if text and text in cmdline:
            return None

    if use_mcp and is_mcp_cmdline(cmdline):
        return i18n.tr("MCP 服务器命令行")

    for keyword in keywords:
        text = str(keyword).lower()
        if keyword_hit(cmdline, text):
            return i18n.tr("关键字 {name}", name=keyword)

    for pattern in patterns:
        text = str(pattern).lower()
        if text and fnmatch.fnmatchcase(cmdline, text):
            return i18n.tr("通配符 {name}", name=pattern)
    return None


def rule_matches(
    rule: Dict[str, Any],
    process_name_lower: str,
    cmdline: str,
    exe_hint: str = "",
    parent_name_lower: str = "",
    publisher: str = "",
) -> bool:
    return (
        match_reason(rule, process_name_lower, cmdline, exe_hint, parent_name_lower, publisher)
        is not None
    )


def _rule_priority(rule: Dict[str, Any]) -> int:
    value = rule.get("priority", 0)
    if isinstance(value, bool):
        return 0
    try:
        return max(-100, min(100, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def ordered_rules(rules: Iterable[Dict[str, Any]]) -> Tuple[Dict[str, Any], ...]:
    """按 priority 降序稳定排序；同优先级保持配置里的原有顺序。

    通用 IDE 档案（如 VS Code）与扩展宿主规则（Cline/Roo）可能同时命中同一个
    code.exe：具体规则通过更高 priority 先匹配，避免被应用档案吞并。
    """
    return tuple(sorted(rules, key=lambda rule: -_rule_priority(rule)))


def first_match(
    rules: Iterable[Dict[str, Any]],
    process_name_lower: str,
    cmdline: str,
    exe_hint: str = "",
    parent_name_lower: str = "",
    publisher: str = "",
) -> Tuple[Optional[Dict[str, Any]], str]:
    """按 priority 顺序返回第一条命中的规则与其原因（同一进程只归属一条规则）。"""
    for rule in ordered_rules(rules):
        reason = match_reason(
            rule, process_name_lower, cmdline, exe_hint, parent_name_lower, publisher
        )
        if reason:
            return rule, reason
    return None, ""
