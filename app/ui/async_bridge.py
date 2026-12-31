"""async_bridge.py - 后台线程向已销毁页面安全回报结果。"""

from __future__ import annotations

from typing import Any


def emit_signal_if_alive(signal: Any, *args: Any) -> bool:
    """直接向 SignalInstance 安全 emit；信号源对象已销毁时静默放弃。"""
    try:
        signal.emit(*args)
        return True
    except RuntimeError:
        return False


def emit_if_alive(bridge: Any, signal_name: str, *args: Any) -> bool:
    """向桥接对象的信号安全 emit；桥接对象已随页面析构时静默放弃。

    后台扫描线程可能在窗口关闭 / 页面销毁后才完成，此时直接调用
    `bridge.done.emit(...)` 会抛 `RuntimeError: Signal source has been deleted`。
    这里把这类异常收口为返回 False，避免后台线程留下未处理异常。
    """
    try:
        signal = getattr(bridge, signal_name)
    except RuntimeError:
        return False
    return emit_signal_if_alive(signal, *args)
