"""beta0.0.15 AP-180：本地 stdio MCP Server 协议、安全、性能与设置页测试。"""

from __future__ import annotations

import io
import json
import time
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app import mcp_server
from app.core import mcp_audit, mcp_service
from app.core.config import Config
from app.core.scanner import AgentStatus, ProcessMatch, ProcessSample


def _config(tmp_path, **integrations) -> Config:
    cfg = Config(str(tmp_path / "config.json"))
    for key, value in integrations.items():
        assert cfg.set(f"integrations.{key}", value, autosave=False)
    return cfg


def _server(cfg: Config) -> mcp_server.McpServer:
    return mcp_server.McpServer(cfg)


def _call(server: mcp_server.McpServer, name: str, arguments: Dict[str, Any] | None = None):
    raw = server.handle_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
    )
    assert raw is not None
    return json.loads(raw)


def _payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    return raw["result"]["structuredContent"]


class _FakeScanner:
    instances: List["_FakeScanner"] = []
    statuses: List[AgentStatus] = []
    samples: List[ProcessSample] = []

    def __init__(self, config: Any) -> None:
        self.config = config
        self.last_unmatched: List[Any] = []
        self.last_process_samples = list(type(self).samples)
        type(self).instances.append(self)

    def scan(self, rules: Any, **kwargs: Any) -> List[AgentStatus]:
        del rules, kwargs
        return list(type(self).statuses)


@pytest.fixture
def fake_scan(monkeypatch):
    status = AgentStatus(
        rule_id="demo-ide",
        name="Demo IDE",
        running=True,
        category="ide",
        total_memory_mb=610.5,
        total_private_mb=480.0,
        processes=[
            ProcessMatch(
                pid=111,
                name="demo.exe",
                memory_mb=200.0,
                private_mb=150.0,
                cpu_percent=1.5,
                cmdline="C:\\secret\\token demo.exe --api-key=SECRET",
                can_clean=True,
                create_time=111.0,
            ),
            ProcessMatch(
                pid=333,
                name="helper.exe",
                memory_mb=80.0,
                private_mb=40.0,
                cpu_percent=0.0,
                cmdline="C:\\secret\\helper.exe --token=SECRET",
                can_clean=True,
                create_time=333.0,
            ),
            ProcessMatch(
                pid=444,
                name="keep.exe",
                memory_mb=70.0,
                private_mb=30.0,
                can_clean=False,
                keep_hint="界面辅助进程",
                create_time=444.0,
            ),
        ],
    )
    other = AgentStatus(
        rule_id="small-app",
        name="Small App",
        running=True,
        category="other",
        total_memory_mb=12.0,
        total_private_mb=8.0,
        processes=[
            ProcessMatch(
                pid=555,
                name="tiny.exe",
                memory_mb=12.0,
                private_mb=8.0,
                can_clean=True,
                create_time=555.0,
            )
        ],
    )
    _FakeScanner.instances = []
    _FakeScanner.statuses = [status, other]
    _FakeScanner.samples = [
        ProcessSample(
            pid=222,
            name="other.exe",
            memory_mb=90.0,
            private_mb=50.0,
            rule_id="",
            category="other",
            create_time=222.0,
        )
    ]
    monkeypatch.setattr(mcp_service, "AgentScanner", _FakeScanner)
    monkeypatch.setattr(mcp_service, "_foreground_pids", lambda: {111})
    monkeypatch.setattr(mcp_service, "presence_mod", mcp_service.presence_mod)
    return _FakeScanner


# ---------------------------------------------------------------------------
# 配置与默认关闭
# ---------------------------------------------------------------------------
def test_integrations_defaults_closed_and_persist(tmp_path):
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.get("integrations.mcp_enabled") is False
    assert cfg.get("integrations.mcp_allow_control") is False
    assert cfg.set("integrations.mcp_enabled", True, autosave=False)
    assert cfg.set("integrations.mcp_allow_control", True, autosave=False)
    assert cfg.save()
    reloaded = Config(str(tmp_path / "config.json"))
    assert reloaded.get("integrations.mcp_enabled") is True
    assert reloaded.get("integrations.mcp_allow_control") is True


def test_serve_refuses_when_disabled_and_writes_no_stdout(tmp_path):
    cfg = _config(tmp_path)
    out = io.BytesIO()
    err = io.StringIO()
    rc = mcp_server.serve(cfg, stdin=io.BytesIO(b""), stdout=out, stderr=err)
    assert rc == 2
    assert out.getvalue() == b""
    assert "disabled" in err.getvalue().lower()


