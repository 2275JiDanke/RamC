"""AP57：审计报告 P1 第 10–12 项回归测试。

- ignore_template_io：UNC 不探测、大小/深度上限、overflow 计数；
- setup_app：ProgramData 策略部署属主/ACL/重解析点校验与随机暂存；
- 发布供应链：Actions 固定 40 位 commit SHA、requirements.lock 全哈希锁定。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from pathlib import Path
from typing import Dict, List

import pytest

from app.core import ignore_template_io as itio
from app.core.ignore_rules import MAX_IGNORE_ENTRIES

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 忽略名单模板（F-869d5ea650 / F-edc1a98d12 / F-648f4ded44）
# ---------------------------------------------------------------------------
def test_load_entries_rejects_oversized_template(tmp_path: Path) -> None:
    target = tmp_path / "big.json"
    target.write_bytes(b"[]\n" + b" " * (itio.MAX_TEMPLATE_BYTES + 16))
    entries, error = itio.load_entries(target)
    assert entries == []
    assert "超过" in error and "KB" in error


def test_load_entries_rejects_deep_json_without_crashing(tmp_path: Path) -> None:
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 100 + "]" * 100, encoding="utf-8")
    entries, error = itio.load_entries(deep)
    assert entries == []
    assert "嵌套层级" in error

    # 超过解释器递归深度的 JSON 也必须转成可读错误，而不是 RecursionError 逃逸
    very_deep = tmp_path / "very_deep.json"
    very_deep.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    entries2, error2 = itio.load_entries(very_deep)
    assert entries2 == []
    assert "嵌套层级" in error2


def test_load_entries_returns_beyond_100_so_overflow_is_counted(tmp_path: Path) -> None:
    template = tmp_path / "many.json"
    payload = {"entries": [f"name:host{i}.exe" for i in range(150)]}
    template.write_text(json.dumps(payload), encoding="utf-8")
    imported, error = itio.load_entries(template)
    assert error == ""
    assert len(imported) == 150

    merged, added, skipped, overflow = itio.merge_entries([], imported)
    assert len(merged) == MAX_IGNORE_ENTRIES
    assert (added, skipped, overflow) == (MAX_IGNORE_ENTRIES, 0, 50)


def test_merge_duplicates_count_as_skipped_even_when_full() -> None:
    existing = [f"name:host{i}.exe" for i in range(MAX_IGNORE_ENTRIES)]
    merged, added, skipped, overflow = itio.merge_entries(
        existing,
        ["name:HOST0.EXE", "name:host1.exe", "name:new1.exe", "name:new2.exe"],
    )
    assert len(merged) == MAX_IGNORE_ENTRIES
    assert added == 0
    assert skipped == 2
    assert overflow == 2


def test_load_entries_rejects_too_many_raw_items(tmp_path: Path) -> None:
    template = tmp_path / "too_many.json"
    payload = [f"name:p{i}.exe" for i in range(itio.MAX_IMPORT_ENTRIES + 1)]
    template.write_text(json.dumps(payload), encoding="utf-8")
    entries, error = itio.load_entries(template)
    assert entries == []
    assert "条目过多" in error


def test_audit_entries_never_probes_unc_paths() -> None:
    probed: List[str] = []

    def fake_exists(value: str) -> bool:
        probed.append(value)
        return value.lower().endswith("local.exe")

    entries = [
        r"path:\\attacker\share\x.exe",
        "path://attacker/share/y.exe",
        r"path:\/attacker/share/z.exe",
        "path:/\\attacker/share/w.exe",
        r"path:C:\local\local.exe",
    ]
    audit = itio.audit_entries(entries, exists=fake_exists)
    assert len(probed) == 1
    assert probed[0].lower().endswith("local.exe")
    assert audit.paths == 5
    assert audit.stale_count == 4
    assert all("attacker" in item for item in audit.missing)


# ---------------------------------------------------------------------------
# 2. ProgramData 策略部署（F-3657b38082）
# ---------------------------------------------------------------------------
def _load_setup_app():
    spec = importlib.util.spec_from_file_location(
        "setup_app_ap57", ROOT / "installer" / "setup_app.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _valid_policy_text() -> str:
    return json.dumps(
        {"schema": "ramc/policy", "version": 1, "settings": {"ui.theme": "dark"}}
    )


def test_admin_sddl_and_security_validation_logic(tmp_path: Path) -> None:
    module = _load_setup_app()
    assert module._admin_security_sddl(True) == (
        "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
        "(A;OICI;FRFX;;;S-1-5-32-545)"
    )
    assert module._admin_security_sddl(False) == (
        "O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;S-1-5-32-545)"
    )

    trusted_aces = [
        (0, module._ADMIN_SID, 0x1F01FF),
        (0, module._SYSTEM_SID, 0x1F01FF),
        (0, module._USERS_SID, 0x1200A9),
    ]
    module._validate_policy_security(
        tmp_path,
        is_dir=True,
        owner_sid=module._ADMIN_SID,
        aces=trusted_aces,
        reparse=False,
    )
    # 拒绝 ACE 不影响允许规则
    module._validate_policy_security(
        tmp_path,
        is_dir=True,
        owner_sid=module._SYSTEM_SID,
        aces=trusted_aces + [(1, "S-1-1-0", 0xFFFFFFFF)],
        reparse=False,
    )
    with pytest.raises(OSError, match="属主不是 Administrators/SYSTEM"):
        module._validate_policy_security(
            tmp_path,
            is_dir=True,
            owner_sid="S-1-5-21-1-2-3-1001",
            aces=trusted_aces,
            reparse=False,
        )
    with pytest.raises(OSError, match="非管理员主体写入"):
        module._validate_policy_security(
            tmp_path,
            is_dir=True,
            owner_sid=module._ADMIN_SID,
            aces=trusted_aces + [(0, "S-1-5-32-545", 0x00000002)],
            reparse=False,
        )
    with pytest.raises(OSError, match="重解析点"):
        module._validate_policy_security(
            tmp_path,
            is_dir=False,
            owner_sid=module._ADMIN_SID,
            aces=trusted_aces,
            reparse=True,
        )


def test_ensure_policy_dir_rejects_untrusted_owner_and_rejects_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_setup_app()
    base = tmp_path / "ProgramData"
    base.mkdir()
    target = base / "RamC"
    target.mkdir()
    monkeypatch.setattr(
        module,
        "_query_security",
        lambda path: ("S-1-5-21-1-2-3-1001", [(0, "S-1-5-21-1-2-3-1001", 0x1F01FF)]),
    )
    with pytest.raises(OSError, match="属主不是 Administrators/SYSTEM"):
        module._ensure_secure_policy_dir(target)

    monkeypatch.setattr(module, "_has_reparse_component", lambda path: path == target)
    with pytest.raises(OSError, match="重解析点"):
        module._ensure_secure_policy_dir(target)


def test_ensure_policy_dir_hardens_legacy_admin_owned_acl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_setup_app()
    base = tmp_path / "ProgramData"
    base.mkdir()
    target = base / "RamC"
    target.mkdir()
    state: Dict[str, object] = {"hardened": False, "calls": 0}

    def fake_apply(path: Path, *, is_dir: bool) -> None:
        assert path == target and is_dir is True
        state["hardened"] = True
        state["calls"] = int(state["calls"]) + 1

    def fake_query(path: Path):
        if not state["hardened"]:
            # 旧安装器留下的继承 ACL：属主 Administrators，但普通用户有写权限
            return module._ADMIN_SID, [(0, "S-1-5-32-545", 0x1F01FF)]
        return module._ADMIN_SID, [
            (0, module._SYSTEM_SID, 0x1F01FF),
            (0, module._ADMIN_SID, 0x1F01FF),
            (0, module._USERS_SID, 0x1200A9),
        ]

    monkeypatch.setattr(module, "_apply_admin_security", fake_apply)
    monkeypatch.setattr(module, "_query_security", fake_query)
    monkeypatch.setattr(module, "_has_reparse_component", lambda path: False)

    module._ensure_secure_policy_dir(target)
    assert state["hardened"] is True
    assert state["calls"] == 1


def test_publish_policy_uses_random_staging_and_cleans_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_setup_app()
    target_dir = tmp_path / "RamC"
    target_dir.mkdir()
    monkeypatch.setattr(module, "_apply_admin_security", lambda path, is_dir: None)
    monkeypatch.setattr(module, "_validate_policy_object", lambda path, is_dir, **kwargs: None)

    created: List[str] = []
    original_mkstemp = module.tempfile.mkstemp

    def spy_mkstemp(*args, **kwargs):
        fd, name = original_mkstemp(*args, **kwargs)
        created.append(name)
        return fd, name

    monkeypatch.setattr(module.tempfile, "mkstemp", spy_mkstemp)
    data = _valid_policy_text().encode("utf-8")
    target = module._publish_policy_bytes(target_dir, data)
    assert target == target_dir / "policy.json"
    assert target.read_bytes() == data
    assert len(created) == 1
    assert Path(created[0]).name.startswith(".policy-")
    assert f".{os.getpid()}" not in Path(created[0]).name
    assert not Path(created[0]).exists()
    assert [p.name for p in target_dir.iterdir()] == ["policy.json"]

    # os.replace 失败：临时文件被清理，不污染目录
    target.unlink()
    created.clear()

    def boom(_src, _dst):
        raise OSError("replace failed")

    monkeypatch.setattr(module.os, "replace", boom)
    with pytest.raises(OSError, match="replace failed"):
        module._publish_policy_bytes(target_dir, data)
    assert len(created) == 1 and not Path(created[0]).exists()
    assert not (target_dir / "policy.json").exists()


def test_deploy_machine_policy_uses_fixed_programdata_and_rejects_bad_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_setup_app()
    policy = tmp_path / "policy.json"
    policy.write_text(_valid_policy_text(), encoding="utf-8")

    base = tmp_path / "ProgramData"
    base.mkdir()
    (base / "RamC").mkdir()
    monkeypatch.setattr(module, "_program_data_dir", lambda: base)
    monkeypatch.setattr(
        module,
        "_query_security",
        lambda path: ("S-1-5-21-1-2-3-1001", [(0, "S-1-5-21-1-2-3-1001", 0x1F01FF)]),
    )
    with pytest.raises(OSError, match="属主不是 Administrators/SYSTEM"):
        module.deploy_machine_policy(policy)
    assert not (base / "RamC" / "policy.json").exists()

    # 正式部署：用已知安全属性桩验证固定目录、写入与内容
    secured = tmp_path / "ProgramData2"
    target_dir = secured / "RamC"
    target_dir.mkdir(parents=True)
    monkeypatch.setattr(module, "_program_data_dir", lambda: secured)
    monkeypatch.setattr(module, "_ensure_secure_policy_dir", lambda target: None)
    monkeypatch.setattr(module, "_apply_admin_security", lambda path, is_dir: None)
    monkeypatch.setattr(module, "_validate_policy_object", lambda path, is_dir, **kwargs: None)
    target = module.deploy_machine_policy(policy)
    assert target == target_dir / "policy.json"
    assert target.read_text(encoding="utf-8") == policy.read_text(encoding="utf-8")


def test_real_windows_security_query_returns_owner_and_aces(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows ACL 接口仅在 Windows 可用")
    module = _load_setup_app()
    owner, aces = module._query_security(tmp_path)
    assert owner.startswith("S-1-")
    assert aces and all(isinstance(item[0], int) for item in aces)
    if owner not in module._TRUSTED_OWNER_SIDS:
        with pytest.raises(OSError, match="属主不是 Administrators/SYSTEM"):
            module._validate_policy_object(tmp_path, is_dir=True)


# ---------------------------------------------------------------------------
# 3. 发布供应链（F-e26012d3a7 / F-d489d71beb）
# ---------------------------------------------------------------------------
_ACTION_PINS = {
    "actions/checkout": "11bd71901bbe5b1630ceea73d27597364c9af683",
    "actions/setup-python": "a26af69be951a213d495a4c3e4e4022e16d87065",
    "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
}


def test_workflows_pin_all_actions_to_full_commit_sha() -> None:
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert {p.name for p in workflows} == {"ci.yml", "release.yml"}
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, flags=re.MULTILINE)
        assert uses, f"{workflow.name} 缺少 uses"
        for reference in uses:
            action, _, rev = reference.partition("@")
            assert re.fullmatch(r"[0-9a-f]{40}", rev), f"{workflow.name}: {reference} 未固定 40 位 SHA"
            assert action in _ACTION_PINS, f"{workflow.name}: 未登记 Action {action}"
            assert rev == _ACTION_PINS[action], f"{workflow.name}: {action} SHA 不符"


def test_workflows_install_dependencies_from_hashed_lock_only() -> None:
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        assert "pip install --require-hashes -r requirements.lock" in text
        assert "pip install --upgrade pip" not in text
        assert "pip install -r requirements.txt" not in text
        assert "pip install pytest" not in text
        assert "pip install pyinstaller" not in text
        for line in text.splitlines():
            if "pip install" in line:
                assert "--require-hashes" in line and "requirements.lock" in line


def test_requirements_lock_pins_every_package_with_sha256() -> None:
    lock = ROOT / "requirements.lock"
    text = lock.read_text(encoding="utf-8")
    entries = re.findall(
        r"^([A-Za-z0-9_.-]+)==([^\s\\]+)\s*\\\n\s+--hash=sha256:([0-9a-f]{64})$",
        text,
        flags=re.MULTILINE,
    )
    assert len(entries) >= 20
    names = {
        re.sub(r"[-_.]+", "-", name.casefold()).replace("-", "")
        for name, _version, _digest in entries
    }
    for required in (
        "pyside6-essentials",
        "shiboken6",
        "psutil",
        "pillow",
        "pywin32",
        "pytest",
        "pytest-qt",
        "ruff",
        "mypy",
        "types-psutil",
        "pyinstaller",
    ):
        normalized = re.sub(r"[-_.]+", "-", required.casefold()).replace("-", "")
        assert normalized in names, f"requirements.lock 缺少 {required}"
    requirement_lines = [
        line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]
    assert all(
        "==" in line or line.strip().startswith("--hash=") for line in requirement_lines
    )
    assert ">=" not in text and "~=" not in text
    # 每条包行后必须紧跟 --hash，不能有未锁定的裸包
    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("--hash="):
            continue
        assert stripped.endswith("\\"), f"未锁定的包行：{line}"
        assert lines[index + 1].strip().startswith("--hash=sha256:"), f"缺少哈希：{line}"