"""key_guard.py - 签名工具私钥文件的最小权限写入与备份辅助。

私钥只允许当前运行用户读取 / 写入：
  - Windows：用受信 System32 icacls 与当前进程用户 SID 关闭继承，只授权该 SID，
    并在写入明文前确认最终 ACL 受保护、无继承、仅当前用户一条完全控制 ACE；
  - POSIX：文件模式 0600。
写入采用独占空临时文件 → 先收紧 ACL → 再写入明文 → 原子替换，避免默认权限窗口。
"""

from __future__ import annotations

import contextlib
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import safe_fs  # noqa: E402
from app.core.winpath import trusted_system_tool  # noqa: E402

_MAX_PRIVATE_KEY_BYTES = 16 * 1024 * 1024
_INHERITED_ACE_FLAG = 0x10
_FULL_FILE_MASK = 0x1F01FF


def current_user_sid() -> str | None:
    """Windows：返回当前进程令牌的用户 SID 字符串；失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.ConvertSidToStringSidW.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.LPWSTR),
        ]
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
            if size.value <= 0:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(token, 1, buffer, size.value, ctypes.byref(size)):
                return None
            sid_ptr = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            sid_text = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(sid_text)):
                return None
            try:
                return str(sid_text.value)
            finally:
                kernel32.LocalFree(sid_text)
        finally:
            kernel32.CloseHandle(token)
    except Exception:  # noqa: BLE001 - 权限收紧失败由调用方决定报错
        return None


def _private_path(path: Path) -> Path:
    return safe_fs.absolute_local_path(Path(path).expanduser())


def _assert_private_acl(path: Path, sid: str) -> None:
    owner, protected, entries = safe_fs.query_windows_dacl(path)
    if not protected:
        raise OSError(f"私钥文件 ACL 未受保护（仍可能继承父目录权限）：{path}")
    if owner != sid:
        raise OSError(f"私钥文件属主不是当前用户（{owner}）：{path}")
    if len(entries) != 1:
        raise OSError(f"私钥文件 ACL 条目不是仅当前用户（{len(entries)} 条）：{path}")
    ace_type, ace_flags, ace_sid, mask = entries[0]
    if ace_flags & _INHERITED_ACE_FLAG:
        raise OSError(f"私钥文件 ACL 仍含继承条目：{path}")
    if ace_type != 0 or ace_sid != sid or (mask & _FULL_FILE_MASK) != _FULL_FILE_MASK:
        raise OSError(f"私钥文件 ACL 不是仅当前用户完全控制：{path}")


def restrict_private_file(path: Path) -> None:
    """把私钥文件权限收紧为仅当前用户可读写；失败时抛 OSError。"""
    target = _private_path(path)
    if os.name == "nt":
        sid = current_user_sid()
        if not sid:
            raise OSError("无法获取当前用户 SID，拒绝以默认权限保存私钥")
        try:
            exe = str(trusted_system_tool("icacls.exe"))
        except OSError as exc:
            raise OSError(f"无法定位受信 icacls.exe：{exc}") from exc
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # Windows 上进程默认属主可能是 Administrators 组（尤其提权终端 / 组策略），
        # 仅 /grant 不会改变属主；若属主不是当前用户，先 /setowner，后续 _assert_private_acl 再兜底。
        try:
            owner, _protected, _entries = safe_fs.query_windows_dacl(target)
        except (OSError, ValueError) as exc:
            raise OSError(f"无法读取私钥临时文件属主：{exc}") from exc
        if owner.casefold() != sid.casefold():
            try:
                owner_result = subprocess.run(
                    [exe, str(target), "/setowner", f"*{sid}"],
                    capture_output=True,
                    timeout=20,
                    creationflags=creationflags,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise OSError(f"无法把私钥文件属主改为当前用户：{exc}") from exc
            if owner_result.returncode != 0:
                raise OSError(
                    f"无法把私钥文件属主改为当前用户（icacls 退出码 {owner_result.returncode}）：{target}"
                )
        try:
            result = subprocess.run(
                [
                    exe,
                    str(target),
                    "/inheritance:r",
                    "/grant:r",
                    f"*{sid}:(F)",
                ],
                capture_output=True,
                timeout=20,
                creationflags=creationflags,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise OSError(f"收紧私钥权限失败：{exc}") from exc
        if result.returncode != 0:
            raw = result.stderr or result.stdout or b""
            detail = (
                raw.decode("mbcs", "replace").strip()
                if os.name == "nt"
                else raw.decode("utf-8", "replace").strip()
            )
            raise OSError(f"收紧私钥权限失败：{detail or result.returncode}")
        # 某些 Windows 配置（如标准用户配置目录）下 /inheritance:r 会把继承 ACE 复制为显式条目，
        # /grant:r 只替换当前用户那条，SYSTEM / Administrators 等仍会残留；逐条移除其它 SID 再复核。
        try:
            _owner_now, _protected_now, entries = safe_fs.query_windows_dacl(target)
        except (OSError, ValueError) as exc:
            raise OSError(f"无法复核私钥文件 ACL：{exc}") from exc
        extra_sids: list[str] = []
        for _ace_type, _flags, ace_sid, _mask in entries:
            if ace_sid.casefold() != sid.casefold() and ace_sid not in extra_sids:
                extra_sids.append(ace_sid)
        if extra_sids:
            remove_args = [exe, str(target)]
            for other in extra_sids:
                remove_args.extend(["/remove", f"*{other}"])
            try:
                removed = subprocess.run(
                    remove_args,
                    capture_output=True,
                    timeout=20,
                    creationflags=creationflags,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise OSError(f"清理私钥文件多余 ACL 条目失败：{exc}") from exc
            if removed.returncode != 0:
                raw = removed.stderr or removed.stdout or b""
                detail = (
                    raw.decode("mbcs", "replace").strip()
                    if os.name == "nt"
                    else raw.decode("utf-8", "replace").strip()
                )
                raise OSError(f"清理私钥文件多余 ACL 条目失败：{detail or removed.returncode}")
        _assert_private_acl(target, sid)
        return
    os.chmod(target, 0o600)


def _reject_target_link(target: Path) -> None:
    try:
        info = safe_fs.lstat_no_follow(target)
    except FileNotFoundError:
        return
    if (
        stat.S_ISLNK(info.st_mode)
        or (getattr(info, "st_file_attributes", 0) & 0x400)
        or not stat.S_ISREG(info.st_mode)
    ):
        raise OSError(f"拒绝覆盖符号链接 / 重解析点或非普通文件：{target}")


def write_private_bytes(path: Path, data: bytes) -> None:
    """以仅当前用户可读的权限原子写入私钥字节。"""
    target = _private_path(path)
    parent = target.parent
    safe_fs.ensure_plain_dir(parent, mode=0o700)
    if not safe_fs.is_plain_dir_no_reparse(parent):
        raise OSError(f"私钥父目录不存在或是链接 / 重解析点：{parent}")
    _reject_target_link(target)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
    temp_path = Path(temp_name)
    try:
        # 空临时文件先收紧 ACL，确认通过后才写入私钥明文
        restrict_private_file(temp_path)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            with contextlib.suppress(OSError):
                os.fsync(handle.fileno())
        _reject_target_link(target)
        os.replace(str(temp_path), str(target))
        if not safe_fs.is_plain_file_no_reparse(target):
            raise OSError(f"私钥写入后不是普通文件：{target}")
        if os.name == "nt":
            sid = current_user_sid()
            if not sid:
                raise OSError("无法获取当前用户 SID，无法复核私钥 ACL")
            _assert_private_acl(target, sid)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            temp_path.unlink()
        raise


def write_private_text(path: Path, text: str) -> None:
    write_private_bytes(path, text.encode("utf-8"))


def backup_private_file(path: Path) -> Path | None:
    """覆盖前把已有私钥文件备份为不重名的 .bak（同样收紧权限且拒绝链接）。"""
    source = _private_path(path)
    try:
        safe_fs.lstat_no_follow(source)
    except FileNotFoundError:
        return None
    if not safe_fs.is_plain_file_no_reparse(source):
        raise OSError(f"拒绝备份符号链接 / 重解析点或非普通文件：{source}")
    data = safe_fs.read_bounded_no_follow(source, _MAX_PRIVATE_KEY_BYTES)
    backup = source.with_name(source.name + ".bak")
    index = 1
    while True:
        try:
            safe_fs.lstat_no_follow(backup)
        except FileNotFoundError:
            break
        backup = source.with_name(f"{source.name}.bak.{index}")
        index += 1
    write_private_bytes(backup, data)
    return backup


if __name__ == "__main__":  # 便于排查当前用户 SID
    print(current_user_sid() or sys.exit(1))
