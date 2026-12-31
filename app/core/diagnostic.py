"""diagnostic.py - 一键诊断包：把排查需要的东西装进一个 zip。

为什么需要：
  出问题时分散在三处——设置（config.json）、日志（logs\\）、扫描结果（只能现扫）。
  让用户逐个找路径既慢又容易漏，还常把整份配置（含用户名路径）直接贴出来。
  这里统一收集，并在打包时把家目录、用户名、计算机名替换成占位符。

原则：
  - 只读，不改任何现有文件；
  - 不含任何密钥（本程序本来也不存），但仍按「可能外发」的标准脱敏；
  - 打不出来就抛 `DiagnosticError`，由 UI / CLI 原样显示，不静默成功。
"""

from __future__ import annotations

import contextlib
import functools
import getpass
import io
import json
import os
import platform
import re
import socket
import stat
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from ..log import get_logger
from . import datadir, i18n, safe_fs
from .config import APP_NAME, APP_VERSION, CONFIG_VERSION, Config
from .safe_json import load_json_file
from .scan_export import csv_text, rows_from_statuses
from .scanner import AgentScanner

logger = get_logger("diagnostic")

# 日志只取尾部：整份日志可能几 MB，诊断包不该变成体积问题
LOG_TAIL_LINES = 400
# 有界尾部读取（AP112）：与现场快照同一口径，拒绝过大源文件与链接 / 重解析点
MAX_LOG_TAIL_BYTES = 64 * 1024
MAX_LOG_SOURCE_BYTES = 16 * 1024 * 1024
# 命令行里可能携带令牌：只脱敏「值」，保留选项名便于排查
_SECRET_OPTION_RE = re.compile(
    r"(?i)(--?(?:access[-_]?token|api[-_]?key|apikey|token|password|passwd|pwd|"
    r"secret|authorization|auth|key|cookie)(?:\s*[=:]\s*|\s+))"
    r"(\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
# 以下为 0.46.0 审查 R5 补充：命令行里的常见非「--选项」形态。
# 认证 / Cookie 头：curl -H "Authorization: Bearer ..." 等；只脱敏到引号或行尾。
_HEADER_SECRET_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)"
    r"\s*[:=]\s*([^\r\n\"']+)"
)
# URL 查询串：?token=...&api_key=...（保留到 & 为止，不吞后续参数）。
_URL_SECRET_RE = re.compile(
    r"(?i)([?&;](?:access_token|api_key|apikey|token|key|secret|password|passwd|sig|signature)=)"
    r"([^&\s\"']+)"
)
# 认证方案：单独的 Bearer / Basic 凭据（头部场景已由上面先处理）。
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/=-]{8,})")
# 环境变量赋值：FOO_TOKEN=... / MY_API_KEY=... / PASSWORD=...。
_ENV_SECRET_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|"
    r"PRIVATE_?KEY|CLIENT_SECRET|AUTH)[A-Z0-9_]*\s*=\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s\"'&]+)"
)


class DiagnosticError(Exception):
    """收集或写包失败。"""


def default_name() -> str:
    return time.strftime("RamC-diag-%Y%m%d-%H%M%S.zip")


@functools.lru_cache(maxsize=1)
def _sensitive_tokens() -> Tuple[Tuple[str, str], ...]:
    """要替换的原文 → 占位符；取不到就不替换，绝不让空串参与 replace。

    结果在一次进程生命周期内稳定（家目录 / 用户名 / 主机名不会运行时变化），
    缓存后打包诊断时 1700+ 次 redact 不再重复调用 Path.home/getpass/socket。
    """
    rows: List[Tuple[str, str]] = []
    try:
        home = str(Path.home())
        if home:
            rows.append((home, "<HOME>"))
            rows.append((home.replace("\\", "/"), "<HOME>"))
    except OSError:
        pass
    try:
        user = getpass.getuser()
        if user and len(user) >= 3:
            rows.append((user, "<USER>"))
    except (OSError, KeyError):
        pass
    try:
        computer = socket.gethostname()
        if computer and len(computer) >= 3:
            rows.append((computer, "<COMPUTER>"))
    except OSError:
        pass
    # 长的先替换：家目录里包含用户名，先换家目录才不会剩下半截路径
    rows.sort(key=lambda item: -len(item[0]))
    return tuple(rows)


@functools.lru_cache(maxsize=1)
def _platform_summary() -> str:
    return f"Python {platform.python_version()} · {platform.platform()}"


def redact(text: str) -> str:
    for raw, placeholder in _sensitive_tokens():
        text = text.replace(raw, placeholder)
    text = _HEADER_SECRET_RE.sub(r"\1: <REDACTED>", text)
    text = _URL_SECRET_RE.sub(r"\1<REDACTED>", text)
    text = _BEARER_RE.sub(r"\1 <REDACTED>", text)
    text = _SECRET_OPTION_RE.sub(r"\1<REDACTED>", text)
    return _ENV_SECRET_RE.sub(r"\1<REDACTED>", text)


