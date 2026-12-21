"""release_sbom.py - 生成本地可复现的 RamC SBOM（AP95 / AP98）。

输出：
  docs/SBOM.json                CycloneDX 1.5 兼容字段（Python 组件 + 构建目录二进制组件）
  docs/SBOM.md                  人类可读清单（含二进制组件与漏洞扫描边界）
  docs/VULNERABILITY_REPORT.md  本地漏洞报告结论；未提供报告时明确写“未执行本次漏洞库查询”

特性：
  - 完全离线、确定性排序，不访问网络；
  - `--dist` 可选解析 `dist/RamC/`（或单文件 exe），列出 bootloader、
    Python 运行时、Qt 运行时 / 插件、VC++ 运行时与 OpenSSL 等关键二进制及 SHA-256；
  - 无法可靠取得版本的二进制明确写 `unknown` 并附原因，不伪造版本号；
  - `--vuln-report` 可读取本地 `pip-audit -f json` 导出文件生成漏洞结论；未提供时
    明确声明未执行查询，不伪造“0 漏洞”；
  - `--check` 校验 SBOM.json / SBOM.md / VULNERABILITY_REPORT.md 是否最新。

用法：
  python tools/release_sbom.py
  python tools/release_sbom.py --dist dist/RamC --vuln-report pip-audit.json
  python tools/release_sbom.py --check
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.lock"

# 逻辑与 app.core.console.ensure_utf8_stdio 相同；工具脚本不依赖 app 包也能单独运行。
for _stream in (sys.stdout, sys.stderr):
    if _stream is None:
        continue
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is None:
        continue
    try:
        if bool(getattr(_stream, "isatty", lambda: False)()):
            _reconfigure(errors="replace")
        else:
            _reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

# SBOM 面向发布目标平台生成，不记录生成机的 Python 补丁号 / Windows 版本，
# 否则本地与 CI 生成结果不同，`--check` 在换机器后会误报“已过期”。
_TARGET_PYTHON = "3.13"
_TARGET_PLATFORM = "Windows amd64"

_RUNTIME = {"psutil", "pyside6_essentials", "shiboken6", "pywin32", "colorama"}
_BUILD = {
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "pefile",
    "altgraph",
    "setuptools",
    "packaging",
}
_DEV = {
    "pytest",
    "pytest-qt",
    "ruff",
    "mypy",
    "mypy-extensions",
    "types-psutil",
    "pluggy",
    "iniconfig",
    "pathspec",
    "librt",
    "pygments",
    "pillow",
    "typing_extensions",
    "ast_serialize",
    "pywin32-ctypes",
    "cryptography",
    "cffi",
    "pycparser",
}

_LINE_RE = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)\s*\\?$")
_HASH_RE = re.compile(r"--hash=sha256:([0-9a-fA-F]{64})")
_PYTHON_DLL_RE = re.compile(r"^python(\d)(\d+)\.dll$", re.IGNORECASE)
_VC_RUNTIME_RE = re.compile(
    r"^(?:vcruntime140(?:_1)?|msvcp140(?:_[12])?|ucrtbase)\.dll$",
    re.IGNORECASE,
)
_SYSTEM_RUNTIME_RE = re.compile(
    r"^(?:libcrypto-3(?:-x64)?|libssl-3(?:-x64)?|libffi-\d+|sqlite3)\.dll$",
    re.IGNORECASE,
)
_PYWINTYPES_RE = re.compile(r"^pywintypes(\d+)\.dll$", re.IGNORECASE)
_BINARY_SKIPPED_NOTE = (
    "api-ms-win-* API-set 存根、Qt 翻译与 *.pyd 扩展模块未逐文件列出；"
    "Python 扩展来源由锁定 wheel 组件记录"
)
_SINGLE_EXE_NOTE = "单文件包仅记录 exe 本身（PyInstaller bootloader + 应用），未展开内嵌组件"
_NO_DIST_NOTE = "未提供 --dist 且未找到 dist/RamC 或 dist/RamC.exe"
_VULN_NOT_RUN_NOTE = (
    "此次 SBOM 生成未提供 --vuln-report 本地报告，因此未执行漏洞库查询，"
    "不声明“0 漏洞”；tools/release_sbom.py 本身不联网"
)
_BINARY_CATEGORIES = (
    "bootloader",
    "python-runtime",
    "qt-runtime",
    "vc-runtime",
    "system-runtime",
)


def parse_lock(path: Path = LOCK) -> list[dict[str, str]]:
    """解析锁定文件中 name/version/sha256；保持文件顺序。"""
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE_RE.match(line)
        if match and "--hash" not in line:
            current = {
                "name": match.group(1),
                "version": match.group(2),
                "sha256": "",
            }
            entries.append(current)
            continue
        hash_match = _HASH_RE.search(line)
        if hash_match and current is not None and not current["sha256"]:
            current["sha256"] = hash_match.group(1).lower()
    return entries


def classify(name: str) -> str:
    lowered = name.lower()
    if lowered in _RUNTIME:
        return "runtime"
    if lowered in _BUILD:
        return "build"
    if lowered in _DEV:
        return "dev"
    return "other"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_regular_file(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not path.is_symlink()


def _regular_files(root: Path) -> list[Path]:
    """递归列出普通文件；不跟随链接 / 重解析点，结果按相对路径排序。"""
    found: list[Path] = []
    if root.is_file():
        return [root] if _is_regular_file(root) else []
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        # 不进入链接目录
        dirs[:] = sorted(
            name for name in dirs if not (here / name).is_symlink()
        )
        for name in sorted(files):
            candidate = here / name
            if _is_regular_file(candidate):
                found.append(candidate)
    found.sort(key=lambda item: item.relative_to(root).as_posix().lower())
    return found


def _pe_version(path: Path) -> str:
    """从 PE 版本资源取 ProductVersion / FileVersion；失败返回空字符串。"""
    try:
        import pefile
    except Exception:
        return ""
    try:
        pe = pefile.PE(str(path), fast_load=True)
    except Exception:
        return ""
    try:
        with contextlib.suppress(Exception):
            pe.parse_data_directories(
                directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
            )
        info = getattr(pe, "FileInfo", None) or []
        for group in info:
            for entry in group if isinstance(group, list) else []:
                for table in getattr(entry, "StringTable", []) or []:
                    values = getattr(table, "entries", {}) or {}
                    for key in (b"ProductVersion", b"FileVersion"):
                        raw = values.get(key)
                        if raw:
                            text = raw.decode("utf-8", "ignore").strip()
                            if text and not text.startswith("0.0.0"):
                                return text
        fixed = getattr(pe, "VS_FIXEDFILEINFO", None) or []
        if fixed:
            item = fixed[0]
            ms = int(item.FileVersionMS)
            ls = int(item.FileVersionLS)
            parts = (
                (ms >> 16) & 0xFFFF,
                ms & 0xFFFF,
                (ls >> 16) & 0xFFFF,
                ls & 0xFFFF,
            )
            text = ".".join(str(part) for part in parts)
            if text != "0.0.0.0":
                return text
    except Exception:
        return ""
    finally:
        with contextlib.suppress(Exception):
            pe.close()
    return ""


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return path.name


def default_dist_path() -> Path | None:
    """默认优先目录版 dist/RamC，其次单文件 dist/RamC.exe。"""
    directory = ROOT / "dist" / "RamC"
    if directory.is_dir():
        return directory
    single = ROOT / "dist" / "RamC.exe"
    if single.is_file():
        return single
    return None


def _lock_versions(lock_path: Path) -> dict[str, str]:
    return {entry["name"].lower(): entry["version"] for entry in parse_lock(lock_path)}


def _classify_binary(relative: str, name: str) -> tuple[str, str] | None:
    """返回 (category, type)；不纳入清单的文件返回 None。"""
    lowered_rel = relative.lower()
    lowered_name = name.lower()
    if "/" not in lowered_rel and lowered_name.endswith(".exe"):
        return "bootloader", "application"
    if _VC_RUNTIME_RE.match(name):
        return "vc-runtime", "library"
    if _PYTHON_DLL_RE.match(name) or lowered_name == "python3.dll":
        return "python-runtime", "library"
    if lowered_name == "base_library.zip":
        return "python-runtime", "library"
    if _PYWINTYPES_RE.match(name):
        return "python-runtime", "library"
    if "/pyside6/" in f"/{lowered_rel}" and lowered_name.endswith(".dll"):
        return "qt-runtime", "library"
    if "/shiboken6/" in f"/{lowered_rel}" and lowered_name.endswith(".dll"):
        return "qt-runtime", "library"
    if _SYSTEM_RUNTIME_RE.match(name):
        return "system-runtime", "library"
    return None


def _binary_version(
    category: str,
    name: str,
    path: Path,
    lock_versions: dict[str, str],
    python_runtime_version: str,
    app_version: str,
) -> tuple[str, str, str]:
    """返回 (version, version_source, note)。无法可靠取版本时 version=unknown。"""
    if category == "bootloader":
        return app_version, "application-version", ""
    lowered_name = name.lower()
    if category == "qt-runtime":
        if "/shiboken6/" in path.as_posix().lower():
            version = lock_versions.get("shiboken6", "")
            if version:
                return version, "lockfile:shiboken6", ""
        version = lock_versions.get("pyside6_essentials", "")
        if version:
            return version, "lockfile:pyside6_essentials", ""
        return "unknown", "unknown", "锁定文件中缺少 PySide6_Essentials 版本"
    if category == "python-runtime":
        if _PYWINTYPES_RE.match(name):
            version = _pe_version(path)
            if version:
                return version, "pe-string", ""
            version = lock_versions.get("pywin32", "")
            if version:
                return version, "lockfile:pywin32", ""
            return "unknown", "unknown", "PE 版本资源缺失，锁定文件也未记录 pywin32"
        if lowered_name == "base_library.zip":
            if python_runtime_version and python_runtime_version != "unknown":
                return (
                    python_runtime_version,
                    "same-as-python-runtime",
                    "",
                )
            return "unknown", "unknown", "压缩包无版本元数据，且未解析到 Python 运行时版本"
        version = _pe_version(path)
        if version:
            return version, "pe-string", ""
        match = _PYTHON_DLL_RE.match(name)
        if match:
            return f"{match.group(1)}.{match.group(2)}", "filename", ""
        if lowered_name == "python3.dll" and python_runtime_version:
            return python_runtime_version, "same-as-python-runtime", ""
        return "unknown", "unknown", "PE 版本资源缺失，文件名也不含完整版本"
    version = _pe_version(path)
    if version:
        return version, "pe-string", ""
    return "unknown", "unknown", "PE 版本资源缺失或无法解析；未伪造版本号"


def collect_binary_components(
    dist_path: Path | None,
    app_version: str,
    lock_versions: dict[str, str],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]], str]:
    """枚举构建目录二进制。

    返回 (components, properties, scope)：
      components 已按类别 / 名称 / 路径确定性排序并按 (name, version, sha256) 去重；
      properties 为追加到元数据的 (name, value) 列表；
      scope 为 none / single-file / directory:<显示路径>。
    """
    if dist_path is None:
        return [], [
            ("ramc:binary-scope", "none"),
            ("ramc:binary-skipped", _NO_DIST_NOTE),
        ], "none"
    if not dist_path.exists():
        raise FileNotFoundError(f"构建目录或文件不存在：{dist_path}")
    display = _display_path(dist_path)
    raw_items: list[tuple[Path, str, str, str, str]] = []
    if dist_path.is_file():
        if not _is_regular_file(dist_path):
            raise ValueError(f"构建产物不是普通文件：{dist_path}")
        classified = _classify_binary(dist_path.name, dist_path.name)
        if classified is None:
            raise ValueError(f"无法识别单文件构建产物：{dist_path.name}")
        raw_items.append((dist_path, dist_path.name, classified[0], classified[1], dist_path.name))
        properties = [
            ("ramc:binary-scope", f"single-file:{display}"),
            ("ramc:binary-skipped", _SINGLE_EXE_NOTE),
        ]
        scope = f"single-file:{display}"
    else:
        for path in _regular_files(dist_path):
            relative = path.relative_to(dist_path).as_posix()
            classified = _classify_binary(relative, path.name)
            if classified is None:
                continue
            raw_items.append((path, relative, classified[0], classified[1], path.name))
        properties = [
            ("ramc:binary-scope", f"directory:{display}"),
            ("ramc:binary-skipped", _BINARY_SKIPPED_NOTE),
        ]
        scope = f"directory:{display}"

    # 先解析 Python 运行时版本（供 python3.dll / base_library.zip 复用）
    python_runtime_version = "unknown"
    for path, _relative, category, _type, name in raw_items:
        if category == "python-runtime" and _PYTHON_DLL_RE.match(name):
            version = _pe_version(path)
            if not version:
                match = _PYTHON_DLL_RE.match(name)
                if match:
                    version = f"{match.group(1)}.{match.group(2)}"
            python_runtime_version = version or "unknown"
            break

    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for path, relative, category, component_type, name in raw_items:
        digest = _sha256_file(path)
        version, source, note = _binary_version(
            category,
            name,
            path,
            lock_versions,
            python_runtime_version,
            app_version,
        )
        key = (name.lower(), version, digest)
        if key in merged:
            merged[key]["paths"].append(relative)
            continue
        merged[key] = {
            "name": name,
            "version": version,
            "category": category,
            "type": component_type,
            "sha256": digest,
            "paths": [relative],
            "version_source": source,
            "version_note": note,
        }

    category_order = {name: index for index, name in enumerate(_BINARY_CATEGORIES)}

    def sort_key(item: dict[str, Any]) -> tuple[int, str, str, str]:
        return (
            category_order.get(str(item["category"]), 99),
            str(item["name"]).lower(),
            str(item["paths"][0]).lower(),
            str(item["sha256"]),
        )

    components: list[dict[str, Any]] = []
    for item in sorted(merged.values(), key=sort_key):
        name = str(item["name"])
        version = str(item["version"])
        relative = str(item["paths"][0])
        digest = str(item["sha256"])
        purl = (
            f"pkg:generic/ramc-binary/{quote(name.lower())}@{quote(version)}"
            f"?path={quote(relative)}&sha256={digest[:12]}"
        )
        properties_list = [
            {"name": "ramc:category", "value": str(item["category"])},
            {"name": "ramc:binary-path", "value": relative},
            {"name": "ramc:version-source", "value": str(item["version_source"])},
        ]
        extra_paths = [str(path) for path in item["paths"][1:]]
        if extra_paths:
            properties_list.append(
                {"name": "ramc:binary-duplicate-paths", "value": ", ".join(extra_paths)}
            )
        if item["version"] == "unknown" and item["version_note"]:
            properties_list.append(
                {"name": "ramc:version-note", "value": str(item["version_note"])}
            )
        if str(item["category"]) == "bootloader":
            bootloader_version = lock_versions.get("pyinstaller", "")
            if bootloader_version:
                properties_list.append(
                    {"name": "ramc:bootloader-version", "value": bootloader_version}
                )
            properties_list.append(
                {
                    "name": "ramc:bootloader-note",
                    "value": "PyInstaller bootloader 与应用入口；文件版本取应用版本",
                }
            )
        component: dict[str, Any] = {
            "type": str(item["type"]),
            "bom-ref": purl,
            "name": name,
            "version": version,
            "purl": purl,
            "scope": "required",
            "hashes": [{"alg": "SHA-256", "content": digest}],
            "properties": properties_list,
        }
        components.append(component)
    return components, properties, scope


def load_vulnerability_findings(
    report_path: Path,
) -> tuple[list[dict[str, str]], str]:
    """读取本地 pip-audit JSON 导出并规范化；不联网、不伪造结论。"""
    if not _is_regular_file(report_path):
        raise ValueError(f"漏洞报告不是普通文件：{report_path}")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from app.core.safe_json import load_json_file

    data, error = load_json_file(report_path, max_bytes=16 * 1024 * 1024)
    if error:
        raise ValueError(f"漏洞报告无法解析：{error}")
    dependencies: Any
    if isinstance(data, list):
        dependencies = data
    elif isinstance(data, dict):
        dependencies = data.get("dependencies")
    else:
        dependencies = None
    if not isinstance(dependencies, list):
        raise ValueError("漏洞报告不是 pip-audit JSON（应为依赖数组或含 dependencies 的对象）")
    findings: list[dict[str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            continue
        package = str(dependency.get("name", "") or "")
        version = str(dependency.get("version", "") or "")
        vulns = dependency.get("vulns")
        if not isinstance(vulns, list):
            continue
        for vuln in vulns:
            if not isinstance(vuln, dict):
                continue
            vuln_id = str(vuln.get("id", "") or "")
            fixes = vuln.get("fix_versions")
            if isinstance(fixes, list):
                fix_text = ", ".join(str(item) for item in fixes if str(item))
            else:
                fix_text = str(fixes) if fixes else ""
            key = (package.lower(), version, vuln_id, fix_text)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                {
                    "package": package,
                    "version": version,
                    "id": vuln_id,
                    "fix": fix_text or "—",
                }
            )
    findings.sort(
        key=lambda item: (
            item["package"].lower(),
            item["id"].lower(),
            item["version"],
            item["fix"].lower(),
        )
    )
    return findings, report_path.name


def _metadata_property(sbom: dict[str, Any], name: str) -> str:
    for prop in sbom.get("metadata", {}).get("properties", []):
        if prop.get("name") == name:
            return str(prop.get("value", ""))
    return ""


def build_sbom(
    version: str,
    lock_path: Path = LOCK,
    *,
    dist_path: Path | None = None,
    vuln_report: Path | None = None,
) -> dict[str, Any]:
    entries = parse_lock(lock_path)
    lock_versions = {entry["name"].lower(): entry["version"] for entry in entries}
    components: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda item: (item["name"].lower(), item["version"])):
        component: dict[str, Any] = {
            "type": "library",
            "bom-ref": f"pkg:pypi/{entry['name'].lower()}@{entry['version']}",
            "name": entry["name"],
            "version": entry["version"],
            "purl": f"pkg:pypi/{entry['name'].lower()}@{entry['version']}",
            "scope": "required" if classify(entry["name"]) in {"runtime", "build"} else "optional",
            "properties": [
                {"name": "ramc:category", "value": classify(entry["name"])}
            ],
        }
        if entry["sha256"]:
            component["hashes"] = [{"alg": "SHA-256", "content": entry["sha256"]}]
        components.append(component)

    findings: list[dict[str, str]] = []
    vuln_source = ""
    if vuln_report is not None:
        findings, vuln_source = load_vulnerability_findings(vuln_report)

    binary_components, binary_properties, binary_scope = collect_binary_components(
        dist_path, version, lock_versions
    )
    components.extend(binary_components)

    metadata_properties: list[dict[str, str]] = [
        {"name": "ramc:lockfile", "value": lock_path.name},
        {"name": "ramc:python", "value": _TARGET_PYTHON},
        {"name": "ramc:platform", "value": _TARGET_PLATFORM},
        {
            "name": "ramc:note",
            "value": "离线由锁定文件与本地构建目录生成；未联网查询漏洞库",
        },
        {"name": "ramc:binary-scope", "value": binary_scope},
    ]
    for prop_name, prop_value in binary_properties:
        if prop_name == "ramc:binary-scope":
            continue
        metadata_properties.append({"name": prop_name, "value": prop_value})
    metadata_properties.extend(
        [
            {
                "name": "ramc:vulnerability-scan",
                "value": "local_report" if vuln_report is not None else "not_run",
            },
            {
                "name": "ramc:vulnerability-report",
                "value": "VULNERABILITY_REPORT.md",
            },
            {
                "name": "ramc:vulnerability-findings",
                "value": str(len(findings)) if vuln_report is not None else "not_run",
            },
            {
                "name": "ramc:vulnerability-source",
                "value": vuln_source or "未提供本地报告",
            },
            {
                "name": "ramc:vulnerability-boundary",
                "value": (
                    "仅代表所读取本地报告输入时的结论，未联网复核漏洞库"
                    if vuln_report is not None
                    else _VULN_NOT_RUN_NOTE
                ),
            },
        ]
    )

    sbom: dict[str, Any] = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "RamC",
                "version": version,
            },
            "tools": [
                {
                    "vendor": "RamC",
                    "name": "release_sbom",
                    "version": version,
                }
            ],
            "properties": metadata_properties,
        },
        "components": components,
    }
    if vuln_report is not None:
        vulnerabilities: list[dict[str, Any]] = []
        for item in findings:
            purl = f"pkg:pypi/{item['package'].lower()}@{item['version']}"
            recommendation = (
                f"升级到修复版本：{item['fix']}"
                if item["fix"] != "—"
                else "暂无已知修复版本"
            )
            vulnerabilities.append(
                {
                    "bom-ref": f"{purl}?vuln={item['id'] or 'unknown'}",
                    "id": item["id"] or "unknown",
                    "source": {"name": "local-pip-audit-report"},
                    "affects": [{"ref": purl}],
                    "recommendation": recommendation,
                }
            )
        sbom["vulnerabilities"] = vulnerabilities
    return sbom


def _component_property(component: dict[str, Any], name: str) -> str:
    for prop in component.get("properties", []):
        if prop.get("name") == name:
            return str(prop.get("value", ""))
    return ""


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _split_pypi_ref(ref: str) -> tuple[str, str]:
    text = ref.removeprefix("pkg:pypi/")
    if "@" in text:
        name, version = text.rsplit("@", 1)
        return name, version
    return text, "—"


def render_markdown(sbom: dict[str, Any]) -> str:
    properties = sbom["metadata"].get("properties", [])
    prop_map = {str(item.get("name")): str(item.get("value")) for item in properties}
    python_components = [
        item for item in sbom["components"] if str(item.get("purl", "")).startswith("pkg:pypi/")
    ]
    binary_components = [
        item
        for item in sbom["components"]
        if not str(item.get("purl", "")).startswith("pkg:pypi/")
    ]
    scan_state = prop_map.get("ramc:vulnerability-scan", "not_run")
    vuln_summary = (
        f"已读取本地报告 `{prop_map.get('ramc:vulnerability-source', '')}`，"
        f"列出 **{prop_map.get('ramc:vulnerability-findings', '0')}** 条已知漏洞；"
        "仅代表该本地报告输入时的结论，未联网复核"
        if scan_state == "local_report"
        else "未执行本次漏洞库查询（未提供本地报告），不声明“0 漏洞”"
    )
    lines = [
        "# RamC 软件物料清单（SBOM）",
        "",
        f"- 应用版本：{sbom['metadata']['component']['version']}",
        f"- 清单格式：CycloneDX {sbom['specVersion']}",
        "- 数据来源：`requirements.lock`（Python 组件名称、版本、wheel SHA-256）"
        " + 本地构建目录二进制（名称、版本、来源路径、SHA-256）",
        "- 生成方式：本地离线、确定性排序",
        f"- 二进制清单范围：`{prop_map.get('ramc:binary-scope', 'none')}`",
        f"- 漏洞扫描状态：{vuln_summary}",
        "",
        f"## Python 组件（{len(python_components)}）",
        "",
        "| 组件 | 版本 | 类别 | SHA-256（wheel） |",
        "|---|---|---|---|",
    ]
    for component in python_components:
        category = _component_property(component, "ramc:category") or "other"
        hashes = component.get("hashes") or []
        digest = str(hashes[0].get("content", "")) if hashes else ""
        lines.append(
            f"| {_md_cell(str(component['name']))} | {_md_cell(str(component['version']))} | "
            f"{_md_cell(category)} | {digest or '—'} |"
        )
    lines.extend(
        [
            "",
            f"## 二进制组件（{len(binary_components)}）",
            "",
        ]
    )
    if binary_components:
        lines.extend(
            [
                "| 组件 | 版本 | 类别 | 来源路径 | 版本依据 | SHA-256 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for component in binary_components:
            category = _component_property(component, "ramc:category") or "other"
            relative = _component_property(component, "ramc:binary-path") or "—"
            source = _component_property(component, "ramc:version-source") or "unknown"
            note = _component_property(component, "ramc:version-note")
            version_text = str(component["version"])
            if version_text == "unknown" and note:
                version_text = f"unknown（{note}）"
            hashes = component.get("hashes") or []
            digest = str(hashes[0].get("content", "")) if hashes else ""
            duplicates = _component_property(component, "ramc:binary-duplicate-paths")
            path_text = relative if not duplicates else f"{relative}（同哈希重复：{duplicates}）"
            lines.append(
                f"| {_md_cell(str(component['name']))} | {_md_cell(version_text)} | "
                f"{_md_cell(category)} | {_md_cell(path_text)} | {_md_cell(source)} | "
                f"{digest or '—'} |"
            )
    else:
        lines.append(f"未枚举二进制组件：{prop_map.get('ramc:binary-skipped', _NO_DIST_NOTE)}")
    skipped = prop_map.get("ramc:binary-skipped", "")
    lines.extend(
        [
            "",
            "## 二进制清单边界",
            "",
            f"- 范围：`{prop_map.get('ramc:binary-scope', 'none')}`。",
            f"- 未逐项列出：{skipped}。" if skipped else "- 未逐项列出：无。",
            "- bootloader 条目为构建产出的 `RamC.exe`（PyInstaller bootloader + 应用入口），"
            "文件版本取应用版本，另在属性中记录 `ramc:bootloader-version`（取自锁定文件）。",
            "- 无法可靠取得版本的二进制明确写 `unknown` 并附原因，不伪造版本号；"
            "同内容重复文件按 `(name, version, sha256)` 去重并记录重复路径。",
            "",
            "## 类别说明",
            "",
            "- runtime：Python 运行时直接依赖（打包进应用）。",
            "- build：打包构建工具链。",
            "- dev：测试 / 静态检查 / 类型检查工具。",
            "- bootloader：PyInstaller bootloader / 应用 exe。",
            "- python-runtime：Python 解释器 DLL、标准库压缩包与 pywin32 运行库。",
            "- qt-runtime：PySide6 / shiboken6 的 Qt DLL 与平台插件。",
            "- vc-runtime：VC++ 运行库（VCRUNTIME / MSVCP / ucrtbase）。",
            "- system-runtime：OpenSSL、libffi、sqlite3 等随包系统库。",
            "",
            "## 漏洞扫描边界",
            "",
            f"- {vuln_summary}。",
            "- 漏洞结论单独见同目录 `VULNERABILITY_REPORT.md`；"
            "`tools/release_sbom.py` 与生成过程不访问网络，不自动查询漏洞库。",
            "- 若需更新结论，请先用 `pip-audit -f json` 离线导出报告，"
            "再运行 `python tools/release_sbom.py --vuln-report <报告.json>`。",
            "",
            "机器可读版本见同目录 `SBOM.json`。",
            "",
        ]
    )
    return "\n".join(lines)


def render_vulnerability_markdown(
    sbom: dict[str, Any],
    report_name: str = "",
) -> str:
    scan_state = _metadata_property(sbom, "ramc:vulnerability-scan")
    findings = sbom.get("vulnerabilities", [])
    lines = [
        "# RamC 漏洞扫描记录",
        "",
        "- 生成方式：本地离线（`tools/release_sbom.py --vuln-report`），不访问网络",
        "- 关联清单：同目录 `SBOM.md` / `SBOM.json`",
        f"- 应用版本：{sbom['metadata']['component']['version']}",
    ]
    if scan_state == "local_report":
        source = report_name or _metadata_property(sbom, "ramc:vulnerability-source")
        count = _metadata_property(sbom, "ramc:vulnerability-findings")
        lines.extend(
            [
                f"- 扫描状态：已读取本地 pip-audit 报告 `{source}`",
                f"- 报告结论：列出 **{count}** 条已知漏洞",
                "- 边界：仅代表该本地报告输入时的漏洞库与版本结论，生成脚本未联网复核；"
                "不代表实时查询结果。",
                "",
            ]
        )
        if findings:
            lines.extend(
                [
                    "| 包 | 当前版本 | 漏洞 ID | 修复版本 / 建议 |",
                    "|---|---|---|---|",
                ]
            )
            for item in findings:
                affects = item.get("affects") or [{}]
                ref = str(affects[0].get("ref", ""))
                package, version = _split_pypi_ref(ref)
                lines.append(
                    f"| {_md_cell(package)} | {_md_cell(version)} | "
                    f"{_md_cell(str(item.get('id', '')))} | "
                    f"{_md_cell(str(item.get('recommendation', '—')))} |"
                )
        else:
            lines.append("- 该本地报告未列出已知漏洞（仅代表所输入报告，不代表联网查询结论）。")
            lines.append("")
    else:
        lines.extend(
            [
                "- 扫描状态：**未执行本次漏洞库查询**",
                f"- 原因：{_VULN_NOT_RUN_NOTE}。",
                "- 结论：不声明“0 漏洞”，也不推测漏洞数量。",
                "",
                "## 如何补齐本地扫描结论",
                "",
                "1. 在可离线提供漏洞数据库的环境中运行 `pip-audit -f json -o pip-audit.json`（由你自行执行，"
                "`release_sbom.py` 不会联网）。",
                "2. 运行 `python tools/release_sbom.py --vuln-report pip-audit.json` 重新生成 SBOM 与本报告。",
                "3. 运行 `python tools/release_sbom.py --check --vuln-report pip-audit.json` 复核一致性。",
                "",
            ]
        )
    return "\n".join(lines)


def generate(
    out_dir: Path = ROOT / "docs",
    version: str | None = None,
    *,
    dist_path: Path | None = None,
    vuln_report: Path | None = None,
) -> tuple[Path, Path]:
    if version is None:
        sys.path.insert(0, str(ROOT))
        from app.core.constants import APP_VERSION

        version = APP_VERSION
    sbom = build_sbom(version, dist_path=dist_path, vuln_report=vuln_report)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "SBOM.json"
    md_path = out_dir / "SBOM.md"
    vuln_path = out_dir / "VULNERABILITY_REPORT.md"
    json_path.write_text(json.dumps(sbom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(sbom), encoding="utf-8")
    vuln_path.write_text(
        render_vulnerability_markdown(sbom, vuln_report.name if vuln_report else ""),
        encoding="utf-8",
    )
    return json_path, md_path


def _resolve_inputs(args: argparse.Namespace) -> tuple[Path | None, Path | None]:
    if args.dist:
        candidate = Path(args.dist).expanduser().resolve()
        if not candidate.exists():
            raise FileNotFoundError(f"--dist 路径不存在：{candidate}")
        dist_path: Path | None = candidate
    else:
        dist_path = default_dist_path()
    vuln_report: Path | None = None
    if args.vuln_report:
        vuln_report = Path(args.vuln_report).expanduser().resolve()
        if not vuln_report.exists():
            raise FileNotFoundError(f"--vuln-report 路径不存在：{vuln_report}")
    return dist_path, vuln_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 RamC SBOM（离线，确定性）")
    parser.add_argument("--out-dir", default=str(ROOT / "docs"), help="输出目录（默认 docs）")
    parser.add_argument("--version", default="", help="应用版本（默认取 APP_VERSION）")
    parser.add_argument(
        "--dist",
        default="",
        help="构建目录（如 dist/RamC）或单文件 exe；默认自动查找 dist/RamC",
    )
    parser.add_argument(
        "--vuln-report",
        default="",
        help="可选本地 pip-audit JSON 报告路径；不提供则明确写未执行漏洞库查询",
    )
    parser.add_argument("--check", action="store_true", help="只校验现有 SBOM 是否最新，不写盘")
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir).expanduser().resolve()
    try:
        dist_path, vuln_report = _resolve_inputs(args)
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc))
        return 1
    if args.check:
        json_path = out_dir / "SBOM.json"
        md_path = out_dir / "SBOM.md"
        vuln_path = out_dir / "VULNERABILITY_REPORT.md"
        if not json_path.is_file() or not md_path.is_file() or not vuln_path.is_file():
            print("SBOM 文件缺失，请先运行 python tools/release_sbom.py")
            return 1
        version = args.version
        stored: Any = None
        if not version:
            sys.path.insert(0, str(ROOT))
            from app.core.safe_json import load_json_file

            stored, error = load_json_file(json_path, max_bytes=8 * 1024 * 1024)
            if error or not isinstance(stored, dict):
                print(f"SBOM.json 无法解析：{error or '结构不是对象'}")
                return 1
            version = str(stored["metadata"]["component"]["version"])
        if args.vuln_report and vuln_report is None:
            print("--vuln-report 路径不存在，无法校验")
            return 1
        if stored is None:
            sys.path.insert(0, str(ROOT))
            from app.core.safe_json import load_json_file

            stored, error = load_json_file(json_path, max_bytes=8 * 1024 * 1024)
            if error or not isinstance(stored, dict):
                print(f"SBOM.json 无法解析：{error or '结构不是对象'}")
                return 1
        stored_props = {
            str(item.get("name")): str(item.get("value"))
            for item in stored.get("metadata", {}).get("properties", [])
        }
        scan_state = stored_props.get("ramc:vulnerability-scan", "not_run")
        if scan_state == "local_report" and vuln_report is None:
            print("SBOM.json 包含本地漏洞报告，请同时传入生成时的 --vuln-report 路径以校验")
            return 1
        if scan_state == "not_run" and vuln_report is not None:
            print("现有 SBOM.json 未包含本地漏洞报告；传入 --vuln-report 时请重新生成")
            return 1
        try:
            sbom = build_sbom(
                version,
                dist_path=dist_path,
                vuln_report=vuln_report,
            )
        except (OSError, ValueError) as exc:
            print(f"生成预期 SBOM 失败：{exc}")
            return 1
        expected_json = json.dumps(sbom, ensure_ascii=False, indent=2) + "\n"
        if json_path.read_text(encoding="utf-8") != expected_json:
            print("SBOM.json 已过期，请重新生成")
            return 1
        if md_path.read_text(encoding="utf-8") != render_markdown(sbom):
            print("SBOM.md 已过期，请重新生成")
            return 1
        expected_vuln = render_vulnerability_markdown(
            sbom, vuln_report.name if vuln_report else ""
        )
        if vuln_path.read_text(encoding="utf-8") != expected_vuln:
            print("VULNERABILITY_REPORT.md 已过期，请重新生成")
            return 1
        python_count = sum(
            1 for item in sbom["components"] if str(item.get("purl", "")).startswith("pkg:pypi/")
        )
        binary_count = len(sbom["components"]) - python_count
        print(
            f"SBOM 校验通过：{len(sbom['components'])} 个组件"
            f"（Python {python_count} + 二进制 {binary_count}）"
        )
        return 0
    try:
        json_path, md_path = generate(
            out_dir,
            args.version or None,
            dist_path=dist_path,
            vuln_report=vuln_report,
        )
    except (OSError, ValueError) as exc:
        print(f"生成 SBOM 失败：{exc}")
        return 1
    print(f"已生成：{json_path}")
    print(f"已生成：{md_path}")
    print(f"已生成：{out_dir / 'VULNERABILITY_REPORT.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())