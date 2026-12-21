"""清理代价采样的用例。

清理的「收益」早就有了测量，「代价」是 v0.4.1 才加的。这里用假进程对象验证：
  - 缺页/读写增量的算法与夹取；
  - 拿不到计数器时不冒充 0（返回 None）；
  - summary() 只在真的有代价数据时才提「代价」。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Optional, Tuple

from app.core.memory import CleanupResult, cost_delta, process_counters


class _FakeIO:
    def __init__(self, read: int, write: int) -> None:
        self.read_bytes = read
        self.write_bytes = write


class _FakeProc:
    """只实现 memory_info() / io_counters()，够 process_counters 用。"""

    def __init__(
        self, rss: int = 0, faults: Optional[int] = 0, io: Optional[Tuple[int, int]] = (0, 0)
    ) -> None:
        self._rss = rss
        self._faults = faults
        self._io = io

    def memory_info(self):  # noqa: ANN201 - 模拟 psutil 的命名元组
        fields = {"rss": self._rss}
        if self._faults is not None:
            fields["num_page_faults"] = self._faults
        return SimpleNamespace(**fields)

    def io_counters(self):
        if self._io is None:
            raise RuntimeError("没有 io 计数")
        return _FakeIO(*self._io)


def test_counters_read_all_three_values() -> None:
    assert process_counters(_FakeProc(faults=120, io=(1024, 2048))) == (120, 1024, 2048)


def test_counters_keep_faults_when_io_missing() -> None:
    # 权限不足时 io_counters 可能抛异常，缺页数据仍然有效，不能整条丢掉
    assert process_counters(_FakeProc(faults=7, io=None)) == (7, 0, 0)


def test_counters_none_when_page_faults_absent() -> None:
    assert process_counters(_FakeProc(faults=None)) is None


def test_cost_delta_basic() -> None:
    assert cost_delta((10, 100, 200), (15, 160, 260)) == (5, 60, 60)


def test_cost_delta_clamps_negative() -> None:
    # PID 复用后计数归零，差值为负时不能出现「负缺页」
    assert cost_delta((100, 500, 500), (0, 0, 0)) == (0, 0, 0)


def test_cost_delta_with_missing_side() -> None:
    assert cost_delta(None, (1, 2, 3)) == (0, 0, 0)


def test_summary_reports_cost_when_present() -> None:
    result = CleanupResult(
        success=True,
        freed_mb=812.0,
        reclaimed_mb=812.0,
        cleaned_processes=3,
        cost_measured=3,
        refaults=12345,
        io_read_mb=3.2,
        io_write_mb=0.4,
    )
    text = result.summary()
    assert "代价" in text
    assert "12345" in text
    assert "3.2/0.4" in text


def test_summary_omits_cost_without_measurement() -> None:
    result = CleanupResult(success=True, freed_mb=100.0, reclaimed_mb=100.0, cleaned_processes=1)
    assert "代价" not in result.summary()


def test_summary_skips_zero_cost() -> None:
    # 测到了但确实是 0（进程立刻又跑满页）：不显示「代价 缺页 0 次」这种噪声
    result = CleanupResult(
        success=True, freed_mb=10.0, reclaimed_mb=10.0, cleaned_processes=1, cost_measured=1
    )
    assert "代价" not in result.summary()


def test_cost_sample_window_is_configurable() -> None:
    """采样窗口从 schema 读：默认 250 ms，越界夹取到 0~3000。"""
    from app.core.config.schema import DEFAULTS, coerce_value

    assert DEFAULTS["cleanup"]["cost_sample_ms"] == 250
    assert coerce_value("cleanup.cost_sample_ms", 5000, 250) == 3000
    assert coerce_value("cleanup.cost_sample_ms", -1, 250) == 0
    assert coerce_value("cleanup.cost_sample_ms", "600", 250) == 600
