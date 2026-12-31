"""csv_safe.py - CSV 公式注入防护。

Excel / WPS 会把以 `= + - @ \t \r` 开头的单元格当公式执行。导出的表里
Agent 名、命令行、规则名都可能由外部文件控制，所以写 CSV 前统一加前置单引号，
让表格软件按纯文本显示。只处理字符串，数值列保持数值类型不变。
"""

from __future__ import annotations

from typing import Any

_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_LEADING_WHITESPACE = " \t\r\n\v\f\x00"


def csv_safe(value: Any) -> Any:
    """中和可能被表格软件当作公式的字符串单元格；非字符串原样返回。

    先跳过前导空白 / 控制字符再判断公式前缀：Excel 会把 `" =1+1"`、`"\n=1+1"`
    等首字符不是 `=` 的单元格也当成公式执行。
    """
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(_LEADING_WHITESPACE)
    if stripped and stripped[0] in _DANGEROUS_PREFIXES:
        return "'" + value
    return value
