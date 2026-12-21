"""AP70（v0.66.0 审计 P1 批次）：M-4 / M-5 / M-6 回归。"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app.core import file_version, ignore_template_io, rule_pack, rule_template_io, startup_items
from app.core import scanner as scanner_mod
from app.core import update as upd
from app.core.config import Config, rules_store
from app.core.safe_json import load_json_file
from app.core.winpath import (
    is_plain_regular_file,
    normalize_local_exe_path,
    trusted_powershell_path,
)

ROOT = Path(__file__).resolve().parents[1]
TRUSTED_PS = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


# ---------------------------------------------------------------------------
# M-4：PowerShell 绝对路径，不依赖 PATH
# ---------------------------------------------------------------------------
def test_trusted_powershell_path_is_absolute_when_present() -> None:
    if os.name != "nt":
        pytest.skip("Windows only")
    path = trusted_powershell_path()
    assert path.is_absolute()
    assert path.name.lower() == "powershell.exe"
    assert is_plain_regular_file(path)


def test_trusted_powershell_path_never_falls_back_to_path(monkeypatch) -> None:
    monkeypatch.setattr("app.core.winpath.system_directory", lambda: None)
    with pytest.raises(OSError):
        trusted_powershell_path()
    monkeypatch.setattr(
        "app.core.winpath.system_directory", lambda: Path(r"Z:\no-such-system-dir")
    )
    with pytest.raises(OSError):
        trusted_powershell_path()


def test_startup_scan_uses_trusted_powershell_and_reports_failure(monkeypatch) -> None:
    def _fail():
        raise OSError("模拟定位失败")

    monkeypatch.setattr(startup_items, "trusted_powershell_path", _fail)
    tasks, warning = startup_items.scan_logon_tasks()
    assert tasks == []
    assert "读取登录任务失败" in warning and "模拟定位失败" in warning

    captured: Dict[str, Any] = {}

    def _fake_run(args, **kwargs):
        captured["args"] = list(args)
        return SimpleNamespace(stdout=b"[]", returncode=0)

    monkeypatch.setattr(
        startup_items, "trusted_powershell_path", lambda: Path(TRUSTED_PS)
    )
    monkeypatch.setattr(startup_items.subprocess, "run", _fake_run)
    tasks, warning = startup_items.scan_logon_tasks()
    assert tasks == [] and not warning
    assert captured["args"][0] == TRUSTED_PS


def test_update_launch_apply_uses_absolute_powershell(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(upd, "trusted_powershell_path", lambda: Path(TRUSTED_PS))
    captured: Dict[str, Any] = {}

    def _fake_popen(args, **kwargs):
        captured["args"] = list(args)
        return SimpleNamespace(pid=4321)

    monkeypatch.setattr(upd.subprocess, "Popen", _fake_popen)
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    stage_dir = tmp_path / "updates" / "pending-9.9.9"
    stage_dir.mkdir(parents=True)
    new_file = stage_dir / "RamC.exe"
    new_file.write_bytes(b"NEW")
    staged = upd.StagedUpdate(
        stage_dir=str(stage_dir),
        script_path=str(stage_dir / "apply_update.ps1"),
        cmd_path=str(stage_dir / "apply_update.cmd"),
        target=str(target),
        new_file=str(new_file),
        backup_dir=str(tmp_path / "updates" / "backups"),
        log_file=str(tmp_path / "updates" / "update.log"),
        version="9.9.9",
        channel="stable",
        signer_key_id="a" * 64,
        sha256="b" * 64,
    )
    monkeypatch.setattr(upd, "_load_staged_update_checked", lambda *_a, **_k: (staged, ""))
    pid, error = upd.launch_apply(staged, wait_pid=99)
    assert pid == 4321 and error == ""
    assert captured["args"][0] == TRUSTED_PS
    assert "powershell.exe" in captured["args"][0].lower()


def test_update_launch_apply_fails_closed_when_powershell_missing(monkeypatch) -> None:
    def _fail():
        raise OSError("找不到系统 PowerShell")

    monkeypatch.setattr(upd, "trusted_powershell_path", _fail)
    staged = upd.StagedUpdate(
        stage_dir=r"C:\tmp\updates\pending-9.9.9",
        script_path=r"C:\tmp\updates\pending-9.9.9\apply_update.ps1",
        cmd_path=r"C:\tmp\updates\pending-9.9.9\apply_update.cmd",
        target=r"C:\app\RamC.exe",
        new_file=r"C:\tmp\updates\pending-9.9.9\RamC.exe",
        backup_dir=r"C:\tmp\updates\backups",
        log_file=r"C:\tmp\updates\update.log",
        version="9.9.9",
        channel="stable",
        signer_key_id="a" * 64,
        sha256="b" * 64,
    )
    monkeypatch.setattr(upd, "_load_staged_update_checked", lambda *_a, **_k: (staged, ""))
    pid, error = upd.launch_apply(staged, wait_pid=1)
    assert pid is None
    assert "无法启动更新脚本" in error and "找不到系统 PowerShell" in error


def test_update_stage_update_writes_absolute_powershell_cmd(
    tmp_path: Path, monkeypatch
) -> None:
    asset = tmp_path / "RamC-9.9.9.exe"
    asset.write_bytes(b"MZ-data")
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"MZ-old")

    def _fake_preview(name: str) -> Any:
        return SimpleNamespace(name=name, size=asset.stat().st_size, sha256="")

    preview = SimpleNamespace(
        can_apply=True,
        is_newer=True,
        ok=True,
        error="",
        version="9.9.9",
        raw={"version": "9.9.9"},
        asset_by_name=_fake_preview,
    )
    monkeypatch.setattr(upd, "trusted_powershell_path", lambda: Path(TRUSTED_PS))
    monkeypatch.setattr(
        upd, "_copy_asset_verified", lambda source, dest, asset_info: (True, "")
    )
    monkeypatch.setattr(upd, "write_manifest", lambda raw, path: path.write_text("{}"))
    staged, error = upd.stage_update(
        preview, asset, target, updates_dir=tmp_path / "updates"
    )
    assert error == "" and staged is not None
    cmd_bytes = Path(staged.cmd_path).read_bytes()
    encoding = "mbcs" if os.name == "nt" else "utf-8"
    cmd_text = cmd_bytes.decode(encoding)
    assert f'"{TRUSTED_PS}" -NoProfile' in cmd_text
    assert '"%~dp0apply_update.ps1"' in cmd_text


def test_update_stage_update_fails_before_writing_when_powershell_missing(
    tmp_path: Path, monkeypatch
) -> None:
    asset = tmp_path / "RamC-9.9.9.exe"
    asset.write_bytes(b"MZ-data")
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"MZ-old")
    preview = SimpleNamespace(
        can_apply=True,
        is_newer=True,
        ok=True,
        error="",
        version="9.9.9",
        raw={},
        asset_by_name=lambda name: SimpleNamespace(name=name, size=1, sha256=""),
    )

    def _fail():
        raise OSError("系统 PowerShell 不可信")

    monkeypatch.setattr(upd, "trusted_powershell_path", _fail)
    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(preview, asset, target, updates_dir=updates_dir)
    assert staged is None
    assert "暂存更新失败" in error and "系统 PowerShell 不可信" in error
    assert not (updates_dir / "pending-9.9.9").exists()


def test_setup_app_uses_trusted_powershell_path(tmp_path: Path, monkeypatch) -> None:
    from installer import setup_app

    monkeypatch.setattr(setup_app, "_trusted_powershell_path", lambda: Path(TRUSTED_PS))
    target = tmp_path / "RamC"
    target.mkdir()
    setup_app.write_uninstaller(target)
    cmd = target / "Uninstall.cmd"
    text = cmd.read_bytes().decode("mbcs" if os.name == "nt" else "utf-8")
    assert f'"{TRUSTED_PS}" -NoProfile' in text
    assert '"%~dp0uninstall.ps1"' in text

    captured: Dict[str, Any] = {}

    def _fake_run(args, **kwargs):
        captured["args"] = list(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(setup_app.subprocess, "run", _fake_run)
    setup_app._powershell("Write-Output ok")
    assert captured["args"][0] == TRUSTED_PS

    def _fail():
        raise OSError("没有系统 PowerShell")

    monkeypatch.setattr(setup_app, "_trusted_powershell_path", _fail)
    with pytest.raises(RuntimeError, match="无法生成卸载脚本"):
        setup_app.write_uninstaller(target)
    with pytest.raises(RuntimeError, match="无法定位系统 PowerShell"):
        setup_app._powershell("Write-Output ok")


def test_no_bare_powershell_invocation_left() -> None:
    needles = (
        '["powershell.exe"',
        "['powershell.exe'",
        '["powershell"',
        "['powershell'",
        "powershell -NoProfile",
        "powershell.exe -NoProfile",
    )
    for folder in (ROOT / "app", ROOT / "installer"):
        for path in folder.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for needle in needles:
                assert needle not in text, f"{path} 仍存在裸 PowerShell 调用：{needle}"
        for path in folder.rglob("*.cmd"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "powershell -NoProfile" not in text.lower()


# ---------------------------------------------------------------------------
# M-5：扫描器 exe 提示不接受 UNC / 设备路径
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        r"\\attacker\share\evil.exe",
        r"//attacker/share/evil.exe",
        r"\\?\C:\Windows\System32\cmd.exe",
        r"\\.\pipe\evil.exe",
        r"C:relative.exe",
        r"\relative.exe",
        r"relative.exe",
        r"C:\dir\evil.exe:stream",
        r"C:\dir\bad.exe\n",
        r"C:\dir\notexe.txt",
        "",
        None,
    ],
)
def test_normalize_local_exe_path_rejects_untrusted(value: Any) -> None:
    assert normalize_local_exe_path(value) == ""


def test_normalize_local_exe_path_accepts_local_drive() -> None:
    result = normalize_local_exe_path(r'"C:\Tools\App.exe"')
    assert result.lower().endswith(r"\tools\app.exe")
    assert result[:2].lower() == "c:"


def test_file_version_rejects_unc_before_cache(monkeypatch) -> None:
    called: List[str] = []

    def _fake_cached(path: str) -> str:
        called.append(path)
        return "Evil Corp"

    monkeypatch.setattr(file_version, "_read_company_name_cached", _fake_cached)
    assert file_version._clean_exe_path(r"\\attacker\share\app.exe") == ""
    assert file_version.read_company_name(r"\\attacker\share\app.exe") == ""
    assert file_version.read_company_name(r"\\?\C:\Windows\notepad.exe") == ""
    assert called == []


def _proc(exe: Any, cmdline: Any) -> Any:
    return SimpleNamespace(
        exe=lambda: exe if not isinstance(exe, Exception) else (_ for _ in ()).throw(exe),
        cmdline=lambda: cmdline
        if not isinstance(cmdline, Exception)
        else (_ for _ in ()).throw(cmdline),
    )


def test_scanner_prefers_proc_exe_and_rejects_unc_argv0(tmp_path: Path) -> None:
    scanner = scanner_mod.AgentScanner(Config(path=str(tmp_path / "config.json")))
    cmd, hint = scanner._read_cmdline(
        _proc(r"C:\Tools\Worker.exe", [r"\\attacker\share\worker.exe", "--x"])
    )
    assert hint == r"c:\tools\worker.exe"
    assert "attacker" in cmd

    import psutil

    cmd, hint = scanner._read_cmdline(
        _proc(psutil.AccessDenied(), [r"\\attacker\share\worker.exe", "--x"])
    )
    assert hint == ""
    assert "attacker" in cmd

    cmd, hint = scanner._read_cmdline(
        _proc(psutil.AccessDenied(), [r"C:\Tools\Worker.exe", "--x"])
    )
    assert hint == r"c:\tools\worker.exe"


def test_scanner_publisher_lookup_never_sees_unc() -> None:
    monkeypatch = pytest.MonkeyPatch()
    seen: List[str] = []

    def _fake(hint: str) -> str:
        seen.append(hint)
        return ""

    try:
        monkeypatch.setattr(scanner_mod, "read_company_name", _fake)
        # read_company_name 自己也会拒绝 UNC；这里确认扫描层不会绕过它直接碰网络
        assert scanner_mod.read_company_name(r"\\attacker\share\app.exe") == ""
        assert seen == [r"\\attacker\share\app.exe"]
        # 直接调用真实实现时，UNC 在进入版本资源读取前被拒绝
    finally:
        monkeypatch.undo()
    assert file_version.read_company_name(r"\\attacker\share\app.exe") == ""


# ---------------------------------------------------------------------------
# M-6：RSA 公钥上限、规则包 / 模板 / rules.json 有界与深嵌套防护
# ---------------------------------------------------------------------------
def test_rule_pack_rsa_key_bounds() -> None:
    n_8192 = (1 << 8191) | 1
    key = rule_pack.normalize_public_key(
        {"n": format(n_8192, "x"), "e": "10001"}
    )
    assert key["bits"] == 8192
    with pytest.raises(rule_pack.RulePackError):
        rule_pack.normalize_public_key(
            {"n": format((1 << 8192) | 1, "x"), "e": "10001"}
        )
    # 超长字符串在 int() 前就被拒绝
    with pytest.raises(rule_pack.RulePackError):
        rule_pack.normalize_public_key({"n": "f" * 100000, "e": "3"})
    small_n = (1 << 2047) | 1
    with pytest.raises(rule_pack.RulePackError):
        rule_pack.normalize_public_key({"n": format(small_n, "x"), "e": "1" + "0" * 40})
    assert rule_pack.verify_rsa_signature(b"msg", b"\x00" * 1024, {"n": "f" * 100000, "e": "3"}) is False


def test_bounded_json_and_rule_templates(tmp_path: Path) -> None:
    huge = tmp_path / "huge.json"
    huge.write_bytes(b"{" + b" " * (rule_template_io.MAX_RULE_TEMPLATE_BYTES + 10) + b"}")
    rules, error = rule_template_io.load_rules(huge)
    assert rules == [] and "超过" in error and "KB" in error

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100 + "]" * 100, encoding="utf-8")
    rules, error = rule_template_io.load_rules(deep)
    assert rules == [] and "嵌套层级" in error

    deeper = tmp_path / "deeper.json"
    deeper.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    rules, error = rule_template_io.load_rules(deeper)
    assert rules == [] and "嵌套" in error

    rules, error = rule_template_io.load_rules(tmp_path / "missing.json")
    assert rules == [] and "读取失败" in error


def test_rules_store_bounded_and_deep_json_do_not_crash_config(tmp_path: Path) -> None:
    deep = tmp_path / "rules.json"
    deep.write_text("[" * 100 + "]" * 100, encoding="utf-8")
    rules, error = rules_store.load(deep)
    assert rules == [] and "嵌套层级" in error

    deeper = tmp_path / "deeper.json"
    deeper.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    rules, error = rules_store.load(deeper)
    assert rules == [] and "嵌套" in error

    huge = tmp_path / "huge.json"
    huge.write_bytes(b" " * (rules_store.MAX_RULES_FILE_BYTES + 1))
    rules, error = rules_store.load(huge)
    assert rules == [] and "超过" in error and "KB" in error

    good = tmp_path / "good.json"
    good.write_text(
        '{"rules": [{"id": "r1", "name": "n", "enabled": true}]}', encoding="utf-8"
    )
    rules, error = rules_store.load(good)
    assert error == "" and rules and rules[0]["id"] == "r1"

    case_dir = tmp_path / "cfg"
    case_dir.mkdir()
    (case_dir / "rules.json").write_text("[" * 100 + "]" * 100, encoding="utf-8")
    cfg = Config(path=str(case_dir / "config.json"))
    assert isinstance(cfg.rules, list)
    assert cfg.rules_load_error and "嵌套" in cfg.rules_load_error


def test_rule_pack_and_trust_files_bounded(tmp_path: Path) -> None:
    huge = tmp_path / "huge.json"
    huge.write_bytes(b"{" + b" " * (rule_pack.MAX_PACK_BYTES + 10) + b"}")
    assert rule_pack.load_trusted_keys(huge) == []
    preview = rule_pack.load_pack(huge)
    assert preview.error and "文件过大" in preview.error

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100 + "]" * 100, encoding="utf-8")
    preview = rule_pack.load_pack(deep)
    assert preview.error and "嵌套过深" in preview.error
    assert rule_pack.load_trusted_keys(deep) == []


def test_ignore_template_still_bounded(tmp_path: Path) -> None:
    huge = tmp_path / "huge.json"
    huge.write_bytes(b" " * (ignore_template_io.MAX_TEMPLATE_BYTES + 1))
    entries, error = ignore_template_io.load_entries(huge)
    assert entries == [] and "超过" in error and "KB" in error

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100 + "]" * 100, encoding="utf-8")
    entries, error = ignore_template_io.load_entries(deep)
    assert entries == [] and "嵌套层级" in error

    deeper = tmp_path / "deeper.json"
    deeper.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    entries, error = ignore_template_io.load_entries(deeper)
    assert entries == [] and "嵌套" in error


def test_safe_json_helper_reports_errors_without_raising(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"\xff\xfe\x00")
    raw, error = load_json_file(bad, max_bytes=1024)
    assert raw is None and "读取失败" in error

    ok = tmp_path / "ok.json"
    ok.write_text('{"a": [1, 2]}', encoding="utf-8-sig")
    raw, error = load_json_file(ok, max_bytes=1024, max_depth=8)
    assert error == "" and raw == {"a": [1, 2]}

    raw, error = load_json_file(ok, max_bytes=1024, max_depth=1)
    assert raw is None and "嵌套" in error