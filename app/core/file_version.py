"""file_version.py - 读取 Windows 可执行文件的发布者（v0.55.0，批次 AP36）。

规则新增「发布者」匹配：同名的通用宿主（python / node / electron）常来自不同厂商，
只看进程名会误伤；Windows PE 文件的版本资源里有 CompanyName（任务管理器「发布者」
一栏就是它）。这里用系统自带的 version.dll 读取，不依赖 PowerShell 或第三方库。

任何失败（非 Windows、文件不存在、无版本资源、权限不足、编码异常）都返回空串，
调用方把空发布者当作「未知」，不会让扫描失败。
"""

from __future__ import annotations

import ctypes
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from .winpath import is_plain_regular_file, normalize_local_exe_path

# 无翻译表时的常见语言 / 代码页兜底：英语(美国)+Unicode，英语(美国)+Windows-1252
_FALLBACK_LANGS = ((0x0409, 0x04B0), (0x0409, 0x04E4))


def _clean_exe_path(exe_hint: str) -> str:
    """只接受本地磁盘绝对 .exe 路径；UNC / 设备命名空间 / 相对路径一律拒绝。"""
    return normalize_local_exe_path(exe_hint)


def _bounded_bytes(address: int, byte_len: int, base: int, buffer_size: int) -> bytes:
    """只读取位于 GetFileVersionInfoW 缓冲区内部的字节，防止恶意 PE 越界读。"""
    if address <= 0 or base <= 0 or byte_len <= 0 or buffer_size <= 0:
        return b""
    offset = address - base
    if offset < 0 or offset >= buffer_size:
        return b""
    length = min(byte_len, buffer_size - offset)
    if length <= 0:
        return b""
    try:
        return ctypes.string_at(address, length)
    except (OSError, ValueError):
        return b""


def _query_string(
    version: Any, buffer_ptr: ctypes.c_void_p, buffer_size: int, sub_block: str
) -> str:
    value_ptr = ctypes.c_void_p()
    value_len = ctypes.c_uint()
    ok = version.VerQueryValueW(
        buffer_ptr, sub_block, ctypes.byref(value_ptr), ctypes.byref(value_len)
    )
    if not ok or not value_ptr.value or value_len.value == 0:
        return ""
    char_size = ctypes.sizeof(ctypes.c_wchar)
    if char_size <= 0:
        return ""
    base = int(buffer_ptr.value or 0)
    raw = _bounded_bytes(
        int(value_ptr.value or 0),
        int(value_len.value) * char_size,
        base,
        int(buffer_size),
    )
    if len(raw) < char_size:
        return ""
    # wstring_at / 解码都只看返回的 value_len 且被缓冲区边界截断；资源缺少
    # NUL 结尾时最多读到缓冲末尾，不会越过 GetFileVersionInfoW 分配的内存。
    for offset in range(0, len(raw) - char_size + 1, char_size):
        if raw[offset : offset + char_size] == b"\x00" * char_size:
            raw = raw[:offset]
            break
    if len(raw) < char_size:
        return ""
    encoding = "utf-16-le" if char_size == 2 else "utf-32-le"
    try:
        return raw.decode(encoding, errors="replace").strip()
    except (LookupError, UnicodeError):
        return ""


@lru_cache(maxsize=512)
def _read_company_name_cached(path: str) -> str:
    if sys.platform != "win32" or not path or not is_plain_regular_file(Path(path)):
        return ""
    try:
        version = ctypes.WinDLL("version", use_last_error=True)
        get_size = version.GetFileVersionInfoSizeW
        get_size.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint)]
        get_size.restype = ctypes.c_uint
        get_info = version.GetFileVersionInfoW
        get_info.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
        get_info.restype = ctypes.c_int
        version.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint),
        ]
        version.VerQueryValueW.restype = ctypes.c_int

        handle = ctypes.c_uint(0)
        size = get_size(path, ctypes.byref(handle))
        if not size:
            return ""
        buffer = ctypes.create_string_buffer(size)
        if not get_info(path, 0, size, buffer):
            return ""
        buf_ptr = ctypes.cast(buffer, ctypes.c_void_p)
        base = int(buf_ptr.value or 0)

        langs = list(_FALLBACK_LANGS)
        trans_ptr = ctypes.c_void_p()
        trans_len = ctypes.c_uint()
        if (
            version.VerQueryValueW(
                buf_ptr,
                "\\VarFileInfo\\Translation",
                ctypes.byref(trans_ptr),
                ctypes.byref(trans_len),
            )
            and trans_ptr.value
            and trans_len.value >= 4
        ):
            try:
                raw = _bounded_bytes(
                    int(trans_ptr.value or 0),
                    int(trans_len.value),
                    base,
                    int(size),
                )
                found = []
                for offset in range(0, len(raw) - 3, 4):
                    lang = int.from_bytes(raw[offset : offset + 2], "little")
                    codepage = int.from_bytes(raw[offset + 2 : offset + 4], "little")
                    found.append((lang, codepage))
                if found:
                    langs = found + [item for item in langs if item not in found]
            except (OSError, ValueError):
                pass

        for lang, codepage in langs:
            sub = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\CompanyName"
            value = _query_string(version, buf_ptr, int(size), sub)
            if value:
                return value
        return ""
    except Exception:  # noqa: BLE001 - 版本资源读取失败一律视为未知发布者
        return ""


def read_company_name(exe_hint: str) -> str:
    """读取 exe 的 CompanyName；失败或没有版本资源时返回空串。"""
    try:
        path = _clean_exe_path(exe_hint)
        if not path:
            return ""
        return _read_company_name_cached(os.path.normcase(path))
    except Exception:  # noqa: BLE001
        return ""


def clear_cache() -> None:
    """测试用：清空按路径缓存。"""
    _read_company_name_cached.cache_clear()
