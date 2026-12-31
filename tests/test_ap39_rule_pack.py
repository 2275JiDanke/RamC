"""AP39（v0.58.0 / C3）：规则包校验、可选签名、可信公钥与 ramc:// 预览。"""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog

import app.ui.settings_rules as settings_rules_module
from app.core import cli, datadir
from app.core import rule_pack as rp
from app.core import url_protocol as up
from app.core.config import Config
from app.ui.rule_pack_dialog import RulePackPreviewDialog

TEST_PRIVATE_KEY = {
    "n": "b03dfa4e1ec71cf599a3c93f2e359df728fc0fd0a3c11677e69ac139650f01414e"
    "c98b47bc4e57b0c04ea6d4c5da6fc2e22a660521eb467355a44af388da7320f13"
    "b83f0c975dcd528765858d503944478e30539408d73ec0dff1f75044a7f933fb2"
    "1b843d8efc55db8ea818b6d219f842fb5f80bb3e667c78b4a261a984be849bd5c"
    "b7842825967c95b0be39a76f85cf4fff51657a1f866893c2a1482f19dad946543"
    "83dfa22248e41d9cea35022c8cf6bc31aa602ac0e5ea687bfe95ce16ede684568"
    "04a77ee06db5d601ba8cb616ccc33316c8e899ed81e7c307685545ef3a2c7faba"
    "db446a4d0735d7065b395824509e96aa18ad61964b54f794c1b60905",
    "e": "10001",
    "d": "4a1d462da3f3c7d1e092680711bfaa764dddf228a33487e6542bb0261ac17c9d"
    "a22c4f4e137a3e962dc8e58f84c49f4b2d20f756213577a2f8d8e64c13b909c1"
    "48b0e68353b524f0dedb25bbf59853b997bca06dbb1fc127fb9ad5f7b79e3c980"
    "7a936b91dca0b836f9946475e5a6c616289a357d7661e6329bf8ca9d547e575db"
    "8366fa99bd02a6f997d6c08206c2d80cb24476be5b539516eeaca7e3b54401f6e"
    "651f878683234f4643bc8446d7e4e43bbf1b199d82c070718ce5ab27af3b059d4"
    "326475db64055e179517611b775ebe19d71a7b4a3e63ffbe3c1c9b12628b2231b"
    "7bcef8eada866632adfd4ce5cdb18b33a9c7d972c2e9be000aaa6c12ff",
}


def _sample_pack(*, name: str = "测试规则包", version: str = "1.2.3", proc: str = "pack-agent.exe"):
    return rp.build_pack(
        [
            {
                "name": "打包 Agent",
                "vendor": "TestVendor",
                "process_names": [proc],
                "cmdline_keywords": ["--pack-test"],
            }
        ],
        name=name,
        version=version,
        publisher="测试发布者",
        description="单元测试规则包",
    )


def _write(pack: dict, path: Path) -> Path:
    saved, error = rp.write_pack(pack, path)
    assert saved is not None, error
    return saved


def test_build_pack_has_version_metadata_and_checksum():
    pack = _sample_pack()
    assert pack["schema"] == rp.SCHEMA
    assert pack["version"] == rp.FORMAT_VERSION
    assert pack["pack"]["name"] == "测试规则包"
    assert pack["pack"]["version"] == "1.2.3"
    assert pack["pack"]["publisher"] == "测试发布者"
    assert pack["checksum"]["algorithm"] == "sha256"
    assert pack["checksum"]["value"] == rp.digest_payload(pack)
    assert len(pack["rules"]) == 1
    assert "id" not in pack["rules"][0]


def test_load_pack_valid_dedup_and_unsigned_warning(tmp_path):
    path = _write(_sample_pack(), tmp_path / "pack.json")
    preview = rp.load_pack(path)
    assert preview.ok and preview.can_import
    assert preview.name == "测试规则包" and preview.version == "1.2.3"
    assert preview.checksum_ok
    assert preview.signature_status == "unsigned"
    assert len(preview.fresh) == 1 and preview.skipped == 0
    assert any("未签名" in item for item in preview.warnings)

    existing = [
        {"id": "x", "process_names": ["pack-agent.exe"], "cmdline_keywords": ["--pack-test"]}
    ]
    duplicate = rp.load_pack(path, existing)
    assert duplicate.ok and not duplicate.fresh and duplicate.skipped == 1
    assert not duplicate.can_import


