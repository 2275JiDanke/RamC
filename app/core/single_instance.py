"""single_instance.py - 单实例管道名、主实例认证握手与状态探测（不含 Qt 界面）。

管道名规则：
  - 带当前用户指纹与用户级随机令牌：管道在 Windows 上落到全局命名空间，名字
    不可预测，别的本机用户无法抢先占用同名管道冒充主实例；
  - 便携版（`--data-dir`）再叠一层数据目录指纹，便携版与安装版互不干扰。

连接协议（防止伪造主实例 / 伪造客户端）：
  server → client:  CHALLENGE <nonce>\\n
  client → server:  AUTH <HMAC-SHA256(token, "RAMC-AUTH:" + nonce)>\\n
  server → client:  ACK <HMAC-SHA256(token, "RAMC-ACK:" + nonce)>\\n
  client → server:  <payload，最多 max_bytes 字节>

  双方都校验对方持有同一个用户级令牌才会收发消息；认证失败的连接不会进入
  主窗口的消息分发。令牌保存在当前用户本地应用数据目录，仅当前用户可读。

为什么要单独一层：
  `--scheduled-clean`（计划任务兜底）在创建 Qt 应用之前就要回答「主程序在不在」：
  在跑就安静让路，不在才自己扫一次。这段判断以前只写在 main.py 里，CLI 拿不到。
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import secrets
import stat
import sys
import time
from pathlib import Path
from typing import Any, Optional

# 计划任务探测用的消息：主窗口收到后只记日志、不弹窗（与 activate 区分开）
PROBE_MESSAGE = b"scheduled"

CHALLENGE_PREFIX = b"CHALLENGE "
AUTH_PREFIX = b"AUTH "
ACK_PREFIX = b"ACK "
MAX_AUTH_LINE_BYTES = 128
_TOKEN_BYTES = 32
_TOKEN_FILE = "instance.token"
_FALLBACK_TOKEN: Optional[str] = None


def _user_base_dir() -> Path:
    """用户级 RamC 本地数据目录（不受便携版 --data-dir 影响）。

    AP136（L-2）：只使用 Known Folder LocalAppData；Known Folder 不可用时才回退
    到经 safe_fs.absolute_local_path 校验的 LOCALAPPDATA，绝不直接信任原值。
    """
    from . import safe_fs

    base: Optional[Path] = None
    try:
        base = safe_fs.known_folder_path("LocalAppData")
    except (OSError, ValueError, AttributeError):
        base = None
    if base is None:
        fallback = str(Path.home() / "AppData" / "Local")
        try:
            base = safe_fs.absolute_local_path(os.environ.get("LOCALAPPDATA") or fallback)
        except (OSError, ValueError, safe_fs.SafePathError):
            base = Path(fallback)
    return safe_fs.absolute_local_path(base) / "RamC"


def _token_path() -> Path:
    return _user_base_dir() / _TOKEN_FILE


def _valid_token(text: str) -> bool:
    return len(text) == _TOKEN_BYTES * 2 and all(c in "0123456789abcdef" for c in text)


def _read_token_file(path: Path) -> Optional[str]:
    """AP106：先 no-follow 打开并 fstat 限制大小，绝不整文件读入后再检查。"""
    fd = -1
    try:
        from . import safe_fs

        candidate = safe_fs.absolute_local_path(path)
        fd = safe_fs.open_no_follow(candidate, os.O_RDONLY)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 256:
            return None
        chunks: list[bytes] = []
        remaining = 257
        while remaining > 0:
            chunk = os.read(fd, min(256, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
    except (OSError, ValueError):
        return None
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
    if len(data) > 256:
        return None
    try:
        text = data.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    return text if _valid_token(text) else None


def _write_exclusive(path: Path, token: str) -> None:
    from . import safe_fs

    candidate = safe_fs.absolute_local_path(path)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = safe_fs.open_no_follow(candidate, flags, 0o600)
    try:
        os.write(fd, token.encode("ascii"))
        with contextlib.suppress(OSError):
            os.fsync(fd)
    finally:
        os.close(fd)
    if sys.platform != "win32":
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)


def instance_token() -> str:
    """读取或原子创建当前用户的单实例认证令牌。"""
    path = _token_path()
    existing = _read_token_file(path)
    if existing is not None:
        return existing
    try:
        from . import safe_fs

        sddl = safe_fs.owner_only_sddl()
        safe_fs.ensure_private_dir(path.parent, sddl=sddl)
        token = secrets.token_hex(_TOKEN_BYTES)
        try:
            _write_exclusive(path, token)
            if sys.platform == "win32" and sddl:
                try:
                    safe_fs._set_windows_dacl_sddl(path, sddl)
                except OSError:
                    # 无法收紧令牌文件 DACL 时删除并走进程内令牌，绝不留下可读令牌
                    with contextlib.suppress(OSError):
                        path.unlink()
                    raise
            return token
        except FileExistsError:
            # 另一个进程抢先创建：读回它写入的令牌，保证双方一致
            existing = _read_token_file(path)
            if existing is not None:
                return existing
            # 非法残留文件：删除后重试一次
            with contextlib.suppress(OSError):
                path.unlink()
            _write_exclusive(path, token)
            return token
    except (OSError, ValueError):
        # 目录不可写时退回进程内随机令牌：单实例能力降级，但绝不使用可预测令牌
        global _FALLBACK_TOKEN
        if _FALLBACK_TOKEN is None:
            _FALLBACK_TOKEN = secrets.token_hex(32)
        return _FALLBACK_TOKEN


def server_name() -> str:
    """当前用户 / 数据目录对应的单实例名（纯 ASCII，同一令牌下保持稳定）。"""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "default"
    digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:8]
    token_tag = hashlib.sha256(instance_token().encode("ascii")).hexdigest()[:16]
    name = f"RamC_Single_Instance_{digest}_{token_tag}"
    try:
        from . import datadir

        custom = datadir.override()
    except Exception:  # noqa: BLE001 - 导入链异常时退回按用户隔离
        return name
    if custom is not None:
        extra = hashlib.sha1(str(custom).casefold().encode("utf-8")).hexdigest()[:6]
        name = f"{name}_{extra}"
    return name


def _proof(token: str, purpose: bytes, nonce: bytes) -> bytes:
    return (
        hmac.new(token.encode("ascii"), purpose + nonce, hashlib.sha256).hexdigest().encode("ascii")
    )


def auth_proof(token: str, nonce: bytes) -> bytes:
    return _proof(token, b"RAMC-AUTH:", nonce)


def ack_proof(token: str, nonce: bytes) -> bytes:
    return _proof(token, b"RAMC-ACK:", nonce)


def build_challenge(nonce: bytes) -> bytes:
    return CHALLENGE_PREFIX + nonce + b"\n"


def parse_challenge(line: bytes) -> Optional[bytes]:
    if not line.startswith(CHALLENGE_PREFIX):
        return None
    nonce = line[len(CHALLENGE_PREFIX) :].strip()
    if len(nonce) < 16 or len(nonce) > 64:
        return None
    try:
        nonce.decode("ascii")
    except UnicodeDecodeError:
        return None
    return nonce


def build_auth_line(token: str, nonce: bytes) -> bytes:
    return AUTH_PREFIX + auth_proof(token, nonce) + b"\n"


def verify_auth_line(line: bytes, nonce: bytes, token: str) -> bool:
    if not line.startswith(AUTH_PREFIX):
        return False
    supplied = line[len(AUTH_PREFIX) :].strip()
    return hmac.compare_digest(supplied, auth_proof(token, nonce))


def build_ack_line(token: str, nonce: bytes) -> bytes:
    return ACK_PREFIX + ack_proof(token, nonce) + b"\n"


def verify_ack_line(line: bytes, nonce: bytes, token: str) -> bool:
    if not line.startswith(ACK_PREFIX):
        return False
    supplied = line[len(ACK_PREFIX) :].strip()
    return hmac.compare_digest(supplied, ack_proof(token, nonce))


def _read_line(socket: Any, limit: int, timeout_ms: int) -> Optional[bytes]:
    """从 QLocalSocket 按字节上限读一行；超限 / 超时 / 断开返回 None。"""
    buf = bytearray()
    deadline = time.monotonic() + max(1, timeout_ms) / 1000.0
    while True:
        idx = buf.find(b"\n")
        if idx >= 0:
            return bytes(buf[:idx])
        if len(buf) > limit:
            return None
        remain = deadline - time.monotonic()
        if remain <= 0 and int(socket.bytesAvailable()) <= 0:
            return None
        if int(socket.bytesAvailable()) <= 0:
            wait_ms = min(100, max(1, int(remain * 1000)))
            if not socket.waitForReadyRead(wait_ms):
                if int(socket.bytesAvailable()) <= 0 and time.monotonic() >= deadline:
                    return None
                continue
        want = limit + 1 - len(buf)
        if want <= 0:
            return None
        chunk = bytes(socket.read(want).data())
        if not chunk:
            if time.monotonic() >= deadline:
                return None
            continue
        buf.extend(chunk)


def _write_and_flush(socket: Any, data: bytes, timeout_ms: int) -> bool:
    try:
        if int(socket.write(data)) < 0:
            return False
        socket.flush()
        if int(socket.bytesToWrite()) > 0 and not socket.waitForBytesWritten(max(1, timeout_ms)):
            return False
        return int(socket.bytesToWrite()) == 0
    except Exception:  # noqa: BLE001 - 对端断开按失败处理
        return False


def authenticate_connection(socket: Any, token: str, timeout_ms: int = 400) -> bool:
    """主实例侧：发送 challenge、校验客户端 AUTH，通过后回 ACK。"""
    nonce = secrets.token_hex(16).encode("ascii")
    if not _write_and_flush(socket, build_challenge(nonce), timeout_ms):
        return False
    line = _read_line(socket, MAX_AUTH_LINE_BYTES, timeout_ms)
    if line is None or not verify_auth_line(line, nonce, token):
        return False
    return _write_and_flush(socket, build_ack_line(token, nonce), timeout_ms)


def send_to_primary(
    name: Optional[str] = None,
    message: bytes = PROBE_MESSAGE,
    timeout_ms: int = 250,
) -> bool:
    """连接主实例并完成双向认证后转发消息；任何一步失败都返回 False。

    返回 False 不区分「没有主实例」与「握手失败 / 伪造管道」：调用方应继续按
    主实例启动，避免被抢注的假管道挡住正常使用。
    """
    try:
        from PySide6.QtNetwork import QLocalSocket
    except Exception:  # noqa: BLE001 - 打包版一定带 QtNetwork，缺失按未运行处理
        return False
    try:
        target = name or server_name()
        token = instance_token()
        socket = QLocalSocket()
        socket.connectToServer(target)
        if not socket.waitForConnected(timeout_ms):
            return False
        try:
            line = _read_line(socket, MAX_AUTH_LINE_BYTES, max(timeout_ms, 400))
            nonce = parse_challenge(line) if line is not None else None
            if nonce is None:
                return False
            if not _write_and_flush(socket, build_auth_line(token, nonce), timeout_ms):
                return False
            ack = _read_line(socket, MAX_AUTH_LINE_BYTES, max(timeout_ms, 400))
            if ack is None or not verify_ack_line(ack, nonce, token):
                return False
            return _write_and_flush(socket, message, timeout_ms)
        finally:
            socket.disconnectFromServer()
    except Exception:  # noqa: BLE001 - 探测失败不能影响兜底清理 / 正常启动
        return False


def gui_running(timeout_ms: int = 250) -> bool:
    """有通过认证的主实例在跑就返回 True。

    连上管道后完成认证再补发一条 `scheduled`：主窗口会记一行日志并保持安静。
    不发消息的话，老版本会把「空消息」按 `activate` 处理，把窗口弹出来。
    任何异常（没有 PySide6、管道权限、超时、认证失败）都按「没在跑」处理——
    宁可多跑一次计划任务清理，也不要把用户的定时清理静默丢掉。
    """
    return send_to_primary(server_name(), PROBE_MESSAGE, timeout_ms)
