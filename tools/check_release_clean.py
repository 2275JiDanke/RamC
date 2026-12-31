"""发布清洁度检查（AP118）。

目的：在打包、推送或上传 Release 前，用一条命令确认“准备进入源码包/发布仓库的内容”
不包含开发记录、本机绝对路径、密钥、缓存/构建产物，并核对版本号一致性。

用法：
    python tools/check_release_clean.py
    python tools/check_release_clean.py --json
    python tools/check_release_clean.py --release-dir release/vbeta0.0.3

检查对象是 `tools/make_release.py::collect_source_files()` 收集到的文件（即源码包内容），
因此开发区的 `scratch/`、`build*/`、`dist/`、`release/` 不会误报；如果源码树里混入
不允许的文件或内容，仍会直接报错。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import make_release  # noqa: E402

FORBIDDEN_DIR_PARTS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "scratch",
    "dist",
    "release",
}
FORBIDDEN_DIR_PREFIXES = ("build",)
FORBIDDEN_FILE_NAMES = {
    ".DS_Store",
    ".env",
    "version_info.txt",
}
FORBIDDEN_RELATIVE_PATHS = {
    "docs/ap80_baseline_eval.json",
    "tools/benchmark_ap80_baseline.py",
}
FORBIDDEN_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".log",
    ".pem",
    ".key",
    ".pfx",
    ".p12",
    ".sqlite",
    ".db",
    ".orig",
    ".rej",
    ".bak",
)
BINARY_SUFFIXES = (
    ".ico",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".exe",
    ".dll",
    ".zip",
    ".gz",
    ".7z",
    ".woff",
    ".woff2",
    ".ttf",
    ".pdf",
)
MAX_SCAN_BYTES = 2 * 1024 * 1024

_DEV_PATH_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("本机用户目录", re.compile(r"(?i)[A-Z]:[\\/]+Users[\\/]+(?:jdk_luo|JDK[^\\/\s\"']*)")),
    (
        "本机开发目录",
        re.compile(r"(?i)(?:[A-Z]:[\\/]+(?:python|WinTemp)\b|F:[\\/]+临时文件)"),
    ),
    (
        "开发记录路径",
        re.compile(
            r"(?i)(?:临时文件[\\/]+RES_cleaner|Documents[\\/]+Trae-CN|Trae-CN[\\/]+temp_2026\d+)"
        ),
    ),
    ("本机用户名", re.compile(r"(?i)(?:jdk_luo|JDK罗)")),
]
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub Token", re.compile(r"(?:ghp_|gho_|ghu_|ghs_|ghr_)[A-Za-z0-9]{20,}")),
    ("GitHub PAT", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Slack Token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("通用 sk- 密钥", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9]{20,}")),
    ("私钥块", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
]
_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")


def _read_app_version(root: Path) -> str:
    path = root / "app" / "core" / "constants.py"
    if not path.is_file():
        return ""
    match = re.search(
        r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']',
        path.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    return match.group(1) if match else ""


def _read_installer_version(root: Path) -> str:
    path = root / "installer" / "_build_version.py"
    if not path.is_file():
        return ""
    match = re.search(
        r'VERSION\s*=\s*["\']([^"\']+)["\']',
        path.read_text(encoding="utf-8"),
    )
    return match.group(1) if match else ""


def _pyproject_version(root: Path) -> str:
    path = root / "pyproject.toml"
    if not path.is_file():
        return ""
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.11+ 自带 tomllib
        return ""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return str(data.get("project", {}).get("version", "") or "")


def check_versions(root: Path = ROOT) -> list[str]:
    issues: list[str] = []
    app_version = _read_app_version(root)
    if not app_version:
        return ["无法从 app/core/constants.py 读取 APP_VERSION"]
    numeric = _VERSION_RE.search(app_version)
    if not numeric:
        issues.append(f"APP_VERSION 格式无法解析：{app_version!r}")
        return issues
    expected_numeric = numeric.group(1)

    py_version = _pyproject_version(root)
    if not py_version:
        issues.append("pyproject.toml 缺少 project.version")
    elif py_version != expected_numeric:
        issues.append(
            f"版本不一致：APP_VERSION={app_version}（pyproject 期望 {expected_numeric}），"
            f"pyproject.toml={py_version}"
        )

    installer_version = _read_installer_version(root)
    if installer_version and installer_version != app_version:
        issues.append(
            f"版本不一致：APP_VERSION={app_version}，"
            f"installer/_build_version.py={installer_version}"
        )

    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        issues.append("缺少 CHANGELOG.md")
    else:
        text = changelog.read_text(encoding="utf-8")
        accepted = {app_version, app_version.removeprefix("v"), f"v{app_version}"}
        if not any(f"## [{item}]" in text for item in accepted):
            issues.append(f"CHANGELOG.md 未找到 {app_version} 的版本标题（## [{app_version}]）")
    return issues


def _relative_forbidden(rel: Path) -> str | None:
    posix = rel.as_posix()
    if posix in FORBIDDEN_RELATIVE_PATHS:
        return f"禁止进入发布包的开发记录：{posix}"
    for part in rel.parts[:-1]:
        if part in FORBIDDEN_DIR_PARTS or part.startswith(FORBIDDEN_DIR_PREFIXES):
            return f"禁止进入发布包的目录：{part}/（{posix}）"
    name = rel.name
    if name in FORBIDDEN_FILE_NAMES or name.startswith("pytest-"):
        return f"禁止进入发布包的文件：{posix}"
    lowered = name.lower()
    for suffix in FORBIDDEN_SUFFIXES:
        if lowered.endswith(suffix):
            return f"禁止进入发布包的扩展名：{suffix}（{posix}）"
    return None


def scan_text(rel: str, text: str, *, skip_dev: bool = False) -> list[str]:
    issues: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not skip_dev:
            for label, pattern in _DEV_PATH_PATTERNS:
                if pattern.search(line):
                    issues.append(f"{rel}:{line_no}: 发现{label}")
        for label, pattern in _SECRET_PATTERNS:
            if pattern.search(line):
                issues.append(f"{rel}:{line_no}: 疑似{label}")
    return issues


SELF_RELATIVE = "tools/check_release_clean.py"


def _decode_text_bytes(raw: bytes) -> str:
    """严格解码文本；支持带 BOM 的 UTF-8 / UTF-16，其余解码失败即报错。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="strict")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="strict")
    return raw.decode("utf-8", errors="strict")