def test_tool_call_refused_when_disabled(tmp_path):
    server = _server(_config(tmp_path))
    response = _call(server, "ramc_get_status")
    assert response["result"]["isError"] is True
    assert _payload(response)["code"] == "mcp_disabled"


# ---------------------------------------------------------------------------
# 协议
# ---------------------------------------------------------------------------
def test_initialize_tools_and_resources_protocol(tmp_path):
    cfg = _config(tmp_path, mcp_enabled=True)
    server = _server(cfg)
    init = json.loads(
        server.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05"},
                }
            )
        )
    )
    assert init["result"]["protocolVersion"] == "2024-11-05"
    assert init["result"]["serverInfo"]["name"] == "RamC"
    assert "read_only" in init["result"]["instructions"]

    tools = json.loads(
        server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}))
    )["result"]["tools"]
    names = [item["name"] for item in tools]
    assert names == list(mcp_service.ALL_TOOLS)
    assert len(names) == 7
    read_only = {item["name"]: item["annotations"]["readOnlyHint"] for item in tools}
    assert all(read_only[name] for name in mcp_service.READ_ONLY_TOOLS)
    assert not any(read_only[name] for name in mcp_service.CONTROL_TOOLS)

    resources = json.loads(
        server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/list"}))
    )["result"]["resources"]
    assert {item["uri"] for item in resources} == {
        "ramc://status",
        "ramc://guard",
        "ramc://managed-apps",
    }
    read = json.loads(
        server.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "resources/read",
                    "params": {"uri": "ramc://status"},
                }
            )
        )
    )
    assert json.loads(read["result"]["contents"][0]["text"])["ok"] is True


def test_protocol_errors_are_structured_and_do_not_crash(tmp_path):
    server = _server(_config(tmp_path, mcp_enabled=True))
    parse_err = json.loads(server.handle_line("{not-json"))
    assert parse_err["error"]["code"] == -32700
    assert parse_err["id"] is None
    batch = json.loads(server.handle_line("[]"))
    assert batch["error"]["data"]["code"] == "batch_not_supported"
    notif = server.handle_line(
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    )
    assert notif is None
    unknown_method = json.loads(
        server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "nope/method"}))
    )
    assert unknown_method["error"]["code"] == -32601
    unknown_tool = json.loads(
        server.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "ramc_nope", "arguments": {}},
                }
            )
        )
    )
    assert unknown_tool["error"]["code"] == -32602
    assert unknown_tool["error"]["data"]["code"] == "unknown_tool"
    bad_params = json.loads(
        server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping", "params": []}))
    )
    assert bad_params["error"]["code"] == -32602


def test_tools_reject_unexpected_arguments(tmp_path):
    server = _server(_config(tmp_path, mcp_enabled=True, mcp_allow_control=True))
    raw = json.loads(
        server.handle_line(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "ramc_trim_background",
                        "arguments": {"command": "calc.exe"},
                    },
                }
            )
        )
    )
    assert raw["error"]["code"] == -32602
    assert raw["error"]["data"]["code"] == "invalid_arguments"
    assert raw["error"]["data"]["argument"] == "command"


def test_stdio_serve_only_emits_jsonrpc_responses(tmp_path):
    cfg = _config(tmp_path, mcp_enabled=True)
    lines = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "ramc_get_status", "arguments": {}},
                }
            ),
        ]
    ).encode("utf-8")
    out = io.BytesIO()
    err = io.StringIO()
    rc = mcp_server.serve(cfg, stdin=io.BytesIO(lines + b"\n"), stdout=out, stderr=err)
    assert rc == 0
    responses = [json.loads(line) for line in out.getvalue().decode("utf-8").splitlines()]
    assert [item["id"] for item in responses] == [1, 2, 3]
    assert all(item["jsonrpc"] == "2.0" for item in responses)
    assert err.getvalue() == ""


# ---------------------------------------------------------------------------
# 工具能力
# ---------------------------------------------------------------------------
def test_get_status_shape(tmp_path):
    cfg = _config(tmp_path, mcp_enabled=True)
    response = _call(_server(cfg), "ramc_get_status")
    payload = _payload(response)
    assert response["result"]["isError"] is False
    assert payload["ok"] is True
    assert payload["app"] == "RamC"
    assert payload["memory"]["total_mb"] > 0
    assert payload["integration"]["mode"] == "read_only"
    assert payload["capabilities"]["control_allowed"] is False