def test_checksum_tamper_rejected(tmp_path):
    path = _write(_sample_pack(), tmp_path / "pack.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["pack"]["version"] = "9.9.9"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    preview = rp.load_pack(path)
    assert not preview.ok
    assert "SHA-256 校验失败" in preview.error


def test_schema_and_format_version_rejected(tmp_path):
    raw = _sample_pack()
    raw["schema"] = "other/schema"
    path = _write(raw, tmp_path / "bad-schema.json")
    assert "不是规则包" in rp.load_pack(path).error

    raw = _sample_pack()
    raw["version"] = 99
    raw["checksum"]["value"] = rp.digest_payload(raw)
    path = _write(raw, tmp_path / "bad-version.json")
    assert "格式版本 99 不受支持" in rp.load_pack(path).error


def test_pack_version_required_and_rules_required(tmp_path):
    raw = _sample_pack()
    raw["pack"]["version"] = ""
    raw["checksum"]["value"] = rp.digest_payload(raw)
    path = _write(raw, tmp_path / "no-version.json")
    assert "缺少版本号" in rp.load_pack(path).error

    raw = _sample_pack()
    raw["rules"] = [{"name": "无条件", "process_names": []}]
    raw["checksum"]["value"] = rp.digest_payload(raw)
    path = _write(raw, tmp_path / "no-rules.json")
    assert "没有可导入的规则" in rp.load_pack(path).error


def test_invalid_entries_skipped_with_warning(tmp_path):
    raw = _sample_pack()
    raw["rules"].append({"name": "缺条件", "process_names": []})
    raw["checksum"]["value"] = rp.digest_payload(raw)
    path = _write(raw, tmp_path / "mixed.json")
    preview = rp.load_pack(path)
    assert preview.ok and len(preview.fresh) == 1 and preview.skipped == 1
    assert any("1 条规则缺少匹配条件" in item for item in preview.warnings)


def test_rsa_sign_verified_untrusted_then_trusted(tmp_path):
    datadir.set_override(tmp_path / "data")
    pack = rp.sign_pack_with_private_key(_sample_pack(), TEST_PRIVATE_KEY)
    path = _write(pack, tmp_path / "signed.json")
    preview = rp.load_pack(path)
    assert preview.ok and preview.signature_status == "valid_untrusted"
    assert preview.signer_key_id and preview.can_import
    assert not preview.is_trusted_signer

    key_id, error = rp.trust_key(preview.signer_public_key, label="测试发布者")
    assert not error and key_id == preview.signer_key_id
    trusted = rp.load_pack(path)
    assert trusted.signature_status == "valid_trusted" and trusted.is_trusted_signer
    assert (tmp_path / "data" / "rule_pack_trust.json").exists()


def test_signature_tamper_and_wrong_key_rejected(tmp_path):
    signed = rp.sign_pack_with_private_key(_sample_pack(), TEST_PRIVATE_KEY)
    path = _write(signed, tmp_path / "signed.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["rules"][0]["vendor"] = "Tampered"
    raw["checksum"]["value"] = rp.digest_payload(raw)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    preview = rp.load_pack(path)
    assert not preview.ok and "签名校验失败" in preview.error
    assert preview.signature_status == "invalid" and not preview.can_import

    raw = copy.deepcopy(signed)
    raw["signature"]["key_id"] = "0000000000000000"
    _write(raw, path)
    assert "key_id 与公钥指纹不一致" in rp.load_pack(path).error

    raw = copy.deepcopy(signed)
    raw["signature"]["value"] = base64.b64encode(b"x" * 16).decode("ascii")
    _write(raw, path)
    assert "签名校验失败" in rp.load_pack(path).error


def test_unsupported_signature_algorithm_and_small_key_rejected():
    small = {"n": "c5", "e": "10001"}
    with pytest.raises(rp.RulePackError):
        rp.normalize_public_key(small)
    from app.core.rule_pack import _verify_signature

    raw = _sample_pack()
    raw["signature"] = {"algorithm": "md5", "public_key": {}, "value": ""}
    status, detail, _, _ = _verify_signature(raw)
    assert status == "invalid" and "不支持的签名算法" in detail


def test_url_build_parse_roundtrip_chinese_and_space(tmp_path):
    path = tmp_path / "规则 包.json"
    url = up.build_import_url(path)
    assert url.startswith("ramc://import?path=")
    parsed, error = up.parse_import_url(url)
    assert not error and parsed is not None
    assert parsed.resolve() == path.resolve()
    assert up.find_import_url(["prog.exe", "--foo", url, "tail"]) == url
    assert up.find_import_url(["prog.exe"]) == ""


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://example.com/x.json",
        "ramc://delete?path=C%3A%5Cx.json",
        "ramc://import/extra?path=C%3A%5Cx.json",
        "ramc://import?path=relative.json",
        "ramc://import?path=%5C%5Cserver%5Cshare%5Cx.json",
        "ramc://import?path=C%3A%5Cx.json&path=D%3A%5Cy.json",
        "ramc://import?other=1",
        "ramc://import?path=" + "a" * 3000,
        "ramc://import?path=C%3A%5Cx%0A.json",
    ],
)
def test_url_parse_rejects_bad_links(url):
    path, error = up.parse_import_url(url)
    assert path is None and error


