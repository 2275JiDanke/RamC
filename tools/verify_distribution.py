"""verify_distribution.py - 发布门禁用的 winget / Scoop 清单校验（AP141/AP143）。

校验项：
  - 当前版本的 winget 三份 YAML 与 Scoop JSON 存在且结构/必填字段完整；
  - PackageVersion / version 与发布版本一致；
  - 下载 URL 指向官方仓库的 `releases/download/v<version>/RamC-<version>.exe`；
  - winget InstallerSha256 与 Scoop hash 和 release/SHA256SUMS.txt、实际 exe 哈希一致；
  - 安装参数（InstallerType: portable、Commands: ramc、bin/shortcuts）符合约定；
  - 清单内不含开发路径、私钥材料或临时目录等敏感内容。

用法：
  python tools/verify_distribution.py --version beta0.0.7 --release-dir release/vbeta0.0.7
  python tools/verify_distribution.py --version beta0.0.7 --release-dir release/vbeta0.0.7 --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.make_distribution import DEFAULT_REPO, parse_sums, validate_inputs  # noqa: E402

_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SENSITIVE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("开发盘路径", re.compile(r"[A-Za-z]:\\(?:Users|临时|My_Project|RES_cleaner)", re.IGNORECASE)),
    ("项目名残留", re.compile(r"RES_cleaner|ROADMAP_NEXT_PHASES|scratch/", re.IGNORECASE)),
    ("私钥材料", re.compile(r'"d"\s*:|BEGIN (?:RSA |OPENSSH )?PRIVATE KEY', re.IGNORECASE)),
    ("本地临时目录", re.compile(r"AppData\\Local\\Temp|/tmp/|/home/", re.IGNORECASE)),
    ("占位仓库", re.compile(r"OWNER/REPO")),
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _read_text(path: Path, errors: List[str], label: str) -> str:
    if not path.is_file():
        errors.append(f"缺少 {label}：{path}")
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"读取 {label} 失败：{exc}")
        return ""


def _scan_sensitive(text: str, label: str, errors: List[str]) -> None:
    for name, pattern in _SENSITIVE_PATTERNS:
        if pattern.search(text):
            errors.append(f"{label} 含有不应出现的敏感内容：{name}")


def _yaml_value(text: str, key: str) -> Optional[str]:
    match = re.search(rf"(?m)^\s*(?:-\s*)?{re.escape(key)}:\s*(.+?)\s*$", text)
    if not match:
        return None
    return match.group(1).strip().strip('"').strip("'")


def verify_winget(
    version: str,
    expected_url: str,
    expected_sha: str,
    repo_url: str,
    packaging_dir: Path,
    errors: List[str],
) -> None:
    manifest_dir = packaging_dir / "winget" / "manifests" / "r" / "RamC" / "RamC" / version
    installer_name = "RamC.RamC.installer.yaml"
    locale_name = "RamC.RamC.locale.zh-CN.yaml"
    version_name = "RamC.RamC.yaml"
    installer = _read_text(manifest_dir / installer_name, errors, "winget installer 清单")
    locale = _read_text(manifest_dir / locale_name, errors, "winget locale 清单")
    version_yaml = _read_text(manifest_dir / version_name, errors, "winget version 清单")
    for label, text in (
        (installer_name, installer),
        (locale_name, locale),
        (version_name, version_yaml),
    ):
        if text:
            _scan_sensitive(text, f"winget {label}", errors)

    if installer:
        exact = {
            "PackageIdentifier": "RamC.RamC",
            "PackageVersion": version,
            "InstallerType": "portable",
            "ManifestType": "installer",
            "Architecture": "x64",
            "InstallerUrl": expected_url,
        }
        for key, expected in exact.items():
            actual = _yaml_value(installer, key)
            if actual != expected:
                errors.append(
                    f"winget {installer_name} 的 {key} 应为 {expected!r}，实际为 {actual!r}"
                )
        sha_value = _yaml_value(installer, "InstallerSha256") or ""
        if not _SHA_RE.fullmatch(sha_value):
            errors.append("winget InstallerSha256 不是合法 SHA-256")
        elif sha_value.lower() != expected_sha.lower():
            errors.append("winget InstallerSha256 与发布 exe 哈希不一致")
        if "Commands:" not in installer or not re.search(r"(?m)^\s+-\s+ramc\s*$", installer):
            errors.append("winget installer 清单缺少 portable 命令映射 Commands: ramc")

    if locale:
        required = {
            "PackageIdentifier": "RamC.RamC",
            "PackageVersion": version,
            "PackageLocale": "zh-CN",
            "Publisher": "RamC",
            "PackageName": "RamC",
            "PackageUrl": repo_url,
            "PublisherUrl": repo_url,
            "License": "Apache-2.0",
            "LicenseUrl": f"{repo_url}/blob/main/LICENSE",
            "ManifestType": "defaultLocale",
        }
        for key, expected in required.items():
            actual = _yaml_value(locale, key)
            if actual != expected:
                errors.append(f"winget {locale_name} 的 {key} 应为 {expected!r}，实际为 {actual!r}")
        for key in ("ShortDescription", "Description"):
            if not (_yaml_value(locale, key) or "").strip():
                errors.append(f"winget {locale_name} 缺少 {key}")

    if version_yaml:
        required = {
            "PackageIdentifier": "RamC.RamC",
            "PackageVersion": version,
            "DefaultLocale": "zh-CN",
            "ManifestType": "version",
        }
        for key, expected in required.items():
            actual = _yaml_value(version_yaml, key)
            if actual != expected:
                errors.append(
                    f"winget {version_name} 的 {key} 应为 {expected!r}，实际为 {actual!r}"
                )


def verify_scoop(
    version: str,
    expected_url: str,
    expected_sha: str,
    exe_name: str,
    repo_url: str,
    packaging_dir: Path,
    errors: List[str],
) -> None:
    manifest_path = packaging_dir / "scoop" / "ramc.json"
    text = _read_text(manifest_path, errors, "Scoop 清单")
    if not text:
        return
    _scan_sensitive(text, "Scoop 清单", errors)
    try:
        data: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        errors.append(f"Scoop 清单不是合法 JSON：{exc}")
        return
    if not isinstance(data, dict):
        errors.append("Scoop 清单顶层必须是对象")
        return
    if data.get("version") != version:
        errors.append(f"Scoop version 应为 {version!r}，实际为 {data.get('version')!r}")
    if data.get("homepage") != repo_url:
        errors.append(f"Scoop homepage 应为 {repo_url!r}")
    if data.get("license") != "Apache-2.0":
        errors.append("Scoop license 应为 Apache-2.0")
    arch = data.get("architecture")
    entry = arch.get("64bit") if isinstance(arch, dict) else None
    if not isinstance(entry, dict):
        errors.append("Scoop 清单缺少 architecture.64bit")
    else:
        if entry.get("url") != expected_url:
            errors.append(f"Scoop 下载 URL 不正确：{entry.get('url')!r}")
        value = str(entry.get("hash") or "")
        if not _SHA_RE.fullmatch(value):
            errors.append("Scoop hash 不是合法 SHA-256")
        elif value.lower() != expected_sha.lower():
            errors.append("Scoop hash 与发布 exe 哈希不一致")
    if data.get("bin") != [[exe_name, "ramc"]]:
        errors.append("Scoop bin 应为 [[exe, ramc]]")
    if data.get("shortcuts") != [[exe_name, "RamC"]]:
        errors.append("Scoop shortcuts 应为 [[exe, RamC]]")
    checkver = data.get("checkver")
    if not isinstance(checkver, dict) or checkver.get("github") != repo_url:
        errors.append("Scoop checkver.github 与官方仓库不一致")
    autoupdate = data.get("autoupdate")
    auto_arch = autoupdate.get("architecture") if isinstance(autoupdate, dict) else None
    auto_entry = auto_arch.get("64bit") if isinstance(auto_arch, dict) else None
    expected_auto = f"{repo_url}/releases/download/v$version/RamC-$version.exe"
    if not isinstance(auto_entry, dict) or auto_entry.get("url") != expected_auto:
        errors.append("Scoop autoupdate URL 不符合约定模板")


def verify(
    version: str,
    release_dir: Path,
    packaging_dir: Optional[Path] = None,
    repo_url: str = DEFAULT_REPO,
) -> List[str]:
    """返回错误列表；空列表表示分发清单通过全部校验。"""
    errors: List[str] = []
    try:
        clean_version, clean_repo = validate_inputs(version, repo_url)
    except ValueError as exc:
        return [str(exc)]
    packaging = packaging_dir or (ROOT / "packaging")
    release = Path(release_dir).expanduser()
    sums_path = release / "SHA256SUMS.txt"
    if not sums_path.is_file():
        errors.append(f"发布目录缺少 SHA256SUMS.txt：{sums_path}")
        return errors
    sums = parse_sums(sums_path)
    exe_name = f"RamC-{clean_version}.exe"
    expected_sha = sums.get(exe_name, "")
    if not _SHA_RE.fullmatch(expected_sha):
        errors.append(f"SHA256SUMS.txt 缺少 {exe_name} 的有效哈希")
    exe_path = release / exe_name
    if not exe_path.is_file():
        errors.append(f"发布目录缺少安装包：{exe_name}")
    elif expected_sha:
        actual = _sha256_file(exe_path)
        if actual != expected_sha:
            errors.append("发布 exe 实际哈希与 SHA256SUMS.txt 不一致")
    expected_url = f"{clean_repo}/releases/download/v{clean_version}/{exe_name}"
    verify_winget(clean_version, expected_url, expected_sha, clean_repo, packaging, errors)
    verify_scoop(clean_version, expected_url, expected_sha, exe_name, clean_repo, packaging, errors)
    return errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="校验 winget / Scoop 分发清单")
    parser.add_argument("--version", required=True)
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--packaging-dir", type=Path, default=None)
    parser.add_argument("--repo-url", default=DEFAULT_REPO)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    errors = verify(args.version, args.release_dir, args.packaging_dir, args.repo_url)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not errors,
                    "version": args.version,
                    "release_dir": str(args.release_dir),
                    "errors": errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif errors:
        print(f"分发清单校验失败（{len(errors)} 项）：")
        for item in errors:
            print(f"  - {item}")
    else:
        print(f"分发清单校验通过：winget / Scoop 清单与 {args.version} 发布产物一致")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