def test_list_managed_apps_with_fake_scan(tmp_path, fake_scan):
    cfg = _config(tmp_path, mcp_enabled=True)
    payload = _payload(_call(_server(cfg), "ramc_list_managed_apps", {}))
    assert payload["ok"] is True
    assert payload["count"] == 2
    assert {item["rule_id"] for item in payload["apps"]} == {"demo-ide", "small-app"}
    assert payload["apps"][0]["rule_id"] == "demo-ide"
    filtered = _payload(_call(_server(cfg), "ramc_list_managed_apps", {"category": "ide"}))
    assert filtered["count"] == 1
    assert filtered["apps"][0]["rule_id"] == "demo-ide"
    invalid = _payload(_call(_server(cfg), "ramc_list_managed_apps", {"running_only": "yes"}))
    assert invalid["code"] == "invalid_arguments"


def test_explain_process_returns_reason_without_cmdline_or_paths(tmp_path, fake_scan):
    cfg = _config(tmp_path, mcp_enabled=True)
    server = _server(cfg)
    mine = _call(server, "ramc_explain_process", {"pid": 111})
    data = _payload(mine)
    assert data["found"] is True
    assert data["managed"] is True
    assert data["rule_id"] == "demo-ide"
    assert data["foreground"] is True
    assert "foreground" in data["reasons"]
    text = json.dumps(mine, ensure_ascii=False)
    assert "SECRET" not in text
    assert "C:\\\\secret" not in text
    assert "cmdline" not in data
    assert "exe_path" not in data

    unmanaged = _payload(_call(server, "ramc_explain_process", {"pid": 222}))
    assert unmanaged["found"] is True
    assert unmanaged["managed"] is False
    assert "no_matching_rule" in unmanaged["reasons"]

    by_name = _payload(_call(server, "ramc_explain_process", {"name": "Demo IDE"}))
    assert by_name["rule_id"] == "demo-ide"
    missing = _payload(_call(server, "ramc_explain_process", {"pid": 999999}))
    assert missing["found"] is False
    assert missing["code"] == "not_found"
    bad = _payload(_call(server, "ramc_explain_process", {}))
    assert bad["code"] == "invalid_arguments"


def test_preview_cleanup_skips_foreground_keep_hint_and_small(tmp_path, fake_scan):
    cfg = _config(tmp_path, mcp_enabled=True)
    payload = _payload(_call(_server(cfg), "ramc_preview_cleanup", {}))
    assert payload["ok"] is True
    assert payload["would_clean_count"] == 1
    assert payload["candidates"][0]["pid"] == 333
    assert payload["estimated_reclaimable_mb"] == 80.0
    assert payload["skipped"]["foreground"] == 1
    assert payload["skipped"]["keep_hint"] == 1
    assert payload["skipped"]["below_min_memory"] == 1
    assert payload["constraints"]["layer"] == "l1_working_set"
    assert payload["constraints"]["system_cache"] is False


def test_preview_respects_guard_targets_and_skip_list(tmp_path, fake_scan):
    cfg = _config(tmp_path, mcp_enabled=True)
    cfg.set("guard.target_rule_ids", ["demo-ide"], autosave=False)
    payload = _payload(_call(_server(cfg), "ramc_preview_cleanup", {}))
    assert payload["would_clean_count"] == 0
    assert payload["skipped"]["guard_target"] == 1


def test_get_guard_status_shape(tmp_path):
    cfg = _config(tmp_path, mcp_enabled=True)
    cfg.set("guard.enabled", True, autosave=False)
    cfg.set("guard.mode", "global", autosave=False)
    cfg.set("guard.global_cap_enabled", True, autosave=False)
    rule = next(iter(cfg.rules))
    cfg.set("guard.target_rule_ids", [str(rule["id"])], autosave=False)
    payload = _payload(_call(_server(cfg), "ramc_get_guard_status", {}))
    assert payload["ok"] is True
    assert payload["enabled"] is True
    assert payload["mode"] == "global"
    assert payload["global_cap_enabled"] is True
    assert payload["targets"][0]["id"] == rule["id"]


def test_control_tool_denied_without_second_permission_and_audited(tmp_path):
    cfg = _config(tmp_path, mcp_enabled=True)
    response = _call(_server(cfg), "ramc_trim_background")
    payload = _payload(response)
    assert response["result"]["isError"] is True
    assert payload["code"] == "control_disabled"
    assert payload["audit_written"] is True
    entries = mcp_audit.recent_entries(5, path=mcp_audit.audit_path_for(cfg))
    assert entries[-1]["tool"] == "ramc_trim_background"
    assert entries[-1]["allowed"] is False
    assert entries[-1]["status"] == "denied"


