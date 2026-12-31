"""匹配与判定：边界匹配、排除词、exe 路径匹配、冗余判定。

这一层是「数字准不准」的根，误伤一个通用宿主（node/trae）就会让用户清错东西，
所以用例写得比功能多。
"""

from __future__ import annotations

from app.core.matcher import first_match, keyword_hit, match_reason
from app.core.scanner import AgentStatus, ProcessMatch


# ---------- 关键字边界 ----------
def test_keyword_requires_word_boundary():
    assert keyword_hit("cursor.exe", "cursor")
    assert keyword_hit("c:/users/a/cursor/cursor.exe", "cursor")
    assert not keyword_hit("c:/bin/traefik.exe", "trae"), "trae 不该命中 traefik"
    assert keyword_hit("trae-cn.exe", "trae")


def test_keyword_is_case_insensitive():
    assert keyword_hit("d:/ai_agent/doubao/app/doubao.exe", "doubao")


def test_empty_haystack_never_matches():
    assert not keyword_hit("", "cursor")
    assert not keyword_hit("cursor.exe", "")


# ---------- 规则匹配 ----------
RULE = {
    "id": "demo",
    "name": "Demo",
    "process_names": ["demo.exe"],
    "cmdline_keywords": ["demo-agent"],
    "exclude_keywords": ["demo-agent-setup"],
}


def test_process_name_matches():
    reason = match_reason(RULE, "demo.exe", "")
    assert reason and "进程名" in reason


def test_cmdline_keyword_matches():
    reason = match_reason(RULE, "node.exe", "node c:/tools/demo-agent serve")
    assert reason and "关键字" in reason


def test_exclude_keyword_blocks_match():
    assert match_reason(RULE, "node.exe", "demo-agent-setup install") is None


def test_exe_hint_matches_install_path():
    """豆包装在 D 盘、命令行里没有关键字时，靠 exe 路径识别。"""
    rule = {
        "id": "doubao",
        "name": "豆包",
        "process_names": ["doubao.exe"],
        "exe_keywords": ["doubao"],
    }
    assert match_reason(
        rule, "file_utils_host.exe", "", exe_hint="d:/ai_agent/doubao/app/doubao.exe"
    )


def test_first_match_returns_earliest_rule():
    rules = [
        {"id": "a", "name": "A", "process_names": ["node.exe"]},
        {"id": "b", "name": "B", "cmdline_keywords": ["demo-agent"]},
    ]
    rule, reason = first_match(rules, "node.exe", "node demo-agent")
    assert rule is not None and rule["id"] == "a", "越靠前的规则优先"
    assert "进程名" in reason

    rule, reason = first_match(rules, "python.exe", "python demo-agent")
    assert rule is not None and rule["id"] == "b"


def test_cline_family_matches_vscode_extension_paths():
    """VS Code 扩展宿主命令行里是扩展目录名而不是独立的 cline 词。"""
    from app.core.config.rules import DEFAULT_RULES

    for ext in (
        "saoudrizwan.claude-dev-3.2.0",
        "RooVeterinaryInc.roo-cline-3.20.0",
        "kilocode.kilo-code-4.60.0",
    ):
        cmd = f'"node.exe" "c:/vscode/extensions/{ext}/dist/extension.js"'
        rule, reason = first_match(DEFAULT_RULES, "node.exe", cmd)
        assert rule is not None and rule["id"] == "cline", (ext, rule, reason)


