"""AP107：安装目标 ACL、JSON/规则健壮性、CLI/策略信任边界与日志清洗回归。"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import log as app_log  # noqa: E402
from app.core import (  # noqa: E402
    cli,
    cli_update,
    datadir,
    policy,
    rule_pack,
    rule_template_io,
    safe_json,
)
from app.core import update as upd  # noqa: E402
from app.core.config import Config, rules_store  # noqa: E402
from tools import policy_sign  # noqa: E402

ADMIN_SID = "S-1-5-32-544"
SYSTEM_SID = "S-1-5-18"
USERS_SID = "S-1-5-32-545"
TRUSTED_INSTALLER_SID = (
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
)


def _load_setup_app():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "setup_app_ap107_under_test", ROOT / "installer" / "setup_app.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_app = _load_setup_app()


@pytest.fixture(autouse=True)
def _clean_overrides():
    datadir.clear_policy_override()
    datadir.clear_override()
    yield
    datadir.clear_policy_override()
    datadir.clear_override()


# ----------------------------------------------------------------------
# M-7：机器安装目标 ACL / 父链
# ----------------------------------------------------------------------
def _fake_machine_aces(*extra: Tuple[int, int, str, int]) -> list[Tuple[int, int, str, int]]:
    return [
        (0, 0, ADMIN_SID, 0x1F01FF),
        (0, 0, SYSTEM_SID, 0x1F01FF),
        (0, 0, USERS_SID, 0x1200A9),
        *extra,
    ]


def test_machine_install_acl_accepts_protected_ancestors_and_skips_inherit_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program_files = tmp_path / "ProgramFiles"
    program_files.mkdir()
    target = program_files / "RamC"
    # 仅继承（INHERIT_ONLY）ACE 不授予当前对象写权限，不应误伤合法 Program Files ACL。
    monkeypatch.setattr(
        setup_app,
        "_query_security_with_flags",
        lambda _p: (
            TRUSTED_INSTALLER_SID,
            _fake_machine_aces((0, 0x08, "S-1-5-32-546", 0x1F01FF)),
        ),
    )
    setup_app._validate_machine_install_security(target, program_files)


def test_machine_install_acl_rejects_user_owned_or_writable_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program_files = tmp_path / "ProgramFiles"
    program_files.mkdir()
    target = program_files / "RamC"
    monkeypatch.setattr(
        setup_app,
        "_query_security_with_flags",
        lambda _p: ("S-1-5-21-1000-1001", _fake_machine_aces()),
    )
    with pytest.raises(ValueError, match="属主"):
        setup_app._validate_machine_install_security(target, program_files)

    monkeypatch.setattr(
        setup_app,
        "_query_security_with_flags",
        lambda _p: (
            TRUSTED_INSTALLER_SID,
            _fake_machine_aces((0, 0, "S-1-5-32-556", 0x00000002)),
        ),
    )
    with pytest.raises(ValueError, match="非管理员主体写入"):
        setup_app._validate_machine_install_security(target, program_files)


def test_machine_install_outside_program_files_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Program Files 子树"):
        setup_app.validate_install_target(tmp_path / "RamC", machine=True)


def test_machine_install_rejects_existing_writable_dir_and_protects_new_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "ProgramFiles"
    output.mkdir()
    target = output / "RamC"
    fake_pf86 = tmp_path / "ProgramFilesX86"
    fake_pf86.mkdir()
    real_required = setup_app._required_known_folder

    def fake_required(csidl: int, label: str) -> Path:
        if label == "ProgramFiles":
            return output
        if label == "ProgramFilesX86":
            return fake_pf86
        return real_required(csidl, label)

    monkeypatch.setattr(setup_app, "_required_known_folder", fake_required)
    monkeypatch.setattr(setup_app, "_is_admin", lambda: True)

    # 已有父目录属主是普通用户：安装必须在写文件前拒绝。
    monkeypatch.setattr(
        setup_app,
        "_query_security_with_flags",
        lambda _p: ("S-1-5-21-1000-1001", _fake_machine_aces()),
    )
    with pytest.raises(ValueError, match="属主"):
        setup_app.install(target, machine=True, shortcuts=False, registry=False)
    assert not target.exists()

    # ACL 合规时新建目录必须套用管理员保护 ACL。
    monkeypatch.setattr(
        setup_app,
        "_query_security_with_flags",
        lambda _p: (TRUSTED_INSTALLER_SID, _fake_machine_aces()),
    )
    payload = tmp_path / "payload.exe"
    payload.write_bytes(b"payload")
    monkeypatch.setattr(setup_app, "payload_path", lambda: payload)
    protected: list[Path] = []
    monkeypatch.setattr(
        setup_app,
        "_apply_admin_security",
        lambda path, is_dir: protected.append(Path(path)),
    )
    exe = setup_app.install(target, machine=True, shortcuts=False, registry=False)
    assert exe == target / setup_app.EXE_NAME
    assert protected == [target]


# ----------------------------------------------------------------------
# M-8 / L-5：非有限 JSON、规则列表与元数据边界
# ----------------------------------------------------------------------
@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_safe_json_rejects_non_finite_json_constants(
    tmp_path: Path, literal: str
) -> None:
    raw, error = safe_json.parse_json_text(
        f'{{"value": {literal}}}', max_bytes=1024
    )
    assert raw is None and "非有限" in error
    file_path = tmp_path / "rules.json"
    file_path.write_text(f'{{"alert_mb": {literal}}}', encoding="utf-8")
    data, load_error = safe_json.load_json_file(file_path, max_bytes=1024)
    assert data is None and "非有限" in load_error


def test_rules_store_infinity_does_not_crash_and_limits_bounds(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "id": "bad-inf",
                        "alert_mb": float("inf"),
                        "process_names": ["Agent.exe"],
                    }
                ]
            },
            allow_nan=True,
        ),
        encoding="utf-8",
    )
    # 整份含 Infinity 的文件被拒绝，但 Config 启动不能崩溃。
    cfg = Config(str(config_path))
    assert cfg.rules_load_error and "非有限" in cfg.rules_load_error

    # 内部归一化遇到非有限 / 超范围数值只跳过该字段。
    for value in (float("inf"), float("-inf"), float("nan"), "NaN", "1e999", True):
        normalized = rules_store._normalize_rule({"id": "x", "alert_mb": value})
        assert normalized is not None
        assert "alert_mb" not in normalized or isinstance(normalized["alert_mb"], int)
    clamped = rules_store._normalize_rule({"id": "x", "alert_mb": 10**20})
    assert clamped is not None and clamped["alert_mb"] == rules_store.ALERT_MB_MAX

    entries = [{"id": f"rule-{i}", "process_names": ["a.exe"]} for i in range(520)]
    entries[0] = {
        "id": "rule-0",
        "process_names": [f"p-{j}.exe" for j in range(100)],
        "cmdline_patterns": ["same"] * 5000,
    }
    rules_path.write_text(json.dumps({"rules": entries}), encoding="utf-8")
    loaded, error = rules_store.load(rules_path)
    assert error == "" and len(loaded) == rules_store.MAX_RULE_ENTRIES
    assert len(loaded[0]["process_names"]) == rule_template_io.MAX_LIST_FIELD_ITEMS
    assert loaded[0]["cmdline_patterns"] == ["same"]


def test_rule_template_list_is_bounded_and_linear_time(tmp_path: Path) -> None:
    many_duplicates = ["Dup.exe"] * 100_000
    started = time.perf_counter()
    assert rule_template_io._as_list(many_duplicates) == ["dup.exe"]
    assert time.perf_counter() - started < 1.0

    unique = [f"item-{i}" for i in range(1000)]
    assert len(rule_template_io._as_list(unique)) == rule_template_io.MAX_LIST_FIELD_ITEMS
    long_item = rule_template_io._as_list(["x" * 1000])[0]
    assert len(long_item) == rule_template_io.MAX_LIST_ITEM_CHARS
    comma_text = ",".join(f"v{i}" for i in range(100_000))
    assert len(rule_template_io._as_list(comma_text)) == rule_template_io.MAX_LIST_FIELD_ITEMS

    bounded = rule_template_io._bounded_fields(
        {
            field: [f"{field}-{i}-" + "x" * 200 for i in range(100)]
            for field in rule_template_io._LIST_FIELDS
        }
    )
    total_items = sum(len(items) for items in bounded.values())
    total_chars = sum(len(item) for items in bounded.values() for item in items)
    assert total_items <= rule_template_io.MAX_LIST_TOTAL_ITEMS
    assert total_chars <= rule_template_io.MAX_LIST_TOTAL_CHARS

    # 超大模板文件解析与导入仍然有界。
    template = tmp_path / "big-template.json"
    template.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "name": "N" * 500,
                        "process_names": ["a.exe"] + [f"b{i}.exe" for i in range(5000)],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rules, error = rule_template_io.load_rules(template)
    assert error == "" and len(rules) == 1
    assert len(rules[0]["name"]) == rule_template_io.MAX_RULE_NAME_CHARS
    assert len(rules[0]["process_names"]) <= rule_template_io.MAX_LIST_FIELD_ITEMS


def test_rule_pack_metadata_rejects_overlong_or_non_string_fields() -> None:
    base = {"name": "团队规则", "version": "1.0.0", "publisher": "Acme"}
    meta = rule_pack._normalize_pack_meta(base)
    assert meta["name"] == "团队规则" and meta["publisher"] == "Acme"
    for field, limit in (
        ("name", rule_pack.MAX_PACK_NAME_CHARS),
        ("version", rule_pack.MAX_PACK_VERSION_CHARS),
        ("publisher", rule_pack.MAX_PACK_PUBLISHER_CHARS),
        ("description", rule_pack.MAX_PACK_DESCRIPTION_CHARS),
    ):
        payload = dict(base)
        payload[field] = "x" * (limit + 1)
        with pytest.raises(rule_pack.RulePackError, match="上限"):
            rule_pack._normalize_pack_meta(payload)
    for field in ("name", "publisher", "description", "version"):
        payload = dict(base)
        payload[field] = ["not", "text"]
        with pytest.raises(rule_pack.RulePackError, match="必须是字符串"):
            rule_pack._normalize_pack_meta(payload)


# ----------------------------------------------------------------------
# M-9：CLI 更新 / 回滚路径边界
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        r"\\server\share\manifest.json",
        r"\\?\C:\temp\manifest.json",
        r"\\.\C:\temp\manifest.json",
        "relative/manifest.json",
        r"C:\temp\manifest.json:alt",
        "",
    ],
)
def test_cli_update_rejects_non_local_paths(bad: str) -> None:
    assert cli_update._normalize_cli_file(bad, "清单")[0] is None
    assert cli_update.run_verify_update(bad, "", json_out=False) == 2


def test_cli_rollback_rejects_non_exe_and_remote_backup(tmp_path: Path) -> None:
    not_exe = tmp_path / "app.txt"
    not_exe.write_text("x", encoding="utf-8")
    assert cli_update._normalize_cli_exe(str(not_exe))[0] is None
    assert (
        cli_update.run_rollback_update("", str(not_exe), json_out=False) == 2
    )
    exe = tmp_path / "RamC.exe"
    exe.write_bytes(b"MZ")
    assert (
        cli_update.run_rollback_update(r"\\server\share\backup.exe", str(exe), json_out=False)
        == 2
    )
    used, error = upd.rollback_update(Path(not_exe))
    assert used is None and ".exe" in error


# ----------------------------------------------------------------------
# M-10：策略信任作用域、离线 verify 边界与报告
# ----------------------------------------------------------------------
def _keypair() -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.private_numbers()
    public = numbers.public_numbers
    private_key = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    public_key = {"n": private_key["n"], "e": private_key["e"]}
    return private_key, public_key


def _signed_policy(tmp_path: Path) -> Tuple[Path, Path]:
    private_key, public_key = _keypair()
    payload = policy.build_policy(
        {"monitor.scan_interval_sec": 15},
        organization="Acme",
        updated_at="2026-12-21",
        revision=1,
    )
    signed = policy.sign_policy_data(payload, private_key)
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(signed, ensure_ascii=False), encoding="utf-8")
    trust_path = tmp_path / "policy_trust.json"
    written, _key_id, error = policy.trust_policy_key(
        public_key, path=trust_path, label="本地自签"
    )
    assert written is not None and not error
    return policy_path, trust_path


def test_policy_sign_verify_does_not_trust_sibling_table_without_explicit_flag(
    tmp_path: Path, capsys
) -> None:
    policy_path, _trust_path = _signed_policy(tmp_path)
    capsys.readouterr()
    code = policy_sign.main(["verify", str(policy_path)])
    out = capsys.readouterr().out
    assert code == 1
    assert "管理员公钥已受信任" not in out
    assert "信任表：未加载" in out
    assert "本地同目录" in out

    code = policy_sign.main(
        ["verify", str(policy_path), "--trust", str(_trust_path), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["trust_scope"] == "explicit"
    assert payload["signature_status"] == "valid_trusted"

    code = policy_sign.main(
        ["verify", str(policy_path), "--trust", str(_trust_path)]
    )
    text = capsys.readouterr().out
    assert code == 0
    assert "显式指定信任表" in text
    assert "管理员公钥已受信任" not in text


def test_local_policy_scope_is_reported_and_never_claims_machine_admin_trust(
    tmp_path: Path, capsys
) -> None:
    policy_path, trust_path = _signed_policy(tmp_path)
    loaded = policy.load_policy(policy_path, use_registry=False, trust_path=trust_path)
    assert loaded.trust_scope == "local"
    assert loaded.signature_status == "valid_trusted"
    assert "管理员公钥已受信任" not in loaded.signature_detail
    assert "本地同目录信任表" in loaded.signature_detail
    assert any("非机器" in item for item in loaded.warnings)
    report = policy.compliance_report(loaded)
    assert report["trust_scope"] == "local"
    assert report["policy"]["trust_scope"] == "local"

    capsys.readouterr()
    code = cli.run_validate_policy(str(policy_path))
    text = capsys.readouterr().out
    assert code == 0
    assert "本地同目录信任表" in text
    assert "管理员公钥已受信任" not in text

    cfg = Config(
        str(tmp_path / "config.json"),
        policy_path=policy_path,
        policy_trust_path=trust_path,
    )
    code = cli.run_policy_status(cfg)
    status_text = capsys.readouterr().out
    assert code == 0
    assert "信任表：" in status_text and "本地同目录信任表" in status_text
    assert "管理员公钥已受信任" not in status_text

    out_path = tmp_path / "compliance.json"
    code = cli.run_policy_report(cfg, str(out_path))
    report_text = capsys.readouterr().out
    assert code == 0 and "本地同目录信任表" in report_text
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["trust_scope"] == "local"


def test_machine_policy_scope_uses_machine_trust_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_key, public_key = _keypair()
    root = tmp_path / "pd" / "RamC"
    root.mkdir(parents=True)
    machine_policy = root / "policy.json"
    machine_policy.write_text(
        json.dumps(
            policy.sign_policy_data(policy.build_policy({"monitor.scan_interval_sec": 15}), private_key),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    trust = root / "policy_trust.json"
    written, _kid, error = policy.trust_policy_key(public_key, path=trust)
    assert written is not None and not error
    monkeypatch.setattr(datadir, "machine_program_data_root", lambda: tmp_path / "pd")
    monkeypatch.setattr(datadir, "machine_policy_path", lambda: machine_policy)
    monkeypatch.setattr(policy, "_verify_machine_policy_path", lambda *_a, **_k: None)
    loaded = policy.load_policy(machine_policy, use_registry=False)
    assert loaded.trust_scope == "machine"
    assert loaded.signature_detail == (
        f"签名有效，管理员公钥已受信任（{loaded.signer_key_id}）"
    )


# ----------------------------------------------------------------------
# L-1：受管 CLI 批量 trim 阈值与跳过名单，显式选择语义区分
# ----------------------------------------------------------------------
def _managed_policy(tmp_path: Path) -> Path:
    policy_path = tmp_path / "policy.json"
    payload = policy.build_policy(
        {
            "cleanup.min_process_memory_mb": 500,
            "cleanup.skip_rule_ids": ["doubao"],
        },
        organization="Acme",
    )
    policy_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return policy_path


class _FakeScanner:
    def __init__(self, _config: Any) -> None:
        pass

    def scan(self, _rules: Any):
        return [
            SimpleNamespace(
                running=True,
                rule_id="doubao",
                name="豆包",
                cleanable_pids=[111],
            ),
            SimpleNamespace(
                running=True,
                rule_id="cursor",
                name="Cursor",
                cleanable_pids=[222],
            ),
        ]


def test_managed_cli_trim_batch_skips_ids_and_enforces_min_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    policy_path = _managed_policy(tmp_path)
    cfg = Config(
        str(tmp_path / "config.json"), policy_path=policy_path, policy_trust_path=tmp_path / "none.json"
    )
    monkeypatch.setattr(cli, "AgentScanner", _FakeScanner)
    from app.core.memory import CleanupResult

    calls: list[dict[str, Any]] = []

    def fake_cleanup(pids, options, **kwargs):
        calls.append({"pids": list(pids), "options": dict(options), **kwargs})
        return CleanupResult(success=True, freed_mb=1.0)

    monkeypatch.setattr("app.core.memory.cleanup", fake_cleanup)
    capsys.readouterr()

    # 批量模式：应用跳过名单（doubao 被排除），强制 respect_min_size=True。
    code = cli.run_trim(cfg, {}, apply=True, json_out=True)
    assert code == 0
    assert calls and calls[-1]["pids"] == [222]
    assert calls[-1]["respect_min_size"] is True

    # 显式 --agent 是手动选择：不受批量跳过名单限制，也不强制策略阈值。
    code = cli.run_trim(cfg, {"agent": "doubao"}, apply=True, json_out=True)
    assert code == 0
    assert calls[-1]["pids"] == [111]
    assert calls[-1]["respect_min_size"] is False

    # 无策略托管的 Config 不强制阈值。
    plain = Config(str(tmp_path / "plain" / "config.json"))
    code = cli.run_trim(plain, {}, apply=True, json_out=True)
    assert code == 0
    assert calls[-1]["respect_min_size"] is False


# ----------------------------------------------------------------------
# L-2：策略错误键名转义与 CLI 日志 / stderr 清洗
# ----------------------------------------------------------------------
def test_policy_errors_escape_control_characters() -> None:
    hostile = "cleanup.\x1b[31mbad"
    payload = policy.template_policy()
    payload["settings"] = {hostile: "x"}
    _norm, error = policy.parse_policy_data(payload)
    assert "\x1b" not in error and "\\x1b" in error

    top = policy.template_policy()
    top["\x1b]0;evil\x07"] = 1
    _norm, top_error = policy.parse_policy_data(top)
    assert top_error and "\x1b" not in top_error and "\\x1b" in top_error


def test_cli_logging_sanitizes_external_control_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    root = logging.getLogger(app_log.LOGGER_ROOT)
    old_handlers = list(root.handlers)
    old_configured = app_log._configured
    monkeypatch.setattr(app_log, "log_dir", lambda: tmp_path / "logs")
    root.handlers.clear()
    app_log._configured = False
    try:
        app_log.setup_cli_logging()
        logging.getLogger(f"{app_log.LOGGER_ROOT}.config").warning(
            "企业策略无效：%s", "未知配置项：'cleanup.\x1b[31mbad'"
        )
        captured = capsys.readouterr()
        assert "\x1b" not in captured.err
        assert "\\x1b" in captured.err

        # lastResort 也被替换，未挂应用 handler 的第三方 logger 不会直出控制字符。
        logging.getLogger("third.party").warning("external \x1b[2J")
        captured = capsys.readouterr()
        assert "\x1b" not in captured.err
    finally:
        root.handlers.clear()
        root.handlers.extend(old_handlers)
        app_log._configured = old_configured


def test_cli_policy_status_stderr_has_no_escape_sequence(
    tmp_path: Path, capsys
) -> None:
    bad_policy = tmp_path / "policy.json"
    bad_policy.write_text(
        json.dumps(
            policy.template_policy() | {"settings": {"cleanup.\x1b[31mbad": 1}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code = cli.handle(
        [
            "prog",
            "--policy-file",
            str(bad_policy),
            "--data-dir",
            str(tmp_path / "data"),
            "--policy-status",
        ]
    )
    captured = capsys.readouterr()
    assert code != 0
    assert "\x1b" not in captured.out
    assert "\x1b" not in captured.err