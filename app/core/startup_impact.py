"""startup_impact.py - 启动项影响评估（v0.68.0，AP84）。

只读统计启动项当前运行进程的内存占位（可得时）和开机后启动延迟；
启动耗时仅在外部提供可靠数据时采用。根据来源、保护状态与采样结果
给出「建议禁用 / 建议保留」及原因，绝不自动修改任何系统启动项，
也不执行扫描到的命令行。

设计要点：
  - 进程采样通过 psutil 只读枚举；失败时降级为「未采样」，不会误报禁用。
  - 命令行仅做静态路径提取，不启动进程、不解析快捷方式目标。
  - 系统级 / 所有用户启动项、登录任务、系统安全组件、本程序自启项
    始终建议保留，避免把系统关键项误标成可禁用。
  - 只有当前用户级、可切换且已启用的条目，在测得高内存（≥100 MB）
    或外部提供的高启动耗时（≥3000 ms）时才给出「建议禁用」。
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

RECOMMEND_DISABLE = "disable"
RECOMMEND_KEEP = "keep"

REASON_HIGH_MEMORY = "high_memory"
REASON_SLOW_STARTUP = "slow_startup"
REASON_LOW_IMPACT = "low_impact"
REASON_ALREADY_DISABLED = "already_disabled"
REASON_SYSTEM_SOURCE = "system_source"
REASON_SYSTEM_COMPONENT = "system_component"
REASON_PROTECTED = "protected"
REASON_READONLY_TASK = "readonly_task"
REASON_NOT_RUNNING = "not_running"
REASON_UNSUPPORTED_COMMAND = "unsupported_command"
REASON_NO_SAMPLE = "no_sample"

# 现有来源常量在此处按字符串复刻，避免与 startup_items 循环导入。
_SYSTEM_SOURCES = frozenset({"run_hklm", "run_hklm32", "folder_common"})
_TASK_SOURCE = "logon_task"

MEMORY_HIGH_MB = 100.0
STARTUP_SLOW_MS = 3000.0

# 即使用户级启动项也默认建议保留的系统 / 安全组件（按名称去 .exe 后比较）。
SYSTEM_COMPONENT_NAMES = frozenset(
    {
        "securityhealth",
        "securityhealthsystray",
        "windows security notification icon",
        "windowsdefender",
        "ctfmon",
        "windows input experience",
    }
)

_EXECUTABLE_RE = re.compile(
    r"^(.+?\.(?:exe|com|bat|cmd|lnk))(?=\s|$)", re.IGNORECASE
)
_DIRECT_EXE_SUFFIXES = frozenset({".exe", ".com"})


@dataclass(frozen=True)
class ProcessSample:
    """只读进程采样；memory_mb 为当前工作集（RSS）占位。"""

    pid: int
    name: str
    exe: str = ""
    memory_mb: Optional[float] = None
    create_time: Optional[float] = None


@dataclass(frozen=True)
class StartupImpact:
    """单个启动项的影响评估结果。"""

    item_id: str
    recommendation: str
    reason_code: str
    memory_mb: Optional[float] = None
    startup_ms: Optional[float] = None
    boot_delay_s: Optional[float] = None
    pids: Tuple[int, ...] = ()

    @property
    def recommended_disable(self) -> bool:
        return self.recommendation == RECOMMEND_DISABLE


ProcessProvider = Callable[[], Sequence[ProcessSample]]
BootTimeProvider = Callable[[], Optional[float]]
StartupTimeProvider = Callable[[Any], Optional[float]]


def default_process_samples() -> List[ProcessSample]:
    """只读枚举当前进程；任何单进程 / 整体失败都降级为空列表。"""
    try:
        import psutil
    except Exception:  # noqa: BLE001 - 缺少依赖时仅退化为未采样
        return []
    samples: List[ProcessSample] = []
    try:
        iterator = psutil.process_iter(
            attrs=["pid", "name", "exe", "create_time", "memory_info"],
            ad_value=None,
        )
    except Exception:  # noqa: BLE001
        return []
    for proc in iterator:
        try:
            info = proc.info
            raw_pid = info.get("pid")
            if raw_pid is None:
                continue
            memory_info = info.get("memory_info")
            rss = getattr(memory_info, "rss", None) if memory_info else None
            memory_mb = (
                round(float(rss) / (1024.0 * 1024.0), 1)
                if rss is not None
                else None
            )
            create_time = info.get("create_time")
            samples.append(
                ProcessSample(
                    pid=int(raw_pid),
                    name=str(info.get("name") or ""),
                    exe=str(info.get("exe") or ""),
                    memory_mb=memory_mb,
                    create_time=(
                        float(create_time)
                        if isinstance(create_time, (int, float))
                        and math.isfinite(float(create_time))
                        else None
                    ),
                )
            )
        except Exception:  # noqa: BLE001 - 进程可能随时退出或无权限
            continue
    return samples


def default_boot_time() -> Optional[float]:
    """返回系统开机时间戳；失败返回 None。"""
    try:
        import psutil

        value = float(psutil.boot_time())
        return value if math.isfinite(value) and value > 0 else None
    except Exception:  # noqa: BLE001
        return None


def extract_executable(command: str) -> str:
    """静态提取命令行中的可执行路径，不执行命令。

    支持带引号路径、不带引号但含空格的 .exe/.com/.bat/.cmd/.lnk 路径；
    提取失败时返回首个空白分词（随后会因扩展名不受支持而不采样）。
    """
    text = (command or "").strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        raw = text[1:end] if end != -1 else text[1:]
    else:
        first = text.split()[0]
        first_leaf = Path(first).suffix.casefold()
        has_path_hint = any(sep in first for sep in ("\\", "/")) or ":" in first
        if first_leaf in _DIRECT_EXE_SUFFIXES or first_leaf in {
            ".bat", ".cmd", ".lnk"
        } or not has_path_hint:
            # 「cmd /c ...」这类命令只取首词，避免把参数里的 demo.exe 当路径。
            raw = first
        else:
            match = _EXECUTABLE_RE.match(text)
            raw = match.group(1) if match else first
    raw = raw.strip().strip('"')
    if not raw:
        return ""
    return os.path.expandvars(raw)


def _normalize_path(value: str) -> str:
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(value)))
    except (OSError, ValueError):
        return os.path.normcase(value)


def _match_samples(
    command: str, samples: Sequence[ProcessSample]
) -> Tuple[str, List[ProcessSample]]:
    """返回 (匹配状态, 进程列表)；状态为 ok / unsupported / no_match。"""
    path = extract_executable(command)
    if not path or "%" in path:
        return "unsupported", []
    try:
        leaf = Path(path).name.casefold()
        suffix = Path(path).suffix.casefold()
    except (OSError, ValueError):
        return "unsupported", []
    if suffix not in _DIRECT_EXE_SUFFIXES:
        return "unsupported", []

    has_dir = bool(os.path.dirname(path))
    target = _normalize_path(path) if has_dir else ""
    exact: List[ProcessSample] = []
    fallback: List[ProcessSample] = []
    for sample in samples:
        sample_exe = (sample.exe or "").strip()
        sample_name = (sample.name or "").strip().casefold()
        sample_leaf = (
            Path(sample_exe).name.casefold()
            if sample_exe
            else sample_name
        )
        if not sample_leaf:
            continue
        if has_dir and sample_exe:
            if _normalize_path(sample_exe) == target:
                exact.append(sample)
            continue
        if sample_leaf == leaf and (not has_dir or not sample_exe):
            # 仅当启动项只写了文件名，或进程 exe 不可读（权限受限）时按文件名兜底。
            fallback.append(sample)
    matched = exact or fallback
    return ("ok" if matched else "no_match"), matched


def _is_system_component(name: str) -> bool:
    base = (name or "").strip().casefold()
    if base.endswith(".exe"):
        base = base[:-4]
    return base in SYSTEM_COMPONENT_NAMES


def _sanitize_ms(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _assess_item(
    item: Any,
    sample_status: str,
    matched: Sequence[ProcessSample],
    boot_time: Optional[float],
    startup_ms: Optional[float],
) -> StartupImpact:
    memory_values = [
        float(sample.memory_mb)
        for sample in matched
        if sample.memory_mb is not None and math.isfinite(float(sample.memory_mb))
    ]
    memory_mb = round(sum(memory_values), 1) if memory_values else None
    create_times = [
        float(sample.create_time)
        for sample in matched
        if sample.create_time is not None
        and math.isfinite(float(sample.create_time))
    ]
    boot_delay_s: Optional[float] = None
    if boot_time is not None and math.isfinite(boot_time) and create_times:
        delay = min(create_times) - float(boot_time)
        if math.isfinite(delay) and delay >= 0:
            boot_delay_s = round(delay, 1)
    pids = tuple(sorted({int(sample.pid) for sample in matched}))

    def impact(
        recommendation: str, reason: str
    ) -> StartupImpact:
        return StartupImpact(
            item_id=str(item.id),
            recommendation=recommendation,
            reason_code=reason,
            memory_mb=memory_mb,
            startup_ms=startup_ms,
            boot_delay_s=boot_delay_s,
            pids=pids,
        )

    if not item.can_toggle:
        if item.source == _TASK_SOURCE:
            return impact(RECOMMEND_KEEP, REASON_READONLY_TASK)
        return impact(RECOMMEND_KEEP, REASON_PROTECTED)
    if not item.enabled:
        return impact(RECOMMEND_KEEP, REASON_ALREADY_DISABLED)
    if item.source in _SYSTEM_SOURCES or item.source == _TASK_SOURCE:
        return impact(RECOMMEND_KEEP, REASON_SYSTEM_SOURCE)
    if _is_system_component(item.name):
        return impact(RECOMMEND_KEEP, REASON_SYSTEM_COMPONENT)

    # 以下只针对当前用户级、可切换且已启用的启动项。
    if memory_mb is not None and memory_mb >= MEMORY_HIGH_MB:
        return impact(RECOMMEND_DISABLE, REASON_HIGH_MEMORY)
    if startup_ms is not None and startup_ms >= STARTUP_SLOW_MS:
        return impact(RECOMMEND_DISABLE, REASON_SLOW_STARTUP)
    if sample_status == "unsupported":
        return impact(RECOMMEND_KEEP, REASON_UNSUPPORTED_COMMAND)
    if sample_status == "provider_error":
        return impact(RECOMMEND_KEEP, REASON_NO_SAMPLE)
    if memory_mb is not None or startup_ms is not None:
        return impact(RECOMMEND_KEEP, REASON_LOW_IMPACT)
    if sample_status == "no_match":
        return impact(RECOMMEND_KEEP, REASON_NOT_RUNNING)
    return impact(RECOMMEND_KEEP, REASON_NO_SAMPLE)


def collect_startup_impact(
    items: Iterable[Any],
    *,
    process_provider: Optional[ProcessProvider] = None,
    boot_time_provider: Optional[BootTimeProvider] = None,
    startup_time_provider: Optional[StartupTimeProvider] = None,
) -> Dict[str, StartupImpact]:
    """为全部启动项生成只读影响评估；任何采样失败都不会抛出异常。"""
    item_list = list(items)
    provider_error = False
    samples: List[ProcessSample] = []
    try:
        raw = (
            process_provider()
            if process_provider is not None
            else default_process_samples()
        )
        samples = [sample for sample in (raw or []) if isinstance(sample, ProcessSample)]
    except Exception:  # noqa: BLE001 - 采样失败降级为未采样
        provider_error = True
        samples = []

    boot_time: Optional[float] = None
    try:
        raw_boot = (
            boot_time_provider()
            if boot_time_provider is not None
            else default_boot_time()
        )
        if isinstance(raw_boot, (int, float)) and math.isfinite(float(raw_boot)):
            boot_time = float(raw_boot)
    except Exception:  # noqa: BLE001
        boot_time = None

    impacts: Dict[str, StartupImpact] = {}
    for item in item_list:
        sample_status: str
        matched: List[ProcessSample]
        if provider_error:
            sample_status, matched = "provider_error", []
        else:
            sample_status, matched = _match_samples(item.command, samples)
        startup_ms: Optional[float] = None
        if startup_time_provider is not None:
            try:
                startup_ms = _sanitize_ms(startup_time_provider(item))
            except Exception:  # noqa: BLE001 - 外部耗时数据失败按未采样
                startup_ms = None
        impacts[str(item.id)] = _assess_item(
            item, sample_status, matched, boot_time, startup_ms
        )
    return impacts