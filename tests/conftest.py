"""pytest 公共夹具：离屏 Qt、隔离的配置/数据目录、常用构造器。

为什么把 APPDATA / LOCALAPPDATA 改到临时目录：
  测试会构造 Config()、MainWindow()、HistoryStore()，它们默认写到用户目录。
  不隔离的话「跑一次测试 = 弄脏一次真实配置」，CI 上也容易串味。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 必须在导入 PySide6 之前设好，否则平台插件已经初始化
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def sandbox(tmp_path_factory):
    """会话级沙箱：整个测试进程的配置与历史都写在临时目录里。"""
    base = tmp_path_factory.mktemp("res_sandbox")
    roaming = base / "roaming"
    local = base / "local"
    roaming.mkdir()
    local.mkdir()
    os.environ["APPDATA"] = str(roaming)
    os.environ["LOCALAPPDATA"] = str(local)
    yield base


@pytest.fixture(autouse=True)
def reset_datadir():
    """每个用例后清掉 `--data-dir` 覆盖，避免进程内互相污染。"""
    from app.core import datadir

    datadir.clear_override()
    yield
    datadir.clear_override()


@pytest.fixture(scope="session", autouse=True)
def qt_application(qapp):
    """所有用例都先有 QApplication：Tokens 会查 QFontDatabase，没有 app 会直接崩。"""
    yield qapp


@pytest.fixture
def config(tmp_path):
    """每个用例一份独立配置（历史落在同目录的 history.jsonl）。"""
    from app.core.config import Config

    return Config(str(tmp_path / "config.json"))


@pytest.fixture
def main_window(config, qtbot):
    """真实主窗口（离屏），关闭时走正常退出流程。

    界面冒烟不依赖真实扫描：关掉自动扫描，避免每个用例都起后台线程枚举
    Windows 进程。扫描本身由 test_scanner / test_scan_service 覆盖。

    teardown 必须把 Qt 对象真正销毁：只 close() 时窗口仍挂在 QApplication
    下，累计几十个窗口后每个新用例的构造都会变慢，全量从 1 分钟拖到 14 分钟。
    """
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    # 测试夹具不弹出首启欢迎弹窗，避免模态窗口干扰键盘 / 焦点类用例
    config.set("meta.welcome_notice_dismissed", True)
    window = MainWindow(config)
    qtbot.addWidget(window)
    yield window
    window._quitting = True
    window._settle_watchdog.stop()
    window.schedule_controller.stop()
    window.scan_service.stop()
    window.scan_service.shutdown()
    window.cleanup_service.shutdown()
    window.close()
    window.deleteLater()
    # 只投递 DeferredDelete，不启动事件循环：qtbot.wait 会在 teardown 中再建
    # QSignalSpy/事件循环，部分 Qt 版本下会在窗口销毁瞬间触发访问冲突。
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
