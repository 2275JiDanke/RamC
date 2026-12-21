# -*- mode: python ; coding: utf-8 -*-
"""安装器打包配置：单文件、无控制台、带品牌图标，载荷是 dist 里的单文件 exe。"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(SPEC))          # noqa: F821 - SPEC 由 PyInstaller 注入
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

a = Analysis(
    [os.path.join(HERE, "setup_app.py")],
    pathex=[REPO, HERE],
    binaries=[],
    datas=[(os.path.join(REPO, "dist", "RamC.exe"), ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "PIL", "numpy", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="RamC-Setup",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=os.path.join(HERE, "setup.ico"),
)
