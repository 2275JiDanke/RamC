"""build_installer.py - 产出「目录版 + 便携 zip + 安装包」。

为什么要有独立脚本：
  1. 目录版要设置 RAMC_ONEDIR=1 再跑 PyInstaller，这一步容易漏，漏了就得到
     「以为在打包安装载荷、实际又打了个 onefile」；
  2. 便携 zip 与安装包必须用**同一份**目录版，避免「zip 里新、安装包里旧」；
  3. Inno Setup 不是人人都有，缺 ISCC 时要给出可执行的替代方案而不是报错退出。

用法：
  python tools/build_installer.py              # 只打包目录版 + 便携 zip
  python tools/build_installer.py --build      # 先重新打包再压缩
  python tools/build_installer.py --build --iss  # 额外调 ISCC 生成 setup.exe

产物：
  dist/RamC/                      目录版（安装载荷）
  dist/RamC-<ver>-portable.zip    便携版
  dist/installer/RamC-<ver>-setup.exe   （仅当找到 ISCC）
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.console import ensure_utf8_stdio  # noqa: E402

ensure_utf8_stdio()

DIST = ROOT / "dist"
PAYLOAD = DIST / "RamC"
SPEC = ROOT / "RamC.spec"

ISCC_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files (x86)\Inno Setup 5\ISCC.exe"),
]


def app_version() -> str:
    sys.path.insert(0, str(ROOT))
    from app.core.constants import APP_VERSION

    return APP_VERSION


def _run(command: list[str], env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True, env=env)


def build_payload(python: str) -> Path:
    """用同一份 spec、开 RAMC_ONEDIR 打目录版。"""
    _run([python, "tools/version_info.py"])
    env = dict(os.environ, RAMC_ONEDIR="1")
    _run(
        [
            python,
            "-m",
            "PyInstaller",
            str(SPEC),
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(ROOT / "build_onedir"),
        ],
        env=env,
    )
    exe = PAYLOAD / "RamC.exe"
    if not exe.exists():
        raise SystemExit(f"打包后找不到 {exe}，检查 spec 里的 ONEDIR 分支")
    return PAYLOAD


PORTABLE_TOP_LEVEL = frozenset({"RamC.exe", "_internal"})
PORTABLE_EXCLUDED_SUFFIXES = (".pdb", ".log", ".tmp", ".bak", ".orig", ".rej")


def portable_files(payload: Path) -> list[Path]:
    """便携包白名单：只收 RamC.exe 与 _internal/，拒绝链接与调试/日志残留。"""
    selected: list[Path] = []
    for path in sorted(payload.rglob("*")):
        if path.is_symlink():
            raise SystemExit(f"便携载荷包含符号链接，已拒绝打包：{path}")
        if not path.is_file():
            continue
        rel = path.relative_to(payload)
        if not rel.parts or rel.parts[0] not in PORTABLE_TOP_LEVEL:
            continue
        if rel.parts[0] == "RamC.exe" and len(rel.parts) != 1:
            continue
        if rel.parts[0] == "_internal" and len(rel.parts) < 2:
            continue
        if path.suffix.lower() in PORTABLE_EXCLUDED_SUFFIXES:
            continue
        selected.append(path)
    if not (payload / "RamC.exe").is_file():
        raise SystemExit(f"便携载荷缺少 RamC.exe：{payload}")
    return selected


def make_zip(payload: Path, version: str) -> Path:
    target = DIST / f"RamC-{version}-portable.zip"
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in portable_files(payload):
            bundle.write(path, Path("RamC") / path.relative_to(payload))
    return target


def find_iscc() -> Path | None:
    for candidate in ISCC_CANDIDATES:
        if candidate.exists():
            return candidate
    found = shutil.which("iscc")
    return Path(found) if found else None


def make_setup(python: str, version: str) -> Path | None:
    iscc = find_iscc()
    if iscc is None:
        print(
            "没找到 ISCC.exe（Inno Setup 未安装）。可选两条路：\n"
            "  1. 现在就能用：dist\\RamC-*-portable.zip 解压后跑 "
            "installer\\install.ps1（免管理员，装到 %LOCALAPPDATA%）\n"
            "  2. 要 setup.exe：装 Inno Setup 6 后重跑 "
            "python tools/build_installer.py --iss"
        )
        return None
    out_dir = DIST / "installer"
    out_dir.mkdir(parents=True, exist_ok=True)
    _run(
        [
            str(iscc),
            f"/DAppVersion={version}",
            f"/O{out_dir}",
            str(ROOT / "installer" / "RamC.iss"),
        ]
    )
    setups = sorted(out_dir.glob("*.exe"), key=lambda path: path.stat().st_mtime, reverse=True)
    return setups[0] if setups else None


def main() -> int:
    parser = argparse.ArgumentParser(description="打包 RamC 的目录版 / 便携版 / 安装包")
    parser.add_argument("--build", action="store_true", help="先重新打目录版（否则复用 dist/RamC）")
    parser.add_argument("--iss", action="store_true", help="尝试调用 Inno Setup 生成 setup.exe")
    parser.add_argument("--python", default=sys.executable, help="用于打包的解释器")
    args = parser.parse_args()

    version = app_version()
    if args.build or not (PAYLOAD / "RamC.exe").exists():
        build_payload(args.python)

    zip_path = make_zip(PAYLOAD, version)
    size_mb = zip_path.stat().st_size / 1024 / 1024
    print(f"便携版：{zip_path}  ({size_mb:.1f} MB)")

    if args.iss:
        setup = make_setup(args.python, version)
        if setup is not None:
            print(f"安装包：{setup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
