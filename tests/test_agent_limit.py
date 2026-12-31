"""AP17：单 Agent 限值告警（v0.37.0）。

用户实测反馈「后台占用低了，但它不干活、不提醒」的根因是旧判定要求
「内存超阈值 + CPU≤5% + 空闲≥60 秒」三条同时成立。这里锁死新语义：
限值只看内存，一过线就提醒；限值可按单条 Agent 覆盖；冷却与自动回收可控。
"""

from __future__ import annotations

from app.core.config import Config
from app.core.scanner import AgentStatus
from app.ui.dashboard import ROLE_ID


def _status(memory_mb: float, cpu: float = 60.0, idle: float = 0.0, **kwargs) -> AgentStatus:
    return AgentStatus(
        rule_id=kwargs.pop("rule_id", "doubao"),
        name=kwargs.pop("name", "豆包"),
        running=kwargs.pop("running", True),
        total_memory_mb=memory_mb,
        total_private_mb=memory_mb,
        cpu_percent=cpu,
        idle_sec=idle,
        **kwargs,
    )


def _manager(window, monkeypatch):
    """把 _show 换成记录器，避免真的弹顶层窗口。"""
    alerts = window.alerts
    calls: list[dict] = []
    monkeypatch.setattr(
        alerts,
        "_show",
        lambda status, reason="idle", limit_mb=0.0, auto_cleaned=False: calls.append(
            {
                "rule_id": status.rule_id,
                "reason": reason,
                "limit": limit_mb,
                "auto_cleaned": auto_cleaned,
            }
        ),
    )
    return alerts, calls


def test_limit_alert_fires_while_agent_is_busy(main_window, monkeypatch):
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_enabled", True, autosave=False)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)

    # CPU 很高、完全没有空闲：旧逻辑永远不报，新逻辑必须报
    alerts.check([_status(1200.0, cpu=80.0, idle=0.0)], snapshot=type("S", (), {"percent": 10.0})())

    assert calls and calls[0]["reason"] == "limit"
    assert calls[0]["limit"] == 800


def test_per_rule_limit_overrides_default(main_window, monkeypatch):
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)

    # 这条规则自己设了 2048，900MB 没到它的线
    alerts.check([_status(900.0, alert_mb=2048)], snapshot=type("S", (), {"percent": 10.0})())
    assert calls == []

    # 过了自己的线就报，并且报告的是自己的限值
    alerts.check([_status(2100.0, alert_mb=2048)], snapshot=type("S", (), {"percent": 10.0})())
    assert calls and calls[0]["limit"] == 2048


def test_limit_alert_respects_cooldown(main_window, monkeypatch):
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)
    main_window.config.set("monitor.agent_limit_cooldown_sec", 900, autosave=False)
    snapshot = type("S", (), {"percent": 10.0})()

    alerts.check([_status(1500.0)], snapshot)
    alerts.check([_status(1500.0)], snapshot)
    assert len(calls) == 1, "冷却期内不应重复弹卡"


def test_limit_alert_can_be_turned_off(main_window, monkeypatch):
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_enabled", False, autosave=False)
    main_window.config.set("monitor.alert_enabled", False, autosave=False)

    alerts.check([_status(4096.0, cpu=60.0)], snapshot=type("S", (), {"percent": 10.0})())
    assert calls == []


def test_limit_alert_survives_idle_alert_switch_off(main_window, monkeypatch):
    """关掉「Agent 冗余内存提醒」只应停止空闲告警，不该连带静音单 Agent 限值提醒。"""
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_enabled", True, autosave=False)
    main_window.config.set("monitor.alert_enabled", False, autosave=False)

    alerts.check([_status(4096.0, cpu=80.0)], snapshot=type("S", (), {"percent": 10.0})())
    assert len(calls) == 1 and calls[0]["reason"] == "limit"

    # 打开空闲提醒后，另一个同时满足空闲冗余条件的超限 Agent 也只走限值通道，不弹第二张卡
    main_window.config.set("monitor.alert_enabled", True, autosave=False)
    alerts.check(
        [_status(4096.0, cpu=0.0, idle=999.0, rule_id="claude-code")],
        snapshot=type("S", (), {"percent": 10.0})(),
    )
    assert [call["reason"] for call in calls] == ["limit", "limit"]


