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
import getpass
import json
import os
import platform
import re
import socket
import stat
import time
import zipfile
from pathlib import Path
from typing import Any, List, Optional, Tuple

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


def _sensitive_tokens() -> List[Tuple[str, str]]:
    """要替换的原文 → 占位符；取不到就不替换，绝不让空串参与 replace。"""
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
    return rows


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
        f"Python {platform.python_version()} · {platform.platform()}",
        i18n.tr(
            "管理员权限：{value}", value=i18n.tr("是" if is_admin() else "否")
        ),
        i18n.tr(
            "数据目录覆盖：{value}",
            value=datadir.override() or i18n.tr("无（默认布局）"),
        ),
        "",
        i18n.tr("路径："),
    ]
    for label, path in datadir.describe():
        lines.append(f"  {i18n.tr(label)}: {path}")
    lines.extend([
        "",
        i18n.tr(
            "扫描：{ms} ms · 进程 {processes} 个 · 命中 {matched} 个 · 运行中 Agent {running} 个",
            ms=f"{scan_ms:.0f}",
            processes=getattr(timings, "processes", 0),
            matched=getattr(timings, "matched_processes", 0),
            running=sum(1 for status in statuses if status.running),
        ),
        i18n.tr("阶段耗时（ms）："),
    ])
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
    if not path.is_file():
        return None
    from . import insights
    from .trend_store import TrendStore, clamp_retention

    store = TrendStore(
        str(path),
        retention_days=clamp_retention(config.get("monitor.trend_retention_days", 14)),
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


def build_pack(
    config: Config,
    target: Optional[Path] = None,
    scan: bool = True,
    log_tail: int = LOG_TAIL_LINES,
) -> Path:
    """收集并写出诊断 zip；返回最终路径。"""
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
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("summary.txt", _summary(config, statuses, scan_ms, timings))

            bundle.writestr(
                "doctor.json",
                json.dumps(_redact_obj(doctor_report(doctor_checks)),
                           ensure_ascii=False, indent=2),
            )

            data = _redact_obj(config.data)
            bundle.writestr(
                "config.json", json.dumps(data, ensure_ascii=False, indent=2)
            )

            rules = Path(config.rules_path)
            if rules.exists():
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

            if statuses:
                rows = rows_from_statuses(statuses)
                safe_rows = [
                    {
                        key: redact(value) if isinstance(value, str) else value
                        for key, value in row.items()
                    }
                    for row in rows
                ]
                bundle.writestr("scan.csv", csv_text(safe_rows))

            history = config.history()
            if history:
                from .history_store import history_csv

                bundle.writestr("history.csv", history_csv(_redact_obj(history)))

            settles = config.settle_store.load()
            if settles:
                bundle.writestr(
                    "settles.json",
                    json.dumps(
                        _redact_obj({"records": settles}), ensure_ascii=False, indent=2
                    ),
                )

            peaks = Path(config.peaks_path)
            if peaks.exists():
                peaks_raw, peaks_error = load_json_file(
                    peaks, max_bytes=2 * 1024 * 1024, max_depth=8
                )
                if not peaks_error:
                    bundle.writestr(
                        "peaks.json",
                        json.dumps(_redact_obj(peaks_raw),
                                   ensure_ascii=False, indent=2),
                    )

            trend = _trend_report(config)
            if trend is not None:
                with contextlib.suppress(TypeError, ValueError):
                    bundle.writestr(
                        "trend.json",
                        json.dumps(_redact_obj(trend), ensure_ascii=False, indent=2),
                    )

            # 崩溃现场：session.json 是本次启动，last_crash.json 是上次异常退出。
            # 两者都可能包含用户名路径，写入前按同一套规则脱敏。
            for session_name in ("session.json", "last_crash.json"):
                session_path = datadir.local_root() / session_name
                if not session_path.exists():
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

            bundle.writestr(
                "logs/ramc.log",
                redact(_tail_log(log_tail)[-200_000:]),
            )
            bundle.writestr(
                "README.txt",
                i18n.tr("本包用于排查问题：summary.txt 是环境与路径，doctor.json 是程序自检结论，")
                + "\n"
                + i18n.tr("trend.json 是内存趋势库的行数统计与当前泄漏嫌疑（只在有趋势库时出现），")
                + "\n"
                + i18n.tr("config.json / rules.json /")
                + "\n"
                + i18n.tr("history.csv / settles.json / session.json / last_crash.json 已脱敏，")
                + "\n"
                + i18n.tr("scan.csv 是打包时的扫描结果（用户名与路径已脱敏，命令行里的")
                + "\n"
                + i18n.tr("token / password / key 等敏感参数、Authorization / Cookie 头、")
                + "\n"
                + i18n.tr("URL 查询参数与 Bearer / Basic 凭据已替换为 <REDACTED>），")
                + "\n"
                + i18n.tr("logs 只保留尾部（同样脱敏）。脱敏为尽力而为，命令行中的特殊格式")
                + "\n"
                + i18n.tr("或位置参数密钥无法保证识别，外发前请自行检查一遍。可直接发给维护者。")
                + "\n",
            )
    except (OSError, zipfile.BadZipFile) as exc:
        raise DiagnosticError(i18n.tr("写诊断包失败：{exc}", exc=exc)) from exc
    return target


def pack_members(path: Path) -> List[str]:
    """测试与排查用：列出包内文件名。"""
    with zipfile.ZipFile(path) as bundle:
        return bundle.namelist()