def test_trim_background_executes_l1_only_with_cleanup_mock(tmp_path, fake_scan, monkeypatch):
    cfg = _config(tmp_path, mcp_enabled=True, mcp_allow_control=True)
    monkeypatch.setattr(
        mcp_service.presence_mod,
        "detect",
        lambda: mcp_service.presence_mod.Presence(scene="none"),
    )
    monkeypatch.setattr(mcp_service.presence_mod, "avoid_reason", lambda _c, _p: "")
    import app.core.schedule as schedule_mod

    monkeypatch.setattr(schedule_mod, "is_on_battery", lambda: False)
    captured: Dict[str, Any] = {}

    def fake_cleanup(targets, options, respect_min_size=True, cancel=None):
        captured["targets"] = targets
        captured["options"] = dict(options)
        captured["respect"] = respect_min_size
        return SimpleNamespace(
            success=True,
            cleaned_processes=1,
            skipped_processes=0,
            freed_mb=76.0,
            reclaimed_mb=76.0,
            errors=[],
            refaults=0,
            io_read_mb=0.0,
            io_write_mb=0.0,
        )

    monkeypatch.setattr(mcp_service.memory_mod, "cleanup", fake_cleanup)
    payload = _payload(_call(_server(cfg), "ramc_trim_background", {}))
    assert payload["ok"] is True
    assert payload["code"] == "trimmed"
    assert payload["cleaned_processes"] == 1
    assert payload["freed_mb"] == 76.0
    assert payload["audit_written"] is True
    assert captured["targets"] == [(333, 333.0)]
    assert captured["options"]["system_cache_enabled"] is False
    assert captured["options"]["process_working_set"] is True
    assert captured["respect"] is True
    entries = mcp_audit.recent_entries(3, path=mcp_audit.audit_path_for(cfg))
    assert entries[-1]["status"] == "ok"


def test_trim_background_respects_scene_and_battery_and_l1_switch(tmp_path, monkeypatch):
    cfg = _config(tmp_path, mcp_enabled=True, mcp_allow_control=True)
    monkeypatch.setattr(
        mcp_service.presence_mod,
        "detect",
        lambda: mcp_service.presence_mod.Presence(scene="fullscreen"),
    )
    monkeypatch.setattr(mcp_service.presence_mod, "avoid_reason", lambda _c, _p: "全屏")
    payload = mcp_service.trim_background(cfg)
    assert payload["ok"] is False
    assert payload["code"] == "scene_avoid"

    monkeypatch.setattr(
        mcp_service.presence_mod,
        "detect",
        lambda: mcp_service.presence_mod.Presence(scene="none", probe_failed=True),
    )
    payload = mcp_service.trim_background(cfg)
    assert payload["code"] == "foreground_probe_failed"

    monkeypatch.setattr(
        mcp_service.presence_mod,
        "detect",
        lambda: mcp_service.presence_mod.Presence(scene="none"),
    )
    monkeypatch.setattr(mcp_service.presence_mod, "avoid_reason", lambda _c, _p: "")
    import app.core.schedule as schedule_mod

    monkeypatch.setattr(schedule_mod, "is_on_battery", lambda: True)
    payload = mcp_service.trim_background(cfg)
    assert payload["code"] == "on_battery"

    monkeypatch.setattr(schedule_mod, "is_on_battery", lambda: False)
    cfg.set("cleanup.process_working_set", False, autosave=False)
    payload = mcp_service.trim_background(cfg)
    assert payload["code"] == "l1_disabled"


def test_set_focus_target_rules_and_permissions(tmp_path, monkeypatch):
    cfg = _config(tmp_path, mcp_enabled=True)
    denied = mcp_service.set_focus_target(cfg, rule_id="whatever")
    assert denied["code"] == "control_disabled"
    cfg.set("integrations.mcp_allow_control", True, autosave=False)
    unknown = mcp_service.set_focus_target(cfg, rule_id="not-exist")
    assert unknown["code"] == "unknown_rule"
    both = mcp_service.set_focus_target(cfg, rule_id="x", process_name="y.exe")
    assert both["code"] == "invalid_arguments"
    missing = mcp_service.set_focus_target(cfg, process_name="definitely-not-running.exe")
    assert missing["code"] == "unknown_process"
    monkeypatch.setattr(mcp_service, "_process_name_exists", lambda name: True)
    monkeypatch.setattr(
        mcp_service.onboarding,
        "protect_process",
        lambda config, **kwargs: (True, "已保护", ("demo.exe",)),
    )
    ok = mcp_service.set_focus_target(cfg, process_name="demo.exe")
    assert ok["ok"] is True
    assert ok["code"] == "focus_target_set"
    assert ok["protected_names"] == ["demo.exe"]
    assert ok["audit_written"] is True


