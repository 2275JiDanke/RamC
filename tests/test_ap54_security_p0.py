"""AP54：安全审计 P0 前三项回归（目录联接 / 协议链接 / 安装卸载目录）。"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_WINDOWS = sys.platform == "win32"


def _make_junction(link: Path, target: Path) -> None:
    if not _WINDOWS:
        pytest.skip("目录联接只在 Windows 上测试")
    link.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not link.exists():
        pytest.skip(f"当前环境无法创建目录联接：{result.stderr or result.stdout}")


def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap54", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# P0-1 磁盘清理：白名单根 / 路径链出现目录联接或重解析点必须拒绝
# ---------------------------------------------------------------------------
def test_disk_clean_rejects_junction_whitelist_root(tmp_path):
    from app.core import disk_clean as dc

    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.tmp"
    secret.write_bytes(b"keep")
    old = 1_700_000_000.0
    os.utime(secret, (old, old))

    link_root = tmp_path / "user_temp"
    _make_junction(link_root, outside)
    scanner = dc.DiskCleanScanner(
        root_overrides={"user_temp": [link_root]},
        now_func=lambda: old + 30 * 86400,
    )
    assert scanner.roots_for("user_temp") == []
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=old + 30 * 86400)
    assert scan.items == []
    assert any("重解析点" in warning for warning in scan.warnings)

    item = dc.DiskItem(
        path=str(link_root / "secret.tmp"),
        category="user_temp",
        category_label="用户临时文件",
        size=4,
        mtime=old,
        root=str(link_root),
    )
    summary = scanner.clean_items([item], mode="permanent")
    assert summary.ok_count == 0
    assert "重解析点" in summary.results[0].message or "白名单" in summary.results[0].message
    assert secret.exists()


def test_disk_clean_skips_nested_junction_and_rejects_clean_through_it(tmp_path):
    from app.core import disk_clean as dc

    root = tmp_path / "user_temp"
    real = root / "real.tmp"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"real")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "secret.tmp"
    target.write_bytes(b"keep")
    junction = root / "jump"
    _make_junction(junction, outside)

    old = 1_700_000_000.0
    for path in (real, target):
        os.utime(path, (old, old))
    scanner = dc.DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=old + 30 * 86400)
    names = {Path(item.path).name for item in scan.items}
    assert names == {"real.tmp"}

    item = dc.DiskItem(
        path=str(junction / "secret.tmp"),
        category="user_temp",
        category_label="用户临时文件",
        size=4,
        mtime=old,
        root=str(root),
    )
    summary = scanner.clean_items([item], mode="permanent")
    assert summary.ok_count == 0
    assert "重解析点" in summary.results[0].message
    assert target.exists()


def test_disk_clean_rejects_root_replaced_by_junction_after_scan(tmp_path):
    from app.core import disk_clean as dc

    root = tmp_path / "user_temp"
    root.mkdir()
    old = 1_700_000_000.0
    file = root / "old.tmp"
    file.write_bytes(b"old")
    os.utime(file, (old, old))
    scanner = dc.DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=old + 30 * 86400)
    assert len(scan.items) == 1

    moved = tmp_path / "moved_root"
    root.rename(moved)
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "old.tmp"
    keep.write_bytes(b"keep")
    _make_junction(root, outside)

    summary = scanner.clean_items(scan.items, mode="permanent")
    assert summary.ok_count == 0
    assert keep.exists(), "根被替换成目录联接后绝不能删除联接指向的文件"


# ---------------------------------------------------------------------------
# P0-2 ramc:// 入口校验与协议命令引号
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        'ramc://import?path=C:\\x.json" --evil',
        "ramc://import?path=C:\\x y.json",
        "ramc://import?path=C:\\x\t.json",
        "ramc://import?path=%22C%3A%5Cx.json%22",
        "ramc://import?path=%2F%5Cattacker%5Cshare%5Cx.json",
        "ramc://import?path=%5C%5C%3F%5CC%3A%5Cx.json",
        "ramc://import?path=C%3A%5C",
    ],
)
def test_parse_import_url_rejects_injection_and_normalization_bypass(url):
    from app.core import url_protocol as up

    path, error = up.parse_import_url(url)
    assert path is None and error


def test_protocol_command_quotes_placeholder_and_executable(monkeypatch):
    from app.core import url_protocol as up

    command = up.protocol_command()
    assert command.endswith('"%1"')
    assert '"' in command
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\RamC\RamC.exe")
    frozen = up.protocol_command()
    assert frozen == '"C:\\Program Files\\RamC\\RamC.exe" "%1"'


def test_main_rule_pack_url_rejects_malformed_protocol_arg():
    import main
    from app.core import cli

    good = "ramc://import?path=C%3A%5Crules%5Cpack.json"
    assert main._rule_pack_url(["RamC.exe", good]) == good
    assert main._rule_pack_url(["RamC.exe", good + '" --apply']) == ""
    assert main._rule_pack_url(["RamC.exe", good.replace("C%3A", "C%20%3A")]) == ""
    assert main._rule_pack_url(["RamC.exe", good, "--apply-update=evil"]) == ""
    with pytest.raises(ValueError, match="唯一参数"):
        cli.parse_args(["RamC.exe", good, "--apply-update=evil"])
    parsed = cli.parse_args(["RamC.exe", good])
    assert parsed["values"]["open_rule_pack_url"] == good


# ---------------------------------------------------------------------------
# P0-3 安装 / 卸载目录约束与安全删除
# ---------------------------------------------------------------------------
def test_validate_install_target_requires_safe_leaf_and_markers(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))

    target = tmp_path / "apps" / "RamC"
    assert setup_app.validate_install_target(target) == target
    target.mkdir(parents=True)
    assert setup_app.validate_install_target(target) == target
    (target / "notes.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="不是 RamC 安装目录"):
        setup_app.validate_install_target(target)
    (target / setup_app.EXE_NAME).write_bytes(b"exe")
    with pytest.raises(ValueError, match="不是 RamC 安装目录"):
        setup_app.validate_install_target(target)
    (target / "uninstall.ps1").write_text("# marker", encoding="utf-8")
    assert setup_app.validate_install_target(target) == target

    with pytest.raises(ValueError, match="最后一级"):
        setup_app.validate_install_target(tmp_path / "apps" / "NotOurApp")
    with pytest.raises(ValueError, match="根目录"):
        setup_app.validate_install_target(Path(tmp_path.anchor))
    system_root = Path(os.environ.get("SYSTEMROOT") or r"C:\Windows")
    with pytest.raises(ValueError, match="系统目录"):
        setup_app.validate_install_target(system_root / "RamC")


def test_validate_install_target_rejects_junction(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    outside = tmp_path / "outside"
    outside.mkdir()
    app_target = tmp_path / "apps" / "RamC"
    app_target.parent.mkdir(parents=True)
    _make_junction(app_target, outside)
    with pytest.raises(ValueError, match="重解析点"):
        setup_app.validate_install_target(app_target)


def test_validate_install_target_accepts_short_alias_path(tmp_path, monkeypatch):
    import ctypes

    setup_app = _load_setup_app()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.WinDLL("kernel32").GetShortPathNameW(str(tmp_path), buf, len(buf))
    if (
        length == 0
        or not buf.value
        or os.path.normcase(buf.value) == os.path.normcase(str(tmp_path))
    ):
        pytest.skip("当前卷未启用 8.3 短名")

    alias_target = Path(buf.value) / "apps" / "RamC"
    alias_target.mkdir(parents=True)
    assert setup_app._has_reparse_component(alias_target / "missing") is False
    assert setup_app.validate_install_target(alias_target) == alias_target
    assert setup_app.validate_install_target(Path(buf.value) / "apps2" / "RamC") == (
        Path(buf.value) / "apps2" / "RamC"
    )


def test_install_refuses_unrelated_existing_directory(tmp_path, monkeypatch):
    setup_app = _load_setup_app()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    target = tmp_path / "apps" / "RamC"
    target.mkdir(parents=True)
    note = target / "important.txt"
    note.write_text("do not delete", encoding="utf-8")
    payload = tmp_path / "payload.exe"
    payload.write_bytes(b"payload")
    monkeypatch.setattr(setup_app, "payload_path", lambda: payload)

    with pytest.raises(ValueError, match="不是 RamC 安装目录"):
        setup_app.install(target, shortcuts=False, registry=False)
    assert note.read_text(encoding="utf-8") == "do not delete"
    assert not (target / setup_app.EXE_NAME).exists()


def test_installer_scripts_enforce_markers_reparse_and_safe_delete(tmp_path):
    root = ROOT / "installer"
    install = (root / "install.ps1").read_text(encoding="utf-8")
    uninstall = (root / "uninstall.ps1").read_text(encoding="utf-8")
    for text in (install, uninstall):
        assert "Test-ReparseTree" in text
        assert "Remove-SafeTree" in text
        assert "重解析点" in text
        assert "-ine 'RamC'" in text or "-ine $appName" in text
    assert "Remove-Item -LiteralPath $Target -Recurse" not in install
    assert "Remove-Item -LiteralPath $Target -Recurse" not in uninstall
    assert "Get-ChildItem -LiteralPath $Target -Recurse" not in uninstall

    setup_app = _load_setup_app()
    target = tmp_path / "RamC"
    target.mkdir()
    setup_app.write_uninstaller(target)
    generated = (target / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert "Test-ReparseTree" in generated
    assert "Remove-SafeTree" in generated
    assert "-ieq $leaf" not in generated  # 使用 -ine 'RamC' 拒绝非安装目录
    assert (
        "(Test-Path -LiteralPath (Join-Path $full 'RamC.exe')) -and (Test-Path -LiteralPath (Join-Path $full 'uninstall.ps1'))"
        in generated
    )
    assert "Remove-Item -LiteralPath $full -Recurse" not in generated


def test_powershell_scripts_parse_without_syntax_errors(tmp_path):
    if not _WINDOWS:
        pytest.skip("PowerShell 语法检查只在 Windows 上运行")
    setup_app = _load_setup_app()
    target = tmp_path / "RamC"
    target.mkdir()
    setup_app.write_uninstaller(target)
    paths = [
        ROOT / "installer" / "install.ps1",
        ROOT / "installer" / "uninstall.ps1",
        target / "uninstall.ps1",
    ]
    for path in paths:
        escaped = str(path).replace("'", "''")
        script = (
            "$errors = $null; $tokens = $null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped}', [ref]$tokens, [ref]$errors) | Out-Null; "
            "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }"
        )
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{path.name} 语法错误：{result.stdout}{result.stderr}"


def test_static_uninstall_refuses_unrelated_directory(tmp_path):
    if not _WINDOWS:
        pytest.skip("只在 Windows 上运行卸载脚本")
    victim = tmp_path / "Documents"
    victim.mkdir()
    keep = victim / "thesis.txt"
    keep.write_text("keep", encoding="utf-8")
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "installer" / "uninstall.ps1"),
            "-Target",
            str(victim),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode != 0
    assert keep.read_text(encoding="utf-8") == "keep"
