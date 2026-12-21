"""AP34（v0.53.0）：省内存模式核心测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Tuple

import pytest

from app.core import datadir, eco
from app.core.config import Config
from app.core.eco import EcoEntry, EcoStore, PlanItem
from app.core.scanner import AgentStatus, ProcessMatch


class FakeWin:
    """假 Win32：记录调用，按配置返回成功/失败。"""

    def __init__(
        self,
        *,
        qos: bool = True,
        priority: bool = True,
        memory: bool = True,
        open_ok: bool = True,
        priority_value: int = 32,
    ) -> None:
        self.qos = qos
        self.priority = priority
        self.memory = memory
        self.open_ok = open_ok
        self.priority_value = priority_value
        self.calls: List[Tuple[str, Any, Any]] = []
        self.opened: List[int] = []
        self.closed: List[int] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "FakeWin":
        monkeypatch.setattr(eco, "is_supported", lambda: (True, ""))
        monkeypatch.setattr(eco, "foreground_pids", lambda: set())
        monkeypatch.setattr(eco, "is_elevated", lambda: False)
        monkeypatch.setattr(eco, "process_create_time", lambda pid: 1000.0 + float(pid))
        monkeypatch.setattr(eco, "process_name", lambda pid: f"p{pid}.exe")
        monkeypatch.setattr(eco, "_open_process", self.open_process)
        monkeypatch.setattr(eco, "_close_handle", self.close_handle)
        monkeypatch.setattr(eco, "_get_priority", self.get_priority)
        monkeypatch.setattr(eco, "_set_priority", self.set_priority)
        monkeypatch.setattr(eco, "_set_qos", self.set_qos)
        monkeypatch.setattr(eco, "_set_memory_priority", self.set_memory_priority)
        return self

    def open_process(self, pid: int) -> Optional[int]:
        self.opened.append(pid)
        return (1000 + pid) if self.open_ok else None

    def close_handle(self, handle: int) -> None:
        self.closed.append(handle)

    def get_priority(self, handle: int) -> int:
        self.calls.append(("get_priority", handle, None))
        return self.priority_value

    def set_priority(self, handle: int, cls: int) -> bool:
        self.calls.append(("set_priority", handle, cls))
        return self.priority

    def set_qos(self, handle: int, enabled: bool) -> bool:
        self.calls.append(("set_qos", handle, enabled))
        return self.qos

    def set_memory_priority(self, handle: int, level: int) -> bool:
        self.calls.append(("set_memory", handle, level))
        return self.memory


@pytest.fixture()
def store(tmp_path: Path) -> EcoStore:
    return EcoStore(str(tmp_path / "eco.json"))


# ---------------- 系统探测 ----------------
def test_is_supported_win11(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "windows_build", lambda: 22621)
    monkeypatch.setattr(eco, "_k32", object())
    assert eco.is_supported() == (True, "")


def test_is_supported_win10(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "windows_build", lambda: 19045)
    monkeypatch.setattr(eco, "_k32", object())
    ok, reason = eco.is_supported()
    assert not ok and "Windows 11" in reason and "19045" in reason


def test_is_supported_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "windows_build", lambda: 0)
    monkeypatch.setattr(eco, "_k32", object())
    ok, reason = eco.is_supported()
    assert not ok and "Windows 11" in reason


def test_is_supported_missing_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "windows_build", lambda: 22621)
    monkeypatch.setattr(eco, "_k32", None)
    ok, reason = eco.is_supported()
    assert not ok and "SetProcessInformation" in reason


# ---------------- 纯决策层 ----------------
def test_plan_targets_filters() -> None:
    items = [
        PlanItem(100, "chrome.exe", "chrome"),
        PlanItem(200, "lsass.exe", "sys"),
        PlanItem(300, "game.exe", "game"),
        PlanItem(400, "helper.exe", "chrome"),
        PlanItem(400, "helper.exe", "chrome"),
        PlanItem(0, "bad.exe", "x"),
        PlanItem(500, "me.exe", "self"),
    ]
    eligible, skipped = eco.plan_targets(
        items,
        foreground={300},
        protected={"lsass.exe"},
        own_pid=500,
    )
    assert [item.pid for item in eligible] == [100, 400]
    reasons = {item.name: reason for item, reason in skipped}
    assert reasons["lsass.exe"] == "保护名单"
    assert reasons["game.exe"] == "前台使用中"
    assert reasons["bad.exe"] == "无效 PID"
    assert reasons["me.exe"] == "本程序自身"


def test_plan_targets_skip_foreground_toggle() -> None:
    eligible, skipped = eco.plan_targets(
        [PlanItem(300, "game.exe")],
        foreground={300},
        protected=set(),
        own_pid=1,
        skip_foreground=False,
    )
    assert [item.pid for item in eligible] == [300]
    assert skipped == []


# ---------------- 配置与账本 ----------------
def test_config_eco_defaults(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.get("eco.enabled") is False
    assert cfg.get("eco.use_eco_qos") is True
    assert cfg.get("eco.lower_priority") is True
    assert cfg.get("eco.memory_priority") is True
    assert cfg.get("eco.max_targets") == 200
    assert cfg.eco_store.path == tmp_path / "eco.json"
    assert cfg.set("eco.enabled", True)
    roundtrip = Config(str(tmp_path / "config.json"))
    assert roundtrip.get("eco.enabled") is True


def test_datadir_eco_path_under_root() -> None:
    assert datadir.eco_path().name == "eco.json"
    assert any(name == "省内存账本" for name, _path in datadir.describe())


def test_store_roundtrip_and_corrupt(store: EcoStore) -> None:
    assert store.load() == []
    entry = EcoEntry(
        pid=1234,
        name="chrome.exe",
        rule_id="chrome",
        create_time=77.5,
        applied_ts=88.0,
        priority_changed=True,
        original_priority=32,
        memory_changed=True,
        qos_changed=False,
    )
    assert store.save([entry])
    assert not list(store.path.parent.glob("eco_*.tmp"))
    loaded = store.load()
    assert len(loaded) == 1 and loaded[0] == entry

    store.path.write_text("{not json", encoding="utf-8")
    assert store.load() == []

    store.path.write_text(
        '{"records": [{"pid": 0}, {"pid": 5, "name": "a.exe"}, {"pid": 5, "name": "b.exe"}]}',
        encoding="utf-8",
    )
    loaded = store.load()
    assert len(loaded) == 1 and loaded[0].name == "a.exe"


def test_store_dedupes_and_caps(tmp_path: Path) -> None:
    store = EcoStore(str(tmp_path / "eco.json"))
    entries = [EcoEntry(pid=i, name=f"p{i}.exe") for i in range(1, eco.MAX_RECORDS + 30)]
    assert store.save(entries)
    loaded = store.load()
    assert len(loaded) == eco.MAX_RECORDS
    assert loaded[-1].pid == eco.MAX_RECORDS + 29


# ---------------- 应用 ----------------
def test_apply_success_all_levers(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    win = FakeWin().install(monkeypatch)
    result = eco.apply_to_processes(
        [
            PlanItem(100, "chrome.exe", "chrome"),
            PlanItem(200, "lsass.exe", "sys"),
            PlanItem(300, "front.exe", "front"),
        ],
        store,
        foreground={300},
        protected={"lsass.exe"},
        now=5000.0,
    )
    assert result.applied_count == 1
    entry = result.applied[0]
    assert entry.pid == 100 and entry.rule_id == "chrome"
    assert entry.create_time == 1100.0 and entry.applied_ts == 5000.0
    assert entry.priority_changed and entry.memory_changed and entry.qos_changed
    assert entry.original_priority == 32
    assert ("set_qos", 1100, True) in win.calls
    assert ("set_priority", 1100, eco.BELOW_NORMAL_PRIORITY_CLASS) in win.calls
    assert ("set_memory", 1100, eco.MEMORY_PRIORITY_LOW) in win.calls
    assert win.closed == [1100]
    skipped_names = {item.name for item, _reason in result.skipped}
    assert skipped_names == {"lsass.exe", "front.exe"}
    stored = store.load()
    assert [e.pid for e in stored] == [100]


def test_apply_own_pid_skipped(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin().install(monkeypatch)
    import os

    result = eco.apply_to_processes([PlanItem(os.getpid(), "python.exe", "x")], store)
    assert result.applied_count == 0
    assert result.skipped and result.skipped[0][1] == "本程序自身"
    assert store.load() == []


def test_apply_partial_lever_failure(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin(qos=False, memory=False).install(monkeypatch)
    result = eco.apply_to_processes([PlanItem(100, "chrome.exe", "chrome")], store)
    assert result.applied_count == 1
    entry = result.applied[0]
    assert entry.priority_changed is True
    assert entry.qos_changed is False and entry.memory_changed is False


def test_apply_all_levers_fail(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin(qos=False, priority=False, memory=False).install(monkeypatch)
    result = eco.apply_to_processes([PlanItem(100, "chrome.exe", "chrome")], store)
    assert result.applied_count == 0
    assert result.failed and "拒绝" in result.failed[0][1]
    assert store.load() == []


def test_apply_levers_off_skips(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin().install(monkeypatch)
    result = eco.apply_to_processes(
        [PlanItem(100, "chrome.exe", "chrome")],
        store,
        use_qos=False,
        lower_priority=False,
        memory_priority=False,
    )
    assert result.applied_count == 0
    assert result.skipped[0][1] == "未选择任何省内存手段"


def test_apply_unsupported(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eco, "is_supported", lambda: (False, "仅 Windows 11"))
    result = eco.apply_to_processes([PlanItem(100, "chrome.exe", "chrome")], store)
    assert result.applied_count == 0
    assert result.skipped[0][1] == "仅 Windows 11"


def test_apply_dead_or_unopenable(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin().install(monkeypatch)
    monkeypatch.setattr(eco, "process_create_time", lambda pid: None)
    dead = eco.apply_to_processes([PlanItem(100, "gone.exe", "x")], store)
    assert dead.applied_count == 0 and "已退出" in dead.skipped[0][1]

    monkeypatch.setattr(eco, "process_create_time", lambda pid: 1100.0)
    FakeWin(open_ok=False).install(monkeypatch)
    denied = eco.apply_to_processes([PlanItem(100, "admin.exe", "x")], store)
    assert denied.applied_count == 0 and "无法打开" in denied.failed[0][1]
    assert store.load() == []


def test_reapply_keeps_original_priority(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin(priority_value=32).install(monkeypatch)
    eco.apply_to_processes([PlanItem(100, "chrome.exe", "chrome")], store, now=1.0)
    # 第二次应用时优先级已经是 BELOW_NORMAL；原值不能被覆盖成 BELOW_NORMAL
    win2 = FakeWin(priority_value=eco.BELOW_NORMAL_PRIORITY_CLASS).install(monkeypatch)
    result = eco.apply_to_processes([PlanItem(100, "chrome.exe", "chrome")], store, now=2.0)
    assert result.applied_count == 1
    entries = store.load()
    assert len(entries) == 1
    assert entries[0].original_priority == 32
    assert entries[0].applied_ts == 2.0
    assert ("set_priority", 1100, eco.BELOW_NORMAL_PRIORITY_CLASS) in win2.calls


def test_reapply_pid_reuse_replaces_entry(
    store: EcoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWin(priority_value=32).install(monkeypatch)
    eco.apply_to_processes([PlanItem(100, "old.exe", "a")], store)
    FakeWin(priority_value=0x20).install(monkeypatch)
    monkeypatch.setattr(eco, "process_create_time", lambda pid: 9999.0)
    result = eco.apply_to_processes([PlanItem(100, "new.exe", "b")], store)
    assert result.applied_count == 1
    entries = store.load()
    assert len(entries) == 1
    assert entries[0].name == "new.exe" and entries[0].create_time == 9999.0
    assert entries[0].rule_id == "b" and entries[0].original_priority == 32


# ---------------- 恢复 ----------------
def _seed(store: EcoStore, pid: int, rule_id: str, ctime: float, **kw: Any) -> None:
    entries = store.load()
    entries.append(
        EcoEntry(
            pid=pid,
            name=f"p{pid}.exe",
            rule_id=rule_id,
            create_time=ctime,
            applied_ts=10.0,
            priority_changed=True,
            original_priority=0x20,
            memory_changed=True,
            qos_changed=True,
            **kw,
        )
    )
    store.save(entries)


def test_restore_all_mixed(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    win = FakeWin().install(monkeypatch)
    _seed(store, 100, "chrome", 1100.0)
    _seed(store, 200, "chrome", 1200.0)
    _seed(store, 300, "game", 999.0)  # 创建时间对不上：PID 复用/已退出

    def ctime(pid: int) -> Optional[float]:
        return 1100.0 if pid == 100 else 1200.0

    monkeypatch.setattr(eco, "process_create_time", ctime)
    def fake_qos(handle: int, enabled: bool) -> bool:
        win.calls.append(("set_qos", handle, enabled))
        return True

    monkeypatch.setattr(eco, "_set_qos", fake_qos)
    result = eco.restore_all(store)
    assert [e.pid for e in result.restored] == [100, 200]
    assert [e.pid for e in result.expired] == [300]
    assert ("set_priority", 1100, 0x20) in win.calls
    assert ("set_qos", 1100, False) in win.calls
    assert ("set_memory", 1100, eco.MEMORY_PRIORITY_NORMAL) in win.calls
    assert store.load() == []


def test_restore_failure_keeps_entry(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin(priority=False).install(monkeypatch)
    _seed(store, 100, "chrome", 1100.0)
    result = eco.restore_all(store)
    assert result.restored_count == 0
    assert result.failed and result.failed[0][0].pid == 100
    assert [e.pid for e in store.load()] == [100]


def test_restore_failure_on_open_keeps_entry(
    store: EcoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeWin(open_ok=False).install(monkeypatch)
    _seed(store, 100, "chrome", 1100.0)
    result = eco.restore_all(store)
    assert result.failed and "无法打开" in result.failed[0][1]
    assert [e.pid for e in store.load()] == [100]


def test_restore_by_rule_and_pid(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    win = FakeWin().install(monkeypatch)
    _seed(store, 100, "chrome", 1100.0)
    _seed(store, 200, "chrome", 1200.0)
    _seed(store, 300, "game", 1300.0)
    res = eco.restore_by_rule(store, "chrome")
    assert res.restored_count == 2
    assert [e.pid for e in store.load()] == [300]

    res2 = eco.restore_by_pid(store, 300)
    assert res2.restored_count == 1
    assert store.load() == []
    assert win.closed  # 每个句柄都关了


def test_restore_only_restores_changed_levers(
    store: EcoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = FakeWin().install(monkeypatch)
    store.save(
        [
            EcoEntry(
                pid=100,
                name="p100.exe",
                rule_id="a",
                create_time=1100.0,
                applied_ts=1.0,
                memory_changed=True,
            )
        ]
    )
    eco.restore_all(store)
    names = [call[0] for call in win.calls]
    assert names == ["set_memory"]
    assert win.calls[0] == ("set_memory", 1100, eco.MEMORY_PRIORITY_NORMAL)


def test_prune_dead(store: EcoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeWin().install(monkeypatch)
    _seed(store, 100, "chrome", 1100.0)
    _seed(store, 999, "chrome", 1.0)  # 假 Win 的 create_time = 1000 + pid，对不上
    removed = eco.prune_dead(store)
    assert removed == 1
    assert [e.pid for e in store.load()] == [100]


# ---------------- 辅助 ----------------
def test_status_summary_and_counts(store: EcoStore) -> None:
    assert eco.status_summary(store) == "尚未作用于任何进程"
    _seed(store, 100, "chrome", 1.0)
    _seed(store, 101, "chrome", 1.0)
    _seed(store, 200, "code", 1.0)
    assert eco.count_by_rule(store.load()) == {"chrome": 2, "code": 1}
    text = eco.status_summary(store)
    assert "2 个 Agent" in text and "3 个进程" in text
    assert "减少调度机会" in text and "不减少内存占用" in text


def test_apply_items_from_statuses() -> None:
    statuses = [
        AgentStatus(
            rule_id="chrome",
            name="Chrome",
            vendor="Google",
            color="#fff",
            enabled=True,
            builtin=True,
            running=True,
            processes=[
                ProcessMatch(pid=10, name="chrome.exe", memory_mb=100.0, private_mb=50.0),
                ProcessMatch(pid=11, name="chrome.exe", memory_mb=80.0, private_mb=40.0),
            ],
            total_memory_mb=180.0,
            total_private_mb=90.0,
            cpu_percent=1.5,
        ),
        AgentStatus(
            rule_id="code",
            name="VS Code",
            vendor="MS",
            color="#fff",
            enabled=True,
            builtin=True,
            running=True,
            processes=[
                ProcessMatch(pid=20, name="Code.exe", memory_mb=300.0, private_mb=100.0)
            ],
            total_memory_mb=300.0,
            total_private_mb=100.0,
            cpu_percent=2.0,
        ),
        AgentStatus(
            rule_id="chrome",
            name="Chrome idle",
            vendor="Google",
            color="#fff",
            enabled=True,
            builtin=True,
            running=False,
        ),
    ]
    items = eco.apply_items_from_statuses(statuses, "chrome")
    assert [(item.pid, item.rule_id) for item in items] == [(10, "chrome"), (11, "chrome")]
    assert eco.apply_items_from_statuses(statuses, "missing") == []
    # AgentStatus 构造可能需要限定参数，见 conftest 不依赖额外默认字段