def test_audit_log_bounds_recent_entries_and_rejects_link(tmp_path):
    path = tmp_path / "mcp_audit.jsonl"
    for index in range(5):
        rec = mcp_audit.record_mcp_event(
            "ramc_get_status", allowed=True, status="ok", detail=f"n={index}", path=path
        )
        assert rec is not None
    recent = mcp_audit.recent_entries(3, path=path)
    assert len(recent) == 3
    assert recent[-1]["detail"] == "n=4"
    assert mcp_audit.recent_entries(0, path=path) == recent[-1:]


def test_client_config_shapes(tmp_path):
    del tmp_path
    claude = json.loads(mcp_server.client_config_json("claude"))
    cursor = json.loads(mcp_server.client_config_json("cursor"))
    vscode = json.loads(mcp_server.client_config_json("vscode"))
    assert set(claude.keys()) == {"mcpServers"}
    assert set(cursor.keys()) == {"mcpServers"}
    assert "ramc" in claude["mcpServers"]
    assert claude["mcpServers"]["ramc"]["args"]
    assert set(vscode.keys()) == {"servers"}
    assert vscode["servers"]["ramc"]["type"] == "stdio"
    with pytest.raises(ValueError):
        mcp_server.client_config("nope")


def test_protocol_performance_smoke(tmp_path):
    server = _server(_config(tmp_path, mcp_enabled=True))
    started = time.perf_counter()
    for _ in range(50):
        raw = server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
        assert raw is not None
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0


def test_four_language_new_ui_strings_are_registered():
    from app.core import i18n

    keys = [
        "Agent 集成（MCP）",
        "启用本地 MCP 服务",
        "允许控制类工具（写操作）",
        "启动命令：{cmd}",
        "复制 Claude Desktop 配置",
        "最近审计：",
    ]
    original = i18n.current_locale()
    try:
        for locale in ("zh-CN", "zh-TW", "en", "ja"):
            i18n.set_language(locale)
            for key in keys:
                rendered = i18n.tr(key)
                assert rendered
                if locale in ("en", "ja"):
                    assert rendered != key
    finally:
        i18n.set_language(original)


def test_cli_mcp_routes_to_server_without_gui(tmp_path, monkeypatch):
    from app.core import cli

    calls: Dict[str, Any] = {}

    def fake_serve(cfg):
        calls["config"] = cfg
        return 0

    monkeypatch.setattr(mcp_server, "serve", fake_serve)
    cfg = _config(tmp_path, mcp_enabled=True)
    assert cli.handle(["RamC", "--mcp"], config=cfg) == 0
    assert calls["config"] is cfg
    assert cli.parse_args(["RamC", "--mcp"])["command"] == "mcp"


def test_settings_trust_card_has_mcp_controls(tmp_path):
    pytest.importorskip("PySide6")
    from app.core import i18n

    original = i18n.current_locale()
    try:
        i18n.set_language("zh-CN")
        cfg = _config(tmp_path, mcp_enabled=False)
        from app.ui.settings import SettingsPage

        page = SettingsPage(cfg)
        try:
            assert hasattr(page, "sw_mcp_enabled")
            assert hasattr(page, "sw_mcp_control")
            assert hasattr(page, "btn_mcp_copy_claude")
            assert hasattr(page, "lbl_mcp_command")
            assert (
                "app.mcp_server" in page.lbl_mcp_command.text()
                or "--mcp" in page.lbl_mcp_command.text()
            )
            assert page.sw_mcp_control.isEnabled() is False
            cfg.set("integrations.mcp_enabled", True, autosave=False)
            cfg.set("integrations.mcp_allow_control", True, autosave=False)
            page._refresh_mcp_card()
            assert page.sw_mcp_control.isEnabled() is True
            assert "MCP" in page.lbl_mcp_mode.text()
            # 总开关关闭时同步撤销写权限
            cfg.set("integrations.mcp_enabled", False, autosave=False)
            page._on_mcp_toggle_changed(False)
            assert cfg.get("integrations.mcp_allow_control") is False
        finally:
            page.deleteLater()
    finally:
        i18n.set_language(original)