def _redact_obj(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_obj(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_obj(item) for key, item in value.items()}
    return value


def _summary(config: Config, statuses: List[Any], scan_ms: float, timings: Any) -> str:
    from .memory import is_admin

    lines = [
        f"{APP_NAME} {APP_VERSION}",
        i18n.tr(
            "配置版本 {version} · 规则 {rules} 条（启用 {enabled}）",
            version=CONFIG_VERSION,
            rules=len(config.rules),
            enabled=len(config.enabled_rules()),
        ),
        _platform_summary(),
        i18n.tr("管理员权限：{value}", value=i18n.tr("是" if is_admin() else "否")),
        i18n.tr(
            "数据目录覆盖：{value}",
            value=datadir.override() or i18n.tr("无（默认布局）"),
        ),
        "",
        i18n.tr("路径："),
    ]
    for label, path in datadir.describe():
        lines.append(f"  {i18n.tr(label)}: {path}")
    lines.extend(
        [
            "",
            i18n.tr(
                "扫描：{ms} ms · 进程 {processes} 个 · 命中 {matched} 个 · 运行中 Agent {running} 个",
                ms=f"{scan_ms:.0f}",
                processes=getattr(timings, "processes", 0),
                matched=getattr(timings, "matched_processes", 0),
                running=sum(1 for status in statuses if status.running),
            ),
            i18n.tr("阶段耗时（ms）："),
        ]
    )
    if timings is not None:
        data = timings.to_dict()
        cache = data.get("cache") or {}
        lines.append(
            "  "
            + i18n.tr(
                "缓存：{entries} 条 / 上限 {max} · 本轮淘汰 {removed}",
                entries=cache.get("entries", 0),
                max=cache.get("max", 0),
                removed=cache.get("removed", 0),
            )
        )
        for name, value in (data.get("stages") or {}).items():
            lines.append(f"  {name}: {value}")
    return redact("\n".join(lines))


def _tail_log(limit: int = LOG_TAIL_LINES) -> str:
    """有界读取日志尾部：不跟随链接 / 重解析点，不把整份日志读进内存。"""
    count = max(0, int(limit))
    if count == 0:
        return ""
    path = datadir.log_dir() / "ramc.log"
    fd = -1
    try:
        candidate = safe_fs.absolute_local_path(path)
        fd = safe_fs.open_no_follow(candidate, os.O_RDONLY)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return i18n.tr("（读取日志失败：日志不是普通文件）")
        if info.st_size > MAX_LOG_SOURCE_BYTES:
            return i18n.tr(
                "（读取日志失败：日志文件过大（{size} B，上限 {limit} B））",
                size=info.st_size,
                limit=MAX_LOG_SOURCE_BYTES,
            )
        offset = max(0, int(info.st_size) - MAX_LOG_TAIL_BYTES)
        os.lseek(fd, offset, os.SEEK_SET)
        remaining = MAX_LOG_TAIL_BYTES
        chunks: List[bytes] = []
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except FileNotFoundError:
        return i18n.tr("（没有日志文件）")
    except (OSError, ValueError) as exc:
        return i18n.tr("（读取日志失败：{exc}）", exc=exc)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
    text = raw.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-count:])


def _trend_report(config: Config) -> Optional[dict]:
    """趋势库摘要 + 当前泄漏嫌疑（v0.51.0）：只读，不存在库时返回 None 不写文件。"""
    raw = str(getattr(config, "trend_path", "") or "")
    if not raw:
        return None
    path = Path(raw)
    if not safe_fs.is_plain_file_no_reparse(path):
        return None
    from . import insights
    from .trend_store import TrendStore, clamp_retention

    store = TrendStore(
        str(path),
        retention_days=clamp_retention(config.get("monitor.trend_retention_days", 14)),
        read_only=True,
    )
    try:
        stats = store.stats()
        now = time.time()
        suspects = insights.detect_leaks(
            store.agent_buckets(now - insights.LEAK_WINDOW_SEC, insights.LEAK_BUCKET_SEC), now
        )
    finally:
        store.close()
    return {
        "stats": stats.as_dict(),
        "trend_enabled": bool(config.get("monitor.trend_enabled", True)),
        "leak_suspects": [item.as_dict() for item in suspects],
    }


@dataclass(frozen=True)
class PreviewItem:
    """AP158：诊断包导出前预览条目；name 与实际 zip 成员名完全一致。"""

    name: str
    title: str
    description: str
    contains_paths: bool = False
    default_include: bool = True


