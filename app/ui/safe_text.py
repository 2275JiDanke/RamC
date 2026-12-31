"""safe_text.py - 对外部可控文本做纯文本展示 / 工具提示转义的小工具。

Qt 的 QLabel、QMessageBox、tooltip 默认是 AutoText：字符串一旦像 HTML 就会被
当成富文本渲染，外部文件名、规则名或错误信息可以伪造提示界面。动态文本统一
用这里的 helper：QLabel 设 PlainText，tooltip / 静态消息框做 HTML 转义。
"""

from __future__ import annotations

import html
from typing import Any


def escape_qt_text(value: Any) -> str:
    """把任意值转成可安全放进 AutoText 控件 / tooltip 的纯文本。"""
    return html.escape("" if value is None else str(value), quote=True)


def plain_text(value: Any) -> str:
    """不做 HTML 转义、仅统一为字符串的展示文本（配合 PlainText 控件使用）。"""
    return "" if value is None else str(value)


def button_text(value: Any) -> str:
    """QCheckBox / QPushButton 等纯文本按钮类控件的显示文本。

    这些控件不吃 HTML，但会把 ``&`` 当作助记符前缀；转义成 ``&&`` 才能原样显示。
    """
    return plain_text(value).replace("&", "&&")
