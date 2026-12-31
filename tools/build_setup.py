"""build_setup.py - 打包自建安装器，并可选地做一次静默安装/卸载验证。

用法（在仓库根目录）：
    python tools\\build_setup.py            # 只打包
    python tools\\build_setup.py --verify   # 打包 + 装到临时目录再卸掉

产物：dist\\RamC-<version>-Setup.exe
前置：dist\\RamC.exe 必须是最新的（先跑 tools\\build_installer.py）。
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.console import ensure_utf8_stdio  # noqa: E402
from app.core.constants import APP_VERSION  # noqa: E402
from app.core.winpath import trusted_powershell_path  # noqa: E402

ensure_utf8_stdio()

SETUP_NAME = "RamC-Setup"


_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def write_version_module() -> Path:
    # AP138（L-6）：版本号写入 Python 源前严格校验字符集，禁止引号 / 换行注入
    if not _SAFE_VERSION_RE.fullmatch(str(APP_VERSION)):
        raise SystemExit(f"APP_VERSION 格式不合法，拒绝写入构建版本模块：{APP_VERSION!r}")
    path = ROOT / "installer" / "_build_version.py"
    path.write_text(f'"""构建期生成，勿手改。"""\n\nVERSION = "{APP_VERSION}"\n', encoding="utf-8")
    return path


def build() -> Path:
    payload = ROOT / "dist" / "RamC.exe"
    if not payload.is_file():
        raise SystemExit(f"缺少载荷：{payload}（先构建主程序）")

    write_version_module()
    dist_dir = ROOT / "dist_setup"
    work_dir = ROOT / "build_setup"
    for stale in (dist_dir, work_dir):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(ROOT / "installer" / "setup.spec"),
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
    ]
    print(" ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    built = dist_dir / f"{SETUP_NAME}.exe"
    if not built.is_file():
        raise SystemExit(f"打包失败：{built} 不存在")
    target = ROOT / "dist" / f"RamC-{APP_VERSION}-Setup.exe"
    shutil.copy2(built, target)
    shutil.rmtree(dist_dir, ignore_errors=True)
    shutil.rmtree(work_dir, ignore_errors=True)
    print(f"安装器：{target}（{target.stat().st_size:,} B）")
    return target


def verify(setup_exe: Path) -> None:
    """静默装到临时目录，检查文件与卸载脚本，再执行卸载确认目录消失。"""
    sandbox = Path(tempfile.mkdtemp(prefix="ramc_setup_"))
    install_dir = sandbox / "RamC"
    print(f"验证安装目录：{install_dir}")
    log_path = sandbox / "setup.log"
    result = subprocess.run(
        [
            str(setup_exe),
            "--silent",
            "--dir",
            str(install_dir),
            "--no-shortcuts",
            "--no-registry",
            "--log",
            str(log_path),
        ],
        capture_output=True,
        timeout=180,
    )
    detail = log_path.read_text(encoding="utf-8-sig").strip() if log_path.exists() else "(无日志)"
    print(f"安装退出码 {result.returncode}：{detail}")
    if result.returncode != 0:
        raise SystemExit("静默安装失败")

    exe = install_dir / "RamC.exe"
    for required in (exe, install_dir / "Uninstall.cmd", install_dir / "uninstall.ps1"):
        if not required.is_file():
            raise SystemExit(f"安装结果缺少 {required.name}")

    version = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60)
    print(f"安装后的程序版本：{version.stdout.strip()}（退出码 {version.returncode}）")
    if APP_VERSION not in version.stdout:
        raise SystemExit("安装后的 exe 版本与预期不一致")

    subprocess.run(
        [
            str(trusted_powershell_path()),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(install_dir / "uninstall.ps1"),
        ],
        check=False,
        timeout=120,
    )
    deadline = time.time() + 20
    while install_dir.exists() and time.time() < deadline:
        time.sleep(0.5)
    if install_dir.exists():
        raise SystemExit(f"卸载后目录仍在：{install_dir}")
    print("卸载验证通过：目录已删除")
    shutil.rmtree(sandbox, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包 RamC 安装器")
    parser.add_argument("--verify", action="store_true", help="打包后做静默安装/卸载验证")
    parser.add_argument("--verify-only", action="store_true", help="只验证现有安装器")
    args = parser.parse_args(argv)

    setup_exe = ROOT / "dist" / f"RamC-{APP_VERSION}-Setup.exe"
    if not args.verify_only:
        setup_exe = build()
    if args.verify or args.verify_only:
        verify(setup_exe)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
