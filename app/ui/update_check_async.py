"""update_check_async.py - 更新检查后台线程与代次取消（AP96）。

UI 线程只负责取配置快照、启动后台线程与在主线程渲染结果；
`check_feed` 在工作线程执行，带 3 秒总耗时预算，避免慢盘 / 大包冻结界面。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from ..core import update_channel
from .async_bridge import emit_if_alive

if TYPE_CHECKING:
    from ..core.github_update import OnlineUpdateInfo

UI_CHECK_DEADLINE_S = 3.0


class UpdateCheckBridge(QObject):
    """后台检查线程 → GUI 线程的完成通知。"""

    done = Signal(int, object)  # generation, UpdateFeedResult
    failed = Signal(int, str)  # generation, message


def start_update_check(
    bridge: UpdateCheckBridge,
    generation: int,
    feed: str,
    channel: str,
    *,
    deadline_s: float = UI_CHECK_DEADLINE_S,
) -> threading.Thread:
    """启动只读更新检查线程；结果由调用方按 generation 在主线程校验。"""

    def work() -> None:
        try:
            result = update_channel.check_feed(feed, channel, deadline_s=deadline_s)
        except Exception as exc:  # noqa: BLE001 - 后台线程必须安全回报错误
            emit_if_alive(bridge, "failed", generation, str(exc))
            return
        emit_if_alive(bridge, "done", generation, result)

    thread = threading.Thread(target=work, name=f"res-update-check-{generation}", daemon=True)
    thread.start()
    return thread


class OnlineUpdateBridge(QObject):
    """GitHub Releases 在线检查 / 下载校验的后台线程 → GUI 线程桥。"""

    check_done = Signal(int, object)  # generation, OnlineUpdateInfo
    check_failed = Signal(int, str)  # generation, message
    prepare_done = Signal(int, object)  # generation, PreparedUpdate
    prepare_failed = Signal(int, str)  # generation, message
    progress = Signal(int, int)  # received, total


def start_online_check(
    bridge: OnlineUpdateBridge,
    generation: int,
    channel: str,
    *,
    cancel_event: threading.Event | None = None,
) -> threading.Thread:
    def work() -> None:
        try:
            from ..core import github_update

            info = github_update.check_latest(channel, cancel_event=cancel_event)
        except Exception as exc:  # noqa: BLE001 - 后台线程必须安全回报错误
            emit_if_alive(bridge, "check_failed", generation, str(exc))
            return
        emit_if_alive(bridge, "check_done", generation, info)

    thread = threading.Thread(target=work, name=f"res-online-check-{generation}", daemon=True)
    thread.start()
    return thread


def start_online_prepare(
    bridge: OnlineUpdateBridge,
    generation: int,
    info: OnlineUpdateInfo,
    dest_dir: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> threading.Thread:
    def work() -> None:
        try:
            from ..core import github_update

            def report(received: int, total: int) -> None:
                emit_if_alive(bridge, "progress", int(received), int(total))

            prepared = github_update.download_and_prepare(
                info,
                dest_dir,
                progress=report,
                cancel_event=cancel_event,
            )
        except Exception as exc:  # noqa: BLE001
            emit_if_alive(bridge, "prepare_failed", generation, str(exc))
            return
        emit_if_alive(bridge, "prepare_done", generation, prepared)

    thread = threading.Thread(target=work, name=f"res-online-prepare-{generation}", daemon=True)
    thread.start()
    return thread