_PREVIEW_SPECS: Sequence[Tuple[str, str, str, bool, bool]] = (
    (
        "summary.txt",
        "环境与摘要",
        "版本、系统、数据目录路径与扫描耗时；路径 / 用户名已脱敏",
        True,
        True,
    ),
    ("doctor.json", "自检结论", "程序自检项与修复建议；已脱敏", True, True),
    ("config.json", "配置", "当前配置（含规则开关与路径设置）；已脱敏", True, True),
    ("rules.json", "规则", "受管应用规则与档案字段；已脱敏", True, True),
    ("scan.csv", "扫描结果", "打包时的进程扫描明细（进程名、路径、内存）；已脱敏", True, True),
    ("history.csv", "清理历史", "本地清理记录与释放量；已脱敏", True, True),
    ("settles.json", "60 秒回读", "回读结果与有效回落数据；已脱敏", True, True),
    ("peaks.json", "内存峰值", "本地峰值记录；已脱敏", True, True),
    ("trend.json", "趋势摘要", "趋势库行数统计与泄漏嫌疑；已脱敏", False, False),
    ("session.json", "本次启动", "本次运行会话信息；已脱敏", False, True),
    ("last_crash.json", "上次崩溃", "上次异常退出现场；已脱敏", True, True),
    ("logs/ramc.log", "日志尾部", "最近 400 行日志；用户名、路径与密钥参数已脱敏", True, True),
    ("README.txt", "说明文件", "诊断包内容与脱敏边界说明", False, False),
)


def preview_items(
    config: Optional[Config] = None,
    target: Optional[Path] = None,
    scan: bool = True,
    log_tail: int = LOG_TAIL_LINES,
) -> List[PreviewItem]:
    """列出导出前预览项；与实际写入 zip 的成员同源。"""
    _ = (config, target, log_tail)
    items: List[PreviewItem] = []
    for name, title, description, contains_paths, default_include in _PREVIEW_SPECS:
        if name == "scan.csv" and not scan:
            # 明确不扫描时 build_pack 不会生成 scan.csv，预览也不应列出来。
            continue
        items.append(
            PreviewItem(
                name=name,
                title=i18n.tr(title),
                description=i18n.tr(description),
                contains_paths=contains_paths,
                default_include=bool(default_include and (scan if name == "scan.csv" else True)),
            )
        )
    return items


