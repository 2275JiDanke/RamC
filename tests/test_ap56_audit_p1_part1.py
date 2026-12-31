"""AP56：审计报告 P1 第 7–9 项回归测试。

- 更新链路：RSA 公钥位长上限、parse_version 超长版本、孤立代理项容错、
  stage_update 单句柄复制+校验+原子改名；
- nvidia-smi 固定系统目录、禁止 PATH / 当前目录搜索、拒绝重解析点；
- 启动文件夹恢复校验 moved_to 必须在 disabled_dir 内且为普通文件。
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from app.core import llm, startup_items
from app.core import update as upd


# ---------------------------------------------------------------------------
# 1. 更新链路（F-578434d367 / F-f386f6d0d2 / F-aca517cb52 / F-b4875f89f8）
# ---------------------------------------------------------------------------
def _rsa_keypair():
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private_key.private_numbers()
    public = numbers.public_numbers
    private = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    pub = {"n": format(public.n, "x"), "e": format(public.e, "x")}
    return private, pub


@pytest.fixture()
def signed_case(tmp_path: Path):
    private, public = _rsa_keypair()
    artifact = tmp_path / "RamC-9.9.9.exe"
    artifact.write_bytes(b"MZ" + os.urandom(4096))
    manifest = upd.build_manifest("9.9.9", upd.assets_from_paths([artifact], ["exe"]))
    signed = upd.sign_manifest(manifest, private)
    manifest_path = tmp_path / "manifest.json"
    upd.write_manifest(signed, manifest_path)
    trust_path = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, "test", path=trust_path)
    assert not error and key_id == signed["signature"]["key_id"]
    return {
        "private": private,
        "public": public,
        "artifact": artifact,
        "manifest": manifest,
        "signed": signed,
        "manifest_path": manifest_path,
        "trust_path": trust_path,
    }


def test_parse_version_rejects_overlong_digits_and_unicode_digits():
    with pytest.raises(upd.UpdateError, match="数字过长"):
        upd.parse_version("1.2." + "9" * 5000)
    for bad in ("١.٢.٣", "１.２.３", "1.2.3.4", "1.2." + "0" * 10):
        with pytest.raises(upd.UpdateError):
            upd.parse_version(bad)
    assert upd.parse_version(" 0.65.3 ") == (0, 65, 3)


def test_canonical_bytes_rejects_lone_surrogates_with_update_error():
    with pytest.raises(upd.UpdateError, match="无法编码"):
        upd.canonical_bytes({"schema": "x", "notes": "bad\ud800text"})


def test_manifest_with_lone_surrogate_reports_invalid_instead_of_crashing(signed_case):
    signed = dict(signed_case["signed"])
    signed["notes"] = "坏字符\ud800"
    status, detail, _key_id, _key = upd._verify_manifest_signature(signed)
    assert status == "invalid"
    assert "无法规范化" in detail

    # 通过 JSON 文件加载（ensure_ascii=True 写出 \ud800 转义）同样只返回 invalid
    path = signed_case["manifest_path"].parent / "surrogate.json"
    path.write_text(json.dumps(signed, ensure_ascii=True), encoding="utf-8")
    preview = upd.load_manifest(path, trust_path=signed_case["trust_path"])
    assert preview.ok is False and preview.signature_status == "invalid"
    assert "签名校验失败" in preview.error


def test_rsa_public_key_bit_length_upper_bounds():
    # 2048 位 n / 64 位 e 边界仍接受
    n_ok = format((1 << 2047) | 1, "x")
    e_ok = format((1 << 63) | 1, "x")
    normalized = upd._normalize_public_key({"n": n_ok, "e": e_ok})
    assert normalized["bits"] == 2048

    # n 超过 8192 位（十六进制 2049 位）拒绝
    with pytest.raises(upd.UpdateError, match="长度超出限制"):
        upd._normalize_public_key({"n": "f" * 2049, "e": e_ok})
    # e 超过 64 位拒绝
    with pytest.raises(upd.UpdateError, match="长度超出限制"):
        upd._normalize_public_key({"n": n_ok, "e": "f" * 17})
    # 防御深度：_verify_rsa 直接收到超大 key 字典也直接返回 False
    huge_key = {"n": format((1 << 10000) | 1, "x"), "e": "3"}
    assert upd._verify_rsa(b"x", b"\x00", huge_key) is False


def test_stage_update_copies_and_hashes_in_one_handle_without_prior_verify(
    signed_case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    preview = upd.load_manifest(signed_case["manifest_path"], trust_path=signed_case["trust_path"])
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    updates_dir = tmp_path / "updates"

    def forbidden_verify(*_args, **_kwargs):
        raise AssertionError("stage_update 不应先按路径 verify 再二次打开复制")

    monkeypatch.setattr(upd, "verify_asset", forbidden_verify)
    staged, error = upd.stage_update(
        preview, signed_case["artifact"], target, updates_dir=updates_dir
    )
    assert staged is not None, error
    assert Path(staged.new_file).read_bytes() == signed_case["artifact"].read_bytes()
    assert target.read_bytes() == b"OLD"


def test_stage_update_rejects_tampered_same_size_asset_and_cleans_stage(
    signed_case, tmp_path: Path
):
    preview = upd.load_manifest(signed_case["manifest_path"], trust_path=signed_case["trust_path"])
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    data = bytearray(signed_case["artifact"].read_bytes())
    data[-1] ^= 0xFF
    signed_case["artifact"].write_bytes(bytes(data))

    updates_dir = tmp_path / "updates"
    staged, error = upd.stage_update(
        preview, signed_case["artifact"], target, updates_dir=updates_dir
    )
    assert staged is None and "SHA-256" in error
    assert target.read_bytes() == b"OLD"
    assert not (updates_dir / "pending-9.9.9").exists()


def test_copy_asset_verified_rejects_size_growth_and_leaves_no_partial(
    tmp_path: Path,
):
    source = tmp_path / "asset.exe"
    payload = b"A" * 100
    source.write_bytes(payload)
    asset = {
        "name": "asset.exe",
        "size": 50,
        "sha256": "0" * 64,
        "kind": "exe",
    }
    destination = tmp_path / "out" / "asset.exe"
    destination.parent.mkdir()
    ok, error = upd._copy_asset_verified(source, destination, asset)
    assert ok is False and "大小" in error
    assert not destination.exists()
    assert not list(destination.parent.iterdir())

    # 内容篡改（大小一致）拒绝
    asset2 = {
        "name": "asset.exe",
        "size": len(payload),
        "sha256": "f" * 64,
        "kind": "exe",
    }
    ok2, error2 = upd._copy_asset_verified(source, destination, asset2)
    assert ok2 is False and "SHA-256" in error2
    assert not destination.exists()
    assert not list(destination.parent.iterdir())


def test_stage_update_expands_tilde_asset_path(signed_case, tmp_path: Path, monkeypatch):
    # 低危 F-8cf5962dd9：verify_asset 支持 ~，stage_update 也必须统一 expanduser。
    preview = upd.load_manifest(signed_case["manifest_path"], trust_path=signed_case["trust_path"])
    target = tmp_path / "RamC.exe"
    target.write_bytes(b"OLD")
    home = tmp_path / "fakehome"
    home.mkdir()
    artifact = home / signed_case["artifact"].name
    artifact.write_bytes(signed_case["artifact"].read_bytes())
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    staged, error = upd.stage_update(
        preview,
        Path("~") / artifact.name,
        target,
        updates_dir=tmp_path / "updates",
    )
    assert staged is not None, error
    assert Path(staged.new_file).read_bytes() == artifact.read_bytes()


# ---------------------------------------------------------------------------
# 2. nvidia-smi 固定系统目录（F-ccdece8b56）
# ---------------------------------------------------------------------------
def test_find_nvidia_smi_uses_fixed_system_dir_and_ignores_path(tmp_path, monkeypatch):
    system_dir = tmp_path / "Windows" / "System32"
    system_dir.mkdir(parents=True)
    legit = system_dir / "nvidia-smi.exe"
    legit.write_bytes(b"MZ-legit")

    rogue_dir = tmp_path / "rogue"
    rogue_dir.mkdir()
    rogue = rogue_dir / "nvidia-smi.exe"
    rogue.write_bytes(b"MZ-rogue")

    monkeypatch.setattr(llm.os, "name", "nt")
    monkeypatch.setattr(llm, "_windows_system_directory", lambda: system_dir)
    monkeypatch.setenv("PATH", str(rogue_dir))
    monkeypatch.chdir(rogue_dir)

    found = llm._find_nvidia_smi()
    assert found is not None
    assert os.path.normcase(found) == os.path.normcase(str(legit))
    assert os.path.normcase(found) != os.path.normcase(str(rogue))


def test_find_nvidia_smi_returns_none_without_system_binary(tmp_path, monkeypatch):
    system_dir = tmp_path / "Windows" / "System32"
    system_dir.mkdir(parents=True)
    rogue_dir = tmp_path / "rogue"
    rogue_dir.mkdir()
    (rogue_dir / "nvidia-smi.exe").write_bytes(b"MZ-rogue")

    monkeypatch.setattr(llm.os, "name", "nt")
    monkeypatch.setattr(llm, "_windows_system_directory", lambda: system_dir)
    monkeypatch.setenv("PATH", str(rogue_dir))
    assert llm._find_nvidia_smi() is None

    # 同名目录不是普通文件，也拒绝
    (system_dir / "nvidia-smi.exe").mkdir()
    assert llm._find_nvidia_smi() is None


def test_find_nvidia_smi_rejects_redirected_reparse_path(tmp_path, monkeypatch):
    system_dir = tmp_path / "Windows" / "System32"
    system_dir.mkdir(parents=True)
    candidate = system_dir / "nvidia-smi.exe"
    candidate.write_bytes(b"MZ")

    monkeypatch.setattr(llm.os, "name", "nt")
    monkeypatch.setattr(llm, "_windows_system_directory", lambda: system_dir)
    monkeypatch.setattr(llm.os.path, "realpath", lambda p: str(tmp_path / "elsewhere.exe"))
    assert llm._find_nvidia_smi() is None


@pytest.mark.skipif(os.name != "nt", reason="GetSystemDirectoryW 仅在 Windows 可用")
def test_windows_system_directory_is_absolute_system32():
    system_dir = llm._windows_system_directory()
    assert system_dir is not None
    assert system_dir.is_absolute()
    assert system_dir.name.casefold() == "system32"


# ---------------------------------------------------------------------------
# 3. 启动文件夹恢复 moved_to 校验（F-45767800da）
# ---------------------------------------------------------------------------
class _NoopRegistry:
    def enum_strings(self, *_args):
        return []

    def query_binary(self, *_args):
        return None


def _manager(tmp_path: Path) -> startup_items.StartupManager:
    user = tmp_path / "user_startup"
    common = tmp_path / "common_startup"
    user.mkdir(exist_ok=True)
    common.mkdir(exist_ok=True)
    return startup_items.StartupManager(
        manifest_path=tmp_path / "startup.json",
        disabled_dir=tmp_path / "startup_disabled",
        user_folder=user,
        common_folder=common,
        registry=_NoopRegistry(),
        task_provider=lambda: ([], None),
    )


def _item(manager: startup_items.StartupManager, name: str) -> startup_items.StartupItem:
    return startup_items.StartupItem(
        id=f"{startup_items.SOURCE_FOLDER_USER}:{name}",
        source=startup_items.SOURCE_FOLDER_USER,
        source_label=startup_items.SOURCE_LABELS[startup_items.SOURCE_FOLDER_USER],
        name=name,
        command="",
        location=str(manager.user_folder),
        enabled=True,
        can_toggle=True,
    )


def _disable(manager: startup_items.StartupManager, name: str):
    shortcut = manager.user_folder / name
    shortcut.write_text("shortcut-bytes", encoding="utf-8")
    item = _item(manager, name)
    ok, message = manager.set_enabled(item, False)
    assert ok, message
    return shortcut, replace(item, enabled=False)


def _tamper_manifest(manager: startup_items.StartupManager, moved_to: str) -> None:
    manifest = json.loads(manager.manifest_path.read_text(encoding="utf-8"))
    key = next(iter(manifest["disabled"]))
    manifest["disabled"][key]["moved_to"] = moved_to
    manager.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def test_folder_restore_rejects_moved_to_outside_disabled_dir(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut, disabled = _disable(manager, "Demo.lnk")
    outside = tmp_path / "outside.lnk"
    outside.write_text("attacker-bytes", encoding="utf-8")
    _tamper_manifest(manager, str(outside))

    ok, message = manager.set_enabled(disabled, True)
    assert ok is False and "拒绝恢复" in message
    assert outside.read_text(encoding="utf-8") == "attacker-bytes"
    assert not shortcut.exists()


def test_folder_restore_rejects_parent_traversal_and_nested_path(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut, disabled = _disable(manager, "Traversal.lnk")
    outside = tmp_path / "outside2.lnk"
    outside.write_text("evil", encoding="utf-8")

    _tamper_manifest(manager, str(manager.disabled_dir / ".." / outside.name))
    ok, message = manager.set_enabled(disabled, True)
    assert ok is False and "拒绝恢复" in message
    assert outside.exists() and not shortcut.exists()

    nested = manager.disabled_dir / "nested"
    nested.mkdir()
    nested_file = nested / "Nested.lnk"
    nested_file.write_text("nested", encoding="utf-8")
    _tamper_manifest(manager, str(nested_file))
    ok2, message2 = manager.set_enabled(disabled, True)
    assert ok2 is False and "拒绝恢复" in message2
    assert nested_file.exists() and not shortcut.exists()


def test_folder_restore_rejects_directory_and_blank_moved_to(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut, disabled = _disable(manager, "Dir.lnk")
    directory = manager.disabled_dir / "fake.lnk"
    directory.mkdir()
    _tamper_manifest(manager, str(directory))
    ok, message = manager.set_enabled(disabled, True)
    assert ok is False and "拒绝恢复" in message
    assert directory.exists() and not shortcut.exists()

    _tamper_manifest(manager, "")
    ok2, message2 = manager.set_enabled(disabled, True)
    assert ok2 is False and "缺少备份路径" in message2
    assert not shortcut.exists()


def test_folder_restore_rejects_reparse_redirected_path(tmp_path: Path):
    manager = _manager(tmp_path)
    shortcut, disabled = _disable(manager, "Reparse.lnk")
    backup = next(manager.disabled_dir.iterdir())
    assert startup_items._plain_regular_file(backup) is True

    # 模拟 realpath 解析到禁用目录外（等价于符号链接 / 目录联接重定向）
    original_realpath = startup_items.os.path.realpath
    try:
        startup_items.os.path.realpath = (  # type: ignore[assignment]
            lambda p, *a, **k: str(tmp_path / "elsewhere.lnk")
        )
        assert startup_items._plain_regular_file(backup) is False
    finally:
        startup_items.os.path.realpath = original_realpath  # type: ignore[assignment]
    ok, message = manager.set_enabled(disabled, True)
    assert ok is True, message
    assert shortcut.read_text(encoding="utf-8") == "shortcut-bytes"
