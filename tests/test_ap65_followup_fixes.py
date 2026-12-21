"""AP65 回归测试：自检动态语言、本地模型线程收尾、延迟回调上下文。

覆盖本轮 3 项：
1. 设置页自检结论与等级标签在运行期切换语言后一致；
2. 主窗口本地模型扫描/卸载线程不捕获窗口，销毁后安全收尾；
3. UI 中所有 QTimer.singleShot 都带 QObject 上下文，目标销毁后自动丢弃。
"""

from __future__ import annotations

import ast
import pathlib
import re
from typing import List

import pytest
from PySide6.QtCore import QObject, Signal

from app.core import doctor, i18n
from app.core.config import Config
from app.ui.async_bridge import emit_signal_if_alive


@pytest.fixture(autouse=True)
def _restore_i18n():
    i18n.reset()
    yield
    i18n.reset()


# ----------------------------------------------------------------------
# 1. 自检页运行期语言切换与等级标签
# ----------------------------------------------------------------------
def test_doctor_level_label_and_conclusion_text_are_localized():
    expected = {
        "zh-CN": "注意",
        "zh-TW": "注意",
        "en": "Warning",
        "ja": "注意",
    }
    for locale, label in expected.items():
        i18n.set_language(locale)
        check = doctor.Check("admin", doctor.LEVEL_WARN, "Title", "Because", "Do it")
        assert check.level_label == label
        assert check.level_label in check.text
        assert i18n.tr("下一步：") in check.text

    i18n.set_language("en")
    check = doctor.Check("admin", doctor.LEVEL_WARN, "Title", "Because", "Do it")
    assert check.text.startswith("[Warning] Title")
    assert "Next: Do it" in check.text


def test_settings_doctor_retranslates_from_saved_inputs(config: Config, monkeypatch):
    from app.ui.settings import SettingsPage

    class FakeScanner:
        last_scan_ms = 12.0

        def __init__(self, _config):
            pass

        def scan(self, _rules=None, **_kwargs):
            return []

    monkeypatch.setattr("app.core.scanner.AgentScanner", FakeScanner)
    page = SettingsPage(config)
    try:
        page._run_doctor()
        assert page._last_doctor_inputs is not None
        assert "项检查" in page.lbl_doctor.text()

        i18n.set_language("en")
        page.retranslate_doctor()
        text = page.lbl_doctor.text()
        assert "checks" in text
        assert "项检查" not in text
        assert "【" not in text
        assert not re.search(r"[\u4e00-\u9fff]", text)

        i18n.set_language("ja")
        page.retranslate_doctor()
        text = page.lbl_doctor.text()
        assert "件のチェック" in text
        assert "次へ：" in text
        assert "项检查" not in text
    finally:
        page.deleteLater()


# ----------------------------------------------------------------------
# 2. 本地模型后台线程生命周期
# ----------------------------------------------------------------------
def test_emit_signal_if_alive_handles_deleted_and_alive_signal(qapp):
    from shiboken6 import delete

    class _Source(QObject):
        sig = Signal(object)

    alive = _Source()
    seen: List[object] = []
    alive.sig.connect(seen.append)
    assert emit_signal_if_alive(alive.sig, {"ok": True}) is True
    assert seen == [{"ok": True}]

    dead = _Source()
    dead_signal = dead.sig
    delete(dead)
    assert emit_signal_if_alive(dead_signal, {"ok": True}) is False


def test_main_window_llm_workers_do_not_capture_window(
    main_window, monkeypatch, qtbot
):
    from app.core import llm as llm_core

    calls = []

    class _FakeThread:
        def __init__(self, target=None, name=None, daemon=None):
            calls.append((target, name))

        def start(self):
            pass

    monkeypatch.setattr("app.ui.main_window.threading.Thread", _FakeThread)
    monkeypatch.setattr(
        llm_core,
        "scan_llm",
        lambda section: llm_core.LlmSnapshot(
            enabled=True,
            providers=[],
            gpu=llm_core.GpuInfo("", 0, 0),
            scanned_ts=1.0,
        ),
    )

    window = main_window
    window._llm_last_scan = 0.0
    window.show()
    if not calls:
        assert window._request_llm_refresh(force=True)
    assert calls and calls[-1][1] == "res-llm-scan"
    scan_worker = calls[-1][0]

    window._llm_scanning = False
    window._on_llm_unload_all("ollama", ["m1"])
    assert calls[-1][1] == "res-llm-unload"
    unload_worker = calls[-1][0]

    for worker in (scan_worker, unload_worker):
        cells = [cell.cell_contents for cell in (worker.__closure__ or ())]
        assert all(value is not window for value in cells)

    # 退出时 abort 已置位：即使线程随后跑完，也不再 emit 完成信号。
    window._llm_abort.set()
    window._llm_scanning = True
    window._llm_unloading = True
    scan_worker()
    unload_worker()
    qtbot.wait(20)
    assert window._llm_scanning is True
    assert window._llm_unloading is True


# ----------------------------------------------------------------------
# 3. 延迟回调上下文生命周期
# ----------------------------------------------------------------------
def test_all_ui_single_shot_calls_pass_a_context_object():
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "ui"
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "singleShot"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "QTimer"
            ):
                continue
            if len(node.args) < 3:
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_help_render_detail_timer_uses_page_context(qtbot, monkeypatch):
    from app.ui import help as help_mod
    from app.ui import tokens as tk

    calls = []

    class _FakeTimer:
        @staticmethod
        def singleShot(ms, context, callback):
            calls.append((ms, context, callback))

    monkeypatch.setattr(help_mod, "QTimer", _FakeTimer)
    page = help_mod.HelpPage(tk.current())
    qtbot.addWidget(page)
    page._render_detail(0, preserve_scroll=True)
    assert calls
    assert calls[0][0] == 0
    assert calls[0][1] is page


def test_notification_delete_timer_uses_dialog_context(qtbot, monkeypatch, tmp_path):
    from app.core.notifications import NotificationStore
    from app.ui import notifications_dialog as notif_mod

    store = NotificationStore(tmp_path / "notifications.json")
    store.add("alert", "Title 1", "Body")
    store.add("alert", "Title 2", "Body")
    dialog = notif_mod.NotificationCenterDialog(store)
    qtbot.addWidget(dialog)
    dialog.show()

    calls = []

    class _FakeTimer:
        @staticmethod
        def singleShot(ms, context, callback):
            calls.append((ms, context, callback))

    monkeypatch.setattr(notif_mod, "QTimer", _FakeTimer)
    dialog._delete_item(dialog.cards[0].item.id)
    assert calls
    assert calls[0][0] == 0
    assert calls[0][1] is dialog