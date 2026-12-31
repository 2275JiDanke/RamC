"""url_protocol.py - `ramc://` 规则包导入链接与 Windows 协议注册。

链接格式（只支持本地文件，不联网下载）：
    ramc://import?path=<percent-encoded 绝对路径>

为什么只接受本地路径：
  - 项目默认零网络；拉取远程规则包会引入下载、重定向、证书与超时问题；
  - 链接只负责「打开预览」，真正读取仍由 rule_pack.load_pack 做结构 /
    校验和 / 可选签名校验，并且在用户于预览对话框点确认之前不写任何配置。

协议注册只写 HKCU\\Software\\Classes\\ramc，不需要管理员权限；不随
安装或启动自动注册，由用户在设置页或 CLI 显式触发。
"""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlencode, urlsplit

SCHEME = "ramc"
HOST = "import"
MAX_URL_LENGTH = 2048
REG_SUBKEY = r"Software\Classes\ramc"


def build_import_url(path: Path | str) -> str:
    """把本地规则包路径编码为 ramc://import?path=... 链接。"""
    absolute = os.path.abspath(os.path.expanduser(str(path)))
    return f"{SCHEME}://{HOST}?{urlencode({'path': absolute}, quote_via=quote)}"


def find_import_url(argv: List[str] | Tuple[str, ...]) -> str:
    """从命令行参数里找出第一个 ramc:// 链接。"""
    for item in argv:
        text = str(item or "").strip()
        if text.lower().startswith(f"{SCHEME}://"):
            return text
    return ""


def _is_drive_absolute(text: str) -> bool:
    return len(text) >= 3 and text[0].isalpha() and text[1] == ":" and text[2] in ("\\", "/")


def parse_import_url(url: str) -> Tuple[Optional[Path], str]:
    """解析导入链接，返回 (本地绝对路径, 错误说明)。只做语法与安全形状检查，不读文件。"""
    text = str(url or "").strip()
    if not text:
        return None, "链接为空"
    if len(text) > MAX_URL_LENGTH:
        return None, f"链接过长（超过 {MAX_URL_LENGTH} 字符）"
    # 原始链接必须是干净的、已百分号编码的 URL：空白 / 双引号 / 控制字符都可能
    # 破坏协议命令行参数边界，一律在入口拒绝。
    if '"' in text or any(ch.isspace() for ch in text):
        return None, "链接包含空白或双引号"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        return None, "链接包含非法控制字符"
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        return None, f"链接格式不对：{exc}"
    if parts.scheme.lower() != SCHEME:
        return None, f"不是 {SCHEME}:// 链接"
    host = (parts.hostname or "").lower()
    if host != HOST:
        return None, f"不支持的链接动作：{host or '空'}（仅支持 {HOST}）"
    if parts.path not in ("", "/"):
        return None, "链接不应包含路径段，请使用 ?path= 指定本地规则包"
    query = parse_qs(parts.query, keep_blank_values=True)
    values = query.get("path") or []
    if len(values) != 1 or not values[0].strip():
        return None, "链接缺少唯一的 path 参数"
    raw_path = values[0].strip()
    if '"' in raw_path or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path):
        return None, "path 包含双引号或非法控制字符"
    if (
        raw_path.startswith("\\\\")
        or raw_path.startswith("//")
        or raw_path.startswith("/\\")
        or raw_path.startswith("\\/")
    ):
        return None, "不支持网络共享路径，请先把规则包保存到本地磁盘"
    expanded = os.path.expanduser(raw_path)
    if os.name == "nt" and not _is_drive_absolute(expanded):
        return None, "path 必须是带盘符的本地绝对路径（不支持设备路径或网络路径）"
    if not os.path.isabs(expanded):
        return None, "path 必须是绝对路径"
    try:
        normalized = os.path.abspath(expanded)
    except (OSError, ValueError) as exc:
        return None, f"路径无效：{exc}"
    # abspath 之后再判一次：防 `/\server\share` 之类被 Windows 规范化为 UNC
    if normalized.startswith("\\\\") or normalized.startswith("//"):
        return None, "不支持网络共享路径，请先把规则包保存到本地磁盘"
    if os.name == "nt" and not _is_drive_absolute(normalized):
        return None, "path 必须是带盘符的本地绝对路径（不支持设备路径或网络路径）"
    if os.path.normcase(os.path.normpath(normalized)) == os.path.normcase(
        os.path.splitdrive(normalized)[0] + os.sep
    ):
        return None, "path 不能指向磁盘根目录"
    path = Path(normalized)
    if not path.is_absolute():
        return None, "path 必须是绝对路径"
    return path, ""


