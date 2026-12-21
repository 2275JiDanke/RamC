"""外部 JSON 文件的有界、安全读取（AP70 / 审计 M-6）。

统一处理：普通文件校验、大小上限、有界读取、UTF-8（含 BOM）解码、
`json.loads` 的 `ValueError` / `RecursionError`，以及可选的嵌套深度上限。
所有失败都返回 `(None, 可读错误)`，绝不向上抛解析异常。
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Optional, Tuple


def read_bounded_text(
    path: Path,
    *,
    max_bytes: int,
    prefix: str = "读取失败：",
) -> Tuple[Optional[str], str]:
    """有界读取普通 JSON 文件文本；失败返回可读错误。"""
    target = Path(path).expanduser()
    try:
        with target.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None, f"{prefix}请选择普通 JSON 文件"
            if info.st_size > max_bytes:
                return None, (
                    f"{prefix}文件过大（{info.st_size} B，超过 "
                    f"{max_bytes // 1024} KB 上限），已拒绝读取"
                )
            data = stream.read(max_bytes + 1)
    except OSError as exc:
        return None, f"{prefix}请确认文件为 UTF-8 编码的 JSON：{exc}"
    if len(data) > max_bytes:
        return None, (
            f"{prefix}文件过大（超过 {max_bytes // 1024} KB 上限），已拒绝读取"
        )
    try:
        return data.decode("utf-8-sig"), ""
    except UnicodeDecodeError as exc:
        return None, f"{prefix}请确认文件为 UTF-8 编码的 JSON：{exc}"


def _reject_json_constant(value: str) -> None:
    """拒绝 JSON 标准不允许的 NaN / Infinity / -Infinity 常量。"""
    raise ValueError(f"不允许非有限 JSON 常量：{value}")


def json_depth_exceeds(value: object, limit: int) -> bool:
    """迭代检查 JSON 嵌套深度，避免深层结构触发递归问题。"""
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(node, dict):
            for child in node.values():
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))
        elif isinstance(node, list):
            for child in node:
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))
    return False


def parse_json_text(
    text: str,
    *,
    max_bytes: int,
    max_depth: Optional[int] = None,
    prefix: str = "解析失败：",
) -> Tuple[Optional[Any], str]:
    """解析已在内存中的 JSON 文本，同时限制字节数与嵌套深度。"""
    encoded = str(text or "").encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        return None, (
            f"{prefix}JSON 文本过大（{len(encoded)} B，超过 "
            f"{max_bytes // 1024} KB 上限），已拒绝解析"
        )
    try:
        raw = json.loads(text, parse_constant=_reject_json_constant)
    except RecursionError:
        return None, f"{prefix}JSON 嵌套层级过深（嵌套过深），已拒绝"
    except (ValueError, TypeError) as exc:
        return None, f"{prefix}不是合法 JSON：{exc}"
    if max_depth is not None and json_depth_exceeds(raw, max_depth):
        return None, (
            f"{prefix}结构不对：JSON 嵌套层级超过 {max_depth} 层上限（嵌套过深）"
        )
    return raw, ""


def load_json_file(
    path: Path,
    *,
    max_bytes: int,
    max_depth: Optional[int] = None,
    prefix: str = "读取失败：",
) -> Tuple[Optional[Any], str]:
    """有界读取并解析 JSON 文件；失败返回 `(None, 可读错误)`。"""
    text, error = read_bounded_text(path, max_bytes=max_bytes, prefix=prefix)
    if error:
        return None, error
    try:
        raw = json.loads(text or "", parse_constant=_reject_json_constant)
    except RecursionError:
        return None, f"{prefix}JSON 嵌套层级过深（嵌套过深），已拒绝"
    except ValueError as exc:
        return None, f"{prefix}请确认文件为 UTF-8 编码的 JSON：{exc}"
    if max_depth is not None and json_depth_exceeds(raw, max_depth):
        return None, (
            f"{prefix}结构不对：JSON 嵌套层级超过 {max_depth} 层上限（嵌套过深）"
        )
    return raw, ""