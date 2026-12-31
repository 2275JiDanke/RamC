"""make_distribution.py - 生成 winget / Scoop 分发包清单（阶段 C5）。

只读取发布目录里的 SHA256SUMS.txt 与文件名，不联网、不上传、不提交 PR。
默认下载地址使用 RamC 官方仓库 https://github.com/2275JiDanke/RamC，
Fork 或镜像可用 --repo-url 覆盖后重新生成。

用法：
  python tools/make_distribution.py --version 0.61.0 --release-dir release/v0.61.0 \
      --repo-url https://github.com/2275JiDanke/RamC --out-dir packaging
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SHA_LINE = re.compile(r"^([0-9a-fA-F]{64})\s+(\S+)(?:\s+(\d+))?\s*$")
_VERSION_RE = re.compile(r"^(?:beta)?[0-9]+(?:\.[0-9]+)+$")
_REPO_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$")
DEFAULT_REPO = "https://github.com/2275JiDanke/RamC"
DESCRIPTION = (
    "Windows 上受管应用运行时内存清理与性能守护工具：支持 AI Agent 与常见大内存软件、"
    "性能守护 / 全局压制、按应用清理规则、场景避让、启动项管理与规则包签名校验。"
)
SHORT_DESCRIPTION = "Windows 上受管应用内存清理与性能守护工具"


def parse_sums(path: Path) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = _SHA_LINE.match(line.strip())
        if match:
            result[match.group(2)] = match.group(1).lower()
    return result


def _release_asset(version: str, release_dir: Path) -> Tuple[str, str]:
    sums_path = release_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        raise FileNotFoundError(f"找不到 {sums_path}")
    sums = parse_sums(sums_path)
    exe_name = f"RamC-{version}.exe"
    if exe_name not in sums:
        raise ValueError(f"SHA256SUMS.txt 中没有 {exe_name}")
    return exe_name, sums[exe_name]


def build_winget(
    version: str, exe_name: str, sha256: str, download_base: str, repo_url: str
) -> Dict[str, str]:
    installer_yaml = "\n".join(
        [
            "# 由 tools/make_distribution.py 生成。",
            "PackageIdentifier: RamC.RamC",
            f"PackageVersion: {version}",
            "InstallerType: portable",
            "Commands:",
            "  - ramc",
            "Installers:",
            "  - Architecture: x64",
            f"    InstallerUrl: {download_base}/{exe_name}",
            f"    InstallerSha256: {sha256.upper()}",
            "ManifestType: installer",
            "ManifestVersion: 1.6.0",
            "",
        ]
    )
    locale_yaml = "\n".join(
        [
            "PackageIdentifier: RamC.RamC",
            f"PackageVersion: {version}",
            "PackageLocale: zh-CN",
            "Publisher: RamC",
            f"PublisherUrl: {repo_url}",
            "PackageName: RamC",
            f"PackageUrl: {repo_url}",
            "License: Apache-2.0",
            f"LicenseUrl: {repo_url}/blob/main/LICENSE",
            f"ShortDescription: {SHORT_DESCRIPTION}",
            f"Description: {DESCRIPTION}",
            "Tags:",
            "  - memory",
            "  - cleaner",
            "  - ai-agent",
            "  - system-tools",
            "ManifestType: defaultLocale",
            "ManifestVersion: 1.6.0",
            "",
        ]
    )
    version_yaml = "\n".join(
        [
            "PackageIdentifier: RamC.RamC",
            f"PackageVersion: {version}",
            "DefaultLocale: zh-CN",
            "ManifestType: version",
            "ManifestVersion: 1.6.0",
            "",
        ]
    )
    return {
        "RamC.RamC.installer.yaml": installer_yaml,
        "RamC.RamC.locale.zh-CN.yaml": locale_yaml,
        "RamC.RamC.yaml": version_yaml,
    }


def build_scoop(
    version: str, exe_name: str, sha256: str, download_base: str, repo_url: str
) -> Dict[str, object]:
    return {
        "version": version,
        "description": DESCRIPTION,
        "homepage": repo_url,
        "license": "Apache-2.0",
        "architecture": {
            "64bit": {
                "url": f"{download_base}/{exe_name}",
                "hash": sha256,
            }
        },
        "bin": [[exe_name, "ramc"]],
        "shortcuts": [[exe_name, "RamC"]],
        "checkver": {"github": repo_url},
        "autoupdate": {
            "architecture": {
                "64bit": {"url": f"{repo_url}/releases/download/v$version/RamC-$version.exe"}
            }
        },
    }


def validate_inputs(version: str, repo_url: str) -> Tuple[str, str]:
    """校验版本号与仓库地址，避免非法字符（换行 / 引号）进入 YAML / JSON 清单。"""
    raw_version = str(version or "")
    if any(ch in raw_version for ch in "\r\n"):
        raise ValueError("版本号不能包含换行")
    raw_version = raw_version.strip()
    if raw_version.startswith("v"):
        raw_version = raw_version[1:]
    if not _VERSION_RE.fullmatch(raw_version):
        raise ValueError(f"版本号格式不合法（仅允许数字与点）：{version!r}")
    raw_repo = str(repo_url or "")
    if any(ch in raw_repo for ch in "\r\n"):
        raise ValueError(f"仓库地址不能包含换行：{repo_url!r}")
    raw_repo = raw_repo.strip().rstrip("/")
    if not _REPO_URL_RE.fullmatch(raw_repo):
        raise ValueError(f"仓库地址必须是 HTTPS GitHub 仓库地址：{repo_url!r}")
    return raw_version, raw_repo


def generate(version: str, release_dir: Path, repo_url: str, out_dir: Path) -> List[Path]:
    version, repo_url = validate_inputs(version, repo_url)
    exe_name, sha256 = _release_asset(version, release_dir)
    download_base = f"{repo_url}/releases/download/v{version}"
    winget_dir = out_dir / "winget" / "manifests" / "r" / "RamC" / "RamC" / version
    winget_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for name, content in build_winget(version, exe_name, sha256, download_base, repo_url).items():
        target = winget_dir / name
        target.write_text(content, encoding="utf-8")
        written.append(target)
    scoop_path = out_dir / "scoop" / "ramc.json"
    scoop_path.parent.mkdir(parents=True, exist_ok=True)
    scoop_path.write_text(
        json.dumps(
            build_scoop(version, exe_name, sha256, download_base, repo_url),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    written.append(scoop_path)
    return written


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="生成 winget / Scoop 分发清单")
    parser.add_argument("--version", required=True)
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--repo-url", default=DEFAULT_REPO)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "packaging")
    args = parser.parse_args(argv)
    try:
        written = generate(args.version, args.release_dir, args.repo_url, args.out_dir)
    except (OSError, ValueError) as exc:
        print(f"生成失败：{exc}")
        return 1
    print(f"已生成 {len(written)} 个分发清单文件：")
    for path in written:
        print(f"  - {path}")
    if "OWNER/REPO" in args.repo_url:
        print(
            "注意：当前仓库地址仍是占位 OWNER/REPO；提交 winget / Scoop 前请用 --repo-url 重新生成。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
