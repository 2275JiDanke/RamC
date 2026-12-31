"""beta0.0.5 阶段 2：安全封板 II（AP133–AP138）回归测试。

覆盖文件系统、工具链、鲁棒性与静态守卫。
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import github_update, policy, safe_fs, static_guard
from app.core.memory_guard import GuardConfig, MemoryGuardEngine, ProcessView
from app.core.scanner import AgentStatus
from app.core.startup_items import StartupManager

ROOT = Path(__file__).resolve().parents[1]


def _rules(issues):
    return {issue.rule for issue in issues}


def _status(rule_id, name, processes):
    return AgentStatus(
        rule_id=rule_id,
        name=name,
        running=bool(processes),
        processes=list(processes),
        total_memory_mb=sum(p.memory_mb for p in processes),
        total_private_mb=sum(p.private_mb for p in processes),
        category="agent",
    )


def _sample(pid, name, mb, *, rule_id="", can_clean=True):
    return ProcessView(
        pid=pid,
        name=name,
        ppid=0,
        memory_mb=mb,
        private_mb=mb,
        rule_id=rule_id,
        can_clean=can_clean,
    )


# ----------------------------------------------------------------------
# AP133 / AP134：部署与发布脚本
# ----------------------------------------------------------------------
def test_deploy_policy_validate_example_passes() -> None:
    if sys.platform != "win32":
        pytest.skip("仅 Windows 脚本")
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "deploy_policy.ps1"),
            "-Validate",
            "-Source",
            str(ROOT / "installer" / "policy.example.json"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_hardened_scripts_do_not_trust_env_or_path() -> None:
    deploy = (ROOT / "tools" / "deploy_policy.ps1").read_text(encoding="utf-8")
    assert "$env:ProgramData" not in deploy and "$env:WINDIR" not in deploy
    assert "GetFolderPath" in deploy and "Read-PlainBytes" in deploy
    sign = (ROOT / "tools" / "sign_release.ps1").read_text(encoding="utf-8")
    assert "GetFolderPath" in sign and "Test-TrustedChain" in sign
    build = (ROOT / "tools" / "build_intunewin.ps1").read_text(encoding="utf-8")
    assert "INTUNEWINAPPUTIL" not in build and "$env:Downloads" not in build
    assert "IntuneToolSha256" in build and "Assert-PathChainNoReparse" in build


# ----------------------------------------------------------------------
# AP135 / L-1：官方静态守卫覆盖
# ----------------------------------------------------------------------
def test_static_guard_sensitive_modules_and_destructive_sinks() -> None:
    assert "tools/rule_pack_sign.py" in static_guard.SENSITIVE_WRITE_MODULES
    assert "app/core/diagnostic.py" in static_guard.SENSITIVE_WRITE_MODULES
    assert "app/core/scene_snapshot.py" in static_guard.SENSITIVE_WRITE_MODULES

    bad_env = 'import os, shutil\nfrom pathlib import Path\np = Path(os.environ["TEMP"]) / "x"\nshutil.rmtree(p)\n'
    assert "DESTRUCTIVE_UNSAFE_TARGET" in _rules(static_guard.scan_destructive_paths(bad_env))

    bad_resolve = 'import os\nfrom pathlib import Path\np = Path("C:/x").resolve()\nos.remove(p)\n'
    assert "DESTRUCTIVE_UNSAFE_TARGET" in _rules(static_guard.scan_destructive_paths(bad_resolve))

    bad_rename = 'import os\nos.rename(os.environ["TEMP"] + "/a", "C:/b")\n'
    assert "DESTRUCTIVE_UNSAFE_TARGET" in _rules(static_guard.scan_destructive_paths(bad_rename))

    safe = 'import os, shutil\np = r"C:\\Temp\\ok"\nshutil.rmtree(p)\nos.remove(p)\n'
    assert static_guard.scan_destructive_paths(safe) == []


def test_static_guard_path_value_propagation_and_shell_variants() -> None:
    cases = {
        "self_attr": 'import subprocess\nclass A:\n    def f(self):\n        self.exe = "cmd"\n        subprocess.run([self.exe, "/c", "dir"])\n',
        "list_append": 'import subprocess\nargs = ["powershell"]\nargs.append("-c")\nsubprocess.run(args)\n',
        "shell_int": 'import subprocess\nsubprocess.run([r"C:\\Windows\\System32\\cmd.exe", "/c", "x"], shell=1)\n',
        "os_popen": 'import os\nos.popen("cmd /c whoami")\n',
        "getoutput": 'import subprocess\nsubprocess.getoutput("powershell -c x")\n',
        "asyncio_exec": 'import asyncio\nasyncio.create_subprocess_exec("cmd", "/c", "x")\n',
        "asyncio_shell": 'import asyncio\nasyncio.create_subprocess_shell("echo hi")\n',
    }
    for name, source in cases.items():
        issues = static_guard.scan_path_tools(source, name)
        assert issues, name
    safe = 'import subprocess\nsubprocess.run([r"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "-NoProfile"])\n'
    assert static_guard.scan_path_tools(safe) == []


def test_static_guard_env_alias_and_normalize_not_whitelisted() -> None:
    cases = [
        'import os\nfrom pathlib import Path\nenv = os.environ.copy()\nPath(env.get("LOCALAPPDATA")) / "x"\n',
        'import os\nfrom pathlib import Path\nenv = dict(os.environ)\nPath(env["TEMP"]) / "x"\n',
        'import os\nfrom pathlib import Path\nraw = os.environ.get("RAMC_DATA_DIR")\nPath(raw) / "x"\n',
        'import os\nfrom pathlib import Path\ndef _normalize(x): return x\nPath(_normalize(os.environ.get("TEMP")))\n',
    ]
    for source in cases:
        assert "ENV_ROOT_UNVALIDATED" in _rules(static_guard.scan_env_roots(source)), source
    safe = 'from pathlib import Path\ndef f():\n    return Path(_validated_env_root("TEMP"))\n'
    assert static_guard.scan_env_roots(safe) == []


def test_static_guard_script_indirect_tools_and_batch() -> None:
    assert "SCRIPT_VARIABLE_TOOL" in _rules(
        static_guard.scan_script_tools(
            '$icacls = "icacls.exe"\n& $icacls $p /setowner x\n', "tools/x.ps1"
        )
    )
    trusted = static_guard.scan_script_tools(
        '$icacls = Resolve-TrustedSysTool "icacls.exe"\n& $icacls $p /setowner x\n', "tools/x.ps1"
    )
    assert trusted == []
    assert "SCRIPT_START_PROCESS_BARE" in _rules(
        static_guard.scan_script_tools(
            "Start-Process -FilePath 'powershell.exe' -ArgumentList @('-c','x')\n", "tools/x.ps1"
        )
    )
    assert "SCRIPT_CMD_SHELL" in _rules(
        static_guard.scan_script_tools("cmd /c whoami\n", "tools/x.ps1")
    )
    assert "SCRIPT_GET_COMMAND_PATH" in _rules(
        static_guard.scan_script_tools("$cmd = Get-Command python\n", "tools/x.ps1")
    )
    assert static_guard.scan_script_tools("Get-Command Get-FileHash\n", "tools/x.ps1") == []
    assert "SCRIPT_BARE_TOOL" in _rules(
        static_guard.scan_script_tools("powershell -File x.ps1\n", "tools/x.cmd")
    )
    assert (
        static_guard.scan_script_tools(
            '"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -File x.ps1\n',
            "tools/x.cmd",
        )
        == []
    )
    # installer/*.ps1 也被扫描
    assert "SCRIPT_BARE_TOOL" in _rules(
        static_guard.scan_script_tools("& icacls $p /grant x\n", "installer/install.ps1")
    )


def test_static_guard_swallowed_permission_cross_method_and_alias() -> None:
    cross = (
        "def _present(p):\n    return p.exists()\n"
        "def f(p):\n    try:\n        return _present(p)\n    except OSError:\n        pass\n"
    )
    assert "PERMISSION_SWALLOWED" in _rules(static_guard.scan_swallowed_permission(cross))
    alias = (
        "import os\ncheck = os.path.exists\n"
        "def f(p):\n    try:\n        return check(p)\n    except OSError:\n        return None\n"
    )
    assert "PERMISSION_SWALLOWED" in _rules(static_guard.scan_swallowed_permission(alias))


def test_static_guard_richtext_dynamic_requires_escaping() -> None:
    bad = (
        "from PySide6.QtWidgets import QLabel\ndef f(user):\n    l = QLabel()\n"
        "    l.setTextFormat(Qt.RichText)\n    l.setText(f'<b>{user}</b>')\n"
    )
    good = (
        "import html\nfrom PySide6.QtWidgets import QLabel\ndef f(user):\n    l = QLabel()\n"
        "    l.setTextFormat(Qt.RichText)\n    l.setText(f'<b>{html.escape(user)}</b>')\n"
    )
    assert "AUTOTEXT_DYNAMIC_RICHTEXT" in _rules(static_guard.scan_autotext(bad))
    assert static_guard.scan_autotext(good) == []


def test_static_guard_scan_tree_is_clean() -> None:
    assert static_guard.scan_tree(ROOT) == []


# ----------------------------------------------------------------------
# AP136 / L-2、L-3：私有目录、清单读取、GPO 权限错误
# ----------------------------------------------------------------------
def test_private_temp_and_owner_only_sddl(tmp_path: Path) -> None:
    if os.name == "nt":
        assert safe_fs.owner_only_sddl().startswith("D:P(A;;FA;;;")
    path = safe_fs.write_private_temp(tmp_path / "private", "tmp-", ".txt", b"hello")
    try:
        assert path.is_file() and path.read_bytes() == b"hello"
        other = safe_fs.write_private_temp(tmp_path / "private", "tmp-", ".txt", b"world")
        assert other != path
    finally:
        for item in (path, other):
            with contextlib.suppress(OSError):
                item.unlink()


def test_startup_manifest_permission_or_corrupt_path_raises(tmp_path: Path) -> None:
    manifest = tmp_path / "startup.json"
    manager = StartupManager(
        manifest_path=manifest,
        disabled_dir=tmp_path / "disabled",
        user_folder=tmp_path / "u",
        common_folder=tmp_path / "c",
    )
    assert manager._load_manifest() == {}
    manifest.mkdir()
    with pytest.raises(OSError):
        manager._load_manifest()


def test_policy_gpo_registry_permission_error_is_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "nt":
        pytest.skip("仅 Windows 注册表")
    import winreg

    monkeypatch.setattr(
        winreg, "OpenKey", lambda *_a, **_k: (_ for _ in ()).throw(FileNotFoundError())
    )
    assert policy._read_registry_values() == {}
    monkeypatch.setattr(
        winreg, "OpenKey", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("denied"))
    )
    with pytest.raises(OSError):
        policy._read_registry_values()


# ----------------------------------------------------------------------
# AP137 / L-4：守护 fail-closed、配额提交回滚、规则限界
# ----------------------------------------------------------------------
def test_guard_presence_failure_pauses_without_actions() -> None:
    engine = MemoryGuardEngine()
    cfg = GuardConfig(enabled=True, mode="guard", target_rule_ids=("doubao",), cooldown_sec=5)
    target = _sample(100, "doubao.exe", 100, rule_id="doubao")
    other = _sample(200, "other.exe", 500)
    decision = engine.evaluate(
        cfg,
        [_status("doubao", "Doubao", [target])],
        [target, other],
        now=100.0,
        presence_failed=True,
    )
    assert decision.state == "paused"
    assert decision.blocked_reason == "presence_unavailable"
    assert not decision.actions
    assert engine.session_actions == 0


def test_guard_actions_commit_only_when_accepted_and_rollback_on_failure() -> None:
    engine = MemoryGuardEngine()
    cfg = GuardConfig(
        enabled=True,
        mode="global",
        target_rule_ids=(),
        include_target_children=False,
        per_app_cap_enabled=False,
        global_cap_enabled=True,
        global_cap_mb=300,
        foreground_grace_sec=0,
        cooldown_sec=5,
    )
    sample = _sample(200, "other.exe", 500)
    decision = engine.evaluate(cfg, [], [sample], now=100.0)
    assert decision.actions, decision
    assert engine.session_actions == 0 and not engine._last_action

    engine.commit_actions(decision.actions, now=100.0)
    assert engine.session_actions == 1
    assert 200 in engine._last_action
    engine.rollback_actions(decision.actions)
    assert engine.session_actions == 0
    assert 200 not in engine._last_action


def test_config_agents_rules_are_normalized_and_bounded() -> None:
    from app.core.config import rules_store, schema

    raw_rule = {"id": "dup", "name": "x" * 4000, "enabled": True, "processes": ["a.exe" * 200]}
    data = {"agents": {"rules": [raw_rule] * (rules_store.MAX_RULE_ENTRIES + 50)}}
    changed = schema.normalize(data)
    rules = data["agents"]["rules"]
    assert changed is True
    assert len(rules) <= rules_store.MAX_RULE_ENTRIES
    assert len({rule["id"] for rule in rules}) == len(rules)
    assert all(isinstance(rule, dict) for rule in rules)
    assert len(rules[0]["name"]) < 4000


# ----------------------------------------------------------------------
# AP138 / L-5、L-6、L-7：发布门禁与更新总时限
# ----------------------------------------------------------------------
def test_github_update_deadline_and_cancel(tmp_path: Path) -> None:
    with pytest.raises(TimeoutError):
        github_update._read_limited(
            SimpleNamespace(read=lambda _n: b"x"), 10, deadline=time.monotonic() - 1
        )
    event = threading.Event()
    event.set()
    with pytest.raises(ValueError):
        github_update._read_limited(SimpleNamespace(read=lambda _n: b"x"), 10, cancel_event=event)
    ok, _digest, error, total = github_update.download_asset(
        "https://github.com/2275JiDanke/RamC/releases/download/v1/a.exe",
        tmp_path / "a.exe",
        deadline=time.monotonic() - 1,
    )
    assert not ok and total == 0 and "总时限" in error


def test_release_clean_decode_and_unreadable_files(tmp_path: Path) -> None:
    from tools import check_release_clean as clean

    assert clean._decode_text_bytes(b"\xef\xbb\xbfabc") == "abc"
    assert clean._decode_text_bytes("hi".encode("utf-16")) == "hi"
    with pytest.raises(UnicodeDecodeError):
        clean._decode_text_bytes(b"\xff\xff\xff")
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"\xff\xff\xff")
    assert any("UTF-8 / UTF-16" in issue for issue in clean._scan_path(bad, "bad.txt"))
    huge = tmp_path / "huge.txt"
    huge.write_bytes(b"a" * (clean.MAX_SCAN_BYTES + 1))
    assert any("扫描上限" in issue for issue in clean._scan_path(huge, "huge.txt"))


def test_verify_manifest_bidirectional_and_duplicate(tmp_path: Path) -> None:
    from tools import make_release

    release = tmp_path / "release"
    release.mkdir()
    (release / "a.bin").write_bytes(b"a")
    make_release.write_manifest(release)
    ok, problems = make_release.verify_manifest(release)
    assert ok, problems
    (release / "extra.txt").write_text("x", encoding="utf-8")
    ok, problems = make_release.verify_manifest(release)
    assert not ok and any("清单外多余文件" in p for p in problems)
    (release / "extra.txt").unlink()
    lines = (release / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    (release / "SHA256SUMS.txt").write_text(
        "\n".join([lines[0], lines[0]]) + "\n", encoding="utf-8"
    )
    ok, problems = make_release.verify_manifest(release)
    assert not ok and any("重复条目" in p for p in problems)


def test_make_distribution_rejects_injection() -> None:
    from tools import make_distribution

    assert make_distribution.validate_inputs(
        "vbeta0.0.5", "https://github.com/2275JiDanke/RamC/"
    ) == (
        "beta0.0.5",
        "https://github.com/2275JiDanke/RamC",
    )
    for version in ("1.0.5\nmalicious: true", "1.0' OR 1", "1.2.3;rm", ""):
        with pytest.raises(ValueError):
            make_distribution.validate_inputs(version, "https://github.com/2275JiDanke/RamC")
    for repo in (
        "http://github.com/a/b",
        "https://github.com/a/b\nmalicious: true",
        "https://evil.example/a/b",
        "https://github.com/a/b?x=1",
    ):
        with pytest.raises(ValueError):
            make_distribution.validate_inputs("beta0.0.5", repo)


def test_portable_files_whitelist_excludes_debug_and_stray(tmp_path: Path) -> None:
    from tools import build_installer

    payload = tmp_path / "RamC"
    (payload / "_internal").mkdir(parents=True)
    (payload / "RamC.exe").write_bytes(b"exe")
    (payload / "_internal" / "ok.dll").write_bytes(b"dll")
    (payload / "_internal" / "debug.pdb").write_bytes(b"pdb")
    (payload / "_internal" / "run.log").write_text("log", encoding="utf-8")
    (payload / "stray.txt").write_text("x", encoding="utf-8")
    files = sorted(
        p.relative_to(payload).as_posix() for p in build_installer.portable_files(payload)
    )
    assert files == ["RamC.exe", "_internal/ok.dll"]


def test_build_setup_version_injection_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools import build_setup

    monkeypatch.setattr(build_setup, "APP_VERSION", '1.0"\nimport os')
    with pytest.raises(SystemExit):
        build_setup.write_version_module()