def _scan_path(path: Path, rel: str) -> list[str]:
    issues: list[str] = []
    try:
        size = path.stat().st_size
    except OSError:
        return [f"{rel}: 无法读取文件属性"]
    if path.suffix.lower() in BINARY_SUFFIXES:
        return issues
    if size > MAX_SCAN_BYTES:
        return [f"{rel}: 文本文件超过 {MAX_SCAN_BYTES} 字节扫描上限，已拒绝进入发布包"]
    try:
        raw = path.read_bytes()
    except OSError:
        return [f"{rel}: 无法读取文件内容"]
    try:
        text = _decode_text_bytes(raw)
    except UnicodeDecodeError:
        return [f"{rel}: 不是可识别的 UTF-8 / UTF-16 文本，无法完成清洁扫描"]
    issues.extend(scan_text(rel, text, skip_dev=rel == SELF_RELATIVE))
    return issues


def check_source_files(root: Path = ROOT) -> tuple[int, list[str]]:
    issues: list[str] = []
    issues.extend(check_versions(root))
    try:
        files = make_release.collect_source_files(root)
    except Exception as exc:  # noqa: BLE001 - 检查工具必须给出可诊断错误
        return 0, issues + [f"收集源码文件失败：{exc}"]
    for path in files:
        rel = path.relative_to(root)
        bad = _relative_forbidden(rel)
        if bad:
            issues.append(bad)
            continue
        if path.is_symlink():
            issues.append(f"{rel.as_posix()}: 源码包不应包含符号链接")
            continue
        issues.extend(_scan_path(path, rel.as_posix()))
    return len(files), issues


def check_source_zip(zip_path: Path) -> tuple[int, list[str]]:
    issues: list[str] = []
    if not zip_path.is_file():
        return 0, [f"源码包不存在：{zip_path}"]
    try:
        archive = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as exc:
        return 0, [f"无法打开源码包 {zip_path.name}：{exc}"]
    with archive:
        names = archive.namelist()
        for raw in names:
            parts = Path(raw).parts
            if not parts:
                continue
            # 去掉顶层目录 RamC-<version>/ 后再检查相对路径
            rel = Path(*parts[1:]) if len(parts) > 1 else Path(parts[0])
            if rel == Path("."):
                continue
            bad = _relative_forbidden(rel)
            if bad:
                issues.append(f"{zip_path.name}: {bad}")
                continue
            if raw.endswith("/"):
                continue
            lowered = raw.lower()
            if any(lowered.endswith(suffix) for suffix in BINARY_SUFFIXES):
                continue
            try:
                info = archive.getinfo(raw)
                if info.file_size > MAX_SCAN_BYTES:
                    issues.append(
                        f"{zip_path.name}: {raw}: 文本文件超过 {MAX_SCAN_BYTES} 字节扫描上限，已拒绝"
                    )
                    continue
                payload = archive.read(raw)
            except (KeyError, OSError):
                issues.append(f"{zip_path.name}: {raw}: 无法读取源码包内文件")
                continue
            try:
                text = _decode_text_bytes(payload)
            except UnicodeDecodeError:
                issues.append(
                    f"{zip_path.name}: {raw}: 不是可识别的 UTF-8 / UTF-16 文本，无法完成清洁扫描"
                )
                continue
            issues.extend(
                f"{zip_path.name}: {item}"
                for item in scan_text(raw, text, skip_dev=rel.as_posix() == SELF_RELATIVE)
            )
    return len(names), issues


def check_release_dir(release_dir: Path) -> list[str]:
    issues: list[str] = []
    ok, problems = make_release.verify_manifest(release_dir)
    if not ok:
        issues.extend(problems)
    for zip_path in sorted(release_dir.glob("*-source.zip")):
        _, zip_issues = check_source_zip(zip_path)
        issues.extend(zip_issues)
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="项目根目录")
    parser.add_argument("--release-dir", default="", help="额外校验归档目录与 SHA256SUMS.txt")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    file_count, issues = check_source_files(root)
    if args.release_dir:
        issues.extend(check_release_dir(Path(args.release_dir).expanduser().resolve()))
    result: dict[str, Any] = {
        "ok": not issues,
        "root": str(root),
        "files": file_count,
        "version": _read_app_version(root),
        "issues": issues,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for issue in issues:
            print(f"- {issue}")
        print(
            f"release clean: {file_count} file(s), version={result['version'] or 'unknown'}, "
            f"{len(issues)} issue(s)"
        )
    return 0 if not issues else 1


if __name__ == "__main__":
    raise SystemExit(main())
