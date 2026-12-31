"""AP90 管理视图测试：只读摘要、计划任务状态、CLI 与设置页同源。"""

from __future__ import annotations

import json
from typing import Any, Dict

from app.core import admin_view, cli, i18n, rule_pack, schedule_task
from app.core.config import Config


def _base_policy(settings: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return {
        "schema": "ramc/policy",
        "version": 1,
        "organization": "测试团队",
        "description": "AP90 管理视图",
        "updated_at": "2026-12-20T09:30:00+08:00",
        "revision": 2,
        "settings": settings
        if settings is not None
        else {
            "monitor.scan_interval_sec": 30,
            "general.minimize_to_tray_on_close": True,
        },
    }


def _write_policy(tmp_path: Any) -> Any:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(_base_policy(), ensure_ascii=False), encoding="utf-8")
    return path


def test_build_admin_view_policy_and_readonly(tmp_path) -> None:
    policy_path = _write_policy(tmp_path)
    data_dir = tmp_path / "data"
    cfg = Config(path=str(data_dir / "config.json"), policy_path=policy_path)
    snapshot = admin_view.build_admin_view(cfg)
    assert snapshot["schema"] == "ramc/admin-view"
    assert snapshot["version"] == 1
    assert snapshot["readonly"] is True and snapshot["uploaded"] is False
    assert snapshot["app"]["version"]
    pol = snapshot["policy"]
    assert pol["active"] is True and pol["managed_count"] == 2
    assert pol["source"] == "file"
    assert pol["organization"] == "测试团队"
    assert pol["last_policy_time"] == "2026-12-20T09:30:00+08:00"
    assert pol["revision"] == 2
    keys = {item["key"]: item for item in pol["managed_keys"]}
    assert keys["monitor.scan_interval_sec"]["value"] == 30
    assert keys["monitor.scan_interval_sec"]["origin"] == "file"
    diag = snapshot["diagnostics"]
    assert diag["local_only"] is True and diag["uploaded"] is False
    assert "--admin-view --json" in diag["admin_view_command"]


def test_build_admin_view_no_policy_and_pending_change(tmp_path) -> None:
    cfg = Config(path=str(tmp_path / "data" / "config.json"), policy_path=tmp_path / "missing.json")
    snapshot = admin_view.build_admin_view(cfg)
    pol = snapshot["policy"]
    assert pol["active"] is False and pol["managed_keys"] == []
    assert pol["last_policy_time"] == ""
    assert snapshot["schedule"]["status"] in ("not_packaged", "unsupported", "disabled")


def test_admin_view_is_read_only(tmp_path) -> None:
    policy_path = _write_policy(tmp_path)
    data_dir = tmp_path / "data"
    cfg = Config(path=str(data_dir / "config.json"), policy_path=policy_path)
    before = {str(p): p.stat().st_mtime_ns for p in data_dir.rglob("*") if p.is_file()}
    admin_view.build_admin_view(cfg)
    after = {str(p): p.stat().st_mtime_ns for p in data_dir.rglob("*") if p.is_file()}
    assert before == after


