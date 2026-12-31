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
    # 辅助功能偏好与会话语言固定，避免英文 CI runner 的“关闭动画”设置影响动效用例
    os.environ["RAMC_A11Y_REDUCE_MOTION"] = "0"
    os.environ["RAMC_A11Y_HIGH_CONTRAST"] = "0"
    from app.core import a11y_prefs

    a11y_prefs.reset_cache()
    yield base


@pytest.fixture(autouse=True)
def deterministic_runtime_defaults(monkeypatch):
    """让各用例的默认前提固定，不受运行机器语言 / 是否提权影响。

    - 简体中文是测试文案的基准语言；需要其他语言的用例会在正文里主动 set_language；
    - 提权分支（eco / update / scene_snapshot / disk_clean）在真实管理员终端才会触发，
      用例默认按普通用户行为断言，专项提权用例可在正文里再 monkeypatch 为 True。
    """
    from app.core import disk_clean, eco, elevate, i18n, memory, scene_snapshot, update
    from app.ui import main_window as main_window_module
    from app.ui import settings as settings_module

    # 有些用例会调用 i18n.reset()，因此连“系统语言”也固定为简体中文
    i18n.set_system_locale_override("zh_CN")
    i18n.set_language("zh-CN")
    monkeypatch.setattr(eco, "is_elevated", lambda: False)
    monkeypatch.setattr(update, "is_elevated", lambda: False)
    monkeypatch.setattr(scene_snapshot, "_is_elevated", lambda: False)
    monkeypatch.setattr(disk_clean.DiskCleanScanner, "_is_elevated", lambda self: False)
    # GitHub Actions 的 windows-latest runner 默认是管理员令牌；清理与告警的
    # 提权安全分支会因此要求目标会话/完整性一致并跳过，导致普通用户前提的
    # 用例在 CI 上整批失败。这里与上面的提权开关一致，默认按普通用户运行；
    # 专项提权用例可在正文里自行 monkeypatch 为 True。
    monkeypatch.setattr(memory, "is_admin", lambda: False)
    monkeypatch.setattr(elevate, "is_admin", lambda: False)
    monkeypatch.setattr(main_window_module, "is_admin", lambda: False)
    monkeypatch.setattr(settings_module, "is_admin", lambda: False)
    yield
    i18n.set_language("zh-CN")
    i18n.set_system_locale_override(None)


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