def test_protocol_command_contains_placeholder():
    command = up.protocol_command()
    assert "%1" in command
    status = up.protocol_status()
    assert set(status) >= {"supported", "registered", "command", "current_command"}


def test_cli_parse_pack_and_url_options():
    parsed = cli.parse_args(["prog", "--export-pack", "a.json"])
    assert parsed["command"] == "export_pack" and parsed["values"]["path"] == "a.json"
    parsed = cli.parse_args(["prog", "--preview-pack", "ramc://import?path=C%3A%5Ca.json"])
    assert parsed["command"] == "preview_pack"
    assert parsed["values"]["source"].startswith("ramc://import")
    parsed = cli.parse_args(["prog", "--import-pack=x.json", "--apply", "--trust-signer"])
    assert parsed["command"] == "import_pack"
    assert {"apply", "trust_signer"} <= parsed["flags"]
    parsed = cli.parse_args(["prog", "--register-protocol"])
    assert parsed["command"] == "register_protocol"
    parsed = cli.parse_args(["prog", "ramc://import?path=C%3A%5Ca.json"])
    assert parsed["command"] == ""
    assert parsed["values"]["open_rule_pack_url"].startswith("ramc://import")


def test_cli_export_preview_import_requires_apply(tmp_path, capsys):
    cfg = Config(str(tmp_path / "config.json"))
    cfg.add_rule(
        {
            "id": "custom_cli_pack",
            "name": "CLI 自定义",
            "process_names": ["cli-pack-agent.exe"],
            "builtin": False,
        }
    )
    pack_path = tmp_path / "out" / "rules-pack.json"
    assert cli.handle(["prog", "--export-pack", str(pack_path)], cfg) == 0
    assert pack_path.exists()

    cfg2 = Config(str(tmp_path / "config2.json"))
    before = len(cfg2.rules)
    assert cli.handle(["prog", "--preview-pack", str(pack_path)], cfg2) == 0
    assert len(cfg2.rules) == before
    assert cli.handle(["prog", "--import-pack", str(pack_path)], cfg2) == 0
    assert len(cfg2.rules) == before, "未加 --apply 不得写入"
    assert cli.handle(["prog", "--import-pack", str(pack_path), "--apply"], cfg2) == 0
    assert len(cfg2.rules) == before + 1
    assert any(r["name"] == "CLI 自定义" for r in cfg2.rules)