def test_over_limit_agent_does_not_double_popup_via_idle_path(main_window, monkeypatch):
    """限值通道在冷却期内也不回落到空闲通道，避免同一 Agent 弹两张卡。"""
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)
    main_window.config.set("monitor.alert_enabled", True, autosave=False)
    main_window.config.set("monitor.alert_threshold_mb", 800, autosave=False)
    snapshot = type("S", (), {"percent": 10.0})()
    busy = _status(4096.0, cpu=80.0, idle=0.0)
    idle = _status(4096.0, cpu=0.0, idle=999.0)

    alerts.check([busy], snapshot)
    alerts.check([idle], snapshot)
    assert [call["reason"] for call in calls] == ["limit"]


def test_idle_redundancy_still_reported(main_window, monkeypatch):
    """限值关闭时，旧的「占着内存却空闲」这条路径不能被改坏。"""
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_enabled", False, autosave=False)
    main_window.config.set("monitor.alert_enabled", True, autosave=False)
    main_window.config.set("monitor.alert_threshold_mb", 800, autosave=False)
    main_window.config.set("monitor.alert_sustain_sec", 60, autosave=False)

    alerts.check(
        [_status(1200.0, cpu=1.0, idle=120.0)], snapshot=type("S", (), {"percent": 10.0})()
    )
    assert calls and calls[0]["reason"] == "idle"


def test_auto_clean_requests_cleanup(main_window, monkeypatch):
    alerts, calls = _manager(main_window, monkeypatch)
    main_window.config.set("monitor.agent_limit_mb", 800, autosave=False)
    main_window.config.set("monitor.agent_limit_auto_clean", True, autosave=False)
    cleaned: list[str] = []
    # v0.44.0（M7）：自动回收走同步回调，只有真正提交清理才写冷却并宣称已回收
    alerts.clean_handler = lambda rule_id: (cleaned.append(rule_id), True)[1]

    alerts.check([_status(1600.0)], snapshot=type("S", (), {"percent": 10.0})())
    assert cleaned == ["doubao"]
    assert calls and calls[0]["reason"] == "limit"
    assert calls[0]["auto_cleaned"] is True


def test_alert_mb_persists_through_save_and_reload(config):
    rule_id = config.rules[0]["id"]
    assert config.update_rule(rule_id, {"alert_mb": 1234})

    reloaded = Config(config.path)
    assert reloaded.get_rule(rule_id)["alert_mb"] == 1234
    assert reloaded.get("monitor.agent_limit_mb") == 800, "新字段要有默认值"


def test_rules_table_exposes_limit_column(main_window):
    page = main_window.settings_page
    table = page.rules_table
    assert table.columnCount() == 8
    assert table.horizontalHeaderItem(6).text() == "限值 MB"
    assert table.horizontalHeaderItem(7).text() == "来源"

    rule_id = main_window.config.rules[0]["id"]
    assert table.item(0, 6).text() == "默认"
    main_window.config.update_rule(rule_id, {"alert_mb": 900})
    page._load_rules()
    assert table.item(0, 6).text() == "900"


def test_dashboard_apply_agent_limit_persists_and_updates_tooltip(main_window):
    """控制台右键改阈值：写进 rules.json、当前行 tooltip 立即刷新、设置页规则表同步。"""
    dashboard = main_window.dashboard
    status = _status(300.0, rule_id="doubao", name="豆包")
    dashboard.set_statuses([status])
    # 先建出设置页，验证联动刷新
    table = main_window.settings_page.rules_table
    seen: list[tuple[str, int]] = []
    dashboard.agentLimitChanged.connect(lambda rule_id, value: seen.append((rule_id, value)))

    dashboard._apply_agent_limit(status, 1200)

    rule = main_window.config.get_rule("doubao")
    assert rule is not None and rule["alert_mb"] == 1200
    assert status.alert_mb == 1200
    assert seen == [("doubao", 1200)]
    root = dashboard.tree.invisibleRootItem()
    item = next(
        root.child(i)
        for i in range(root.childCount())
        if root.child(i).data(0, ROLE_ID) == "doubao"
    )
    assert "告警阈值 1200 MB（自定义" in item.toolTip(1)
    row = next(
        r
        for r in range(table.rowCount())
        if table.item(r, 1) is not None and table.item(r, 1).text() == "豆包"
    )
    assert table.item(row, 6).text() == "1200"

    # 设回 0 = 跟随默认
    dashboard._apply_agent_limit(status, 0)
    assert main_window.config.get_rule("doubao")["alert_mb"] == 0
    assert "告警阈值 800 MB（跟随默认" in item.toolTip(1)
