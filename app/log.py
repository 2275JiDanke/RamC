"""
log.py - 日志初始化

为什么不用 print：
  打包成 windowed exe（PyInstaller console=False）后 sys.stdout 为 None，
  print 会被静默丢弃——配置损坏、保存失败这类关键诊断完全不可见，也没有落盘痕迹。

日志位置：%LOCALAPPDATA%\\RamC\\logs\\ramc.log（1 MB × 3 轮转）
文件不可写时退化为 NullHandler，绝不影响启动。
"""

from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional, TextIO

LOGGER_ROOT = "ramc"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

_configured = False
# faulthandler 写的是 C 层崩溃栈，单独一个不轮转的小文件；必须保活文件对象
_fault_stream: Optional[TextIO] = None


def log_dir() -> Path:
    """日志目录跟随数据目录；`--data-dir` 时与配置落在同一处。"""
    from .core.datadir import log_dir as resolve

    return resolve()


def get_logger(name: str = "app") -> logging.Logger:
    """取子日志器。未调用 setup_logging 时也能安全使用。"""
    return logging.getLogger(f"{LOGGER_ROOT}.{name}")


def sanitize_log_text(text: str) -> str:
    """转义 C0/C1/DEL 控制字符，避免日志/终端出现 ESC 序列注入。"""
    out: list[str] = []
    for ch in str(text):
        code = ord(ch)
        if ch in "\n\r\t":
            out.append(ch)
        elif code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    return "".join(out)


class _SanitizingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return sanitize_log_text(super().format(record))


class _SanitizingStreamHandler(logging.StreamHandler):
    """lastResort 兜底 handler：任何未被应用日志器接管的日志也不直出控制字符。"""

    def __init__(self, stream: Optional[TextIO] = None) -> None:
        super().__init__(stream)
        self.setFormatter(_SanitizingFormatter("%(levelname)s: %(message)s"))


def setup_cli_logging() -> logging.Logger:
    """CLI 日志初始化：文件 + 清洗后的 stderr 输出，并禁用原始 lastResort。"""
    root = setup_logging()
    # 每次 CLI 入口都重新绑定当前 stderr（测试 capsys / 重定向场景也生效），
    # 并确保所有控制台输出走清洗 formatter。
    for handler in list(root.handlers):
        if isinstance(handler, logging.StreamHandler) and not isinstance(
            handler, RotatingFileHandler
        ):
            root.removeHandler(handler)
        elif isinstance(handler, RotatingFileHandler):
            handler.setFormatter(_SanitizingFormatter(LOG_FORMAT))
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(_SanitizingFormatter(LOG_FORMAT))
        root.addHandler(console)
    # 未挂 handler 的第三方/临时 logger 不再原样把外部文本写 stderr。
    logging.lastResort = _SanitizingStreamHandler(sys.stderr)
    return root


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    global _configured
    root = logging.getLogger(LOGGER_ROOT)
    if _configured:
        return root

    root.setLevel(level)
    root.propagate = False
    formatter = logging.Formatter(LOG_FORMAT)

    try:
        directory = log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            directory / "ramc.log",
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001 - 日志不可用不应影响启动
        handler = logging.NullHandler()
    handler.setFormatter(formatter)
    root.addHandler(handler)

    # 源码运行 / 控制台模式下同时输出到 stderr；windowed exe 下 stderr 为 None
    if sys.stderr is not None:
        try:
            console = logging.StreamHandler(sys.stderr)
            console.setFormatter(_SanitizingFormatter(LOG_FORMAT))
            root.addHandler(console)
        except Exception:  # noqa: BLE001
            pass

    _configured = True
    install_fault_handler()
    return root


def install_fault_handler() -> bool:
    """让 C 层硬崩溃（访问冲突、栈溢出等）也在日志目录留下 Python 栈。

    v0.38.0 用户反馈「睡眠后程序没了」，日志在待机前戛然而止：Python 的
    excepthook 拦不住 TerminateProcess，也拦不住 C 层崩溃。faulthandler 能
    覆盖后者；前者靠 watchdog / 电源事件自愈（见 app/core/watchdog.py）。
    写单独的 `faults.log`（Append，不轮转）：避免 RotatingFileHandler 轮转后
    faulthandler 手里的文件描述符指到旧文件。失败不影响运行。
    """
    global _fault_stream
    if _fault_stream is not None:
        return True
    try:
        import faulthandler

        directory = log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        # 故意不关：faulthandler 一直拿着这个文件流，进程生命周期内保活
        stream = open(directory / "faults.log", "a", encoding="utf-8")  # noqa: SIM115
        faulthandler.enable(file=stream, all_threads=True)
        _fault_stream = stream
        return True
    except Exception:  # noqa: BLE001 - 诊断增强失败不能影响启动
        return False


def install_excepthook() -> None:
    """未捕获异常写入日志，避免窗口版程序无声退出。"""
    logger = get_logger("crash")

    def _hook(exc_type, exc, tb) -> None:
        logger.critical("未捕获异常", exc_info=(exc_type, exc, tb))

    def _thread_hook(args: Any) -> None:
        """后台线程（扫描 / 回读）里的异常以前只打到 stderr，windowed 下等于丢失。"""
        thread = getattr(args, "thread", None)
        logger.critical(
            "线程 %s 未捕获异常",
            getattr(thread, "name", "?"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _hook
    threading.excepthook = _thread_hook
