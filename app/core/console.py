"""console.py - 命令行脚本的标准输出编码自愈。

背景：Windows 英文系统的管道/重定向 stdout 编码是 cp1252，脚本一旦 print 中文就会
抛 UnicodeEncodeError（本机中文代码页或现代终端不会暴露这个问题，CI 上必炸）。

策略与 `app.core.cli._out` 保持一致：
  - 输出被重定向（非 TTY）时强制 UTF-8，方便 CI 日志与下游按 UTF-8 读取；
  - 真正的终端保持系统代码页，只把不可编码字符替换掉，避免 cmd 花屏或崩溃。
"""

from __future__ import annotations

import sys


def ensure_utf8_stdio() -> None:
    """让 stdout / stderr 在任意 Windows 代码页下都不会因中文输出崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            is_tty = bool(getattr(stream, "isatty", lambda: False)())
            if is_tty:
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
