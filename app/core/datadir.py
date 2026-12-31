"""datadir.py - 数据目录的唯一解析入口。

默认布局（和安装版一致）：

    %APPDATA%\\RamC\\config.json      设置（漫游）
    %APPDATA%\\RamC\\rules.json       规则外置文件
    %LOCALAPPDATA%\\RamC\\history.jsonl  清理历史（可再生，不漫游）
    %LOCALAPPDATA%\\RamC\\peaks.json     会话峰值
    %LOCALAPPDATA%\\RamC\\settles.json  清理后 60 秒回读结果
    %LOCALAPPDATA%\\RamC\\trend.db      按分钟的内存趋势（v0.51.0）
    %LOCALAPPDATA%\\RamC\\notifications.json 通知中心记录（v0.55.0）
    %LOCALAPPDATA%\\RamC\\startup.json 启动项禁用清单（v0.56.0）
    %LOCALAPPDATA%\\RamC\\startup_disabled\\ 被禁用但仍保留的启动文件夹文件（v0.56.0）
    %LOCALAPPDATA%\\RamC\\eco.json      省内存模式账本（v0.53.0）
    %LOCALAPPDATA%\\RamC\\session.json   本次运行标记（正常退出删除）
    %LOCALAPPDATA%\\RamC\\last_crash.json 上次异常退出标记
    %LOCALAPPDATA%\\RamC\\logs\\        日志
    %ProgramData%\\RamC\\policy.json    企业策略只读层（v0.59.0，不由本程序写入）

便携 / 测试场景可以把全部数据收进一个目录：

    RamC.exe --data-dir D:\\Portable\\RamC
    RAMC_DATA_DIR=D:\\Portable\\RamC

两者同时存在时命令行优先。目录一旦覆盖，所有文件（含日志、历史、峰值、
规则、备份）都落到该目录下，U 盘拔走后本机不留痕迹。

为什么单独抽一层：路径原先散落在 config/store、rules_store、history_store、
peaks、log 五个模块里各自读环境变量；加 `--data-dir` 时如果逐处打补丁，
很容易漏掉日志或峰值，导致「改了一半」。这里只做纯路径计算，不碰 Qt，
也不在导入时创建目录。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
from pathlib import Path
from typing import List, Optional, Tuple

APP_FOLDER = "RamC"
ENV_VAR = "RAMC_DATA_DIR"
POLICY_ENV_VAR = "RAMC_POLICY_FILE"

_override: Optional[Path] = None
_policy_override: Optional[Path] = None


def _validated_env_root(name: str, fallback: str = "") -> Path:
    """AP109：读取环境变量根路径并校验为本地盘绝对路径，非法时回退。

    只接受 ``safe_fs.absolute_local_path`` 认可的值（拒绝 UNC、设备命名空间、
    ADS、相对路径与控制字符）；环境变量被篡改时不会把数据 / 策略目录导向远程
    或非法位置。``fallback`` 应为可信的本地绝对路径（Known Folder 或固定常量）。
    """
    from . import safe_fs

    raw = os.environ.get(name, "")
    for candidate in (raw, fallback):
        if not candidate:
            continue
        try:
            return safe_fs.absolute_local_path(candidate)
        except (OSError, ValueError, safe_fs.SafePathError):
            continue
    raise ValueError(f"无法解析受信的本地根目录：{name}")


def _known_folder_text(folder: str, fallback: str) -> str:
    """Known Folder 优先，失败返回静态本地回退路径文本。"""
    try:
        from . import safe_fs

        return str(safe_fs.known_folder_path(folder))
    except (OSError, ValueError):
        return fallback


def _normalize(value: object) -> Optional[Path]:
    text = str(value or "").strip().strip('"')
    if not text:
        return None
    # 统一规范成绝对路径：相对路径会被子进程 / 提权实例 / 自启项按不同工作目录解析，
    # 导致「同一个 --data-dir 实际落到不同目录」。先展开环境变量与 ~，再绝对化。
    expanded = os.path.expandvars(text)
    return Path(os.path.abspath(os.path.expanduser(expanded)))


def normalize_path(value: object) -> Optional[Path]:
    """公开的规范化入口；供提权参数改写等场景复用。"""
    return _normalize(value)


def cli_args() -> List[str]:
    """把当前数据目录覆盖转换成可追加到自启 / 守护 / 重启命令行的参数。"""
    custom = override()
    if custom is None:
        return []
    return ["--data-dir", str(custom)]


def is_under_user_profile(path: Optional[Path] = None) -> bool:
    """路径是否位于当前用户 Profile 下；用于提权前判断数据目录是否可信。

    只做启发式判断（不查 ACL）：不在用户目录下的便携目录仍可能是用户自己的
    U 盘或 D 盘目录，所以调用方只应作为提示，而不是直接拒绝启动。
    """
    target = Path(path) if path is not None else override()
    if target is None:
        return True
    candidates: List[Path] = []
    with contextlib.suppress(OSError):
        candidates.append(Path.home())
    for env_name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        value = os.environ.get(env_name)
        if value:
            try:
                from . import safe_fs

                candidates.append(safe_fs.absolute_local_path(value))
            except (OSError, ValueError, safe_fs.SafePathError):
                continue
    norm_target = os.path.normcase(os.path.normpath(os.path.abspath(str(target))))
    for base in candidates:
        try:
            norm_base = os.path.normcase(os.path.normpath(os.path.abspath(str(base))))
            if os.path.commonpath([norm_target, norm_base]) == norm_base:
                return True
        except ValueError:
            continue
    return False


def set_override(value: object) -> Optional[Path]:
    """设置数据目录（命令行 `--data-dir`）；返回规范化后的路径。"""
    global _override
    _override = _normalize(value)
    return _override


def clear_override() -> None:
    """恢复默认布局；主要给测试用，避免进程内互相污染。"""
    global _override
    _override = None


def set_policy_override(value: object) -> Optional[Path]:
    """指定策略文件路径（CLI `--policy-file`，也用于本地预览 / 测试）。"""
    global _policy_override
    _policy_override = _normalize(value)
    return _policy_override


def clear_policy_override() -> None:
    """恢复默认企业策略路径（ProgramData / 环境变量）。"""
    global _policy_override
    _policy_override = None


def machine_program_data_root() -> Path:
    """受信任的 ProgramData 根目录：优先 Known Folder，不信任可被改写的环境变量。"""
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(32768)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            # CSIDL_COMMON_APPDATA = 0x0023
            if shell32.SHGetFolderPathW(None, 0x0023, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except OSError:
            pass
    return _validated_env_root("PROGRAMDATA", r"C:\ProgramData")


def machine_policy_path() -> Path:
    """机器级企业策略固定位置（真实运行期只读这一个位置）。"""
    return machine_program_data_root() / APP_FOLDER / "policy.json"


def policy_trust_path() -> Path:
    """机器级策略管理员公钥信任表位置（与策略文件同目录，仅管理员可写）。"""
    return machine_policy_path().with_name("policy_trust.json")


def organization_rule_pack_trust_path() -> Path:
    """组织级规则包受信公钥表（与机器策略同目录，仅管理员可写）。"""
    return machine_policy_path().with_name("rule_pack_trust.json")


def machine_update_root() -> Path:
    """AP103：提权更新实例唯一允许使用的机器级更新根目录。"""
    return machine_policy_path().parent / "updates"


def machine_update_trust_path() -> Path:
    """AP103：提权更新实例唯一允许使用的机器级更新公钥信任表。"""
    return machine_policy_path().with_name("update_trust.json")


def rule_pack_audit_path() -> Path:
    """规则包分发审计日志（当前用户级，最多保留最近若干条）。"""
    return roaming_root() / "rule_pack_audit.json"


def runtime_policy_path() -> Path:
    """运行期生效的策略路径：只认机器级位置或显式只读命令设置的覆盖。

    环境变量 RAMC_POLICY_FILE 不再参与运行期解析，避免普通用户用
    一个不存在的文件让 ProgramData 机器策略整份失效；`--policy-file` 也只在
    CLI 只读校验 / 状态命令里通过 set_policy_override 设置。
    """
    if _policy_override is not None:
        return _policy_override
    return machine_policy_path()


def policy_path() -> Path:
    """企业策略文件位置：机器策略存在时永远优先；否则兼容命令行 / 环境变量 / 旧路径。

    注释（v0.67.0 安全加固）：真实运行期的 Config 使用 runtime_policy_path()，
    本函数保留 override / RAMC_POLICY_FILE / PROGRAMDATA 环境变量，只给
    CLI 只读命令、本地预览和测试使用，不再作为执行路径的权威解析。
    """
    machine = machine_policy_path()
    if os.path.lexists(machine):
        return machine
    if _policy_override is not None:
        return _policy_override
    env_value = os.environ.get(POLICY_ENV_VAR, "")
    if env_value.strip().strip('"'):
        resolved = _normalize(env_value)
        if resolved is not None:
            return resolved
    base = _validated_env_root("PROGRAMDATA", r"C:\ProgramData")
    return base / APP_FOLDER / "policy.json"


def override() -> Optional[Path]:
    """当前生效的数据目录：命令行 > 环境变量 > None（走默认布局）。"""
    if _override is not None:
        return _override
    env_value = os.environ.get(ENV_VAR, "")
    if not env_value.strip().strip('"'):
        return None
    # 环境变量场景也做同样的绝对化；缓存到 _override 会影响 clear_override 语义，
    # 所以这里每次规范化即可（开销只有一次字符串处理与 abspath）。
    return _normalize(env_value)


def is_portable() -> bool:
    return override() is not None


def roaming_root() -> Path:
    """设置与规则文件所在目录。"""
    custom = override()
    if custom is not None:
        return custom
    fallback = _known_folder_text("RoamingAppData", str(Path.home() / "AppData" / "Roaming"))
    base = _validated_env_root("APPDATA", fallback)
    return base / APP_FOLDER


def local_root() -> Path:
    """历史、峰值与日志所在目录。"""
    custom = override()
    if custom is not None:
        return custom
    fallback = _known_folder_text("LocalAppData", str(Path.home() / "AppData" / "Local"))
    base = _validated_env_root("LOCALAPPDATA", fallback)
    return base / APP_FOLDER


def config_path() -> Path:
    return roaming_root() / "config.json"


def rules_path() -> Path:
    return roaming_root() / "rules.json"


def history_path() -> Path:
    return local_root() / "history.jsonl"


def peaks_path() -> Path:
    return local_root() / "peaks.json"


def settle_path() -> Path:
    """清理后 60 秒的回读结果：和峰值一样是可再生的本地观测。"""
    return local_root() / "settles.json"


def trend_path() -> Path:
    """按分钟聚合的内存趋势库（v0.51.0）：和峰值、回读一样是可再生的本地观测。"""
    return local_root() / "trend.db"


def eco_path() -> Path:
    """省内存模式账本（v0.53.0）：记录被降过调度的进程，用于恢复与清理。"""
    return local_root() / "eco.json"


def notifications_path() -> Path:
    """应用内通知中心记录（v0.55.0）：可再生的本地通知历史与未读状态。"""
    return local_root() / "notifications.json"


def startup_path() -> Path:
    """启动项自管清单（v0.56.0）：记录被移到禁用区的启动文件夹条目。"""
    return local_root() / "startup.json"


def disk_state_path() -> Path:
    """磁盘清理状态（v0.68.0 / AP85）：最近一次磁盘清理释放量与可选提醒记录。"""
    return local_root() / "disk_state.json"


def startup_disabled_dir() -> Path:
    """启动文件夹禁用区（v0.56.0）：不删除原文件，恢复时移回原目录。"""
    return local_root() / "startup_disabled"


def log_dir() -> Path:
    return local_root() / "logs"


def describe() -> List[Tuple[str, str]]:
    """返回 [(说明, 路径)]，供 `--paths` 与帮助页展示。"""
    rows: List[Tuple[str, str]] = []
    custom = override()
    if custom is not None:
        rows.append(("数据目录", str(custom)))
    rows.extend(
        [
            ("设置", str(config_path())),
            ("规则", str(rules_path())),
            ("清理历史", str(history_path())),
            ("会话峰值", str(peaks_path())),
            ("回读结果", str(settle_path())),
            ("内存趋势", str(trend_path())),
            ("省内存账本", str(eco_path())),
            ("通知记录", str(notifications_path())),
            ("启动项记录", str(startup_path())),
            ("磁盘清理记录", str(disk_state_path())),
            ("规则包信任公钥", str(roaming_root() / "rule_pack_trust.json")),
            ("组织级规则包信任公钥", str(organization_rule_pack_trust_path())),
            ("规则包分发审计", str(rule_pack_audit_path())),
            ("企业策略", str(policy_path())),
            ("企业策略公钥信任表", str(policy_trust_path())),
            ("会话标记", str(local_root() / "session.json")),
            ("上次崩溃", str(local_root() / "last_crash.json")),
            ("日志", str(log_dir())),
        ]
    )
    return rows
