"""make_release.py - 把 dist 产物归档成 release/v<版本>/ 并生成校验清单。

为什么要有这个脚本：
  1. 发版归档原本靠手工复制 + 逐条算哈希，文件名、字节数、顺序都容易抄错；
  2. 源码包必须排除 dist/build/release/缓存，手工打包很容易把旧产物塞进去；
  3. `--verify-only` 让「归档完再复核」变成一条命令，不用再核对 Excel 或肉眼比对。

前置（先按 README 的打包步骤产出）：
  dist/RamC.exe
  dist/RamC-<版本>-portable.zip
  dist/RamC-<版本>-Setup.exe

用法：
  python tools/make_release.py                 # 归档当前 APP_VERSION
  python tools/make_release.py --force         # 覆盖同名归档目录
  python tools/make_release.py --dry-run       # 只打印会做什么
  python tools/make_release.py --verify-only   # 只复核已有 SHA256SUMS.txt

产物（release/v<版本>/）：
  RamC-<版本>.exe          单文件版
  RamC-<版本>-portable.zip 便携版
  RamC-<版本>-Setup.zip    安装版压缩包（内含 Setup.exe）
  RamC-<版本>-source.zip   源码包
  SHA256SUMS.txt                  SHA256 + 字节数 + 文件名
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.console import ensure_utf8_stdio  # noqa: E402

ensure_utf8_stdio()

DIST = ROOT / "dist"
RELEASE_ROOT = ROOT / "release"

EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "__pycache__",
    "node_modules",
    "release",
    "scratch",
}
EXCLUDED_DIR_PREFIXES = ("dist", "build")
EXCLUDED_FILE_NAMES = {".DS_Store", ".env", "version_info.txt"}
EXCLUDED_FILE_SUFFIXES = (".pyc", ".pyo", ".log", ".pem", ".key", ".pfx", ".p12")
EXCLUDED_RELATIVE_PATHS = {
    "docs/ap80_baseline_eval.json",
    "tools/benchmark_ap80_baseline.py",
}


def app_version() -> str:
    sys.path.insert(0, str(ROOT))
    from app.core.constants import APP_VERSION

    return APP_VERSION


def installer_version() -> str | None:
    path = ROOT / "installer" / "_build_version.py"
    if not path.is_file():
        return None
    match = re.search(r'VERSION\s*=\s*["\']([^"\']+)["\']', path.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _excluded_dir(name: str) -> bool:
    return name in EXCLUDED_DIR_NAMES or name.startswith(EXCLUDED_DIR_PREFIXES)


def collect_source_files(root: Path = ROOT) -> list[Path]:
    """按白名单式排除收集源码；release/dist/build/缓存都不进源码包。"""
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(_excluded_dir(part) for part in relative.parts[:-1]):
            continue
        if path.name in EXCLUDED_FILE_NAMES or path.name.endswith(EXCLUDED_FILE_SUFFIXES):
            continue
        if relative.as_posix() in EXCLUDED_RELATIVE_PATHS:
            continue
        if len(relative.parts) == 1 and path.name.startswith("pytest-"):
            continue
        files.append(path)
    return sorted(files, key=lambda item: item.relative_to(root).as_posix())


def write_source_zip(target: Path, version: str, root: Path = ROOT) -> Path:
    root_name = f"RamC-{version}"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in collect_source_files(root):
            arcname = f"{root_name}/{path.relative_to(root).as_posix()}"
            bundle.write(path, arcname)
    return target


def build_setup_zip(setup_exe: Path, target: Path) -> Path:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        bundle.write(setup_exe, setup_exe.name)
    return target


def write_manifest(release_dir: Path) -> Path:
    entries = sorted(
        (
            path
            for path in release_dir.iterdir()
            if path.is_file() and path.name != "SHA256SUMS.txt"
        ),
        key=lambda path: path.name,
    )
    lines = [f"{sha256_file(path)}  {path.name}  {path.stat().st_size}" for path in entries]
    manifest = release_dir / "SHA256SUMS.txt"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def verify_manifest(release_dir: Path) -> tuple[bool, list[str]]:
    manifest = release_dir / "SHA256SUMS.txt"
    if not manifest.is_file():
        return False, [f"缺少校验清单：{manifest}"]
    problems: list[str] = []
    listed: set[str] = set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split("  ")
        if len(parts) != 3:
            problems.append(f"清单行格式不对：{line}")
            continue
        expected_hash, name, expected_size = parts
        if name in listed:
            problems.append(f"清单重复条目：{name}")
            continue
        listed.add(name)
        if Path(name).name != name or name in (".", ".."):
            problems.append(f"清单文件名不安全：{name}")
            continue
        path = release_dir / name
        if not path.is_file():
            problems.append(f"缺少文件：{name}")
            continue
        actual_hash = sha256_file(path)
        actual_size = path.stat().st_size
        if actual_hash != expected_hash or str(actual_size) != expected_size:
            problems.append(
                f"{name} 不一致：SHA256 {actual_hash[:12]}… / {expected_hash[:12]}…，"
                f"字节 {actual_size} / {expected_size}"
            )
    # AP138（L-6）：双向比对，归档目录里出现清单外的文件同样判失败
    try:
        actual_names = {
            path.name
            for path in release_dir.iterdir()
            if path.is_file() and path.name != "SHA256SUMS.txt"
        }
    except OSError as exc:
        problems.append(f"读取归档目录失败：{exc}")
        actual_names = set()
    for extra in sorted(actual_names - listed):
        problems.append(f"清单外多余文件：{extra}")
    return not problems, problems


def archive(version: str, force: bool, dry_run: bool) -> Path:
    single_exe = DIST / "RamC.exe"
    portable = DIST / f"RamC-{version}-portable.zip"
    setup_exe = DIST / f"RamC-{version}-Setup.exe"
    required = (single_exe, portable, setup_exe)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise SystemExit("缺少构建产物，先按 README 打包：\n  " + "\n  ".join(missing))

    target_dir = RELEASE_ROOT / f"v{version}"
    if target_dir.exists() and not force:
        raise SystemExit(f"{target_dir} 已存在；确认要覆盖时加 --force")
    if dry_run:
        print(f"会归档到 {target_dir}")
        for path in required:
            print(f"  + {path.name} ({path.stat().st_size:,} B)")
        print("  + 源码 zip + Setup zip + SHA256SUMS.txt")
        return target_dir

    RELEASE_ROOT.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=f".{target_dir.name}.tmp-", dir=str(RELEASE_ROOT)))
    backup_dir: Path | None = None
    try:
        shutil.copy2(single_exe, staging_dir / f"RamC-{version}.exe")
        shutil.copy2(portable, staging_dir / portable.name)
        build_setup_zip(setup_exe, staging_dir / f"RamC-{version}-Setup.zip")
        write_source_zip(staging_dir / f"RamC-{version}-source.zip", version)
        write_manifest(staging_dir)
        if target_dir.exists():
            backup_dir = RELEASE_ROOT / f".{target_dir.name}.old-{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            os.replace(target_dir, backup_dir)
        try:
            os.replace(staging_dir, target_dir)
        except OSError:
            if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
                os.replace(backup_dir, target_dir)
            raise
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    if backup_dir is not None:
        shutil.rmtree(backup_dir, ignore_errors=True)
    return target_dir


def print_release_summary(release_dir: Path) -> None:
    print(f"归档：{release_dir}")
    for path in sorted(release_dir.iterdir(), key=lambda item: item.name):
        if path.is_file():
            print(f"  {path.name}  {path.stat().st_size:,} B")


def main() -> int:
    parser = argparse.ArgumentParser(description="归档 RamC 发布产物并生成校验清单")
    parser.add_argument(
        "--version", default=None, help="默认取 app/core/constants.py 的 APP_VERSION"
    )
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 release/v<版本>/")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不复制/压缩")
    parser.add_argument(
        "--verify-only", action="store_true", help="只复核已有归档的 SHA256 与字节数"
    )
    args = parser.parse_args()

    version = args.version or app_version()
    build_version = installer_version()
    if build_version and build_version != version:
        raise SystemExit(f"版本不一致：APP_VERSION={version}，installer VERSION={build_version}")

    if args.verify_only:
        release_dir = RELEASE_ROOT / f"v{version}"
        ok, problems = verify_manifest(release_dir)
        print(f"复核 {release_dir}：{'PASS' if ok else 'FAIL'}")
        for problem in problems:
            print(f"  - {problem}")
        return 0 if ok else 1

    release_dir = archive(version, force=args.force, dry_run=args.dry_run)
    if not args.dry_run:
        print_release_summary(release_dir)
        ok, problems = verify_manifest(release_dir)
        if not ok:
            for problem in problems:
                print(f"  - {problem}")
            return 1
        print("SHA256 / 字节数复核：PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