def build_pack(
    config: Config,
    target: Optional[Path] = None,
    scan: bool = True,
    log_tail: int = LOG_TAIL_LINES,
    include: Optional[Iterable[str]] = None,
) -> Path:
    """收集并写出诊断 zip；返回最终路径。

    AP158：`include` 为 None 时保持旧行为写入全部成员；传入成员名集合时只写
    勾选成员（由导出前预览对话框提供），保证预览与实际包内容一致。
    """
    selected: Optional[set[str]] = None
    if include is not None:
        selected = {str(name) for name in include if str(name).strip()}

    def want(name: str) -> bool:
        return selected is None or name in selected

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if target is None:
        target = datadir.local_root() / f"RamC-diag-{stamp}.zip"
    else:
        target = Path(target).expanduser()
        if target.suffix.lower() != ".zip":
            target = target / f"RamC-diag-{stamp}.zip"

    statuses: List[Any] = []
    scan_ms = 0.0
    timings: Any = None
    scan_ok = True
    if scan:
        try:
            scanner = AgentScanner(config)
            statuses = scanner.scan(config.enabled_rules())
            scan_ms = scanner.last_scan_ms
            timings = scanner.last_timings
        except Exception as exc:  # noqa: BLE001 - 扫描失败也要出包，只是缺 scan.csv
            logger.warning("诊断包扫描失败: %s", exc)
            scan_ok = False

    # 自检结论：让维护者拿到包就能看到「程序自己怎么判断的」
    from .doctor import collect as doctor_collect
    from .doctor import report as doctor_report

    doctor_checks = doctor_collect(config, statuses, scan_ok=scan_ok, scan_ms=scan_ms)

    try:
        # 先在内存构造 zip，再经 safe_fs 原子写入；避免直接 ZipFile(target)
        # 跟随用户可预置的符号链接 / 重解析点或覆盖特殊文件。
        target = safe_fs.absolute_local_path(target)
        from . import scene_snapshot

        try:
            scene_snapshot._validate_target_path(target)
            scene_snapshot._check_elevated_target_access(target)
        except scene_snapshot.SnapshotError as exc:
            raise DiagnosticError(i18n.tr("写诊断包失败：{exc}", exc=exc)) from exc
        safe_fs.ensure_plain_dir(target.parent)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
            if want("summary.txt"):
                bundle.writestr("summary.txt", _summary(config, statuses, scan_ms, timings))

            if want("doctor.json"):
                bundle.writestr(
                    "doctor.json",
                    json.dumps(
                        _redact_obj(doctor_report(doctor_checks)),
                        ensure_ascii=False,
                        indent=2,
                    ),
                )

            if want("config.json"):
                data = _redact_obj(config.data)
                bundle.writestr("config.json", json.dumps(data, ensure_ascii=False, indent=2))

            rules = Path(config.rules_path)
            if want("rules.json") and safe_fs.is_plain_file_no_reparse(rules):
                rules_raw, rules_error = load_json_file(
                    rules, max_bytes=2 * 1024 * 1024, max_depth=16
                )
                if not rules_error:
                    bundle.writestr(
                        "rules.json",
                        json.dumps(
                            _redact_obj(rules_raw),
                            ensure_ascii=False,
                            indent=2,
                        ),
                    )

            if scan and scan_ok and want("scan.csv"):
                # 即使没有识别到受管进程，也写一份只有表头的 CSV：预览勾选了它就一定
                # 能在包里找到，而不是「看起来勾了、实际缺文件」。
                rows = rows_from_statuses(statuses) if statuses else []
                safe_rows = [
                    {
                        key: redact(value) if isinstance(value, str) else value
                        for key, value in row.items()
                    }
                    for row in rows
                ]
                bundle.writestr("scan.csv", csv_text(safe_rows))

            history = config.history()
            if history and want("history.csv"):
                from .history_store import history_csv

                bundle.writestr("history.csv", history_csv(_redact_obj(history)))

            settles = config.settle_store.load()
            if settles and want("settles.json"):
                bundle.writestr(
                    "settles.json",
                    json.dumps(_redact_obj({"records": settles}), ensure_ascii=False, indent=2),
                )

            peaks = Path(config.peaks_path)
            if want("peaks.json") and safe_fs.is_plain_file_no_reparse(peaks):
                peaks_raw, peaks_error = load_json_file(
                    peaks, max_bytes=2 * 1024 * 1024, max_depth=8
                )
                if not peaks_error:
                    bundle.writestr(
                        "peaks.json",
                        json.dumps(_redact_obj(peaks_raw), ensure_ascii=False, indent=2),
                    )

            trend = _trend_report(config) if want("trend.json") else None
            if trend is not None:
                with contextlib.suppress(TypeError, ValueError):
                    bundle.writestr(
                        "trend.json",
                        json.dumps(_redact_obj(trend), ensure_ascii=False, indent=2),
                    )

            # 崩溃现场：session.json 是本次启动，last_crash.json 是上次异常退出。
            # 两者都可能包含用户名路径，写入前按同一套规则脱敏。
            for session_name in ("session.json", "last_crash.json"):
                if not want(session_name):
                    continue
                session_path = datadir.local_root() / session_name
                if not safe_fs.is_plain_file_no_reparse(session_path):
                    continue
                session_raw, session_error = load_json_file(
                    session_path, max_bytes=256 * 1024, max_depth=8
                )
                if not session_error:
                    bundle.writestr(
                        session_name,
                        json.dumps(
                            _redact_obj(session_raw),
                            ensure_ascii=False,
                            indent=2,
                        ),
                    )

            if want("logs/ramc.log"):
                bundle.writestr(
                    "logs/ramc.log",
                    redact(_tail_log(log_tail)[-200_000:]),
                )
            if want("README.txt"):
                bundle.writestr(
                    "README.txt",
                    i18n.tr(
                        "本包用于排查问题：summary.txt 是环境与路径，doctor.json 是程序自检结论，"
                    )
                    + "\n"
                    + i18n.tr(
                        "trend.json 是内存趋势库的行数统计与当前泄漏嫌疑（只在有趋势库时出现），"
                    )
                    + "\n"
                    + i18n.tr("config.json / rules.json /")
                    + "\n"
                    + i18n.tr(
                        "history.csv / settles.json / session.json / last_crash.json 已脱敏，"
                    )
                    + "\n"
                    + i18n.tr("scan.csv 是打包时的扫描结果（用户名与路径已脱敏，命令行里的")
                    + "\n"
                    + i18n.tr("token / password / key 等敏感参数、Authorization / Cookie 头、")
                    + "\n"
                    + i18n.tr("URL 查询参数与 Bearer / Basic 凭据已替换为 <REDACTED>），")
                    + "\n"
                    + i18n.tr("logs 只保留尾部（同样脱敏）。脱敏为尽力而为，命令行中的特殊格式")
                    + "\n"
                    + i18n.tr(
                        "或位置参数密钥无法保证识别，外发前请自行检查一遍。可直接发给维护者。"
                    )
                    + "\n",
                )
        safe_fs.write_new_atomic_no_follow(target, buffer.getvalue(), mode=0o600)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise DiagnosticError(i18n.tr("写诊断包失败：{exc}", exc=exc)) from exc
    return target


def pack_members(path: Path) -> List[str]:
    """测试与排查用：列出包内文件名。"""
    with zipfile.ZipFile(path) as bundle:
        return bundle.namelist()
