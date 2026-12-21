"""session.py - 判断「上次是不是崩溃退出」。

窗口版程序崩溃时，excepthook 只能写日志，用户看不到任何提示；下次启动也没有
线索。这里在 GUI 启动时写一个 `session.json`，正常退出删除；如果启动时发现
上一份还在，说明上次没有走正常退出流程，把内容复制成 `last_crash.json` 供
状态条提示和诊断包收集。

只做文件读写，不依赖 Qt；所有失败都不阻断启动。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .core import datadir
from .core.safe_json import load_json_file
from .log import get_logger

logger = get_logger("session")

SESSION_FILE = "session.json"
CRASH_FILE = "last_crash.json"
# 「用户主动退出」标记：进程被杀时来不及写，所以它只可能由正常退出路径留下；
# 唤醒守护（watchdog）拉起的 `--recover` 见到它就静默退出，不把用户关掉的程序复活
QUIT_FLAG_FILE = "user_quit.flag"


def session_path() -> Path:
    return datadir.local_root() / SESSION_FILE


def crash_path() -> Path:
    return datadir.local_root() / CRASH_FILE


def quit_flag_path() -> Path:
    return datadir.local_root() / QUIT_FLAG_FILE


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_suffix(path.suffix + ".new")
    staging.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(staging, path)


def begin(version: str, *, pid: Optional[int] = None) -> None:
    """记录本次 GUI 启动；失败只写日志，绝不影响启动。"""
    payload = {
        "version": version,
        "pid": pid if pid is not None else os.getpid(),
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "data_dir": str(datadir.local_root()),
    }
    try:
        _write_json(session_path(), payload)
    except OSError as exc:
        logger.warning("写会话标记失败：%s", exc)


def read_stale() -> Optional[Dict[str, Any]]:
    """读取上一份会话标记；没有就返回 None。损坏文件按异常退出处理。"""
    path = session_path()
    if not path.exists():
        return None
    try:
        parsed, error = load_json_file(
            path, max_bytes=64 * 1024, max_depth=4, prefix="会话标记读取失败："
        )
        if error:
            raise ValueError(error)
        if not isinstance(parsed, dict):
            raise ValueError("会话标记不是对象")
        return parsed
    except (OSError, ValueError) as exc:
        logger.warning("会话标记损坏：%s", exc)
        try:
            mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
        except OSError:
            mtime = ""
        return {"version": "", "pid": 0, "started_at": mtime, "corrupt": True}


def take_stale() -> Optional[Dict[str, Any]]:
    """取出上一份异常标记，并复制到 `last_crash.json` 供诊断包读取。"""
    stale = read_stale()
    if stale is None:
        return None
    try:
        _write_json(crash_path(), stale)
    except OSError as exc:
        logger.warning("保存崩溃标记失败：%s", exc)
    return stale


def end() -> None:
    """正常退出时清掉会话标记与崩溃副本。"""
    for path in (session_path(), crash_path()):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("清除会话标记失败（%s）：%s", path, exc)


def mark_user_quit(reason: str = "") -> None:
    """在「用户主动退出」路径（托盘退出 / 关窗退出 / 重启切换）调用。

    注意 `end()` 不删这个标记：`aboutToQuit → end()` 晚于 `_quit()` 里的
    `mark_user_quit()` 执行，删了就等于没写。标记由下次正常启动清除。
    """
    payload = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pid": os.getpid(),
        "reason": reason,
    }
    try:
        _write_json(quit_flag_path(), payload)
    except OSError as exc:
        logger.warning("写主动退出标记失败：%s", exc)


def user_quit_marked() -> bool:
    """上次是否由用户主动退出（而不是被系统杀掉 / 崩溃）。"""
    return quit_flag_path().exists()


def clear_user_quit() -> None:
    """正常启动时清掉主动退出标记。"""
    try:
        quit_flag_path().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("清除主动退出标记失败：%s", exc)


def describe(info: Optional[Dict[str, Any]]) -> str:
    """状态条 tooltip 用的可读描述。"""
    if not info:
        return ""
    when = str(info.get("started_at") or "时间未知")
    version = str(info.get("version") or "版本未知")
    if info.get("corrupt"):
        return f"{when} 的会话标记损坏，上次可能异常退出"
    try:
        pid = int(info.get("pid") or 0)
    except (TypeError, ValueError, OverflowError):
        pid = 0
    tail = f"，PID {pid}" if pid else ""
    return f"上次启动于 {when}（v{version}{tail}），没有正常退出"
