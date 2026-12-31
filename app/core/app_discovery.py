"""app_discovery.py - 发现本机大内存应用并生成可添加规则（纯逻辑 + 安全采集）。

只读扫描，不提权、不递归遍历全盘、不解析可执行文件内容、不联网：
1. 运行中 / 最近见过的进程（psutil），按进程树聚合工作集；
2. 当前用户与机器级卸载注册表 / App Paths 中的已安装程序元数据；
3. 匹配内置档案库（DEFAULT_RULES / HEAVY_APP_RULES），未命中但内存达到阈值的
   列为“自定义候选”，必须由用户明确确认后才创建 builtin=False 的规则；
4. 共享宿主（浏览器、办公通讯、网盘、游戏反作弊、容器虚拟化等）只作为
   “仅识别观测”规则加入，auto_trim_allowed 保持 False，不默认勾选自动清理。
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .app_profiles import ensure_rule_defaults, suggest_rule_from_process
from .config.app_profile_data import CATEGORY_LABELS

DISCOVERY_CACHE_VERSION = 1
DISCOVERY_CACHE_TTL_SEC = 24 * 3600
DISCOVERY_CACHE_NAME = "app_discovery_cache.json"
DEFAULT_PEAK_THRESHOLD_MB = 300.0
DEFAULT_CURRENT_THRESHOLD_MB = 200.0
MAX_RESULT_ITEMS = 200
MAX_INSTALLED_ITEMS = 600
MAX_PROCESS_ITEMS = 4000

STATUS_ADDED = "added"
STATUS_AVAILABLE = "available"
STATUS_NEEDS_CONFIRM = "needs_confirm"

SYSTEM_PROCESS_NAMES = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "memory compression",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "lsaiso.exe",
        "winlogon.exe",
        "svchost.exe",
        "explorer.exe",
        "dwm.exe",
        "taskhostw.exe",
        "taskhost.exe",
        "conhost.exe",
        "runtimebroker.exe",
        "searchindexer.exe",
        "searchhost.exe",
        "searchapp.exe",
        "textinputhost.exe",
        "widgetservice.exe",
        "widgets.exe",
        "peopleexperiencehost.exe",
        "gamebar.exe",
        "xboxgamebarwidgets.exe",
        "nvcontainer.exe",
        "nvsphelper64.exe",
        "searchprotocolhost.exe",
        "searchfilterhost.exe",
        "sihost.exe",
        "fontdrvhost.exe",
        "ctfmon.exe",
        "spoolsv.exe",
        "securityhealthservice.exe",
        "securityhealthsystray.exe",
        "audiodg.exe",
        "wudfhost.exe",
        "backgroundtaskhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "applicationframehost.exe",
        "lockapp.exe",
        "dllhost.exe",
        "wuauclt.exe",
        "msmpeng.exe",
        "nissrv.exe",
        "mpdefendercoreservice.exe",
        "ramc.exe",
    }
)
_NOISE_NAME_TOKENS = (
    "update.exe",
    "updater.exe",
    "setup.exe",
    "installer.exe",
    "uninstall.exe",
    "unins",
    "crashhandler",
    "crashpad",
    "reportuploader",
)


@dataclass
class ProcessSample:
    """单个进程的只读快照（测试可直接构造）。"""

    pid: int
    name: str
    exe: str = ""
    memory_mb: float = 0.0
    current_mb: float = 0.0
    ppid: int = 0


@dataclass
class DiscoveredApp:
    """一个可展示的发现候选。"""

    key: str
    name: str
    source: str
    category: str
    process_names: List[str]
    exe_path: str = ""
    install_location: str = ""
    publisher: str = ""
    memory_mb: float = 0.0
    current_mb: float = 0.0
    matched_profile_id: str = ""
    status: str = STATUS_NEEDS_CONFIRM
    auto_trim_allowed: bool = True
    suggested_rule: Dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    @property
    def selectable(self) -> bool:
        return self.status != STATUS_ADDED

    @property
    def default_checked(self) -> bool:
        return self.status == STATUS_AVAILABLE and self.auto_trim_allowed

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, CATEGORY_LABELS.get("other", self.category))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "source": self.source,
            "category": self.category,
            "process_names": list(self.process_names),
            "exe_path": self.exe_path,
            "install_location": self.install_location,
            "publisher": self.publisher,
            "memory_mb": round(float(self.memory_mb), 1),
            "current_mb": round(float(self.current_mb), 1),
            "matched_profile_id": self.matched_profile_id,
            "status": self.status,
            "auto_trim_allowed": bool(self.auto_trim_allowed),
            "suggested_rule": copy.deepcopy(self.suggested_rule),
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "DiscoveredApp":
        process_names = [str(v).lower() for v in raw.get("process_names", []) if str(v)]
        raw_rule = raw.get("suggested_rule")
        rule: Dict[str, Any] = copy.deepcopy(raw_rule) if isinstance(raw_rule, dict) else {}
        return cls(
            key=str(raw.get("key") or raw.get("matched_profile_id") or "unknown"),
            name=str(raw.get("name") or ""),
            source=str(raw.get("source") or "running"),
            category=str(raw.get("category") or "other"),
            process_names=process_names,
            exe_path=str(raw.get("exe_path") or ""),
            install_location=str(raw.get("install_location") or ""),
            publisher=str(raw.get("publisher") or ""),
            memory_mb=float(raw.get("memory_mb") or 0.0),
            current_mb=float(raw.get("current_mb") or 0.0),
            matched_profile_id=str(raw.get("matched_profile_id") or ""),
            status=str(raw.get("status") or STATUS_NEEDS_CONFIRM),
            auto_trim_allowed=bool(raw.get("auto_trim_allowed", True)),
            suggested_rule=copy.deepcopy(rule),
            detail=str(raw.get("detail") or ""),
        )


@dataclass
class DiscoveryScanResult:
    items: List[DiscoveredApp] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    scanned_processes: int = 0
    scanned_installed: int = 0
    elapsed_ms: int = 0
    cancelled: bool = False
    generated_at: float = 0.0
    from_cache: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": DISCOVERY_CACHE_VERSION,
            "generated_at": float(self.generated_at or time.time()),
            "scanned_processes": self.scanned_processes,
            "scanned_installed": self.scanned_installed,
            "elapsed_ms": self.elapsed_ms,
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "DiscoveryScanResult":
        if int(raw.get("version") or 0) != DISCOVERY_CACHE_VERSION:
            raise ValueError("unsupported discovery cache version")
        raw_items = raw.get("items")
        if not isinstance(raw_items, list):
            raise ValueError("invalid discovery cache")
        items: List[DiscoveredApp] = []
        for entry in raw_items[:MAX_RESULT_ITEMS]:
            if isinstance(entry, dict):
                try:
                    items.append(DiscoveredApp.from_dict(entry))
                except (TypeError, ValueError):
                    continue
        return cls(
            items=items,
            scanned_processes=int(raw.get("scanned_processes") or 0),
            scanned_installed=int(raw.get("scanned_installed") or 0),
            elapsed_ms=int(raw.get("elapsed_ms") or 0),
            generated_at=float(raw.get("generated_at") or 0.0),
        )


@dataclass
class DiscoveryAddResult:
    added: int = 0
    skipped: int = 0
    conflicts: List[str] = field(default_factory=list)


@dataclass
class InstalledApp:
    name: str
    exe_name: str = ""
    install_location: str = ""
    publisher: str = ""


_PROFILE_CACHE: Optional[Tuple[Dict[str, Any], ...]] = None


def _builtin_profiles() -> Tuple[Dict[str, Any], ...]:
    """返回归一化后的内置档案（DEFAULT_RULES 已包含 HEAVY_APP_RULES）。"""
    global _PROFILE_CACHE
    if _PROFILE_CACHE is None:
        from .config.rules import DEFAULT_RULES

        profiles: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for raw in DEFAULT_RULES:
            rule = copy.deepcopy(raw)
            ensure_rule_defaults(rule)
            rule_id = str(rule.get("id") or "")
            if rule_id and rule_id not in seen:
                seen.add(rule_id)
                profiles.append(rule)
        _PROFILE_CACHE = tuple(profiles)
    return tuple(copy.deepcopy(rule) for rule in _PROFILE_CACHE)


def builtin_profile_count() -> int:
    return len(_builtin_profiles())


def _norm(value: str) -> str:
    return str(value or "").strip().strip('"').replace("/", "\\").lower()


def _basename(value: str) -> str:
    cleaned = str(value or "").strip().strip('"')
    if not cleaned:
        return ""
    return os.path.basename(cleaned.replace("/", "\\")).lower()


def match_builtin_profile(
    process_name: str, exe_path: str = "", install_location: str = ""
) -> Optional[Dict[str, Any]]:
    """按进程名、可执行文件路径或安装目录匹配内置档案。"""
    name = _basename(process_name)
    exe = _norm(exe_path)
    install = _norm(install_location)
    if not name and exe:
        name = _basename(exe)
    if not name and not exe and not install:
        return None
    for rule in _builtin_profiles():
        names = {str(item).strip().lower() for item in rule.get("process_names", []) or []}
        if name and name in names:
            return rule
        for keyword in rule.get("exe_keywords", []) or []:
            needle = _norm(str(keyword))
            if not needle:
                continue
            if exe and needle in exe:
                return rule
            if install and needle in install:
                return rule
    return None


def _is_noise_process(name: str) -> bool:
    lower = _basename(name)
    if not lower or lower in SYSTEM_PROCESS_NAMES:
        return True
    return any(token in lower for token in _NOISE_NAME_TOKENS)


def collect_running_samples() -> List[ProcessSample]:
    """只读枚举当前进程，任何单项失败都跳过，绝不阻断整体扫描。"""
    try:
        import psutil
    except Exception:
        return []
    samples: List[ProcessSample] = []
    self_pid = os.getpid()
    self_exe = ""
    try:
        self_exe = _norm(psutil.Process(self_pid).exe())
    except Exception:
        self_exe = ""
    try:
        iterator = psutil.process_iter(["pid", "ppid", "name", "exe"])
    except Exception:
        return []
    for proc in iterator:
        try:
            if len(samples) >= MAX_PROCESS_ITEMS:
                break
            info = proc.info
            pid = int(info.get("pid") or 0)
            if pid <= 0 or pid == self_pid:
                continue
            name = _basename(str(info.get("name") or ""))
            if not name or name in SYSTEM_PROCESS_NAMES:
                continue
            exe = str(info.get("exe") or "")
            if self_exe and exe and _norm(exe) == self_exe:
                continue
            try:
                mem = proc.memory_info()
                rss_mb = float(getattr(mem, "rss", 0) or 0) / (1024.0 * 1024.0)
                peak_bytes = float(getattr(mem, "peak_wset", 0) or 0)
                peak_mb = peak_bytes / (1024.0 * 1024.0) if peak_bytes else rss_mb
            except Exception:
                rss_mb = 0.0
                peak_mb = 0.0
            samples.append(
                ProcessSample(
                    pid=pid,
                    name=name,
                    exe=exe,
                    memory_mb=max(rss_mb, peak_mb),
                    current_mb=rss_mb,
                    ppid=int(info.get("ppid") or 0),
                )
            )
        except Exception:
            continue
    return samples


def _strip_icon_path(raw: str) -> str:
    text = str(raw or "").strip().strip('"')
    if not text:
        return ""
    if "," in text:
        text = text.split(",", 1)[0].strip().strip('"')
    if text.lower().endswith(".exe"):
        return text
    return ""


def _collect_installed_windows() -> List[InstalledApp]:
    try:
        import winreg

        hklm = winreg.HKEY_LOCAL_MACHINE
        hkcu = winreg.HKEY_CURRENT_USER
        access = winreg.KEY_READ
    except Exception:
        return []

    apps: List[InstalledApp] = []
    seen: set[tuple[str, str, str]] = set()
    uninstall_paths = (
        (hklm, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (hklm, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (hkcu, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )

    def add_app(app: InstalledApp) -> None:
        key = (app.name.lower(), app.exe_name.lower(), _norm(app.install_location))
        if not app.name or key in seen or len(apps) >= MAX_INSTALLED_ITEMS:
            return
        seen.add(key)
        apps.append(app)

    def read_value(key: Any, name: str) -> str:
        try:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value or "")
        except Exception:
            return ""

    for root, subpath in uninstall_paths:
        try:
            parent = winreg.OpenKey(root, subpath, 0, access)
        except Exception:
            continue
        try:
            index = 0
            while len(apps) < MAX_INSTALLED_ITEMS:
                try:
                    child_name = winreg.EnumKey(parent, index)
                except OSError:
                    break
                index += 1
                if index > MAX_INSTALLED_ITEMS * 2:
                    break
                try:
                    child = winreg.OpenKey(parent, child_name, 0, access)
                except Exception:
                    continue
                try:
                    display = read_value(child, "DisplayName").strip()
                    if not display:
                        continue
                    if read_value(child, "SystemComponent").strip() == "1":
                        continue
                    if read_value(child, "ParentKeyName").strip():
                        continue
                    lower_name = display.lower()
                    if lower_name.startswith(("update for ", "security update", "hotfix")):
                        continue
                    icon_path = _strip_icon_path(read_value(child, "DisplayIcon"))
                    install_location = read_value(child, "InstallLocation").strip()
                    exe_name = _basename(icon_path)
                    publisher = read_value(child, "Publisher").strip()
                    add_app(
                        InstalledApp(
                            name=display,
                            exe_name=exe_name,
                            install_location=install_location,
                            publisher=publisher,
                        )
                    )
                finally:
                    with contextlib.suppress(Exception):
                        winreg.CloseKey(child)
        finally:
            with contextlib.suppress(Exception):
                winreg.CloseKey(parent)

    app_path_keys = (
        (hklm, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
        (hklm, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths"),
        (hkcu, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
    )
    for root, subpath in app_path_keys:
        try:
            parent = winreg.OpenKey(root, subpath, 0, access)
        except Exception:
            continue
        try:
            index = 0
            while len(apps) < MAX_INSTALLED_ITEMS and index < 400:
                try:
                    exe_key = winreg.EnumKey(parent, index)
                except OSError:
                    break
                index += 1
                try:
                    child = winreg.OpenKey(parent, exe_key, 0, access)
                except Exception:
                    continue
                try:
                    path = read_value(child, "").strip()
                    if not path or not path.lower().endswith(".exe"):
                        continue
                    exe_name = _basename(path)
                    if _is_noise_process(exe_name):
                        continue
                    stem = os.path.splitext(exe_key)[0]
                    add_app(
                        InstalledApp(
                            name=stem,
                            exe_name=exe_name,
                            install_location=os.path.dirname(path),
                        )
                    )
                finally:
                    with contextlib.suppress(Exception):
                        winreg.CloseKey(child)
        finally:
            with contextlib.suppress(Exception):
                winreg.CloseKey(parent)
    return apps


def collect_installed_apps() -> List[InstalledApp]:
    if sys.platform != "win32":
        return []
    try:
        return _collect_installed_windows()
    except Exception:
        return []


def aggregate_process_samples(samples: Sequence[ProcessSample]) -> List[ProcessSample]:
    """按父进程树聚合到根进程，并合并同名/同路径进程的工作集。"""
    by_pid: Dict[int, ProcessSample] = {}
    for sample in samples:
        if sample.pid > 0 and sample.name:
            by_pid.setdefault(sample.pid, sample)

    def root_of(sample: ProcessSample) -> ProcessSample:
        current = sample
        seen: set[int] = {sample.pid}
        depth = 0
        while depth < 32:
            parent = by_pid.get(current.ppid)
            if parent is None or parent.pid in seen:
                break
            parent_name = _basename(parent.name)
            if parent_name in SYSTEM_PROCESS_NAMES:
                break
            seen.add(parent.pid)
            current = parent
            depth += 1
        return current

    groups: Dict[str, ProcessSample] = {}
    for sample in by_pid.values():
        root = root_of(sample)
        key = _norm(root.exe) or _basename(root.name)
        if not key:
            continue
        existing = groups.get(key)
        if existing is None:
            groups[key] = ProcessSample(
                pid=root.pid,
                name=_basename(root.name),
                exe=root.exe,
                memory_mb=max(0.0, float(root.memory_mb)),
                current_mb=max(0.0, float(root.current_mb)),
                ppid=root.ppid,
            )
        else:
            existing.memory_mb += max(0.0, float(sample.memory_mb))
            existing.current_mb += max(0.0, float(sample.current_mb))
    return list(groups.values())


def _find_existing_rule(
    process_names: Sequence[str],
    exe_path: str,
    install_location: str,
    matched_profile_id: str,
    rules: Sequence[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """返回命中的现有规则及是否已启用；优先按档案 id 匹配。"""
    profile_id = matched_profile_id.strip().lower()
    names = {_basename(name) for name in process_names if _basename(name)}
    if profile_id:
        for rule in rules:
            if str(rule.get("id") or "").strip().lower() == profile_id:
                return rule, bool(rule.get("enabled", True))
    for rule in rules:
        rule_names = {_basename(str(v)) for v in rule.get("process_names", []) or []}
        if names & rule_names:
            return rule, bool(rule.get("enabled", True))
    haystacks = (_norm(exe_path), _norm(install_location))
    if any(haystacks):
        for rule in rules:
            for keyword in rule.get("exe_keywords", []) or []:
                needle = _norm(str(keyword))
                if needle and any(needle in hay for hay in haystacks if hay):
                    return rule, bool(rule.get("enabled", True))
    return None, False


def _rule_from_existing(rule: Dict[str, Any]) -> Dict[str, Any]:
    copy_rule = copy.deepcopy(rule)
    ensure_rule_defaults(copy_rule)
    copy_rule["auto_trim"] = False
    return copy_rule


def _existing_status(existing: Optional[Dict[str, Any]], enabled: bool, fallback: str) -> str:
    if existing is None:
        return fallback
    return STATUS_ADDED if enabled else STATUS_AVAILABLE


def _suggest_for_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    rule = copy.deepcopy(profile)
    ensure_rule_defaults(rule)
    rule["enabled"] = True
    rule["builtin"] = True
    rule["auto_trim"] = False
    return rule


def _suggest_for_custom(
    name: str,
    process_name: str,
    exe_path: str,
    existing_ids: Sequence[str],
    publisher: str = "",
) -> Dict[str, Any]:
    rule = suggest_rule_from_process(
        process_name,
        exe_path,
        existing_ids=existing_ids,
        name=name or process_name,
        category="other",
    )
    rule["enabled"] = True
    rule["builtin"] = False
    rule["auto_trim"] = False
    if publisher and not rule.get("publishers"):
        rule["publishers"] = [publisher]
    return rule


def _status_for_profile(rule: Dict[str, Any]) -> str:
    return STATUS_AVAILABLE


def scan_apps(
    config: Any,
    *,
    process_samples: Optional[Sequence[ProcessSample]] = None,
    installed_apps: Optional[Sequence[InstalledApp]] = None,
    peak_threshold_mb: float = DEFAULT_PEAK_THRESHOLD_MB,
    current_threshold_mb: float = DEFAULT_CURRENT_THRESHOLD_MB,
    max_items: int = MAX_RESULT_ITEMS,
    should_cancel: Optional[Callable[[], bool]] = None,
    now: Optional[float] = None,
) -> DiscoveryScanResult:
    """扫描本机应用并生成发现候选（不写配置、不弹窗）。"""
    started = time.perf_counter()
    cancel = should_cancel or (lambda: False)
    result = DiscoveryScanResult(generated_at=float(now if now is not None else time.time()))
    existing_rules = list(getattr(config, "rules", []) or [])
    existing_ids = sorted(
        {str(rule.get("id") or "") for rule in existing_rules if str(rule.get("id") or "")}
    )

    if process_samples is None:
        try:
            raw_samples = collect_running_samples()
        except Exception as exc:
            result.errors.append(f"process scan failed: {type(exc).__name__}")
            raw_samples = []
    else:
        raw_samples = list(process_samples)
    result.scanned_processes = len(raw_samples)
    if cancel():
        result.cancelled = True
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return result

    if installed_apps is None:
        try:
            raw_installed = collect_installed_apps()
        except Exception as exc:
            result.errors.append(f"installed scan failed: {type(exc).__name__}")
            raw_installed = []
    else:
        raw_installed = list(installed_apps)
    result.scanned_installed = len(raw_installed)
    if cancel():
        result.cancelled = True
        result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return result

    candidates: Dict[str, DiscoveredApp] = {}
    aggregated = aggregate_process_samples(raw_samples)
    for sample in aggregated:
        if cancel():
            result.cancelled = True
            break
        name = _basename(sample.name)
        if _is_noise_process(name):
            continue
        profile = match_builtin_profile(name, sample.exe)
        qualifies = (
            sample.memory_mb >= peak_threshold_mb or sample.current_mb >= current_threshold_mb
        )
        if profile is None and not qualifies:
            continue
        if profile is not None:
            profile_id = str(profile.get("id") or "")
            process_names = [str(v).lower() for v in profile.get("process_names", []) or []]
            if not process_names and name:
                process_names = [name]
            rule = _suggest_for_profile(profile)
            existing_rule, existing_enabled = _find_existing_rule(
                process_names,
                sample.exe,
                "",
                profile_id,
                existing_rules,
            )
            status = _existing_status(existing_rule, existing_enabled, STATUS_AVAILABLE)
            if existing_rule is not None and not existing_enabled:
                rule = _rule_from_existing(existing_rule)
            key = profile_id or name
            existing = candidates.get(key)
            if existing is not None:
                existing.memory_mb = max(existing.memory_mb, sample.memory_mb)
                existing.current_mb = max(existing.current_mb, sample.current_mb)
                if sample.exe and not existing.exe_path:
                    existing.exe_path = sample.exe
                if status == STATUS_ADDED:
                    existing.status = STATUS_ADDED
                continue
            candidates[key] = DiscoveredApp(
                key=key,
                name=str(profile.get("name") or name),
                source="running",
                category=str(profile.get("category") or "other"),
                process_names=process_names,
                exe_path=sample.exe,
                memory_mb=sample.memory_mb,
                current_mb=sample.current_mb,
                matched_profile_id=profile_id,
                status=status,
                auto_trim_allowed=bool(profile.get("auto_trim_allowed", True)),
                suggested_rule=rule,
                detail="running",
            )
            continue
        # 未命中内置档案：只把高内存进程列为自定义候选，且不默认勾选
        existing_rule, existing_enabled = _find_existing_rule(
            [name], sample.exe, "", "", existing_rules
        )
        status = _existing_status(existing_rule, existing_enabled, STATUS_NEEDS_CONFIRM)
        if existing_rule is not None:
            rule = _rule_from_existing(existing_rule)
        else:
            rule = _suggest_for_custom(name, name, sample.exe, existing_ids)
        candidates[name] = DiscoveredApp(
            key=name,
            name=name,
            source="running",
            category="other",
            process_names=[name],
            exe_path=sample.exe,
            memory_mb=sample.memory_mb,
            current_mb=sample.current_mb,
            status=status,
            auto_trim_allowed=True,
            suggested_rule=rule,
            detail="custom_candidate",
        )

    for installed in raw_installed:
        if cancel():
            result.cancelled = True
            break
        if not installed.name or len(candidates) >= max_items:
            continue
        profile = match_builtin_profile(installed.exe_name, "", installed.install_location)
        if profile is None:
            continue
        profile_id = str(profile.get("id") or "")
        key = profile_id or _norm(installed.exe_name) or installed.name.lower()
        process_names = [str(v).lower() for v in profile.get("process_names", []) or []]
        if not process_names and installed.exe_name:
            process_names = [_basename(installed.exe_name)]
        rule = _suggest_for_profile(profile)
        existing_rule, existing_enabled = _find_existing_rule(
            process_names,
            "",
            installed.install_location,
            profile_id,
            existing_rules,
        )
        status = _existing_status(existing_rule, existing_enabled, STATUS_AVAILABLE)
        if existing_rule is not None and not existing_enabled:
            rule = _rule_from_existing(existing_rule)
        existing = candidates.get(key)
        if existing is not None:
            existing.install_location = existing.install_location or installed.install_location
            existing.publisher = existing.publisher or installed.publisher
            if not existing.exe_path and installed.exe_name:
                existing.exe_path = installed.exe_name
            if status == STATUS_ADDED:
                existing.status = STATUS_ADDED
            continue
        candidates[key] = DiscoveredApp(
            key=key,
            name=str(profile.get("name") or installed.name),
            source="installed",
            category=str(profile.get("category") or "other"),
            process_names=process_names,
            install_location=installed.install_location,
            publisher=installed.publisher,
            matched_profile_id=profile_id,
            status=status,
            auto_trim_allowed=bool(profile.get("auto_trim_allowed", True)),
            suggested_rule=rule,
            detail="installed",
        )

    items = list(candidates.values())
    items.sort(
        key=lambda item: (
            0 if item.status != STATUS_ADDED else 1,
            -float(item.memory_mb),
            0 if item.source == "running" else 1,
            item.name.lower(),
        )
    )
    result.items = items[: max(1, int(max_items))]
    result.elapsed_ms = int((time.perf_counter() - started) * 1000)
    return result


def scan_discovery(
    config: Any,
    *,
    force: bool = False,
    use_cache: bool = True,
    save_cache: bool = True,
    now: Optional[float] = None,
    cache_ttl_sec: float = DISCOVERY_CACHE_TTL_SEC,
    should_cancel: Optional[Callable[[], bool]] = None,
    **scan_kwargs: Any,
) -> DiscoveryScanResult:
    """带 24 小时缓存的应用发现入口；缓存损坏或过期时静默重扫。"""
    if use_cache and not force:
        cached = load_cached_result(config, ttl_sec=cache_ttl_sec, now=now)
        if cached is not None:
            cached.from_cache = True
            return cached
    result = scan_apps(config, should_cancel=should_cancel, now=now, **scan_kwargs)
    if save_cache and not result.cancelled:
        save_cached_result(config, result)
    return result


def discovery_cache_path(config: Any) -> Path:
    path = getattr(config, "path", None)
    if path is not None:
        try:
            return Path(path).with_name(DISCOVERY_CACHE_NAME)
        except Exception:
            pass
    return Path(DISCOVERY_CACHE_NAME)


def load_cached_result(
    config: Any,
    *,
    ttl_sec: float = DISCOVERY_CACHE_TTL_SEC,
    now: Optional[float] = None,
) -> Optional[DiscoveryScanResult]:
    from . import safe_json

    path = discovery_cache_path(config)
    try:
        raw, error = safe_json.load_json_file(path, max_bytes=2 * 1024 * 1024, max_depth=12)
        if error or not isinstance(raw, dict):
            return None
        current = float(now if now is not None else time.time())
        generated = float(raw.get("generated_at") or 0.0)
        if generated <= 0 or current - generated > ttl_sec or current < generated - 300:
            return None
        result = DiscoveryScanResult.from_dict(raw)
        result.generated_at = generated
        return result
    except Exception:
        return None


def save_cached_result(config: Any, result: DiscoveryScanResult) -> bool:
    path = discovery_cache_path(config)
    if not result.generated_at:
        result.generated_at = time.time()
    try:
        payload = json.dumps(result.to_dict(), ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > 2 * 1024 * 1024:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def clear_discovery_cache(config: Any) -> bool:
    try:
        discovery_cache_path(config).unlink(missing_ok=True)
        return True
    except Exception:
        return False


def add_selected_discoveries(config: Any, selected: Iterable[DiscoveredApp]) -> DiscoveryAddResult:
    """批量添加已确认的候选规则；冲突项跳过并返回原因，写盘只发生一次。"""
    from .rule_conflict import find_conflicts

    outcome = DiscoveryAddResult()
    existing = list(getattr(config, "rules", []) or [])
    existing_by_id = {str(rule.get("id") or ""): rule for rule in existing}
    existing_ids = set(existing_by_id)
    existing_names = {
        _basename(str(name)) for rule in existing for name in (rule.get("process_names", []) or [])
    }
    to_add: List[Dict[str, Any]] = []
    staged_ids = set(existing_ids)
    for item in selected:
        if item.status == STATUS_ADDED:
            outcome.skipped += 1
            continue
        rule = copy.deepcopy(item.suggested_rule)
        if not rule:
            outcome.skipped += 1
            continue
        rule_id = str(rule.get("id") or "")
        existing_rule = existing_by_id.get(rule_id)
        if existing_rule is not None:
            if not bool(existing_rule.get("enabled", True)):
                if config.update_rule(rule_id, {"enabled": True}):
                    outcome.added += 1
                    existing_rule["enabled"] = True
                else:
                    outcome.skipped += 1
            else:
                outcome.skipped += 1
            continue
        rule["enabled"] = True
        rule["auto_trim"] = False
        rule["auto_trim_allowed"] = bool(item.auto_trim_allowed)
        ensure_rule_defaults(rule)
        names = [_basename(str(name)) for name in rule.get("process_names", []) or []]
        if not rule_id or rule_id in staged_ids:
            outcome.skipped += 1
            continue
        if any(name in existing_names for name in names):
            outcome.skipped += 1
            conflicts = find_conflicts(rule, existing + to_add)
            if conflicts:
                outcome.conflicts.append(f"{item.name}: {conflicts[0].text}")
            else:
                outcome.conflicts.append(f"{item.name}: 进程名重叠（{'、'.join(names)}）")
            continue
        conflicts = find_conflicts(rule, existing + to_add)
        if conflicts:
            outcome.skipped += 1
            outcome.conflicts.append(f"{item.name}: {conflicts[0].text}")
            continue
        staged_ids.add(rule_id)
        existing_names.update(name for name in names if name)
        to_add.append(rule)
    if to_add:
        added = int(config.add_rules(to_add))
        outcome.added += added
        if added < len(to_add):
            outcome.skipped += len(to_add) - added
    return outcome