# ----------------------------------------------------------------------
# Windows 协议注册（HKCU，无管理员权限）
# ----------------------------------------------------------------------
def _winreg() -> Any:
    if sys.platform != "win32":
        return None
    import winreg

    return winreg


def protocol_command() -> str:
    """当前运行方式对应的协议处理命令（带引号包裹的 "%1" 占位符）。"""
    # 始终用双引号包住 %1：浏览器 / 系统把链接替换进 %1 后，整条链接作为一个
    # 命令行参数传入，避免空格、& 或引号拆出额外参数。
    if getattr(sys, "frozen", False):
        exe = str(sys.executable).replace('"', "")
        return f'"{exe}" "%1"'
    if sys.argv and sys.argv[0].lower().endswith(".py"):
        script_path = Path(sys.argv[0]).expanduser().resolve()
    else:
        script_path = Path(__file__).resolve().parents[2] / "main.py"
    script = str(script_path)
    python_dir = sys.executable.rsplit("\\", 1)[0]
    pythonw = os.path.join(python_dir, "pythonw.exe")
    launcher = pythonw if os.path.isfile(pythonw) else sys.executable
    launcher_text = str(launcher).replace('"', "")
    script_text = str(script).replace('"', "")
    return f'"{launcher_text}" "{script_text}" "%1"'


def registered_command() -> str:
    reg = _winreg()
    if reg is None:
        return ""
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, REG_SUBKEY + r"\shell\open\command") as key:
            value, _kind = reg.QueryValueEx(key, "")
            return str(value)
    except OSError:
        return ""


def is_registered() -> bool:
    reg = _winreg()
    if reg is None:
        return False
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, REG_SUBKEY) as key:
            reg.QueryValueEx(key, "URL Protocol")
        return bool(registered_command())
    except OSError:
        return False


def register_protocol(command: str = "") -> Tuple[bool, str]:
    """注册 ramc:// 到当前用户；返回 (是否成功, 说明)。"""
    reg = _winreg()
    if reg is None:
        return False, "仅 Windows 支持 ramc:// 协议注册"
    cmd = command.strip() or protocol_command()
    try:
        with reg.CreateKey(reg.HKEY_CURRENT_USER, REG_SUBKEY) as key:
            reg.SetValueEx(key, "", 0, reg.REG_SZ, "URL:RamC Rule Pack")
            reg.SetValueEx(key, "URL Protocol", 0, reg.REG_SZ, "")
        with reg.CreateKey(reg.HKEY_CURRENT_USER, REG_SUBKEY + r"\shell\open\command") as key:
            reg.SetValueEx(key, "", 0, reg.REG_SZ, cmd)
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"
    return True, f"已注册 {SCHEME}:// 规则包链接"


def unregister_protocol() -> Tuple[bool, str]:
    reg = _winreg()
    if reg is None:
        return False, "仅 Windows 支持 ramc:// 协议注册"
    for suffix in (r"\shell\open\command", r"\shell\open", r"\shell"):
        with contextlib.suppress(OSError):
            reg.DeleteKey(reg.HKEY_CURRENT_USER, REG_SUBKEY + suffix)
    try:
        reg.DeleteKey(reg.HKEY_CURRENT_USER, REG_SUBKEY)
    except OSError as exc:
        return False, f"移除注册表项失败：{exc}"
    return True, f"已取消注册 {SCHEME}:// 规则包链接"


def protocol_status() -> Dict[str, Any]:
    command = registered_command()
    return {
        "supported": _winreg() is not None,
        "registered": is_registered(),
        "command": command,
        "current_command": protocol_command(),
    }


__all__ = [
    "HOST",
    "MAX_URL_LENGTH",
    "REG_SUBKEY",
    "SCHEME",
    "build_import_url",
    "find_import_url",
    "is_registered",
    "parse_import_url",
    "protocol_command",
    "protocol_status",
    "register_protocol",
    "registered_command",
    "unregister_protocol",
]
