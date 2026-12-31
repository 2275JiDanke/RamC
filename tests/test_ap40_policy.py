"""AP40（v0.59.0 / C4）：企业策略只读层、CLI、ADMX 与设置页可见性。"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.core import cli, datadir, policy
from app.core.config import Config
from app.ui.settings import SettingsPage

ROOT = Path(__file__).resolve().parents[1]
NS = {"a": "http://schemas.microsoft.com/GroupPolicy/2006/07/PolicyDefinitions"}


def _valid_policy(settings: dict | None = None, **extra) -> dict:
    payload = {
        "schema": policy.POLICY_SCHEMA,
        "version": policy.POLICY_VERSION,
        "organization": "Acme",
        "description": "测试企业策略",
        "updated_at": "2026-12-19",
        "settings": settings
        if settings is not None
        else {
            "monitor.scan_interval_sec": 15,
            "monitor.silent_mode": True,
        },
    }
    payload.update(extra)
    return payload


def _write_policy(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _clean_policy_override():
    datadir.clear_policy_override()
    yield
    datadir.clear_policy_override()
    datadir.clear_override()


def test_template_policy_is_valid_and_writes_atomically(tmp_path):
    template = policy.template_policy()
    assert template["schema"] == policy.POLICY_SCHEMA
    assert template["version"] == policy.POLICY_VERSION
    normalized, error = policy.parse_policy_data(template)
    assert error == "" and normalized["settings"] == {}

    written, err = policy.write_template(tmp_path / "sub" / "template.json")
    assert written is not None and err == ""
    loaded = json.loads(written.read_text(encoding="utf-8"))
    assert loaded["schema"] == policy.POLICY_SCHEMA
    assert loaded["settings"] == {}


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (lambda p: p.update(schema="wrong"), "schema"),
        (lambda p: p.update(version=2), "版本"),
        (lambda p: p.update(version=True), "版本"),
        (lambda p: p.pop("settings"), None),
        (lambda p: p.update(settings=[]), "settings"),
        (lambda p: p.update(extra=1), "不支持"),
        (lambda p: p.update(organization="x" * 201), "过长"),
        (lambda p: p.update(settings={"ui.theme": "dark"}), "不允许"),
        (lambda p: p.update(settings={"agent.rules": []}), "不允许"),
        (lambda p: p.update(settings={"nope.key": 1}), "不允许"),
    ],
)
def test_parse_policy_rejects_malformed_whole_file(mutate, needle):
    payload = _valid_policy()
    mutate(payload)
    _normalized, error = policy.parse_policy_data(payload)
    assert error
    if needle:
        assert needle in error


def test_parse_policy_accepts_bom_and_list_values(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(
        "\ufeff"
        + json.dumps(
            _valid_policy({"cleanup.schedule_times": ["12:00", "18:30"]}),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    snapshot = policy.load_policy(path, use_registry=False)
    assert snapshot.ok and snapshot.file_ok and snapshot.active
    assert snapshot.settings["cleanup.schedule_times"] == ["12:00", "18:30"]
    assert snapshot.source == "file"
    assert snapshot.origin_label("cleanup.schedule_times") == "policy.json"


@pytest.mark.parametrize(
    "key, value, ok",
    [
        ("monitor.silent_mode", True, True),
        ("monitor.silent_mode", 1, False),
        ("monitor.scan_interval_sec", 15, True),
        ("monitor.scan_interval_sec", 1.5, False),
        ("monitor.scan_interval_sec", 1, False),
        ("monitor.scan_interval_sec", 9999, False),
        ("monitor.scan_interval_sec", "15", False),
        ("cleanup.schedule_times", ["12:00"], True),
        ("cleanup.schedule_times", "12:00", False),
        ("cleanup.schedule_times", ["bad"], False),
    ],
)
def test_validate_setting_is_strict(key, value, ok):
    valid, fixed, error = policy.validate_setting(key, value)
    assert valid is ok, error
    if ok:
        assert fixed == value


def test_load_policy_missing_is_silent_not_error(tmp_path):
    snapshot = policy.load_policy(tmp_path / "missing.json", use_registry=False)
    assert not snapshot.exists and not snapshot.file_ok
    assert snapshot.error == "" and not snapshot.active and snapshot.ok
    assert snapshot.settings == {}


@pytest.mark.parametrize(
    "content, needle",
    [
        ("{not json", "JSON"),
        (json.dumps({"schema": "ramc/policy", "version": 1, "settings": {"x": 1}}), "不合法"),
        ("x" * (policy.MAX_POLICY_BYTES + 10), "上限"),
    ],
)
def test_load_policy_bad_file_is_rejected_as_a_whole(tmp_path, content, needle):
    path = tmp_path / "policy.json"
    path.write_text(content, encoding="utf-8")
    snapshot = policy.load_policy(path, use_registry=False)
    assert snapshot.exists and not snapshot.file_ok
    assert "无效" in snapshot.error and needle in snapshot.error
    assert snapshot.settings == {} and not snapshot.ok
    assert snapshot.source == "invalid"


def test_load_policy_empty_settings_warns_but_ok(tmp_path):
    path = _write_policy(tmp_path / "policy.json", _valid_policy({}))
    snapshot = policy.load_policy(path, use_registry=False)
    assert snapshot.ok and snapshot.file_ok and not snapshot.active
    assert any("没有包含" in w for w in snapshot.warnings)


def test_validate_policy_file_missing_and_valid(tmp_path):
    missing, ok = policy.validate_policy_file(tmp_path / "none.json")
    assert not ok and "不存在" in missing.error
    path = _write_policy(tmp_path / "policy.json", _valid_policy())
    snapshot, ok = policy.validate_policy_file(path)
    assert ok and snapshot.file_ok and snapshot.settings["monitor.scan_interval_sec"] == 15


def test_file_and_gpo_merge_with_gpo_priority(tmp_path):
    path = _write_policy(
        tmp_path / "policy.json",
        _valid_policy({"monitor.scan_interval_sec": 15, "monitor.silent_mode": True}),
    )
    snapshot = policy.load_policy(
        path,
        registry_reader=lambda: {
            "ScanIntervalSec": 45,
            "AlertThresholdMb": 900,
            "SilentMode": 0,
        },
    )
    assert snapshot.ok and snapshot.source == "file+registry"
    assert snapshot.settings["monitor.scan_interval_sec"] == 45
    assert snapshot.settings["monitor.silent_mode"] is False
    assert snapshot.settings["monitor.alert_threshold_mb"] == 900
    assert snapshot.origins["monitor.alert_threshold_mb"] == "gpo"
    assert snapshot.origins["monitor.scan_interval_sec"] == "gpo"
    assert "组策略" in snapshot.origin_label("monitor.alert_threshold_mb")


def test_gpo_schedule_times_accepts_string_and_invalid_items_are_skipped():
    snapshot = policy.load_policy(
        registry_reader=lambda: {
            "ScheduleTimes": "08:00, 12:30",
            "ScanIntervalSec": 99999,
            "AgentLimitMb": "not-a-number",
            "AutoScan": 1,
            "EcoEnabled": "yes",
        },
        use_registry=True,
    )
    assert snapshot.settings["cleanup.schedule_times"] == ["08:00", "12:30"]
    assert snapshot.settings["monitor.auto_scan"] is True
    assert "monitor.scan_interval_sec" not in snapshot.settings
    assert "monitor.agent_limit_mb" not in snapshot.settings
    assert "eco.enabled" not in snapshot.settings
    assert len(snapshot.warnings) == 3
    assert snapshot.source == "registry"


def test_gpo_reader_failure_does_not_block_file_policy(tmp_path):
    path = _write_policy(tmp_path / "policy.json", _valid_policy())
    snapshot = policy.load_policy(
        path, registry_reader=lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    assert snapshot.ok and snapshot.active
    assert snapshot.settings["monitor.scan_interval_sec"] == 15
    assert "boom" in snapshot.registry_error


def test_gpo_invalid_file_does_not_block_gpo_values(tmp_path):
    bad = tmp_path / "policy.json"
    bad.write_text("{broken", encoding="utf-8")
    snapshot = policy.load_policy(bad, registry_reader=lambda: {"SilentMode": 1})
    assert not snapshot.ok
    assert snapshot.error and snapshot.registry_error == ""
    assert snapshot.settings["monitor.silent_mode"] is True
    assert snapshot.source == "registry"


def test_check_and_build_policy_returns_normalized():
    built = policy.build_policy(
        {"monitor.silent_mode": True}, organization="Org", updated_at="2026-12-19"
    )
    assert built["organization"] == "Org" and built["settings"] == {"monitor.silent_mode": True}
    with pytest.raises(policy.PolicyError):
        policy.build_policy({"monitor.scan_interval_sec": 99999})


def test_config_applies_policy_read_only_and_never_writes_back(tmp_path):
    path = _write_policy(
        tmp_path / "policy.json",
        _valid_policy({"monitor.scan_interval_sec": 15, "monitor.silent_mode": True}),
    )
    cfg = Config(tmp_path / "config.json")
    assert cfg.policy_path == path and cfg.policy.active
    assert cfg.get("monitor.scan_interval_sec") == 15
    assert cfg.get("monitor.silent_mode") is True
    assert cfg.is_managed("monitor.scan_interval_sec")

    assert cfg.set("monitor.scan_interval_sec", 5) is False
    assert cfg.get("monitor.scan_interval_sec") == 15
    assert "企业策略" in cfg.last_policy_error

    assert cfg.set("monitor.alert_threshold_mb", 1200) is True
    assert cfg.get("monitor.alert_threshold_mb") == 1200
    on_disk = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert on_disk["monitor"]["scan_interval_sec"] == 5
    assert on_disk["monitor"]["alert_threshold_mb"] == 1200
    assert "silent_mode" not in on_disk["monitor"] or on_disk["monitor"]["silent_mode"] is False

    reloaded = Config(tmp_path / "config.json")
    assert reloaded.get("monitor.scan_interval_sec") == 15
    assert reloaded.get("monitor.alert_threshold_mb") == 1200


def test_config_explicit_policy_path_and_clear_policy_recovers_user_value(tmp_path):
    user = Config(tmp_path / "config.json")
    assert user.set("monitor.auto_scan", True) is True
    policy_path = _write_policy(
        tmp_path / "custom-policy.json", _valid_policy({"monitor.auto_scan": False})
    )
    cfg = Config(tmp_path / "config.json", policy_path=policy_path)
    assert cfg.get("monitor.auto_scan") is False
    assert cfg.set("monitor.auto_scan", True) is False
    on_disk = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert on_disk["monitor"]["auto_scan"] is True

    # 移除策略后按用户层恢复
    policy_path.unlink()
    reloaded = Config(tmp_path / "config.json", policy_path=policy_path)
    assert reloaded.get("monitor.auto_scan") is True
    assert not reloaded.is_managed("monitor.auto_scan")


def test_config_invalid_policy_is_reported_and_ignored(tmp_path):
    (tmp_path / "policy.json").write_text("{oops", encoding="utf-8")
    cfg = Config(tmp_path / "config.json")
    assert not cfg.policy.ok and "无效" in cfg.policy.error
    assert cfg.get("monitor.scan_interval_sec") == 5


def test_datadir_policy_path_override_and_describe(tmp_path, monkeypatch):
    monkeypatch.delenv(datadir.POLICY_ENV_VAR, raising=False)
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "pd"))
    assert datadir.policy_path() == tmp_path / "pd" / "RamC" / "policy.json"
    datadir.set_policy_override(str(tmp_path / "x.json"))
    assert datadir.policy_path() == tmp_path / "x.json"
    assert ("企业策略", str(tmp_path / "x.json")) in datadir.describe()
    datadir.clear_policy_override()
    monkeypatch.setenv(datadir.POLICY_ENV_VAR, str(tmp_path / "env.json"))
    assert datadir.policy_path() == tmp_path / "env.json"


def test_cli_parse_policy_arguments(tmp_path):
    parsed = cli.parse_args(["prog", "--policy-status", "--json"])
    assert parsed["command"] == "policy_status" and "json" in parsed["flags"]

    parsed = cli.parse_args(["prog", "--policy-file", str(tmp_path / "p.json"), "--paths"])
    assert parsed["values"]["policy_file"] == str(tmp_path / "p.json")

    parsed = cli.parse_args(["prog", f"--policy-file={tmp_path / 'q.json'}", "--paths"])
    assert parsed["values"]["policy_file"] == str(tmp_path / "q.json")

    parsed = cli.parse_args(["prog", "--validate-policy", str(tmp_path / "v.json"), "--json"])
    assert parsed["command"] == "validate_policy" and parsed["values"]["path"].endswith("v.json")

    parsed = cli.parse_args(["prog", "--validate-policy"])
    assert parsed["command"] == "validate_policy" and "path" not in parsed["values"]

    parsed = cli.parse_args(["prog", "--export-policy-template", str(tmp_path / "t.json")])
    assert parsed["command"] == "export_policy_template"

    with pytest.raises(ValueError):
        cli.parse_args(["prog", "--policy-file="])


def test_cli_validate_export_and_status_json(tmp_path, capsys):
    pol = _write_policy(tmp_path / "policy.json", _valid_policy())
    data_dir = tmp_path / "data"

    code = cli.handle(["prog", "--validate-policy", str(pol), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True and payload["settings_count"] == 2

    code = cli.handle(["prog", "--validate-policy", str(tmp_path / "missing.json"), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1 and payload["ok"] is False

    tpl = tmp_path / "template.json"
    code = cli.handle(["prog", "--export-policy-template", str(tpl), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True and tpl.is_file()

    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(pol),
            "--data-dir",
            str(data_dir),
            "--policy-status",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["active"] is True
    assert payload["effective"]["monitor.scan_interval_sec"] == 15
    assert payload["effective"]["monitor.silent_mode"] is True

    bad = tmp_path / "bad.json"
    bad.write_text("{bad", encoding="utf-8")
    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(bad),
            "--data-dir",
            str(data_dir),
            "--policy-status",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1 and payload["ok"] is False and "无效" in payload["error"]


def test_cli_text_outputs_mention_policy(tmp_path, capsys):
    pol = _write_policy(tmp_path / "policy.json", _valid_policy())
    code = cli.handle(
        ["prog", "--policy-file", str(pol), "--data-dir", str(tmp_path / "d2"), "--policy-status"]
    )
    out = capsys.readouterr().out
    assert (
        code == 0
        and "企业策略已生效" in out
        and "Acme" in out
        and "monitor.scan_interval_sec" in out
    )

    code = cli.handle(["prog", "--validate-policy", str(pol)])
    assert code == 0 and "校验通过" in capsys.readouterr().out


def test_settings_page_shows_policy_card_and_locks_managed_widgets(tmp_path, qtbot):
    _write_policy(tmp_path / "policy.json", _valid_policy())
    cfg = Config(tmp_path / "config.json")
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    text = page.lbl_policy_state.text()
    assert "企业策略已生效：2 项" in text and "Acme" in text
    assert "monitor.scan_interval_sec = 15" in text
    assert page._bound_widgets["monitor.scan_interval_sec"].isEnabled() is False
    assert page.sw_silent.isEnabled() is False
    assert page._bound_widgets["monitor.alert_threshold_mb"].isEnabled() is True
    assert "由企业策略管理" in page._bound_widgets["monitor.scan_interval_sec"].toolTip()
    assert str(tmp_path / "policy.json") in page.lbl_policy_detail.text()


def test_settings_page_unconfigured_and_invalid_policy_states(tmp_path, qtbot):
    cfg = Config(tmp_path / "config.json")
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    assert "未配置企业策略" in page.lbl_policy_state.text()

    (tmp_path / "policy.json").write_text("{bad", encoding="utf-8")
    cfg2 = Config(tmp_path / "config.json")
    page2 = SettingsPage(cfg2)
    qtbot.addWidget(page2)
    assert "策略文件无效" in page2.lbl_policy_state.text()


def test_admx_adml_xml_matches_registry_mapping():
    admx_path = ROOT / "installer" / "admx" / "RamC.admx"
    root = ET.parse(admx_path).getroot()
    policies = root.findall(".//a:policy", NS)
    names = [node.get("valueName") for node in policies]
    assert names == [spec.value_name for spec in policy.REGISTRY_SETTINGS]
    for node in policies:
        assert node.get("key") == policy.REGISTRY_POLICY_PATH
        assert node.get("class") == "Machine"
        assert node.find("a:parentCategory", NS) is not None

    admx_text = admx_path.read_text(encoding="utf-8")
    refs = set(re.findall(r"\$\(string\.([A-Za-z0-9_]+)\)", admx_text))
    for lang in ("zh-CN", "en-US"):
        adml_path = ROOT / "installer" / "admx" / lang / "RamC.adml"
        adml_root = ET.parse(adml_path).getroot()
        ids = {node.get("id") for node in adml_root.findall(".//a:string", NS)}
        assert refs.issubset(ids), f"{lang} 缺少字符串：{sorted(refs - ids)}"
        pres_ids = {node.get("id") for node in adml_root.findall(".//a:presentation", NS)}
        assert {
            "ScanIntervalSecEdit",
            "AlertThresholdMbEdit",
            "AgentLimitMbEdit",
            "SystemAlertThresholdPctEdit",
            "ScheduleTimesEdit",
        }.issubset(pres_ids)


def test_policy_example_and_deploy_scripts_exist_and_validate(tmp_path):
    example = ROOT / "installer" / "policy.example.json"
    doc = json.loads(example.read_text(encoding="utf-8-sig"))
    normalized, error = policy.parse_policy_data(doc)
    assert error == "" and normalized["settings"]

    deploy = ROOT / "tools" / "deploy_policy.ps1"
    remove = ROOT / "tools" / "remove_policy.ps1"
    assert deploy.is_file() and remove.is_file()
    deploy_text = deploy.read_text(encoding="utf-8")
    assert "ProgramData" in deploy_text and "InstallAdmx" in deploy_text
    assert "-Remove" in remove.read_text(encoding="utf-8")

    import subprocess

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(deploy),
            "-Validate",
            "-Source",
            str(example),
        ],
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    # Windows PowerShell 5.1 的输出编码取决于宿主控制台（UTF-8 或 GBK），两种都接受
    output = ""
    for enc in ("utf-8", "gb18030"):
        try:
            output = result.stdout.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    assert "校验通过" in output, result.stdout


def test_installer_policy_validation_and_deploy(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "setup_app_under_test", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    valid = _write_policy(tmp_path / "policy.json", _valid_policy())
    assert module.validate_policy_source(valid)["schema"] == policy.POLICY_SCHEMA

    for content in (
        "{bad",
        json.dumps({"schema": "x", "version": 1, "settings": {}}),
        json.dumps({"schema": policy.POLICY_SCHEMA, "version": 1, "settings": []}),
    ):
        bad = tmp_path / "bad.json"
        bad.write_text(content, encoding="utf-8")
        with pytest.raises((OSError, ValueError)):
            module.validate_policy_source(bad)

    pd = tmp_path / "pd"
    pd.mkdir()
    monkeypatch.setattr(module, "_program_data_dir", lambda: pd)
    monkeypatch.setattr(
        module, "_ensure_secure_policy_dir", lambda target: target.mkdir(exist_ok=True)
    )
    monkeypatch.setattr(module, "_apply_admin_security", lambda path, is_dir: None)
    monkeypatch.setattr(module, "_validate_policy_object", lambda path, is_dir, **kwargs: None)
    target = module.deploy_machine_policy(valid)
    assert target == pd / "RamC" / "policy.json"
    assert target.read_text(encoding="utf-8") == valid.read_text(encoding="utf-8")