def test_schedule_inspect_states_and_no_mutation(tmp_path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_query() -> str:
        calls.append(["query"])
        return ""

    monkeypatch.setattr(schedule_task, "_query_xml", fake_query)
    monkeypatch.setattr(schedule_task, "_windows", lambda: True)
    monkeypatch.setattr(schedule_task, "current_exe", lambda: r"C:\Apps\RamC\RamC.exe")

    state = schedule_task.inspect(False, ["09:00"], False, True)
    assert state["status"] == "backup_disabled" and state["ready"] is False

    state = schedule_task.inspect(True, ["09:00"], False, False)
    assert state["status"] == "schedule_disabled"

    state = schedule_task.inspect(True, [], False, True)
    assert state["status"] == "no_times"

    state = schedule_task.inspect(True, ["09:00"], False, True)
    assert state["status"] == "not_registered" and state["registered"] is False
    assert calls == [["query"]]

    xml_ready = (
        "<Task><Actions><Exec><Command>C:\\Apps\\RamC\\RamC.exe</Command>"
        "</Exec></Actions><Triggers><CalendarTrigger><StartBoundary>2026-12-20T09:00:00"
        "</StartBoundary></CalendarTrigger></Triggers></Task>"
    )
    monkeypatch.setattr(schedule_task, "_query_xml", lambda: xml_ready)
    state = schedule_task.inspect(True, ["09:00"], False, True)
    assert state["status"] == "ready" and state["ready"] is True
    assert state["registered_times"] == ["09:00"]

    state = schedule_task.inspect(True, ["10:00"], False, True)
    assert state["status"] == "pending_sync"

    state = schedule_task.inspect(True, ["09:00"], True, True)
    assert state["status"] == "pending_sync"

    monkeypatch.setattr(schedule_task, "current_exe", lambda: r"D:\Old\RamC.exe")
    state = schedule_task.inspect(True, ["09:00"], False, True)
    assert state["status"] == "outdated"

    monkeypatch.setattr(schedule_task, "current_exe", lambda: "")
    assert schedule_task.inspect(True, ["09:00"], False, True)["status"] == "not_packaged"
    monkeypatch.setattr(schedule_task, "_windows", lambda: False)
    assert schedule_task.inspect(True, ["09:00"], False, True)["status"] == "unsupported"


def test_admin_view_team_summary_audit_and_trust(tmp_path, monkeypatch) -> None:
    cfg = Config(path=str(tmp_path / "data" / "config.json"), policy_path=tmp_path / "missing.json")
    monkeypatch.setattr(
        rule_pack,
        "load_organization_trust",
        lambda path=None: rule_pack.OrgTrustStore(
            path=tmp_path / "org_trust.json",
            exists=True,
            keys=[{"key_id": "K1", "label": "团队"}],
            error="",
        ),
    )
    monkeypatch.setattr(rule_pack, "audit_path", lambda: tmp_path / "audit.json")
    monkeypatch.setattr(
        rule_pack,
        "load_audit_log",
        lambda path=None: (
            {
                "schema": rule_pack.AUDIT_SCHEMA,
                "version": rule_pack.AUDIT_VERSION,
                "entries": [
                    {
                        "timestamp": "2026-12-20T10:00:00+08:00",
                        "action": "import",
                        "ok": True,
                        "pack_id": "p1",
                    },
                    {
                        "timestamp": "2026-12-20T11:00:00+08:00",
                        "action": "import_preview",
                        "ok": True,
                        "pack_id": "p2",
                    },
                ],
            },
            "",
        ),
    )
    team = admin_view.build_admin_view(cfg)["team"]
    org = team["organization_rule_pack_trust"]
    assert org["enforced"] is True and len(org["keys"]) == 1
    audit = team["audit"]
    assert audit["count"] == 2 and audit["error"] == ""
    assert audit["last_event"]["action"] == "import_preview"
    assert audit["last_event"]["timestamp"] == "2026-12-20T11:00:00+08:00"


def test_cli_admin_view_json_matches_policy_status_and_text(tmp_path, capsys) -> None:
    policy_path = _write_policy(tmp_path)
    parsed = cli.parse_args(["prog", "--admin-view", "--json"])
    assert parsed["command"] == "admin_view" and "json" in parsed["flags"]

    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(policy_path),
            "--data-dir",
            str(tmp_path / "d1"),
            "--admin-view",
            "--json",
        ]
    )
    view = json.loads(capsys.readouterr().out)
    assert code == 0 and view["command"] == "admin_view" and view["ok"] is True
    assert view["policy"]["managed_count"] == 2
    assert view["policy"]["revision"] == 2

    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(policy_path),
            "--data-dir",
            str(tmp_path / "d1"),
            "--policy-status",
            "--json",
        ]
    )
    status = json.loads(capsys.readouterr().out)
    assert code == 0 and status["ok"] is True
    management = status["management"]
    assert management["schema"] == view["schema"]
    assert management["policy"] == view["policy"]
    assert (
        management["team"]["organization_rule_pack_trust"]
        == view["team"]["organization_rule_pack_trust"]
    )
    assert management["schedule"]["status"] == view["schedule"]["status"]

    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(policy_path),
            "--data-dir",
            str(tmp_path / "d1"),
            "--admin-view",
        ]
    )
    text = capsys.readouterr().out
    assert code == 0
    assert "管理视图（只读，不上传）" in text
    assert "misconfigured" not in text
    assert "monitor.scan_interval_sec" in text
    assert "--diag-pack" in text


def test_settings_policy_admin_summary_matches_cli_and_english(tmp_path, qtbot) -> None:
    from app.ui.settings import SettingsPage
    from app.ui.settings_policy import admin_summary_text

    policy_path = _write_policy(tmp_path)
    cfg = Config(path=str(tmp_path / "data" / "config.json"), policy_path=policy_path)
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    summary = page.lbl_admin_summary.text()
    assert "管理视图（只读，不上传）" in summary
    assert "程序版本" in summary
    assert "最后策略时间：2026-12-20T09:30:00+08:00" in summary
    assert "monitor.scan_interval_sec" in summary
    assert "--admin-view --json" in summary

    snapshot = admin_view.build_admin_view(cfg)
    assert str(snapshot["policy"]["managed_count"]) in summary
    assert snapshot["schedule"]["status_text"] in summary
    assert "自定义规则" in summary and "分发审计" in summary

    i18n.set_language("en")
    try:
        english = admin_summary_text(cfg)
        assert "Management view (read-only, no upload)" in english
        assert not any("\u4e00" <= ch <= "\u9fff" for ch in english), english
    finally:
        i18n.reset()


def test_admin_summary_english_active_policy(tmp_path) -> None:
    from app.ui.settings_policy import admin_summary_text

    policy_path = _write_policy(tmp_path)
    cfg = Config(path=str(tmp_path / "data" / "config.json"), policy_path=policy_path)
    i18n.set_language("en")
    try:
        english = admin_summary_text(cfg)
        assert "Enterprise policy: 2 managed items" in english
        assert "policy.json" in english
        assert "Scheduled task:" in english
        assert "Custom rules:" in english
        assert not any("\u4e00" <= ch <= "\u9fff" for ch in english), english
    finally:
        i18n.reset()
