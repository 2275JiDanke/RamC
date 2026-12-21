"""AP60：外部审计 P2 第二批（P2-16 工具脚本与安装器路径）回归测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import make_distribution, make_release, rule_pack_sign, update_sign  # noqa: E402


def _fake_rsa_numbers() -> SimpleNamespace:
    n = (1 << 2047) | 1
    return SimpleNamespace(
        public_numbers=SimpleNamespace(n=n, e=65537),
        d=(1 << 2046) | 9,
    )


def _patch_fake_rsa(monkeypatch) -> None:
    rsa_mod = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    fake_key = SimpleNamespace(private_numbers=lambda: _fake_rsa_numbers())
    monkeypatch.setattr(rsa_mod, "generate_private_key", lambda **_kw: fake_key)


# ---------------------------------------------------------------------------
# 私钥覆盖保护
# ---------------------------------------------------------------------------
def test_update_sign_generate_key_refuses_existing_private_and_public(tmp_path, capsys):
    private = tmp_path / "private.json"
    public = tmp_path / "public.json"
    private.write_text("OLD PRIVATE", encoding="utf-8")
    public.write_text("OLD PUBLIC", encoding="utf-8")

    code = update_sign.main(["generate-key", str(private), "--public", str(public)])
    out = capsys.readouterr().out
    assert code == 1
    assert "已存在" in out and "--force" in out
    assert private.read_text(encoding="utf-8") == "OLD PRIVATE"
    assert public.read_text(encoding="utf-8") == "OLD PUBLIC"
    assert not private.with_name("private.json.bak").exists()

    other_private = tmp_path / "other" / "private.json"
    code = update_sign.main(["generate-key", str(other_private), "--public", str(public)])
    out = capsys.readouterr().out
    assert code == 1 and "公钥已存在" in out
    assert not other_private.exists()
    assert public.read_text(encoding="utf-8") == "OLD PUBLIC"


def test_update_sign_generate_key_force_backs_up_then_overwrites(tmp_path, monkeypatch, capsys):
    _patch_fake_rsa(monkeypatch)
    private = tmp_path / "private.json"
    public = tmp_path / "public.json"
    private.write_text("OLD PRIVATE", encoding="utf-8")
    public.write_text("OLD PUBLIC", encoding="utf-8")

    code = update_sign.main(
        ["generate-key", str(private), "--public", str(public), "--force"]
    )
    out = capsys.readouterr().out
    assert code == 0 and "已备份原私钥" in out and "已备份原公钥" in out
    assert private.with_name("private.json.bak").read_text(encoding="utf-8") == "OLD PRIVATE"
    assert public.with_name("public.json.bak").read_text(encoding="utf-8") == "OLD PUBLIC"
    payload = json.loads(private.read_text(encoding="utf-8"))
    assert {"n", "e", "d"}.issubset(payload)
    assert payload["e"] == "10001"


def test_rule_pack_sign_generate_key_protects_and_backs_up(tmp_path, monkeypatch, capsys):
    key = tmp_path / "rule-key.json"
    key.write_text("OLD KEY", encoding="utf-8")
    code = rule_pack_sign.main(["generate-key", str(key)])
    out = capsys.readouterr().out
    assert code == 1 and "已存在" in out and "--force" in out
    assert key.read_text(encoding="utf-8") == "OLD KEY"
    assert not key.with_name("rule-key.json.bak").exists()

    _patch_fake_rsa(monkeypatch)
    code = rule_pack_sign.main(["generate-key", str(key), "--force"])
    out = capsys.readouterr().out
    assert code == 0 and "已备份原私钥" in out
    assert key.with_name("rule-key.json.bak").read_text(encoding="utf-8") == "OLD KEY"
    payload = json.loads(key.read_text(encoding="utf-8"))
    assert {"n", "e", "d"}.issubset(payload)


# ---------------------------------------------------------------------------
# PowerShell 脚本健壮性与严格类型校验
# ---------------------------------------------------------------------------
def _parse_ps1(script: Path) -> None:
    if os.name != "nt":
        pytest.skip("仅 Windows PowerShell 可解析")
    cmd = (
        "$errors = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($env:TEST_SCRIPT, [ref]$null, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 } else { exit 0 }"
    )
    env = dict(os.environ)
    env["TEST_SCRIPT"] = str(script)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_verify_l2_admin_ps1_guards_null_stderr_and_parses():
    script = ROOT / "tools" / "verify_l2_admin.ps1"
    text = script.read_text(encoding="utf-8")
    assert "if ($null -eq $errText) { $errText = '' }" in text
    assert "[string]::IsNullOrWhiteSpace($errText)" in text
    assert "$errText.Trim()" in text
    _parse_ps1(script)


def _run_deploy_validate(source: Path) -> subprocess.CompletedProcess:
    deploy = ROOT / "tools" / "deploy_policy.ps1"
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(deploy),
            "-Validate",
            "-Source",
            str(source),
        ],
        capture_output=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    "mutation",
    [
        {"schema": "RAMC/POLICY"},
        {"schema": 1},
        {"version": "1"},
        {"version": True},
        {"version": 1.0},
    ],
)
def test_deploy_policy_rejects_non_strict_schema_and_version(tmp_path, mutation):
    if os.name != "nt":
        pytest.skip("依赖 Windows PowerShell")
    source = tmp_path / "policy.json"
    doc = {"schema": "ramc/policy", "version": 1, "settings": {"monitor.scan_interval_sec": 5}}
    doc.update(mutation)
    source.write_text(json.dumps(doc), encoding="utf-8")
    result = _run_deploy_validate(source)
    assert result.returncode != 0, result.stdout + result.stderr


def test_deploy_policy_accepts_strict_1_and_lowercase_schema(tmp_path):
    if os.name != "nt":
        pytest.skip("依赖 Windows PowerShell")
    example = ROOT / "installer" / "policy.example.json"
    result = _run_deploy_validate(example)
    assert result.returncode == 0, result.stdout + result.stderr
    _parse_ps1(ROOT / "tools" / "deploy_policy.ps1")


# ---------------------------------------------------------------------------
# Scoop autoupdate 与 make_release --force 清理旧归档
# ---------------------------------------------------------------------------
def test_scoop_autoupdate_uses_version_placeholder(tmp_path):
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "RamC-0.61.0.exe").write_bytes(b"x")
    sha = "a" * 64
    (release_dir / "SHA256SUMS.txt").write_text(
        f"{sha}  RamC-0.61.0.exe  1\n", encoding="utf-8"
    )
    written = make_distribution.generate(
        "0.61.0", release_dir, "https://github.com/acme/ramc", tmp_path / "out"
    )
    scoop = json.loads(
        next(p for p in written if p.name == "ramc.json").read_text(encoding="utf-8")
    )
    auto_url = scoop["autoupdate"]["architecture"]["64bit"]["url"]
    assert auto_url == "https://github.com/acme/ramc/releases/download/v$version/RamC-$version.exe"
    assert "v0.61.0" not in auto_url
    assert scoop["architecture"]["64bit"]["url"].endswith(
        "/releases/download/v0.61.0/RamC-0.61.0.exe"
    )

    committed = json.loads(
        (ROOT / "packaging" / "scoop" / "ramc.json").read_text(encoding="utf-8")
    )
    committed_auto = committed["autoupdate"]["architecture"]["64bit"]["url"]
    assert "/download/v$version/RamC-$version.exe" in committed_auto
    assert "v0.61.0" not in committed_auto


def test_make_release_force_removes_stale_files(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "RamC.exe").write_bytes(b"single-exe")
    (dist / "RamC-1.2.3-portable.zip").write_bytes(b"portable")
    (dist / "RamC-1.2.3-Setup.exe").write_bytes(b"setup-exe")
    release_root = tmp_path / "release"
    target = release_root / "v1.2.3"
    target.mkdir(parents=True)
    (target / "stale-old-file.exe").write_bytes(b"stale")
    (target / "SHA256SUMS.txt").write_text("stale manifest\n", encoding="utf-8")

    monkeypatch.setattr(make_release, "DIST", dist)
    monkeypatch.setattr(make_release, "RELEASE_ROOT", release_root)
    monkeypatch.setattr(
        make_release,
        "build_setup_zip",
        lambda _src, dst: dst.write_bytes(b"setup-zip"),
    )
    monkeypatch.setattr(
        make_release,
        "write_source_zip",
        lambda dst, _version: dst.write_bytes(b"source-zip"),
    )

    with pytest.raises(SystemExit):
        make_release.archive("1.2.3", force=False, dry_run=False)

    result = make_release.archive("1.2.3", force=True, dry_run=False)
    assert result == target
    names = {p.name for p in target.iterdir()}
    assert names == {
        "RamC-1.2.3.exe",
        "RamC-1.2.3-portable.zip",
        "RamC-1.2.3-Setup.zip",
        "RamC-1.2.3-source.zip",
        "SHA256SUMS.txt",
    }
    assert "stale-old-file.exe" not in names
    assert make_release.verify_manifest(target) == (True, [])
    # 临时/备份目录不会残留
    assert [p.name for p in release_root.iterdir()] == ["v1.2.3"]


# ---------------------------------------------------------------------------
# 安装器相对路径解析
# ---------------------------------------------------------------------------
def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap60", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_normalizes_relative_target_to_absolute(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    payload = tmp_path / "payload.exe"
    payload.write_bytes(b"payload")
    monkeypatch.setattr(setup_app, "payload_path", lambda: payload)
    monkeypatch.chdir(tmp_path)

    exe = setup_app.install(Path("apps") / "RamC", shortcuts=False, registry=False)
    expected_dir = setup_app.normalize_install_dir(tmp_path / "apps" / "RamC")
    assert exe.is_absolute()
    assert exe == expected_dir / setup_app.EXE_NAME
    assert exe.is_file()
    uninstaller = (exe.parent / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert f"$dir = '{expected_dir}'" in uninstaller
    assert "apps\\RamC" in uninstaller
    assert setup_app.normalize_install_dir("~").is_absolute()