"""开机自启（Run 项 / StartupApproved）与托盘提升（NotifyIconSettings）的读写规则。

两部分都不碰真实注册表：`_reg()` 被替换成进程内的假注册表（字典 + 子键），
所以用例可以放心地模拟「Run 项指向已删除的旧版本目录」「被任务管理器标成禁用」
「NotifyIconSettings 里新建的记录没有 IsPromoted」这些现场。
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

import pytest

from app.core import autostart, tray_promote


# ---------- 假注册表 ----------
class _FakeHandle:
    def __init__(self, fake: "FakeWinreg", path: str, access: int = 0) -> None:
        self._fake = fake
        self.path = path
        self.access = access

    def __enter__(self) -> "_FakeHandle":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_WRITE = 0x20006
    KEY_READ = 0x20019
    KEY_QUERY_VALUE = 0x0001
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self) -> None:
        self.keys: Dict[str, Dict[str, Tuple[object, int]]] = {}

    def add_key(self, path: str) -> Dict[str, Tuple[object, int]]:
        return self.keys.setdefault(path, {})

    def set_value(self, path: str, name: str, value: object, kind: int) -> None:
        self.add_key(path)[name] = (value, kind)

    def OpenKey(self, hkey: object, subkey: str, reserved: int = 0, access: int = 0) -> _FakeHandle:
        path = subkey if isinstance(hkey, str) else hkey.path + "\\" + subkey
        if path not in self.keys:
            raise FileNotFoundError(path)
        return _FakeHandle(self, path, access)

    def EnumKey(self, key: _FakeHandle, index: int) -> str:
        prefix = key.path + "\\"
        children = sorted(
            path[len(prefix) :]
            for path in self.keys
            if path.startswith(prefix) and "\\" not in path[len(prefix) :]
        )
        if index >= len(children):
            raise OSError("no more data")
        return children[index]

    def QueryValueEx(self, key: _FakeHandle, name: str) -> Tuple[object, int]:
        # 模拟真实注册表：只给 KEY_SET_VALUE / KEY_WRITE 的句柄读不了值
        if key.access and not (key.access & (self.KEY_QUERY_VALUE | self.KEY_READ)):
            raise PermissionError("QueryValueEx 需要 KEY_QUERY_VALUE")
        values = self.keys.get(key.path, {})
        if name not in values:
            raise FileNotFoundError(name)
        return values[name]

    def SetValueEx(
        self, key: _FakeHandle, name: str, reserved: int, kind: int, value: object
    ) -> None:
        self.add_key(key.path)[name] = (value, kind)

    def DeleteValue(self, key: _FakeHandle, name: str) -> None:
        values = self.keys.get(key.path, {})
        if name not in values:
            raise FileNotFoundError(name)
        del values[name]


WANT = '"C:\\Apps\\RamC\\release\\v0.38.0\\RamC-0.38.0.exe" --autostart'
STALE = '"C:\\Apps\\RamC\\release\\v0.35.0\\RamC-0.35.0.exe" --autostart'


@pytest.fixture
def fake_reg(monkeypatch):
    fake = FakeWinreg()
    fake.add_key(autostart.RUN_KEY)
    fake.add_key(autostart.APPROVED_KEY)
    monkeypatch.setattr(autostart, "_reg", lambda: fake)
    monkeypatch.setattr(autostart, "current_command", lambda: WANT)
    return fake


# ---------- 纯函数 ----------
def test_command_exe_path_handles_quotes_and_bare_path() -> None:
    assert autostart.command_exe_path(WANT) == r"C:\Apps\RamC\release\v0.38.0\RamC-0.38.0.exe"
    assert autostart.command_exe_path("F:\\x\\a.exe --autostart") == r"F:\x\a.exe"
    assert autostart.command_exe_path("") == ""


def test_mark_disabled_reads_first_byte_low_bit() -> None:
    assert autostart.mark_disabled(bytes([3, 0, 0, 0]) + b"\x00" * 8) is True
    assert autostart.mark_disabled(bytes([2, 0, 0, 0]) + b"\x00" * 8) is False
    assert autostart.mark_disabled(None) is False
    assert autostart.mark_disabled(b"") is False


# ---------- 开关读写 ----------
def test_set_autostart_writes_command_and_clears_disabled_mark(fake_reg) -> None:
    fake_reg.set_value(
        autostart.APPROVED_KEY, autostart.VALUE_NAME, bytes([3, 0, 0, 0]) + b"\x00" * 8, 3
    )

    assert autostart.set_autostart(True) == "已启用开机自启（已清除系统禁用标记）"
    assert autostart.registered_command() == WANT
    assert autostart.approved_bytes() is None, "被标禁用的记录要清掉，否则开机照样不启动"


def test_set_autostart_false_removes_both_values(fake_reg) -> None:
    autostart.set_autostart(True)
    fake_reg.set_value(autostart.APPROVED_KEY, autostart.VALUE_NAME, bytes([2]) + b"\x00" * 11, 3)

    assert autostart.set_autostart(False) == "已关闭开机自启"
    assert autostart.registered_command() is None
    assert autostart.approved_bytes() is None


def test_set_autostart_without_winreg_reports_unsupported(monkeypatch) -> None:
    monkeypatch.setattr(autostart, "_reg", lambda: None)
    assert autostart.set_autostart(True) == "仅 Windows 支持开机自启"


# ---------- 启动自愈 ----------
def test_sync_rewrites_stale_path_once(fake_reg) -> None:
    fake_reg.set_value(autostart.RUN_KEY, autostart.VALUE_NAME, STALE, FakeWinreg.REG_SZ)

    healed = autostart.sync_autostart(True)
    assert "更新为当前版本" in healed
    assert autostart.registered_command() == WANT
    assert autostart.sync_autostart(True) == "", "已经是当前路径就不该反复写注册表"


def test_sync_writes_when_missing(fake_reg) -> None:
    assert "更新为当前版本" in autostart.sync_autostart(True)
    assert autostart.registered_command() == WANT


def test_sync_clears_disabled_mark_even_if_path_current(fake_reg) -> None:
    fake_reg.set_value(autostart.RUN_KEY, autostart.VALUE_NAME, WANT, FakeWinreg.REG_SZ)
    fake_reg.set_value(
        autostart.APPROVED_KEY, autostart.VALUE_NAME, bytes([3, 0, 0, 0]) + b"\x00" * 8, 3
    )

    healed = autostart.sync_autostart(True)
    assert "禁用" in healed
    assert autostart.approved_bytes() is None
    assert autostart.sync_autostart(True) == ""


def test_sync_removes_leftover_when_config_says_off(fake_reg) -> None:
    fake_reg.set_value(autostart.RUN_KEY, autostart.VALUE_NAME, STALE, FakeWinreg.REG_SZ)

    healed = autostart.sync_autostart(False)
    assert "移除" in healed
    assert autostart.registered_command() is None
    assert autostart.sync_autostart(False) == ""


def test_sync_without_winreg_is_silent(monkeypatch) -> None:
    monkeypatch.setattr(autostart, "_reg", lambda: None)
    assert autostart.sync_autostart(True) == ""


def test_describe_flags_invalid_registered_path(fake_reg) -> None:
    text, ok = autostart.describe()
    assert ok is False and "尚未" in text

    fake_reg.set_value(autostart.RUN_KEY, autostart.VALUE_NAME, STALE, FakeWinreg.REG_SZ)
    text, ok = autostart.describe()
    assert ok is False and "失效" in text and "v0.35.0" in text

    # 指向真实存在的文件（当前解释器）才算有效
    import sys

    fake_reg.set_value(
        autostart.RUN_KEY,
        autostart.VALUE_NAME,
        f'"{sys.executable}" --autostart',
        FakeWinreg.REG_SZ,
    )
    text, ok = autostart.describe()
    assert ok is True and sys.executable in text


# ---------- 托盘提升 ----------
@pytest.fixture
def fake_notify(monkeypatch):
    fake = FakeWinreg()
    base = tray_promote.NOTIFY_KEY
    fake.add_key(base)
    fake.add_key(base + "\\111111")
    fake.set_value(
        base + "\\111111", "ExecutablePath", "C:/Apps/RamC/release/v0.38.0/RamC-0.38.0.exe", 1
    )
    fake.set_value(base + "\\111111", "UID", 0, 4)
    fake.add_key(base + "\\222222")
    fake.set_value(base + "\\222222", "ExecutablePath", r"D:\Other\other.exe", 1)
    monkeypatch.setattr(tray_promote, "_reg", lambda: fake)
    return fake


def test_matching_subkeys_compares_normalized_path(fake_notify) -> None:
    exe = r"C:\Apps\RamC\release\v0.38.0\RamC-0.38.0.exe"
    assert tray_promote.matching_subkeys(exe) == ["111111"]
    assert tray_promote.matching_subkeys(r"D:\Nope\nope.exe") == []


def test_ensure_promoted_writes_flag_once(fake_notify) -> None:
    exe = r"C:\Apps\RamC\release\v0.38.0\RamC-0.38.0.exe"

    assert tray_promote.ensure_promoted(exe) is True
    stored = fake_notify.keys[tray_promote.NOTIFY_KEY + "\\111111"]["IsPromoted"]
    assert stored == (1, FakeWinreg.REG_DWORD)
    assert "IsPromoted" not in fake_notify.keys[tray_promote.NOTIFY_KEY + "\\222222"], (
        "别的 exe 不该被动到"
    )

    assert tray_promote.ensure_promoted(exe) is False, "已经是 1 就不必反复写"


def test_ensure_promoted_without_winreg_is_noop(monkeypatch) -> None:
    monkeypatch.setattr(tray_promote, "_reg", lambda: None)
    assert tray_promote.ensure_promoted(r"C:\x\a.exe") is False
    assert tray_promote.matching_subkeys(r"C:\x\a.exe") == []