def test_new_builtin_rules_match_their_own_processes():
    from app.core.config.rules import DEFAULT_RULES

    cases = [
        ("qoder.exe", "", "", "qoder"),
        ("kiro.exe", "", "", "kiro"),
        ("antigravity.exe", "", "", "antigravity"),
        ("zed.exe", "", "", "zed"),
        ("codebuddy.exe", "", "", "codebuddy"),
        ("marscode.exe", "", "", "marscode"),
        ("yuanbao.exe", "", "", "yuanbao"),
        ("file_utils_host.exe", "", "d:/apps/yuanbao/yuanbao.exe", "yuanbao"),
        ("goose.exe", "", "", "goose"),
        ("copilot.exe", "", "", "copilot"),
        ("node.exe", "node c:/npm/@github/copilot/index.js", "", "copilot"),
    ]
    for proc, cmd, exe_hint, expected in cases:
        rule, reason = first_match(DEFAULT_RULES, proc, cmd, exe_hint)
        assert rule is not None and rule["id"] == expected, (proc, cmd, exe_hint, rule, reason)


def test_new_builtin_rules_do_not_grab_common_lookalikes():
    from app.core.config.rules import DEFAULT_RULES

    # 常见词 / 相近拼写不应被新规则吞掉
    for proc, cmd in (
        ("node.exe", "node server.js --project kiro-notes-app"),
        ("python.exe", "python goose_weather.py"),
        ("chrome.exe", "chrome --url=https://qoder.example.com"),
    ):
        rule, _ = first_match(DEFAULT_RULES, proc, cmd)
        assert rule is None or rule["id"] not in {
            "kiro",
            "goose",
            "qoder",
            "antigravity",
            "zed",
            "codebuddy",
            "marscode",
        }, (proc, cmd, rule)


def test_disabled_rules_are_filtered_by_config(config):
    """禁用不是匹配层的事：由 Config.enabled_rules() 先过滤掉。"""
    config.set(
        "agents.rules",
        [
            {"id": "off", "name": "Off", "process_names": ["off.exe"], "enabled": False},
            {"id": "on", "name": "On", "process_names": ["on.exe"], "enabled": True},
        ],
    )

    enabled_ids = [rule["id"] for rule in config.enabled_rules()]

    assert "on" in enabled_ids and "off" not in enabled_ids


# ---------- 冗余判定 ----------
def _status(memory_mb: float, cpu: float, idle: float, running: bool = True) -> AgentStatus:
    status = AgentStatus(rule_id="x", name="X", running=running)
    status.total_memory_mb = memory_mb
    status.cpu_percent = cpu
    status.idle_sec = idle
    return status


def test_redundant_requires_all_three_conditions():
    assert _status(1200, 0.5, 120).is_redundant(800, 5.0, 60)
    assert not _status(1200, 40.0, 120).is_redundant(800, 5.0, 60), "CPU 忙不算冗余"
    assert not _status(1200, 0.5, 10).is_redundant(800, 5.0, 60), "空闲不够久不该提醒"
    assert not _status(200, 0.5, 120).is_redundant(800, 5.0, 60), "内存没过阈值"
    assert not _status(1200, 0.5, 120, running=False).is_redundant(800, 5.0, 60)


def test_cpu_is_sum_not_average():
    """20 个空闲子进程不能盖住 1 个满载进程：CPU 是求和，不是平均。"""
    status = AgentStatus(rule_id="x", name="X", running=True)
    status.processes = [
        ProcessMatch(pid=1, name="a.exe", memory_mb=100, private_mb=100, cpu_percent=95.0),
        *[
            ProcessMatch(pid=i, name="idle.exe", memory_mb=10, private_mb=10, cpu_percent=0.0)
            for i in range(2, 22)
        ],
    ]
    status.cpu_percent = sum(p.cpu_percent for p in status.processes)
    status.total_memory_mb = 1200
    status.idle_sec = 300

    assert status.cpu_percent == 95.0
    assert not status.is_redundant(800, 5.0, 60)


def test_cleanable_pids_skips_keep_hint():
    status = AgentStatus(rule_id="x", name="X", running=True)
    status.processes = [
        ProcessMatch(pid=1, name="a.exe", memory_mb=1, private_mb=1),
        ProcessMatch(
            pid=2, name="pwsh.exe", memory_mb=1, private_mb=1, can_clean=False, keep_hint="保留"
        ),
    ]
    assert status.cleanable_pids == [1]