def test_cli_import_pack_signed_trust_signer(tmp_path, monkeypatch):
    datadir.set_override(tmp_path / "data")
    cfg = Config(str(tmp_path / "config.json"))
    signed = rp.sign_pack_with_private_key(_sample_pack(proc="trusted-agent.exe"), TEST_PRIVATE_KEY)
    path = _write(signed, tmp_path / "signed.json")
    assert cli.handle(["prog", "--import-pack", str(path), "--apply"], cfg) == 0
    preview = rp.load_pack(path)
    assert preview.signature_status == "valid_untrusted"
    assert cli.handle(["prog", "--import-pack", str(path), "--apply", "--trust-signer"], cfg) == 0
    assert rp.load_pack(path).signature_status == "valid_trusted"


def test_rule_pack_preview_dialog_states(qapp, tmp_path, monkeypatch):
    datadir.set_override(tmp_path / "data")
    unsigned = rp.load_pack(_write(_sample_pack(), tmp_path / "u.json"))
    dialog = RulePackPreviewDialog(unsigned)
    assert dialog.table.rowCount() == 1
    assert dialog.btn_import.isEnabled()
    assert dialog.chk_trust.isHidden()
    assert "未签名" in dialog.preview.signature_detail
    dialog.close()

    signed = rp.load_pack(
        _write(rp.sign_pack_with_private_key(_sample_pack(), TEST_PRIVATE_KEY), tmp_path / "s.json")
    )
    dialog = RulePackPreviewDialog(signed)
    assert not dialog.chk_trust.isHidden()
    assert dialog.table.item(0, 0).text() == "新增"
    trusted_calls = []
    monkeypatch.setattr(
        "app.ui.rule_pack_dialog.trust_key",
        lambda key, label="": (trusted_calls.append(key["key_id"]) or key["key_id"], ""),
    )
    dialog.chk_trust.setChecked(True)
    dialog.btn_import.click()
    assert dialog.result() == QDialog.Accepted
    assert dialog.wants_trust and trusted_calls
    dialog.close()


def test_main_window_rule_pack_url_preview_only(main_window, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        settings_rules_module.SettingsRulesMixin,
        "import_rule_pack_from_source",
        lambda self, source: calls.append(source) or False,
    )
    path = tmp_path / "规则 包.json"
    url = up.build_import_url(path)
    main_window.on_instance_message(("rulepack:" + url).encode("utf-8"))
    assert calls == [url]
    assert main_window.stack.currentIndex() == 2
    assert any(r.get("id") for r in main_window.config.rules)


def test_settings_import_rule_pack_confirm_adds_and_cancel_keeps(
    main_window, tmp_path, monkeypatch
):
    path = _write(_sample_pack(proc="ui-pack-agent.exe"), tmp_path / "ui.json")
    page = main_window.settings_page
    before = len(main_window.config.rules)

    class RejectDialog:
        def __init__(self, preview, parent=None):
            self.preview = preview
            self.chk_trust = SimpleNamespace(isChecked=lambda: False, isVisible=lambda: False)

        def exec(self):
            return QDialog.Rejected

    monkeypatch.setattr(settings_rules_module, "RulePackPreviewDialog", RejectDialog)
    assert page.import_rule_pack_from_source(str(path)) is False
    assert len(main_window.config.rules) == before

    class AcceptDialog(RejectDialog):
        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(settings_rules_module, "RulePackPreviewDialog", AcceptDialog)
    assert page.import_rule_pack_from_source(str(path)) is True
    assert len(main_window.config.rules) == before + 1
    assert any(r["name"] == "打包 Agent" for r in main_window.config.rules)


def test_settings_has_pack_buttons_and_protocol_row(main_window):
    page = main_window.settings_page
    assert page.btn_export_pack.text() == "导出规则包"
    assert page.btn_import_pack.text() == "导入规则包"
    assert hasattr(page, "lbl_protocol_state") and hasattr(page, "btn_protocol")


def test_main_instance_message_for_rule_pack_url():
    import main as entry

    url = "ramc://import?path=C%3A%5Crules%5Cpack.json"
    msg = entry._instance_message(["prog", url], False, True)
    assert msg.decode("utf-8") == "rulepack:" + url
    assert not entry._wants_start_hidden(["prog", url], True, True)
    assert entry._instance_message(["prog", "--recover"], False, True) == b"resume"


def test_datadir_describes_trust_keys():
    labels = [label for label, _path in datadir.describe()]
    assert "规则包信任公钥" in labels
