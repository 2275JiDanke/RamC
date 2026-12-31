"""扫描器：未识别高内存进程的过滤、采集与排序。

这一层的风险不是「漏掉」而是「太吵」：系统服务、浏览器、已归属 Agent
一旦混进未识别列表，用户就会关掉这个功能。所以用假进程把边界钉死。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import List

import pytest

from app.core import scanner as scanner_module
from app.core.scanner import (
    UNMATCHED_LIMIT,
    AgentScanner,
    is_unmatched_candidate,
)


@pytest.fixture(autouse=True)
def _force_psutil_fallback(monkeypatch):
    """假进程测试必须走 psutil 分支，否则 Windows 快照会读到真实系统。"""
    monkeypatch.setattr(scanner_module, "_win32_process_basics", lambda: None)


class FakeProc:
    def __init__(self, pid: int, name: str, rss_mb: float, cmdline: str, ppid: int = 0) -> None:
        self.info = {"pid": pid, "name": name, "ppid": ppid}
        self._name = name
        self._rss = rss_mb
        self._cmdline = cmdline.split()
        self._ppid = ppid
        self.cmdline_calls = 0

    def cmdline(self) -> List[str]:
        self.cmdline_calls += 1
        return self._cmdline

    def memory_info(self):
        return SimpleNamespace(
            rss=int(self._rss * 1024 * 1024), private=int(self._rss * 512 * 1024)
        )

    def cpu_percent(self, interval=None) -> float:
        return 0.0

    def create_time(self) -> float:
        return 1.0


def test_unmatched_candidate_filters_system_noise():
    assert is_unmatched_candidate("newagent.exe", r"c:\apps\newagent\newagent.exe")
    assert not is_unmatched_candidate("explorer.exe", r"c:\windows\explorer.exe")
    assert not is_unmatched_candidate("chrome.exe", r"c:\program files\google\chrome\chrome.exe")
    assert not is_unmatched_candidate("svchost.exe", r"c:\windows\system32\svchost.exe")
    assert not is_unmatched_candidate("helper.exe", r"c:\windows\system32\helper.exe")


def test_scan_collects_only_high_memory_unmatched(config, monkeypatch):
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    processes = [
        FakeProc(1, "known.exe", 900, r"c:\apps\known\known.exe"),
        FakeProc(2, "newagent.exe", 900, r"c:\apps\newagent\newagent.exe --serve"),
        FakeProc(3, "small.exe", 120, r"c:\apps\small\small.exe"),
        FakeProc(4, "explorer.exe", 800, r"c:\windows\explorer.exe"),
        FakeProc(5, "systemtool.exe", 700, r"c:\windows\system32\systemtool.exe"),
        FakeProc(6, "second.exe", 500, r"c:\apps\second\second.exe"),
    ]
    monkeypatch.setattr(
        scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter(processes)
    )

    scanner = AgentScanner(config)
    statuses = scanner.scan(rules, 5.0, collect_unmatched=True)

    assert [status.rule_id for status in statuses] == ["known"]
    assert [process.name for process in scanner.last_unmatched] == [
        "newagent.exe",
        "second.exe",
    ], "按工作集降序，只保留未命中且非系统噪音的进程"


def test_scan_limits_unmatched_and_skips_when_disabled(config, monkeypatch):
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    processes = [
        FakeProc(pid, f"agent{pid}.exe", 400 + pid, rf"c:\apps\agent{pid}\agent{pid}.exe")
        for pid in range(1, UNMATCHED_LIMIT + 3)
    ]
    monkeypatch.setattr(
        scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter(processes)
    )

    scanner = AgentScanner(config)
    scanner.scan(rules, 5.0, collect_unmatched=False)
    assert scanner.last_unmatched == [], "CLI 等旧调用方默认不付未识别采集的开销"

    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert len(scanner.last_unmatched) == UNMATCHED_LIMIT
    assert scanner.last_unmatched[0].name == f"agent{UNMATCHED_LIMIT + 2}.exe"


def test_unmatched_refresh_is_throttled_until_rules_change(config, monkeypatch):
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    big = FakeProc(1, "newagent.exe", 900, r"c:\apps\newagent\newagent.exe")
    monkeypatch.setattr(scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter([big]))

    scanner = AgentScanner(config)
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert [item.name for item in scanner.last_unmatched] == ["newagent.exe"]

    big._rss = 100  # 内存已降下去，但 30 秒窗口内不应重新 probe
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert [item.name for item in scanner.last_unmatched] == ["newagent.exe"]

    scanner._unmatched_next_at = 0.0  # 模拟窗口到期
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert scanner.last_unmatched == []

    big._rss = 1200
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert scanner.last_unmatched == [], "窗口未到期仍不刷新"

    changed_rules = rules + [{"id": "other", "name": "Other", "process_names": ["other.exe"]}]
    scanner.scan(changed_rules, 5.0, collect_unmatched=True)
    assert [item.name for item in scanner.last_unmatched] == ["newagent.exe"], (
        "规则变化要立即重算，否则新建规则后卡片还会停留 30 秒"
    )


def test_unmatched_ignore_filters_by_path_and_name(config, monkeypatch):
    """忽略要能只针对某个路径；按名称才隐藏全部同名进程。"""
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    first = FakeProc(1, "python.exe", 900, r"c:\work\a\python.exe train.py")
    second = FakeProc(2, "python.exe", 800, r"d:\work\b\python.exe serve.py")
    other = FakeProc(3, "Other.exe", 700, r"c:\apps\other\other.exe")
    monkeypatch.setattr(
        scanner_module.psutil,
        "process_iter",
        lambda attrs, ad_value: iter([first, second, other]),
    )

    scanner = AgentScanner(config)
    scanner.scan(
        rules,
        5.0,
        collect_unmatched=True,
        unmatched_ignore=[r"path:C:\work\a\python.exe"],
    )
    assert {item.pid for item in scanner.last_unmatched} == {2, 3}, (
        "只应隐藏第一个路径，不能把 D 盘的 python 一起吞掉"
    )

    scanner.scan(rules, 5.0, collect_unmatched=True, unmatched_ignore=[r"name:python.exe"])
    assert {item.pid for item in scanner.last_unmatched} == {3}

    scanner.scan(rules, 5.0, collect_unmatched=True, unmatched_ignore=[r"cmdline:serve.py"])
    assert {item.pid for item in scanner.last_unmatched} == {1, 3}

    # 旧格式（裸进程名）仍按 name 处理
    scanner.scan(rules, 5.0, collect_unmatched=True, unmatched_ignore=["python.exe"])
    assert {item.pid for item in scanner.last_unmatched} == {3}


def test_unmatched_ignore_change_recomputes_immediately(config, monkeypatch):
    """撤销忽略后不等 30 秒窗口，下一轮必须重新出现。"""
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    big = FakeProc(1, "NewAgent.exe", 900, r"c:\apps\newagent\newagent.exe")
    monkeypatch.setattr(scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter([big]))

    scanner = AgentScanner(config)
    scanner.scan(rules, 5.0, collect_unmatched=True, unmatched_ignore=["newagent.exe"])
    assert scanner.last_unmatched == []

    scanner.scan(rules, 5.0, collect_unmatched=True, unmatched_ignore=[])
    assert [item.name for item in scanner.last_unmatched] == ["NewAgent.exe"]


def test_cmdline_cache_reads_each_process_once(config, monkeypatch):
    """首轮读取后主循环只命缓存；第二轮不能再读命令行。"""
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    processes = [
        FakeProc(pid, f"proc{pid}.exe", 10, rf"c:\apps\proc{pid}\proc{pid}.exe")
        for pid in range(1, 25)
    ]
    monkeypatch.setattr(
        scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter(processes)
    )
    # FakeProc 的创建时间固定为 1.0；AP137 起创建时间未知(0)的缓存不再复用
    monkeypatch.setattr(scanner_module, "_win32_process_created", lambda pid: 1.0)

    scanner = AgentScanner(config)
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert all(proc.cmdline_calls == 1 for proc in processes)
    assert len(scanner._cmdline_cache) == len(processes)

    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert all(proc.cmdline_calls == 1 for proc in processes), "进程存活期间命令行只应读取一次"


def test_win32_process_created_is_cheap_and_correct():
    """创建时间要能读到当前进程，且不依赖 psutil 的慢路径。"""
    import os
    import sys
    import time

    if sys.platform != "win32":
        pytest.skip("仅 Windows")
    created = scanner_module._win32_process_created(os.getpid())
    assert created > 0
    assert 0 <= time.time() - created < 86400
    assert scanner_module._win32_process_created(999_999_999) == 0.0


def test_cmdline_cache_prunes_dead_stale_and_overflow(config):
    """缓存要按死进程、代次、上限三层清理，不能只靠 seen_pids。"""
    scanner = AgentScanner(config)
    scanner._scan_generation = 100
    scanner._cmdline_cache = {pid: ("proc.exe", 1.0, "", "") for pid in (1, 2, 3, 4)}
    scanner._cmdline_touched = {1: 100, 2: 100, 3: 1, 4: 100}

    removed = scanner._prune_cmdline_cache({1, 2, 3})
    assert removed == 2, "PID 4 已退出，PID 3 太久没命中"
    assert set(scanner._cmdline_cache) == {1, 2}
    assert set(scanner._cmdline_touched) == {1, 2}

    cap = scanner_module.CMDLINE_CACHE_MAX
    scanner._cmdline_cache = {pid: ("proc.exe", 1.0, "", "") for pid in range(cap + 5)}
    scanner._cmdline_touched = {pid: 100 for pid in range(cap + 5)}
    removed = scanner._prune_cmdline_cache(set(range(cap + 5)))
    assert removed == 5
    assert len(scanner._cmdline_cache) == cap
    assert scanner._cmdline_touched.keys() == scanner._cmdline_cache.keys()


def test_scan_reports_stage_timings_and_reuse(config, monkeypatch):
    """分阶段耗时必须是可解释的数字：非负、能覆盖主要阶段、节流有标记。"""
    rules = [{"id": "known", "name": "Known", "process_names": ["known.exe"]}]
    processes = [
        FakeProc(1, "known.exe", 900, r"c:\apps\known\known.exe --serve"),
        FakeProc(2, "newagent.exe", 900, r"c:\apps\newagent\newagent.exe --serve"),
    ]
    monkeypatch.setattr(
        scanner_module.psutil, "process_iter", lambda attrs, ad_value: iter(processes)
    )

    scanner = AgentScanner(config)
    scanner.scan(rules, 5.0, collect_unmatched=True)
    timings = scanner.last_timings

    assert timings.total_ms == scanner.last_scan_ms
    assert timings.processes == 2
    assert timings.matched_processes == 1
    assert timings.rules == 1
    assert timings.running_agents == 1
    assert timings.unmatched_reused is False
    stage_values = dict(timings.stages())
    assert set(stage_values) == {
        "enumerate",
        "cmdline",
        "match",
        "memory",
        "children",
        "unmatched",
        "summarize",
    }
    assert all(value >= 0 for value in stage_values.values())
    assert sum(stage_values.values()) <= timings.total_ms + 2.0

    # 缓存诊断：条数必须与实际缓存一致，上限来自常量
    assert timings.cache_entries == len(scanner._cmdline_cache) == 2
    assert timings.cache_max == scanner_module.CMDLINE_CACHE_MAX
    assert timings.cache_removed == 0
    cache = timings.to_dict()["cache"]
    assert cache == {
        "entries": 2,
        "removed": 0,
        "max": scanner_module.CMDLINE_CACHE_MAX,
    }

    # 30 秒窗口内不重复探测，但必须明确标记「复用」而不是伪装成 0 开销
    scanner.scan(rules, 5.0, collect_unmatched=True)
    assert scanner.last_timings.unmatched_reused is True
    assert scanner.last_timings.unmatched_ms == 0.0
