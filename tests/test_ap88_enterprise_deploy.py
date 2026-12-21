"""AP88 企业部署包：机器级安装、策略目录预建、Intune 打包与验收脚本。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_setup_app():
    spec = importlib.util.spec_from_file_location("setup_app", ROOT / "installer" / "setup_app.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_app = _load_setup_app()


def _prepare_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    payload = tmp_path / "payload.exe"
    payload.write_bytes(b"payload-bytes")
    monkeypatch.setattr(setup_app, "payload_path", lambda: payload)
    return payload


def test_machine_target_requires_machine_flag_and_allows_program_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_pf = tmp_path / "ProgramFiles"
    fake_pf86 = tmp_path / "ProgramFilesX86"
    fake_pf.mkdir()
    fake_pf86.mkdir()
    real_required = setup_app._required_known_folder

    def fake_required(csidl: int, label: str) -> Path:
        if label == "ProgramFiles":
            return fake_pf
        if label == "ProgramFilesX86":
            return fake_pf86
        return real_required(csidl, label)

    monkeypatch.setattr(setup_app, "_required_known_folder", fake_required)
    # 本用例只验证位置规则；ACL/属主校验由 AP107 的独立用例覆盖。
    monkeypatch.setattr(
        setup_app, "_validate_machine_install_security", lambda *_a, **_k: None
    )
    machine_target = fake_pf / "RamC"
    with pytest.raises(ValueError, match="系统目录"):
        setup_app.validate_install_target(machine_target)
    assert setup_app.validate_install_target(machine_target, machine=True) == machine_target
    with pytest.raises(ValueError, match="Program Files 子树"):
        setup_app.validate_install_target(tmp_path / "RamC", machine=True)

    monkeypatch.setattr(setup_app, "_is_admin", lambda: False)
    with pytest.raises(RuntimeError, match="管理员权限"):
        setup_app.install(machine_target, machine=True, shortcuts=False, registry=False)


def test_machine_install_uses_common_shortcuts_and_hklm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_payload(tmp_path, monkeypatch)
    monkeypatch.setattr(setup_app, "_is_admin", lambda: True)
    common_start = tmp_path / "common_start"
    common_desktop = tmp_path / "common_desktop"
    monkeypatch.setattr(setup_app, "common_start_menu_programs_dir", lambda: common_start)
    monkeypatch.setattr(setup_app, "common_desktop_dir", lambda: common_desktop)
    monkeypatch.setattr(
        setup_app,
        "start_menu_programs_dir",
        lambda: (_ for _ in ()).throw(AssertionError("不应使用当前用户开始菜单")),
    )
    monkeypatch.setattr(
        setup_app,
        "desktop_dir",
        lambda: (_ for _ in ()).throw(AssertionError("不应使用当前用户桌面")),
    )
    created: list[Path] = []

    def fake_shortcut(link: Path, target: Path) -> None:
        created.append(link)

    monkeypatch.setattr(setup_app, "make_shortcut", fake_shortcut)
    fake_pf = tmp_path / "PF"
    fake_pf.mkdir()
    real_required = setup_app._required_known_folder

    def fake_required(csidl: int, label: str) -> Path:
        if label == "ProgramFiles":
            return fake_pf
        return real_required(csidl, label)

    monkeypatch.setattr(setup_app, "_required_known_folder", fake_required)
    monkeypatch.setattr(
        setup_app, "_validate_machine_install_security", lambda *_a, **_k: None
    )
    monkeypatch.setattr(setup_app, "_apply_admin_security", lambda *_a, **_k: None)
    target = fake_pf / "RamC"
    exe = setup_app.install(
        target,
        shortcuts=True,
        desktop=True,
        registry=False,
        machine=True,
    )
    assert exe == target / setup_app.EXE_NAME
    assert created == [
        common_start / f"{setup_app.APP_NAME}.lnk",
        common_desktop / f"{setup_app.APP_NAME}.lnk",
    ]
    generated = (target / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert "CommonPrograms" in generated and "CommonDesktopDirectory" in generated
    assert "HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\RamC" in generated
    assert "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\RamC" in generated


def test_write_registry_uses_hklm_for_machine_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "RamC"
    target.mkdir()
    (target / setup_app.EXE_NAME).write_bytes(b"exe")
    calls: list[tuple[int, str]] = []
    values: dict[str, object] = {}

    class FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake_winreg = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        HKEY_LOCAL_MACHINE=2,
        REG_DWORD=4,
        REG_SZ=1,
        CreateKey=lambda root, path: (calls.append((root, path)) or FakeKey()),
        SetValueEx=lambda key, name, _reserved, _kind, value: values.__setitem__(name, value),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    setup_app.write_registry(target, machine=True)
    assert calls == [(2, setup_app.UNINSTALL_KEY)]
    assert values["DisplayVersion"] == setup_app.VERSION
    assert values["InstallLocation"] == str(target)
    calls.clear()
    setup_app.write_registry(target, machine=False)
    assert calls == [(1, setup_app.UNINSTALL_KEY)]


def test_prepare_policy_dir_failure_blocks_install_and_success_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "install.log"
    installed: list[object] = []
    monkeypatch.setattr(
        setup_app,
        "install",
        lambda *args, **kwargs: installed.append((args, kwargs)) or tmp_path / "x.exe",
    )

    def boom() -> Path:
        raise OSError("拒绝接管普通用户预建目录")

    monkeypatch.setattr(setup_app, "prepare_machine_policy_dir", boom)
    code = setup_app.main(
        ["--silent", "--dir", str(tmp_path / "RamC"), "--prepare-policy-dir", "--log", str(log)]
    )
    assert code == 3
    assert not installed
    assert "ERROR policy_dir" in log.read_text(encoding="utf-8-sig")

    policy_dir = tmp_path / "ProgramData" / "RamC"
    monkeypatch.setattr(setup_app, "prepare_machine_policy_dir", lambda: policy_dir)
    code = setup_app.main(
        [
            "--silent",
            "--dir",
            str(tmp_path / "RamC"),
            "--prepare-policy-dir",
            "--no-shortcuts",
            "--no-registry",
            "--log",
            str(log),
        ]
    )
    assert code == 0
    assert installed
    text = log.read_text(encoding="utf-8-sig")
    assert "POLICY_DIR=" in text and str(policy_dir) in text


def test_machine_silent_install_requires_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup_app, "_is_admin", lambda: False)
    installed: list[object] = []
    monkeypatch.setattr(setup_app, "install", lambda *args, **kwargs: installed.append(True))
    log = tmp_path / "machine.log"
    code = setup_app.main(
        ["--silent", "--machine", "--dir", str(tmp_path / "RamC"), "--log", str(log)]
    )
    assert code == 1
    assert not installed
    assert "administrator" in log.read_text(encoding="utf-8-sig")


def test_prepare_machine_policy_dir_targets_fixed_programdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "ProgramData"
    base.mkdir()
    seen: list[Path] = []
    monkeypatch.setattr(setup_app, "_program_data_dir", lambda: base)
    monkeypatch.setattr(setup_app, "_ensure_secure_policy_dir", lambda target: seen.append(target))
    assert setup_app.prepare_machine_policy_dir() == base / "RamC"
    assert seen == [base / "RamC"]


def test_new_powershell_scripts_parse_without_syntax_errors(monkeypatch) -> None:
    if os.name != "nt":
        pytest.skip("PowerShell 语法检查只在 Windows 上运行")
    paths = [
        ROOT / "tools" / "build_intunewin.ps1",
        ROOT / "tools" / "verify_setup_acceptance.ps1",
    ]
    target = ROOT / "build_check" / "_ap88_uninstall_probe" / "RamC"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        setup_app, "_validate_target_location", lambda p, machine=False: Path(p)
    )
    try:
        setup_app.write_uninstaller(target, machine=True)
        paths.append(target / "uninstall.ps1")
        for path in paths:
            escaped = str(path).replace("'", "''")
            script = (
                "$errors = $null; $tokens = $null; "
                f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped}', [ref]$tokens, [ref]$errors) | Out-Null; "
                "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
            )
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, f"{path.name} 语法错误：{result.stdout}{result.stderr}"
    finally:
        import shutil

        shutil.rmtree(target.parent, ignore_errors=True)


def test_build_intunewin_dry_run_creates_staging_and_manifest(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("PowerShell 打包脚本验收只在 Windows 上运行")
    setup_exe = tmp_path / "RamC-0.68.0-Setup.exe"
    setup_exe.write_bytes(b"fake-setup-bytes")
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"schema": "ramc/policy", "version": 1, "revision": 2, "settings": {}}),
        encoding="utf-8",
    )
    trust = tmp_path / "policy_trust.json"
    trust.write_text(
        json.dumps({"schema": "ramc/policy-trust", "version": 1, "keys": [{"key_id": "x"}]}),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "build_intunewin.ps1"),
            "-Setup",
            str(setup_exe),
            "-OutputDir",
            str(out),
            "-Policy",
            str(policy),
            "-PolicyTrust",
            str(trust),
            "-DryRun",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    stage = out / "RamC-0.68.0-Intune"
    assert (stage / "RamC-0.68.0-Setup.exe").read_bytes() == b"fake-setup-bytes"
    assert (stage / "policy.json").exists() and (stage / "policy_trust.json").exists()
    install_cmd = (stage / "install.cmd").read_text(encoding="utf-8")
    assert "--silent --machine --prepare-policy-dir" in install_cmd
    assert '--policy "%~dp0policy.json"' in install_cmd
    assert '--policy-trust "%~dp0policy_trust.json"' in install_cmd
    uninstall_cmd = (stage / "uninstall.cmd").read_text(encoding="utf-8")
    assert "%ProgramFiles%\\RamC" in uninstall_cmd and "uninstall.ps1" in uninstall_cmd
    manifest = json.loads((out / "intune-deployment.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == "ramc/intune-package"
    assert manifest["app_version"] == "0.68.0"
    assert manifest["setup_sha256"] == hashlib.sha256(b"fake-setup-bytes").hexdigest()
    assert manifest["package_files"] == [
        "install.cmd",
        "uninstall.cmd",
        "policy.json",
        "policy_trust.json",
    ]
    assert manifest["policy_included"] is True and manifest["policy_trust_included"] is True
    assert manifest["detection"]["expected_version"] == "0.68.0"
    assert manifest["intunewin"] is None
    assert "DRY-RUN OK" in result.stdout


def test_build_intunewin_rejects_invalid_policy_and_missing_tool(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("PowerShell 打包脚本验收只在 Windows 上运行")
    setup_exe = tmp_path / "RamC-0.68.0-Setup.exe"
    setup_exe.write_bytes(b"fake")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": "wrong", "version": 1}), encoding="utf-8")
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "build_intunewin.ps1"),
            "-Setup",
            str(setup_exe),
            "-OutputDir",
            str(tmp_path / "out"),
            "-Policy",
            str(bad),
            "-DryRun",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode != 0
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "build_intunewin.ps1"),
            "-Setup",
            str(setup_exe),
            "-OutputDir",
            str(tmp_path / "out2"),
            "-IntuneTool",
            str(tmp_path / "missing.exe"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode != 0


def test_acceptance_script_and_docs_cover_enterprise_chain() -> None:
    script = (ROOT / "tools" / "verify_setup_acceptance.ps1").read_text(encoding="utf-8-sig")
    for token in (
        "PreviousSetup",
        "TestEnterprisePolicyDir",
        "--prepare-policy-dir",
        "Get-AppVersion",
        "Assert-PolicyDirSecure",
        "用户配置",
        "RamC.exe.new",
    ):
        assert token in script
    docs = (ROOT / "docs" / "ENTERPRISE_DEPLOYMENT.md").read_text(encoding="utf-8")
    for token in (
        "--machine",
        "--prepare-policy-dir",
        "install.cmd",
        "uninstall.cmd",
        "intunewin",
        "DisplayVersion",
        "真实域控与 Intune",
        "tools\\build_intunewin.ps1",
    ):
        assert token in docs
