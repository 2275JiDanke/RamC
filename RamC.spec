# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置。

体积主要来自 Qt：PySide6 完整包约 200 MB，只保留 QtCore/QtGui/QtWidgets/QtNetwork
（图标是构建期预渲染的 PNG 遮罩，运行时不需要 QtSvg）能把单文件压到 40 MB 以内。这里用 excludes
显式排掉用不到的模块——它们会被 Analysis 扫进来，但运行时一次也不会用到。

改代码后如果新引入了别的 Qt 模块（Qml/Charts/WebEngine…），要同时把这里和下面的
DROP_DLL_PREFIXES 一起改，否则会得到「源码能跑、exe 起不来」。

两种产物：
  - 默认 onefile（`dist/RamC.exe`）：单个文件，分发方便，但每次启动都要把
    Qt 解压到临时目录，冷启动多 2-4 秒；
  - `RAMC_ONEDIR=1`：目录版（`dist/RamC/RamC.exe`），启动不再解压，
    安装包就用它作为载荷（见 installer/ 与 tools/build_installer.py）。
"""

import os
import sys

ROOT = os.path.abspath(".")
sys.path.insert(0, ROOT)

ONEDIR = os.environ.get("RAMC_ONEDIR") == "1"

from app.core.constants import APP_NAME, APP_VERSION  # noqa: E402

# 用不到的 Qt 子模块：图表、多媒体、Web 内核、3D、QML 全家桶、数据库、测试框架等
UNUSED_QT = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DExtras", "PySide6.Qt3DAnimation",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtLocation", "PySide6.QtSerialPort",
    "PySide6.QtSensors", "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtRemoteObjects",
    "PySide6.QtStateMachine", "PySide6.QtTextToSpeech", "PySide6.QtUiTools",
]
# 标准库里明显用不到的重量级模块
UNUSED_STDLIB = ["tkinter", "unittest", "pydoc", "doctest", "pytest", "setuptools", "pip", "numpy"]

version_file = os.path.join(ROOT, "version_info.txt")
if not os.path.exists(version_file):
    version_file = None

a = Analysis(
    ["main.py"],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=UNUSED_QT + UNUSED_STDLIB,
    noarchive=False,
    optimize=0,
)

# PySide6 的 hook 会 collect_dynamic_libs 整个包，把每一条 Qt6*.dll 都塞进来，
# 只靠 excludes 拦不住它们——必须在 Analysis 之后按名字过滤。
DROP_DLL_PREFIXES = tuple(
    "qt6" + name
    for name in (
        "qml", "qmlmodels", "qmlworkerscript", "quick", "quickwidgets", "quickcontrols2",
        "pdf", "pdfwidgets", "opengl", "openglwidgets", "virtualkeyboard",
        "designer", "help", "uitools", "sql", "test", "charts", "graphs",
        "multimedia", "multimediawidgets", "webengine", "webenginecore", "webenginewidgets",
        "webchannel", "websockets", "bluetooth", "nfc", "positioning", "location",
        "serialport", "sensors", "remoteobjects", "statemachine", "texttospeech",
        "datavisualization", "spatialaudio", "3dcore", "3drender", "3dinput", "3dlogic",
        "3dextras", "3danimation",
    )
)
# 只留 Windows 平台插件、ICO 图标插件、原生样式；其余插件（tls/imageformats 等）用不到
KEEP_PLUGIN_PREFIXES = (
    "pyside6/plugins/platforms/qwindows.dll",
    "pyside6/plugins/styles/",
    "pyside6/plugins/imageformats/qico.dll",
)


def _keep(entry):
    name = entry[0].replace("\\", "/").lower()
    if name.startswith("pyside6/opengl32sw.dll"):
        return False  # 软件 OpenGL 回退，QtWidgets 程序用不到（7 MB）
    if name.startswith("pyside6/translations/"):
        return False  # 没有 QTranslator，Qt 自带翻译表用不上
    if "/plugins/" in name:
        return name.startswith(KEEP_PLUGIN_PREFIXES)
    if "/" in name and name.split("/")[-1].startswith(DROP_DLL_PREFIXES):
        return False
    return True


a.binaries = [entry for entry in a.binaries if _keep(entry)]
pyz = PYZ(a.pure)

if ONEDIR:
    # 目录版：exe 只带入口，其余进 _internal/，由 COLLECT 复制——启动时不再解压
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="RamC",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=["ramc.ico"],
        version=version_file,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="RamC",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="RamC",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=["ramc.ico"],
        version=version_file,
    )
