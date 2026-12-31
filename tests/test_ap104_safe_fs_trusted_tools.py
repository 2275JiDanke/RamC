"""AP104：文件系统安全底座、受信系统工具与 key_guard 权限窗口回归。"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, List

import pytest

from app.core import safe_fs, winpath
from app.core.static_guard import (
    scan_following_writes,
    scan_path_tools,
    scan_resolved_writes,
    scan_script_tools,
    scan_unresolvable_writes,
)

ROOT = Path(__file__).resolve().parents[1]
REPARSE = 0x400


def _norm(path: object) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _fake_reparse_lstat(target: Path, *, kind: str = "file") -> Callable[[object], Any]:
    original = os.lstat

    def fake(candidate: object) -> Any:
        if _norm(candidate) == _norm(target):
            mode = stat.S_IFREG if kind == "file" else stat.S_IFDIR
            return SimpleNamespace(
                st_mode=mode | 0o644,
                st_file_attributes=REPARSE,
                st_size=64,
            )
        return original(candidate)

    return fake


# ---------------------------------------------------------------------------
# safe_fs：路径边界 / 链接拒绝 / 原子写
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        r"\\server\share\file.txt",
        "//server/share/file.txt",
        r"\\.\C:\file.txt",
        r"\\?\C:\file.txt",
        r"\Windows\System32\drivers\etc\hosts",
        r"C:\temp\file.txt:ads",
        "C:relative.txt",
        "file.txt:ads",
    ],
)
def test_absolute_local_path_rejects_unc_device_ads(raw: str) -> None:
    if os.name != "nt":
        pytest.skip("Windows 路径规则")
    with pytest.raises(safe_fs.SafePathError):
        safe_fs.absolute_local_path(raw)


def test_absolute_local_path_rejects_relative_and_accepts_local_absolute(tmp_path: Path) -> None:
    with pytest.raises(safe_fs.SafePathError, match="相对路径"):
        safe_fs.absolute_local_path("sub/file.txt")
    if os.name == "nt":
        with pytest.raises(safe_fs.SafePathError, match="相对路径|非法盘符"):
            safe_fs.absolute_local_path("C:relative/file.txt")
    target = tmp_path / "sub" / "file.txt"
    assert safe_fs.absolute_local_path(target) == target


def test_suffix_validation(tmp_path: Path) -> None:
    target = tmp_path / "manifest.json"
    assert safe_fs.absolute_local_path(target, suffix=".json") == target
    with pytest.raises(safe_fs.SafePathError):
        safe_fs.absolute_local_path(tmp_path / "manifest.txt", suffix=".json")


def test_read_and_write_are_bounded(tmp_path: Path) -> None:
    target = tmp_path / "data.bin"
    written = safe_fs.write_new_atomic_no_follow(target, b"abc", mode=0o644)
    assert written == target and target.read_bytes() == b"abc"
    assert safe_fs.read_bounded_no_follow(target, 3) == b"abc"
    with pytest.raises(OSError, match="过大|超过"):
        safe_fs.read_bounded_no_follow(target, 2)
    with pytest.raises(ValueError):
        safe_fs.read_bounded_no_follow(target, -1)


def test_read_rejects_reparse_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data.txt"
    target.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    with pytest.raises(safe_fs.SafePathError, match="普通文件"):
        safe_fs.read_bounded_no_follow(target, 100)


def test_write_rejects_reparse_target_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "out.txt"
    target.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    with pytest.raises(safe_fs.SafePathError, match="链接"):
        safe_fs.write_new_atomic_no_follow(target, "new")
    monkeypatch.undo()
    assert target.read_text(encoding="utf-8") == "keep"
    assert list(tmp_path.glob("*.tmp")) == []


def test_ensure_plain_dir_creates_nested_and_rejects_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = safe_fs.ensure_plain_dir(tmp_path / "a" / "b")
    assert nested.is_dir() and safe_fs.is_plain_dir_no_reparse(nested)

    component = tmp_path / "a"
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(component, kind="dir"))
    with pytest.raises(safe_fs.SafePathError, match="重解析点|链接"):
        safe_fs.ensure_plain_dir(tmp_path / "a" / "c")
    monkeypatch.undo()
    assert not (tmp_path / "a" / "c").exists()


def test_known_folder_and_dacl_query(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows Known Folder / DACL")
    local = safe_fs.known_folder_path("LocalAppData")
    assert local.is_absolute() and local.is_dir()
    with pytest.raises(OSError):
        safe_fs.known_folder_path("UnknownFolder")
    target = tmp_path / "acl.txt"
    target.write_text("x", encoding="utf-8")
    owner, protected, entries = safe_fs.query_windows_dacl(target)
    assert owner.startswith("S-1-")
    assert isinstance(protected, bool)
    assert entries and all(len(entry) == 4 for entry in entries)


def test_write_supports_string_payload_and_harden_callback(tmp_path: Path) -> None:
    target = tmp_path / "text.txt"
    seen: List[int] = []

    def harden(temp_path: Path, destination: Path) -> None:
        assert destination == target
        seen.append(temp_path.stat().st_size)

    safe_fs.write_new_atomic_no_follow(target, "中文内容", harden=harden)
    assert seen == [len("中文内容".encode())]
    assert target.read_text(encoding="utf-8") == "中文内容"


# ---------------------------------------------------------------------------
# 受信系统工具
# ---------------------------------------------------------------------------
def test_trusted_system_tool_from_fake_system32(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system32 = tmp_path / "System32"
    system32.mkdir()
    tool = system32 / "icacls.exe"
    tool.write_bytes(b"MZ")
    monkeypatch.setattr(winpath, "system_directory", lambda: system32)
    if os.name != "nt":
        pytest.skip("Windows 受信系统工具")
    assert winpath.trusted_system_tool("icacls") == tool
    assert winpath.trusted_system_tool("ICACLS.EXE") == tool
    with pytest.raises(OSError, match="不存在|受信任"):
        winpath.trusted_system_tool("missing-tool.exe")
    monkeypatch.setattr(winpath, "is_plain_regular_file", lambda _p: False)
    with pytest.raises(OSError, match="受信任"):
        winpath.trusted_system_tool("icacls.exe")


@pytest.mark.parametrize(
    "name",
    [
        "",
        r"..\icacls.exe",
        r"sub/icacls.exe",
        r"C:\Windows\icacls.exe",
        "icacls.exe:ads",
        "bad name.exe",
        "..exe",
    ],
)
def test_trusted_system_tool_rejects_non_names(name: str) -> None:
    with pytest.raises(OSError):
        winpath.trusted_system_tool(name)


def test_trusted_system_tool_never_falls_back_to_path(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "nt":
        pytest.skip("Windows 受信系统工具")
    monkeypatch.setattr(winpath, "system_directory", lambda: None)
    with pytest.raises(OSError, match="GetSystemDirectoryW"):
        winpath.trusted_system_tool("icacls.exe")


def test_schedule_and_watchdog_use_trusted_schtasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import schedule_task, watchdog

    fake = tmp_path / "schtasks.exe"
    fake.write_bytes(b"MZ")
    monkeypatch.setattr(schedule_task.winpath, "trusted_system_tool", lambda _n: fake)
    monkeypatch.setattr(watchdog.winpath, "trusted_system_tool", lambda _n: fake)
    captured: List[List[str]] = []

    def fake_run(args: List[str], **_kwargs: Any) -> SimpleNamespace:
        captured.append(list(args))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(schedule_task.subprocess, "run", fake_run)
    monkeypatch.setattr(watchdog.subprocess, "run", fake_run)
    assert schedule_task._run_schtasks(["/Query", "/TN", "x"]) == (0, "ok", "")
    assert watchdog._run_schtasks(["/Query", "/TN", "x"]) == (0, "ok", "")
    assert captured == [[str(fake), "/Query", "/TN", "x"], [str(fake), "/Query", "/TN", "x"]]

    def missing(_name: str) -> Path:
        raise OSError("missing")

    monkeypatch.setattr(schedule_task.winpath, "trusted_system_tool", missing)
    code, _out, err = schedule_task._run_schtasks(["/Query"])
    assert code == 1 and "missing" in err


# ---------------------------------------------------------------------------
# key_guard：ACL 先收紧再写明文、备份 / 目标链接拒绝
# ---------------------------------------------------------------------------
def test_private_key_acl_tightened_before_plaintext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        pytest.skip("Windows ACL")
    from tools import key_guard

    sizes: List[int] = []
    original = key_guard.restrict_private_file

    def spy(path: Path) -> None:
        sizes.append(path.stat().st_size)
        original(path)

    monkeypatch.setattr(key_guard, "restrict_private_file", spy)
    target = tmp_path / "private.json"
    key_guard.write_private_text(target, '{"d":"secret"}')
    assert sizes == [0]
    assert target.read_text(encoding="utf-8") == '{"d":"secret"}'
    owner, protected, entries = safe_fs.query_windows_dacl(target)
    assert protected
    assert owner == key_guard.current_user_sid()
    assert len(entries) == 1
    assert entries[0][0] == 0 and entries[0][1] == 0
    assert entries[0][2] == owner
    assert entries[0][3] & 0x1F01FF == 0x1F01FF


def test_private_key_write_failure_leaves_no_plaintext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools import key_guard

    def fail(_path: Path) -> None:
        raise OSError("ACL 收紧失败")

    monkeypatch.setattr(key_guard, "restrict_private_file", fail)
    target = tmp_path / "private.json"
    with pytest.raises(OSError, match="ACL 收紧失败"):
        key_guard.write_private_text(target, '{"d":"TOP-SECRET"}')
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_private_key_rejects_reparse_target_and_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools import key_guard

    target = tmp_path / "private.json"
    target.write_text("original", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    with pytest.raises(OSError, match="链接|重解析点"):
        key_guard.write_private_text(target, "overwrite")
    with pytest.raises(OSError, match="链接|重解析点"):
        key_guard.backup_private_file(target)
    monkeypatch.undo()
    assert target.read_text(encoding="utf-8") == "original"
    assert not (tmp_path / "private.json.bak").exists()


def test_private_key_refuses_missing_trusted_icacls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        pytest.skip("Windows ACL")
    from tools import key_guard

    monkeypatch.setattr(
        key_guard,
        "trusted_system_tool",
        lambda _name: (_ for _ in ()).throw(OSError("no trusted icacls")),
    )
    target = tmp_path / "private.json"
    with pytest.raises(OSError, match="受信 icacls"):
        key_guard.write_private_text(target, "secret")
    assert not target.exists()


# ---------------------------------------------------------------------------
# 静态守卫扩展与 PowerShell 脚本
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "source",
    [
        "import subprocess\nsubprocess.run(['icacls', 'x', '/inheritance:r'])\n",
        "import subprocess\nsubprocess.run(['schtasks.exe', '/Query'])\n",
        "import subprocess\nsubprocess.Popen(['signtool.exe', 'verify'])\n",
        "import shutil\nshutil.which('icacls')\n",
    ],
)
def test_static_guard_blocks_managed_tools(source: str) -> None:
    assert scan_path_tools(source), source


def test_static_guard_blocks_resolve_replace_and_resolved_writes() -> None:
    bad_replace = (
        "import os\nfrom pathlib import Path\n"
        "target = Path('a').expanduser().resolve()\n"
        "os.replace(tmp, target)\n"
    )
    bad_write = "from pathlib import Path\nPath('a').resolve().write_text('x')\n"
    assert any(i.rule == "WRITE_RESOLVE_REPLACE" for i in scan_resolved_writes(bad_replace))
    assert any(i.rule == "WRITE_RESOLVE_TARGET" for i in scan_resolved_writes(bad_write))
    good = (
        "import os\nfrom pathlib import Path\n"
        "target = Path('a')\n"
        "os.replace(tmp, target)\n"
        "target.write_text('x')\n"
    )
    assert scan_resolved_writes(good) == []
    assert scan_following_writes(good)  # 直接写仍由既有规则拦截


def test_static_guard_blocks_unresolvable_write_paths() -> None:
    env_write = (
        "import os\ntarget = os.environ['LOCALAPPDATA'] + '\\\\x.json'\nos.replace(tmp, target)\n"
    )
    assert any(
        issue.rule == "WRITE_UNRESOLVABLE_PATH" for issue in scan_unresolvable_writes(env_write)
    )
    unc_write = "def f(path):\n    path.write_text('x')\n"
    assert scan_unresolvable_writes(unc_write) == []
    literal_unc = "import os\nos.replace(tmp, r'\\\\server\\share\\x.json')\n"
    assert any(
        issue.rule == "WRITE_UNRESOLVABLE_PATH" for issue in scan_unresolvable_writes(literal_unc)
    )
    safe = (
        "import os\nfrom app.core import safe_fs\n"
        "target = safe_fs.absolute_local_path(path)\n"
        "os.replace(tmp, target)\n"
    )
    assert scan_unresolvable_writes(safe) == []


def test_static_guard_blocks_scripts_with_bare_tools() -> None:
    bad = '& icacls $Path /setowner "*S-1-5-32-544"\n$cmd = Get-Command "signtool.exe"\n'
    issues = scan_script_tools(bad)
    rules = {issue.rule for issue in issues}
    assert "SCRIPT_BARE_TOOL" in rules and "SCRIPT_SIGNTOOL_PATH_FIRST" in rules
    good = '$icacls = Resolve-TrustedSysTool "icacls.exe"\n& $icacls $Path /setowner x\n# & icacls ignored\n'
    assert scan_script_tools(good) == []


def test_release_scripts_no_path_first_or_bare_tool() -> None:
    sign = (ROOT / "tools" / "sign_release.ps1").read_text(encoding="utf-8")
    deploy = (ROOT / "tools" / "deploy_policy.ps1").read_text(encoding="utf-8")
    assert 'Get-Command "signtool.exe"' not in sign
    assert "Windows Kits\\10\\bin" in sign and "ReparsePoint" in sign
    assert scan_script_tools(sign, "sign_release.ps1") == []
    assert "Resolve-TrustedSysTool" in deploy and "[Environment]::SystemDirectory" in deploy
    assert scan_script_tools(deploy, "deploy_policy.ps1") == []


# ---------------------------------------------------------------------------
# L-4：清单 / 模板 / 工具公钥输出拒绝不安全路径
# ---------------------------------------------------------------------------
def test_write_manifest_rejects_unc_ads_and_target_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import update

    manifest = {"schema": "x", "version": "1.0.0"}
    if os.name == "nt":
        for bad in (r"\\server\share\manifest.json", r"C:\temp\manifest.json:ads"):
            with pytest.raises(update.UpdateError):
                update.write_manifest(manifest, Path(bad))
    target = tmp_path / "manifest.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    with pytest.raises(update.UpdateError, match="链接|重解析点"):
        update.write_manifest(manifest, target)


def test_write_template_rejects_unc_and_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import policy

    if os.name == "nt":
        written, error = policy.write_template(Path(r"\\server\share\policy.json"))
        assert written is None and error
    target = tmp_path / "policy.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    written, error = policy.write_template(target)
    assert written is None and ("链接" in error or "重解析点" in error)


def test_policy_sign_atomic_write_rejects_reparse_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools import policy_sign

    target = tmp_path / "signed.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(safe_fs.os, "lstat", _fake_reparse_lstat(target))
    with pytest.raises(safe_fs.SafePathError):
        policy_sign._write_text_atomic(target, '{"x":1}')


def test_update_sign_public_key_written_via_safe_atomic(tmp_path: Path) -> None:
    from tools import policy_sign, update_sign

    for source_path in (ROOT / "tools" / "policy_sign.py", ROOT / "tools" / "update_sign.py"):
        source = source_path.read_text(encoding="utf-8")
        assert scan_following_writes(source, source_path.name) == []
        assert "write_text(" not in source
    public = tmp_path / "sub" / "public.json"
    target = safe_fs.absolute_local_path(public)
    if not safe_fs.is_plain_dir_no_reparse(target.parent):
        safe_fs.ensure_plain_dir(target.parent)
    safe_fs.write_new_atomic_no_follow(target, '{"n":"1","e":"65537"}', mode=0o644)
    assert target.is_file() and target.read_text(encoding="utf-8").startswith("{")
    assert policy_sign is not None and update_sign is not None
