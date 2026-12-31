"""界面冒烟：主窗口装配、换肤、页面切换、设置项落地。

不做像素级断言（离屏没有真字体），只守住「点了有反应、配置真的变了」。
"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app.ui import tokens as tk


def test_main_window_builds(main_window):
    window = main_window

    assert window.stack.count() == 6
    assert window.dashboard is not None
    assert window.settings_page is not None
    assert tk.current().accent, "令牌应已注入"


def test_legacy_ignore_notice_is_visible_until_acknowledged(tmp_path):
    """旧忽略名单迁移提示：设置页可见，点「知道了」后永久收起。"""
    from app.core.config import Config
    from app.ui.main_window import MainWindow

    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"version": 5, "monitor": {"unmatched_ignore": ["python.exe"]}}),
        encoding="utf-8",
    )
    config = Config(str(path))
    config.set("monitor.auto_scan", False)
    window = MainWindow(config)
    try:
        page = window.settings_page
        assert not page.ignore_scope_notice.isHidden()
        window._show_ignore_scope_notice()
        assert config.get("monitor.ignore_scope_toast_shown") is True
        page._ack_ignore_scope_notice()
        assert page.ignore_scope_notice.isHidden()
        assert config.get("monitor.ignore_scope_notice") is False
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()


def test_switch_page_updates_stack(main_window):
    window = main_window

    window._switch_page(2)
    QTest.qWait(220)  # 等淡入动画结束

    assert window.stack.currentIndex() == 2
    assert window.nav_group.button(2).isChecked()


def test_accent_hex_takes_effect(main_window):
    window = main_window
    page = window.settings_page

    page.edt_accent.setText("8B5CF6")
    page._on_accent_hex()

    # AP-171：输入只进草稿，点击「应用」才写盘并触发换肤
    assert str(window.config.get("ui.accent")).upper() != "#8B5CF6"
    assert str(page._app_value("ui.accent")).upper() == "#8B5CF6"
    assert page._apply_appearance_draft() is True
    assert str(window.config.get("ui.accent")).upper() == "#8B5CF6"
    # 外观重建走 60ms 合并（防止输入框/滑块连发把界面冻住），测试里直接落地
    window._flush_theme()
    assert tk.current().accent.upper() == "#8B5CF6"


def test_accent_invalid_input_is_rejected(main_window):
    window = main_window
    page = window.settings_page
    before = str(window.config.get("ui.accent"))

    page.edt_accent.setText("oops")
    page._on_accent_hex()

    assert str(window.config.get("ui.accent")) == before
    assert page.edt_accent.text().startswith("#")


def test_font_combo_apply_and_reset(main_window):
    window = main_window
    page = window.settings_page
    combo = page.cmb_font

    assert combo.count() >= 1 and combo.itemText(0).startswith("自动")
    assert combo.isEditable(), "要能直接输入字体名"

    combo.setCurrentIndex(0)
    page._apply_family("ui.font_family", combo)
    assert str(window.config.get("ui.font_family")) == ""

    page._select_family(combo, "NotARealFont_X")
    assert combo.currentText() == "NotARealFont_X", "配置值不在列表时要如实显示"


def test_animation_toggle_reaches_tokens(main_window):
    window = main_window
    page = window.settings_page

    page.seg_motion.setCurrentIndex(2, animate=False)
    page._on_motion_changed(2)
    assert window.config.get("ui.motion_level") == "full"
    assert page._apply_appearance_draft() is True
    assert window.config.get("ui.motion_level") == "off"
    assert window.config.get("ui.show_animations") is False
    window._flush_theme()
    assert tk.current().animations is False
    assert tk.current().motion_level == "off"

    page.seg_motion.setCurrentIndex(1, animate=False)
    page._on_motion_changed(1)
    assert page._apply_appearance_draft() is True
    assert window.config.get("ui.motion_level") == "low"
    assert window.config.get("ui.show_animations") is True
    window._flush_theme()
    assert tk.current().animations is True
    assert tk.current().motion_low is True

    page.seg_motion.setCurrentIndex(0, animate=False)
    page._on_motion_changed(0)
    assert page._apply_appearance_draft() is True
    window._flush_theme()
    assert tk.current().animations is True
    assert tk.current().motion_level == "full"


def test_theme_rebuild_skips_identical_stylesheet(main_window):
    """同一份 QSS 不该重设：app.setStyleSheet 每次都按全量控件重新 polish。"""
    window = main_window
    applied = window._theme_applied

    window._apply_theme()
    assert window._theme_applied == applied, "同串又刷了一遍样式表"

    window.settings_page._apply_accent("#F97316")
    assert window.settings_page._apply_appearance_draft() is True
    window._flush_theme()
    assert window._theme_applied == applied + 1, "主色变了却没重建"

    window.settings_page._apply_accent("#22D3EE")
    assert window.settings_page._apply_appearance_draft() is True
    window._flush_theme()


def test_scale_slider_defers_commit(main_window):
    """AP-171：拖字号滑块只改草稿，点「应用」才一次性落盘并换肤。"""
    window = main_window
    page = window.settings_page

    page.sld_scale.setValue(130)
    assert str(window.config.get("ui.font_scale")) != "130", "拖动中途就写盘了"
    assert page.lbl_scale.text() == "130%"
    assert page._appearance_draft.value("ui.font_scale", 100) == 130

    assert page._apply_appearance_draft() is True
    assert int(window.config.get("ui.font_scale")) == 130
    window._flush_theme()
    assert tk.current().font_scale == 1.3

    page.sld_scale.setValue(100)
    assert page._apply_appearance_draft() is True
    window._flush_theme()


def test_elevation_row_reflects_privilege(main_window):
    from app.core.memory import is_admin

    page = main_window.settings_page

    assert hasattr(page, "btn_elevate")
    assert page.btn_elevate.isEnabled() is (not is_admin())


def test_dashboard_lists_unmatched_and_emits_rule_request(main_window):
    from app.core.scanner import ProcessMatch

    page = main_window.dashboard
    requested = []
    ignored = []
    # 主窗口默认把按钮接到「一键受管 / 写忽略名单」；测试只验证信号，先断开入口
    page.unmatchedRuleRequested.disconnect()
    page.unmatchedRuleRequested.connect(requested.append)
    page.unmatchedQuickAddRequested.disconnect()
    page.unmatchedQuickAddRequested.connect(requested.append)
    page.unmatchedIgnoreRequested.disconnect()
    page.unmatchedIgnoreRequested.connect(lambda proc, scope: ignored.append((proc.pid, scope)))
    page.set_unmatched(
        [
            ProcessMatch(
                pid=4321,
                name="NewAgent.exe",
                memory_mb=912.4,
                private_mb=1200.0,
                cmdline=r"c:\apps\newagent\newagent.exe --serve",
                exe_path=r"c:\apps\newagent\newagent.exe",
            )
        ]
    )

    assert not page.unmatched_card.isHidden()
    assert page.chip_unmatched.text() == "未收录 1 个"
    assert len(page._unmatched_buttons) == 1
    assert len(page._unmatched_ignore_buttons) == 1
    page._unmatched_buttons[0].click()
    page._unmatched_ignore_buttons[0].menu().actions()[0].trigger()
    assert len(requested) == 1 and requested[0].name == "NewAgent.exe"
    assert ignored == [(4321, "path")]

    page.set_unmatched([])
    assert page.unmatched_card.isHidden()


def test_dashboard_empty_hint_follows_rows(main_window):
    """表里没有 Agent 时给一句解释，有数据就收起；否则整块空白像是坏了。"""
    page = main_window.dashboard
    page.statuses = []
    page._sync_empty_hint()
    # 用 isHidden 而不是 isVisible：离屏测试里窗口没 show，isVisible 恒为 False
    assert not page.empty_hint.isHidden()
    assert page.empty_hint.geometry() == page.tree.viewport().geometry()

    page.statuses = [object()]  # 只要非空即可，几何同步不依赖具体状态字段
    page._sync_empty_hint()
    assert page.empty_hint.isHidden()


def test_add_rule_for_prefills_process_name(main_window, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from app.ui import settings_rules as rules_module

    captured = {}

    class FakeDialog:
        def __init__(self, rule=None, parent=None):
            captured["rule"] = dict(rule or {})

        def exec(self):
            return QDialog.Accepted

        def values(self):
            rule = captured["rule"]
            return {
                "name": rule["name"],
                "vendor": rule["vendor"],
                "process_names": rule["process_names"],
                "exe_keywords": [],
                "cmdline_keywords": [],
                "exclude_keywords": [],
                "enabled": True,
                "include_children": True,
            }

    monkeypatch.setattr(rules_module, "RuleDialog", FakeDialog)
    page = main_window.settings_page
    page.add_rule_for("NewAgent.exe")

    assert captured["rule"]["process_names"] == ["NewAgent.exe"]
    assert captured["rule"]["name"] == "NewAgent"
    assert any(rule.get("name") == "NewAgent" for rule in main_window.config.rules)
    assert page.seg_section.currentIndex() == 2, "应切到规则分区"


def test_add_rule_from_template_prefills_and_saves(main_window, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from app.core.rule_templates import get_template
    from app.ui import settings_rules as rules_module

    captured = {}

    class FakePicker:
        def __init__(self, parent=None):
            pass

        def exec(self):
            return QDialog.Accepted

        def selected_template(self):
            return get_template("tpl-ollama")

    class FakeDialog:
        def __init__(self, rule=None, parent=None):
            captured["rule"] = dict(rule or {})

        def exec(self):
            return QDialog.Accepted

        def values(self):
            rule = captured["rule"]
            return {
                "name": rule["name"],
                "vendor": rule["vendor"],
                "process_names": rule["process_names"],
                "exe_keywords": rule["exe_keywords"],
                "cmdline_keywords": rule["cmdline_keywords"],
                "exclude_keywords": rule["exclude_keywords"],
                "enabled": rule["enabled"],
                "include_children": rule["include_children"],
            }

    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(rules_module, "RuleTemplateDialog", FakePicker)
    monkeypatch.setattr(rules_module, "RuleDialog", FakeDialog)
    # beta0.0.13 起 Ollama 已成为内置档案，模板保存会先弹出重叠确认；测试显式确认继续
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page = main_window.settings_page
    page._add_rule_from_template()

    assert captured["rule"]["process_names"] == ["ollama.exe", "ollama app.exe"]
    assert "alert_mb" not in captured["rule"], "限值是本机偏好，模板不应携带"
    added = next(
        rule
        for rule in main_window.config.rules
        if rule["name"] == "Ollama" and not rule.get("builtin")
    )
    assert added["process_names"] == ["ollama.exe", "ollama app.exe"]


def test_add_rule_from_template_strips_limit_even_if_template_has_one(main_window, monkeypatch):
    """即便将来模板带上限值，进入对话框前也要摘掉，由用户自己从「跟随默认」决定。"""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QDialog

    from app.ui import settings_rules as rules_module

    captured = {}

    class FakePicker:
        def __init__(self, parent=None):
            pass

        def exec(self):
            return QDialog.Accepted

        def selected_template(self):
            return SimpleNamespace(
                to_rule=lambda: {
                    "name": "Tpl",
                    "vendor": "V",
                    "process_names": ["tpl.exe"],
                    "exe_keywords": [],
                    "cmdline_keywords": [],
                    "exclude_keywords": [],
                    "enabled": True,
                    "include_children": True,
                    "alert_mb": 512,
                }
            )

    class FakeDialog:
        def __init__(self, rule=None, parent=None):
            captured["rule"] = dict(rule or {})

        def exec(self):
            return QDialog.Rejected

    monkeypatch.setattr(rules_module, "RuleTemplateDialog", FakePicker)
    monkeypatch.setattr(rules_module, "RuleDialog", FakeDialog)
    main_window.settings_page._add_rule_from_template()

    assert captured["rule"]["name"] == "Tpl"
    assert "alert_mb" not in captured["rule"]


def test_rule_conflict_prompt_blocks_and_allows(main_window, monkeypatch):
    """保存前预检：选「否」不落盘，选「是」照常添加。"""
    from PySide6.QtWidgets import QMessageBox

    from app.ui import settings_rules as rules_module

    page = main_window.settings_page
    before = len(main_window.config.rules)
    candidate = {
        "name": "豆包副本",
        "vendor": "自定义",
        "process_names": ["Doubao.exe"],
        "exe_keywords": [],
        "cmdline_keywords": [],
        "exclude_keywords": [],
        "enabled": True,
        "include_children": True,
    }

    asked = {}

    def answer_no(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        asked["text"] = args[2]
        return QMessageBox.No

    monkeypatch.setattr(rules_module.QMessageBox, "question", answer_no)
    page._save_new_rule(dict(candidate))
    assert len(main_window.config.rules) == before, "选「否」时不应新增"
    assert "豆包" in asked["text"] and "进程名重叠" in asked["text"]

    monkeypatch.setattr(rules_module.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page._save_new_rule(dict(candidate))
    assert len(main_window.config.rules) == before + 1


def test_rule_move_up_changes_priority_and_keeps_selection(main_window):
    """规则表「上移」：顺序写回配置，重建表格后选中行仍跟着这条规则。"""
    window = main_window
    page = window.settings_page
    page._load_rules()
    moved = window.config.rules[1]["id"]
    page.rules_table.selectRow(1)
    page._move_rule(-1)

    assert [rule["id"] for rule in window.config.rules][0] == moved
    assert page.rules_table.currentRow() == 0
    assert page.rules_table.item(0, 0).data(Qt.UserRole) == moved


def test_rule_move_can_be_undone_with_button(main_window):
    """「撤销排序」只回退最近一次排序，并恢复选中行与按钮状态。"""
    window = main_window
    page = window.settings_page
    page._load_rules()
    before = [rule["id"] for rule in window.config.rules]
    moved = before[1]
    assert not page.btn_rule_undo.isEnabled()

    page.rules_table.selectRow(1)
    page._move_rule(-1)
    assert page.btn_rule_undo.isEnabled()

    messages: list = []
    page.statusMessage.connect(messages.append)
    page.btn_rule_undo.click()

    assert [rule["id"] for rule in window.config.rules] == before
    assert not page.btn_rule_undo.isEnabled()
    assert page.rules_table.currentRow() == 1
    assert page.rules_table.item(1, 0).data(Qt.UserRole) == moved
    assert messages and "已撤销最近一次排序" in messages[-1]


def test_rule_sort_ctrl_z_undoes_last_move(main_window):
    """规则表获得焦点时 Ctrl+Z 与撤销按钮等价。"""
    window = main_window
    page = window.settings_page
    page._load_rules()
    before = [rule["id"] for rule in window.config.rules]
    table = page.rules_table
    table.setFocus()
    table.setCurrentCell(1, 0)

    QTest.keyClick(table, Qt.Key_Up, Qt.ControlModifier)
    assert [rule["id"] for rule in window.config.rules][:2] == [before[1], before[0]]
    assert page.btn_rule_undo.isEnabled()

    QTest.keyClick(table, Qt.Key_Z, Qt.ControlModifier)
    assert [rule["id"] for rule in window.config.rules] == before
    assert not page.btn_rule_undo.isEnabled()


def test_rule_move_at_top_reports_and_keeps_order(main_window):
    window = main_window
    page = window.settings_page
    page._load_rules()
    before = [rule["id"] for rule in window.config.rules]
    messages: list = []
    page.statusMessage.connect(messages.append)

    page.rules_table.selectRow(0)
    page._move_rule(-1)

    assert [rule["id"] for rule in window.config.rules] == before
    assert messages and "已经在最前" in messages[-1]


def test_settings_cleanup_skip_summary_and_reset(main_window):
    """设置页能看到跳过名单摘要，并能一键全部恢复。"""
    window = main_window
    page = window.settings_page
    window.config.set("cleanup.skip_rule_ids", ["doubao", "cursor"])
    page.refresh_cleanup_skip()

    assert "2 个" in page.lbl_cleanup_skip.text()
    assert "豆包" in page.lbl_cleanup_skip.text()
    assert page.btn_clear_cleanup_skip.isEnabled()
    assert page.btn_manage_cleanup_skip.isEnabled()
    signals: list = []
    page.cleanupSkipChanged.connect(lambda: signals.append(True))

    page._clear_cleanup_skips()

    assert window.config.cleanup_skip_ids() == []
    assert page.lbl_cleanup_skip.text() == "当前没有跳过任何应用"
    assert not page.btn_clear_cleanup_skip.isEnabled()
    assert signals


def test_cleanup_skip_dialog_searches_and_removes_one(main_window):
    """管理对话框能按名称过滤，并逐条移出跳过名单。"""
    from app.ui.settings import CleanupSkipDialog

    window = main_window
    window.config.set("cleanup.skip_rule_ids", ["doubao", "cursor"])
    dialog = CleanupSkipDialog(window.config, window.settings_page)
    changed: list = []
    dialog.changed.connect(lambda: changed.append(True))
    try:
        assert dialog.list_items.count() == 2
        dialog.edt_search.setText("豆包")
        hidden = [
            dialog.list_items.item(row).isHidden() for row in range(dialog.list_items.count())
        ]
        assert hidden == [False, True]

        dialog.list_items.item(0).setSelected(True)
        dialog._remove_selected()

        assert window.config.cleanup_skip_ids() == ["cursor"]
        assert dialog.list_items.count() == 1
        assert changed
        assert "已移出 1 个" in dialog.lbl_status.text()
    finally:
        dialog.close()


def test_rule_ctrl_arrow_moves_row_and_persists(main_window):
    """Ctrl+↑/↓ 是不方便拖动时的等价路径，仍然走 reorder_rules 落盘。"""
    window = main_window
    page = window.settings_page
    page._load_rules()
    before = [rule["id"] for rule in window.config.rules]
    table = page.rules_table
    table.setFocus()
    table.setCurrentCell(1, 0)

    QTest.keyClick(table, Qt.Key_Up, Qt.ControlModifier)
    after = [rule["id"] for rule in window.config.rules]
    assert after[:2] == [before[1], before[0]]
    assert after[2:] == before[2:]
    assert table.currentRow() == 0

    QTest.keyClick(table, Qt.Key_Down, Qt.ControlModifier)
    assert [rule["id"] for rule in window.config.rules] == before
    assert table.currentRow() == 1


def test_rule_drag_moves_row_and_persists(main_window):
    """真实 dropEvent：第 2 行拖到第 1 行前，表格与配置顺序都要变。"""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    window = main_window
    page = window.settings_page
    page._load_rules()
    QApplication.processEvents()
    table = page.rules_table
    before = [rule["id"] for rule in window.config.rules]

    table.selectRow(1)
    mime = table.model().mimeData(
        [table.model().index(1, col) for col in range(table.columnCount())]
    )
    rect = table.visualRect(table.model().index(0, 0))
    event = QDropEvent(QPointF(rect.center()), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    table.dropEvent(event)
    QApplication.processEvents()

    assert event.isAccepted()
    after = [rule["id"] for rule in window.config.rules]
    assert after[0] == before[1]
    assert after[1] == before[0]
    assert after[2:] == before[2:]
    assert table.item(0, 0).data(Qt.UserRole) == before[1]


def test_rule_drag_is_rejected_while_searching(main_window):
    """搜索过滤时拖不动：先提示并重建表格，不能只改界面不改配置。"""
    from PySide6.QtWidgets import QApplication

    window = main_window
    page = window.settings_page
    page._load_rules()
    before = [rule["id"] for rule in window.config.rules]
    messages: list = []
    page.statusMessage.connect(messages.append)

    page.edt_rule_search.setText("豆包")
    page._on_rows_moved()
    QApplication.processEvents()

    assert [rule["id"] for rule in window.config.rules] == before
    assert messages and "不能拖动排序" in messages[-1]


def test_status_strip_pending_badge(main_window):
    window = main_window
    strip = window.status_strip
    strip.set_pending(2)
    assert strip.pending.isVisibleTo(window)
    assert "2 次" in strip.pending.text()
    assert "等 60 秒" in strip.pending.text()

    strip.set_pending(1, scanning=True)
    assert "等待扫描" in strip.pending.text()

    strip.set_pending(0)
    assert not strip.pending.isVisibleTo(window)


def _settle_pending_item() -> dict:
    return {
        "ref_ts": 1_700_000_000.0,
        "before": {"agent": 100.0},
        "names": {"agent": "Agent"},
        "freed": 100.0,
    }


def test_settle_scan_failure_is_visible_and_retryable(main_window, monkeypatch):
    """扫描失败不能把待回读永远留在「等待扫描」：转失败态并给重试入口。"""
    window = main_window
    item = _settle_pending_item()
    window._settle_queue = [item]
    window._update_settle_badge()
    assert "等待扫描" in window.status_strip.pending.text()
    assert not window.status_strip.settle_retry.isVisibleTo(window)

    window._on_scan_failed("拒绝访问")

    assert window.status_strip.pending.text().endswith("扫描失败")
    assert "拒绝访问" in window.status_strip.pending.toolTip()
    assert window.status_strip.settle_retry.isVisibleTo(window)
    assert window._settle_failed == [item]
    assert window._settle_queue == []

    calls = []
    monkeypatch.setattr(window, "refresh", lambda *args, **kwargs: calls.append(True))
    window.status_strip.settle_retry.click()

    assert calls, "重试按钮应主动发起补扫"
    assert window._settle_queue == [item]
    assert window._settle_failed == []
    assert not window.status_strip.settle_retry.isVisibleTo(window)


def test_settle_timeout_becomes_retryable(main_window):
    """复扫超时与扫描失败同一出口，不让条目无限等待。"""
    window = main_window
    window._settle_queue = [_settle_pending_item()]
    window._update_settle_badge()

    window._on_settle_timeout()

    assert window._settle_failed
    assert "超时" in window._settle_failed_reason
    assert "扫描失败" in window.status_strip.pending.text()
    assert window.status_strip.settle_retry.isVisibleTo(window)


def test_settle_write_failure_is_reported(main_window, monkeypatch):
    """写盘失败不能被静默吞掉，应返回 False 供上层转失败态。"""
    window = main_window
    monkeypatch.setattr(window.config.settle_store, "put", lambda result: False)

    assert window._complete_settle(_settle_pending_item()) is False


def test_successful_scan_settles_previously_failed_item(main_window):
    """扫描恢复后自动补结算失败项，用户可以不必手动点重试。"""
    window = main_window
    item = _settle_pending_item()
    window._settle_failed = [item]
    window._settle_failed_reason = "复扫失败：临时错误"
    window._update_settle_badge()

    window._on_statuses([], 1.0)

    assert window._settle_failed == []
    records = window.config.settle_store.load()
    assert records and records[-1]["ref_ts"] == item["ref_ts"]
    assert "回读" not in window.status_strip.pending.text()


def test_unmatched_ignore_persists_by_path_and_can_be_restored(main_window, monkeypatch):
    from app.core.scanner import ProcessMatch

    window = main_window
    monkeypatch.setattr(window, "refresh", lambda *args, **kwargs: None)
    first = ProcessMatch(
        pid=1,
        name="NewAgent.exe",
        memory_mb=900,
        private_mb=500,
        cmdline=r"c:\apps\a\newagent.exe",
        exe_path=r"c:\apps\a\newagent.exe",
    )
    second = ProcessMatch(
        pid=2,
        name="NewAgent.exe",
        memory_mb=800,
        private_mb=400,
        cmdline=r"d:\apps\b\newagent.exe",
        exe_path=r"d:\apps\b\newagent.exe",
    )
    window.unmatched = [first, second]

    window._on_unmatched_ignore(first, "path")

    assert window.config.get("monitor.unmatched_ignore") == [r"path:c:\apps\a\newagent.exe"]
    assert [p.pid for p in window.unmatched] == [2], "只移除当前路径，同名另一份仍保留"
    assert window.settings_page.lbl_unmatched_ignore.text() == ("1 个：newagent.exe（仅此路径）")
    assert window.settings_page.btn_restore_unmatched.isEnabled()

    window.settings_page.btn_restore_unmatched.click()
    assert window.config.get("monitor.unmatched_ignore") == []
    assert not window.settings_page.btn_restore_unmatched.isEnabled()


def test_rule_template_dialog_filters_rows(qapp):
    from app.ui.rule_template_dialog import RuleTemplateDialog

    dialog = RuleTemplateDialog()
    assert dialog.table.rowCount() >= 10
    dialog.edt_search.setText("ollama app")
    visible = [row for row in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(row)]
    assert visible == [0]
    assert dialog.selected_template() is not None
    dialog.close()


def test_theme_replay_keeps_window_minimum(main_window):
    window = main_window
    window.config.set("ui.font_scale", 160)
    window._apply_theme()

    assert window.minimumWidth() > 0 and window.minimumHeight() > 0
    assert tk.current().font_scale == 1.6


def test_export_rules_from_settings(main_window, tmp_path):
    """设置页的「导出 rules.json」要真的落盘，且内容能被重载回来。"""
    window = main_window
    page = window.settings_page
    target = tmp_path / "rules.json"
    window.config.rules_path = target

    messages = []
    page.statusMessage.connect(messages.append)
    page._export_rules()

    assert target.exists(), "导出后文件应该存在"
    assert messages and str(target) in messages[-1]
    assert str(page.btn_export.toolTip()).endswith("rules.json")


def test_export_rule_template_from_selected_row(main_window, tmp_path, monkeypatch):
    """选中一条规则时只导出这一条，且文件中不带 id。"""
    import json

    from PySide6.QtCore import Qt

    from app.ui import settings_rules as rules_module

    window = main_window
    page = window.settings_page
    window.config.add_rule(
        {
            "id": "custom_template_test",
            "name": "My Agent",
            "process_names": ["myagent.exe"],
        }
    )
    page._load_rules()
    for row in range(page.rules_table.rowCount()):
        item = page.rules_table.item(row, 0)
        if item is not None and item.data(Qt.UserRole) == "custom_template_test":
            page.rules_table.setCurrentCell(row, 0)
            break
    target = tmp_path / "my-agent.json"
    monkeypatch.setattr(
        rules_module.QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), "规则模板 (*.json)"),
    )

    page._export_rule_template()

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert len(payload["rules"]) == 1
    assert payload["rules"][0]["name"] == "My Agent"
    assert "id" not in payload["rules"][0]


def test_import_rule_template_adds_new_rules_and_skips_duplicates(
    main_window, tmp_path, monkeypatch
):
    import json

    from PySide6.QtWidgets import QMessageBox

    from app.ui import settings_rules as rules_module

    window = main_window
    page = window.settings_page
    target = tmp_path / "team.json"
    target.write_text(
        json.dumps(
            {
                "schema": "ramc/rules-template",
                "rules": [
                    {"name": "Team Agent", "process_names": ["team-agent.exe"]},
                    {"name": "Duplicate Doubao", "process_names": ["doubao.exe"]},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        rules_module.QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(target), "规则模板 (*.json)"),
    )
    monkeypatch.setattr(
        rules_module.QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes
    )
    infos = []
    monkeypatch.setattr(
        rules_module.QMessageBox,
        "information",
        lambda *args, **kwargs: infos.append(args[2] if len(args) > 2 else ""),
    )

    page._import_rule_template()

    imported = next(rule for rule in window.config.rules if rule["name"] == "Team Agent")
    assert imported["builtin"] is False
    assert imported["id"].startswith("custom_tpl_")
    assert page.rules_table.rowCount() == len(window.config.rules)

    before = len(window.config.rules)
    page._import_rule_template()
    assert len(window.config.rules) == before
    assert infos and "重复" in infos[-1]


def test_ignore_dialog_adds_and_removes_scoped_entries(qapp):
    from PySide6.QtCore import Qt

    from app.core.ignore_rules import KIND_PATH
    from app.ui.ignore_dialog import IgnoreListDialog

    dialog = IgnoreListDialog(["name:foo.exe"])
    changed = []
    dialog.entriesChanged.connect(changed.append)

    index = dialog.cmb_kind.findData(KIND_PATH)
    dialog.cmb_kind.setCurrentIndex(index)
    dialog.edt_value.setText(r"C:\Apps\Python\python.exe")
    dialog._add()

    assert dialog.entries() == ["name:foo.exe", r"path:c:\apps\python\python.exe"]
    assert changed and changed[-1] == dialog.entries()
    assert dialog.lst_entries.count() == 2

    dialog.lst_entries.setCurrentRow(1)
    dialog._remove()
    assert dialog.entries() == ["name:foo.exe"]
    assert dialog.lst_entries.item(0).data(Qt.UserRole) == "name:foo.exe"


def test_ignore_dialog_imports_and_exports(monkeypatch, tmp_path):
    """对话框要能直接把名单带走 / 带进来，且导入只做合并。"""
    import json

    from app.ui import ignore_dialog as module
    from app.ui.ignore_dialog import IgnoreListDialog

    dialog = IgnoreListDialog(["name:node.exe"])
    assert dialog.btn_export.isEnabled()
    assert dialog.btn_import.isEnabled()
    assert "1 / 100" in dialog.lbl_count.text()

    target = tmp_path / "ignore.json"
    monkeypatch.setattr(
        module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "*.json")
    )
    monkeypatch.setattr(module.QMessageBox, "information", lambda *a, **k: None)
    dialog._export()
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["entries"] == ["name:node.exe"]

    source = tmp_path / "incoming.json"
    source.write_text(
        json.dumps({"entries": ["NODE.EXE", r"C:\Apps\python.exe"]}), encoding="utf-8"
    )
    changed = []
    dialog.entriesChanged.connect(changed.append)
    monkeypatch.setattr(
        module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), "*.json")
    )
    # 这条模板里有本机不存在的路径；这里模拟「全部导入」，跳过分支另有用例
    monkeypatch.setattr(dialog, "_confirm_stale", lambda audit: "all")
    dialog._import()
    assert dialog.entries() == ["name:node.exe", r"path:c:\apps\python.exe"]
    assert changed and changed[-1] == dialog.entries()


def test_ignore_dialog_import_can_skip_stale_paths(monkeypatch, tmp_path):
    """换机器导入时，「跳过失效条目」要真的只留下能生效的那些。"""
    import json

    from app.ui import ignore_dialog as module
    from app.ui.ignore_dialog import IgnoreListDialog

    source = tmp_path / "team.json"
    source.write_text(
        json.dumps(["name:node.exe", r"path:D:\gone\tool.exe", "cmdline:serve"]),
        encoding="utf-8",
    )
    dialog = IgnoreListDialog([])
    monkeypatch.setattr(
        module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), "*.json")
    )
    monkeypatch.setattr(dialog, "_confirm_stale", lambda audit: "skip")
    monkeypatch.setattr(module.QMessageBox, "information", lambda *a, **k: None)
    dialog._import()
    assert dialog.entries() == ["name:node.exe", "cmdline:serve"]


def test_ignore_dialog_import_cancel_keeps_list(monkeypatch, tmp_path):
    import json

    from app.ui import ignore_dialog as module
    from app.ui.ignore_dialog import IgnoreListDialog

    source = tmp_path / "team.json"
    source.write_text(json.dumps([r"path:D:\gone\tool.exe"]), encoding="utf-8")
    dialog = IgnoreListDialog(["name:node.exe"])
    monkeypatch.setattr(
        module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), "*.json")
    )
    monkeypatch.setattr(dialog, "_confirm_stale", lambda audit: "cancel")
    dialog._import()
    assert dialog.entries() == ["name:node.exe"]


def test_ignore_dialog_export_disabled_when_empty(qapp):
    from app.ui.ignore_dialog import IgnoreListDialog

    dialog = IgnoreListDialog([])
    assert dialog.btn_export.isEnabled() is False
    assert "0 / 100" in dialog.lbl_count.text()


def test_scan_performance_shows_cache_line(main_window):
    """扫描性能卡要显示缓存条数与淘汰量，否则 2000 条上限无法验证。"""
    from app.core.scanner import ScanTimings

    page = main_window.settings_page
    timings = ScanTimings(
        total_ms=42.0,
        processes=120,
        matched_processes=40,
        rules=27,
        running_agents=4,
        cache_entries=120,
        cache_removed=3,
        cache_max=2000,
    )
    page.update_scan_timings(timings)
    assert "120 / 2000 条" in page.lbl_scan_cache.text()
    assert "本轮淘汰 3 条" in page.lbl_scan_cache.text()


def test_reload_rules_from_settings_applies_override(main_window, tmp_path):
    """重载后内存里的规则要立刻变，并通知主窗口重扫。"""
    import json

    window = main_window
    page = window.settings_page
    target = tmp_path / "rules.json"
    window.config.rules_path = target
    target.write_text(
        json.dumps({"rules": [{"id": "doubao", "enabled": False}]}, ensure_ascii=False),
        encoding="utf-8",
    )

    rescan = []
    page.rulesChanged.connect(lambda: rescan.append(True))
    page._reload_rules()

    doubao = next(rule for rule in window.config.rules if rule["id"] == "doubao")
    assert doubao["enabled"] is False
    assert rescan == [True]
    assert page.rules_table.item(0, 0) is not None


def test_reload_without_file_reports_clearly(main_window, tmp_path):
    window = main_window
    page = window.settings_page
    window.config.rules_path = tmp_path / "missing.json"

    messages = []
    page.statusMessage.connect(messages.append)
    page._reload_rules()

    assert messages and "没有找到" in messages[-1]


def test_include_children_toggle_from_rules_table(main_window):
    """规则表「子进程」列要能逐条取消，写回规则的 include_children。"""
    from PySide6.QtCore import Qt

    window = main_window
    page = window.settings_page
    window.config.update_rule("doubao", {"include_children": True})
    page._load_rules()

    row = next(
        index
        for index in range(page.rules_table.rowCount())
        if page.rules_table.item(index, 0).data(Qt.UserRole) == "doubao"
    )
    item = page.rules_table.item(row, 5)
    assert item is not None and item.checkState() == Qt.Checked

    rescan = []
    page.rulesChanged.connect(lambda: rescan.append(True))
    item.setCheckState(Qt.Unchecked)  # 触发 itemChanged → 写回配置

    doubao = next(rule for rule in window.config.rules if rule["id"] == "doubao")
    assert doubao["include_children"] is False
    assert rescan == [True]


def test_refresh_reuses_row_styles(main_window, monkeypatch):
    """同样的数据再刷一遍，不该重新光栅化图标、重设颜色（换肤除外）。"""
    from app.core.scanner import AgentStatus, ProcessMatch
    from app.ui import dashboard as dash

    window = main_window
    page = window.dashboard
    statuses = [
        AgentStatus(
            rule_id=f"r{index}",
            name=f"Agent {index}",
            vendor="V",
            running=True,
            processes=[
                ProcessMatch(
                    pid=900 + index, name=f"a{index}.exe", memory_mb=100.0, private_mb=200.0
                )
            ],
            total_memory_mb=100.0,
            total_private_mb=200.0,
        )
        for index in range(3)
    ]

    page.set_statuses(statuses)  # 首次：建行 + 上样式

    calls = {"icon": 0}
    real = dash.vector.bar_pixmap

    def counting(*args, **kwargs):
        calls["icon"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(dash.vector, "bar_pixmap", counting)
    page.set_statuses(statuses)  # 数据没变：不应重设图标
    assert calls["icon"] == 0

    page.apply_theme()  # 换肤：必须重刷样式
    assert calls["icon"] == 3, "换肤后每行图标要重建一次"


def test_sort_switch_reorders_rows_and_keeps_expansion(main_window):
    """切到「可回收↓」：运行中的在前、内存大的在前，展开态不丢。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    window = main_window
    page = window.dashboard
    statuses = [
        AgentStatus(
            rule_id=f"r{index}",
            name=name,
            vendor="V",
            running=running,
            processes=[
                ProcessMatch(
                    pid=700 + index, name=f"a{index}.exe", memory_mb=100.0, private_mb=100.0
                )
            ],
            total_memory_mb=memory,
            total_private_mb=100.0,
        )
        for index, (name, running, memory) in enumerate(
            [("小", True, 50.0), ("大", True, 900.0), ("未运行", False, 999.0)]
        )
    ]
    page.set_statuses(statuses)
    page.tree.topLevelItem(0).setExpanded(True)  # 「小」展开

    index = page.sort.findData("reclaim")
    page.sort.setCurrentIndex(index)

    names = [page.tree.topLevelItem(i).text(1) for i in range(page.tree.topLevelItemCount())]
    assert names == ["大", "小", "未运行"], "运行中优先，再按可回收降序"
    assert page.tree.topLevelItem(1).isExpanded(), "重排后展开态应恢复"
    assert window.config.get("ui.sort_key") == "reclaim"


def test_sort_applies_on_every_scan(main_window):
    """排序不是一次性的：下一轮数值变了，行要跟着换位置。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    page = main_window.dashboard

    def build(a_mb: float, b_mb: float) -> list:
        return [
            AgentStatus(
                rule_id=rule_id,
                name=name,
                vendor="V",
                running=True,
                processes=[
                    ProcessMatch(pid=pid, name=f"{rule_id}.exe", memory_mb=mb, private_mb=1.0)
                ],
                total_memory_mb=mb,
                total_private_mb=1.0,
            )
            for rule_id, name, pid, mb in (
                ("a", "A", 601, a_mb),
                ("b", "B", 602, b_mb),
            )
        ]

    page.set_statuses(build(500.0, 100.0))
    page.sort.setCurrentIndex(page.sort.findData("reclaim"))
    assert page.tree.topLevelItem(0).text(1) == "A"

    page.set_statuses(build(50.0, 700.0))
    assert page.tree.topLevelItem(0).text(1) == "B", "每次扫描都要按当前数值重排"


def test_reorder_rows_uses_delegate_without_editor_lifecycle_crash(main_window, qtbot):
    """AP115：排序重排不再创建/摘除行内按钮控件，点击与键盘触发仍指向正确行。

    旧实现：removeItemWidget（旧按钮被 deleteLater）→ takeChild/insertChild →
    setItemWidget(同一个按钮)。现在「清理」由列 7 的 delegate 按需绘制，重排只搬
    节点；这里用真实事件循环验证点击命中、Enter 快捷键与几何刷新都不会崩溃。
    """
    from PySide6.QtCore import QCoreApplication, QEvent

    from app.core.scanner import AgentStatus, ProcessMatch

    window = main_window
    page = window.dashboard
    window.config.set("ui.sort_key", "reclaim")

    def build(a_mb: float, b_mb: float) -> list:
        return [
            AgentStatus(
                rule_id=rule_id,
                name=name,
                vendor="V",
                running=True,
                processes=[
                    ProcessMatch(pid=pid, name=f"{rule_id}.exe", memory_mb=mb, private_mb=1.0)
                ],
                total_memory_mb=mb,
                total_private_mb=1.0,
            )
            for rule_id, name, pid, mb in (("a", "A", 611, a_mb), ("b", "B", 612, b_mb))
        ]

    page.set_statuses(build(900.0, 100.0))
    assert [page.tree.topLevelItem(i).text(1) for i in range(2)] == ["A", "B"]
    assert page.tree.itemWidget(page.tree.topLevelItem(0), 7) is None

    page.set_statuses(build(50.0, 700.0))  # 顺序翻转 → 触发重排
    assert [page.tree.topLevelItem(i).text(1) for i in range(2)] == ["B", "A"]

    # 真实事件循环里处理任何延迟删除/布局刷新都不应出问题
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    window.show()
    qtbot.wait(20)
    page.tree.resize(900, 320)
    qtbot.wait(10)
    first = page.tree.topLevelItem(0)
    assert first is not None and first.text(1) == "B"
    assert page.tree.itemWidget(first, 7) is None

    collected: list = []
    page.cleanupPids.connect(collected.append)
    page.tree.scrollToItem(first)
    index = page.tree.indexFromItem(first, 7)
    rect = page.tree.visualRect(index)
    assert rect.isValid() and rect.width() > 0
    QTest.mouseClick(page.tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert collected == [[612]], "重排后点击第一行按钮仍要请求清理对应行"

    collected.clear()
    page.tree.setCurrentItem(first)
    QTest.keyClick(page.tree, Qt.Key.Key_Return)
    assert collected == [[612]], "选中 Agent 行按 Enter 也要触发该行清理"

    page.tree.updateGeometries()
    QCoreApplication.processEvents()


def test_sort_key_is_validated(config):
    """非法排序键回落到默认，不会把空值写进配置。"""
    config.set("ui.sort_key", "bogus")
    assert config.get("ui.sort_key") == "default"


def test_peak_sort_keeps_history_high_watermark(main_window):
    """「峰值 ↓」用本会话见过的最大值排序，清理后掉下来的 Agent 不会沉底。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    page = main_window.dashboard

    def build(current_a: float, current_b: float) -> list:
        return [
            AgentStatus(
                rule_id=rule_id,
                name=name,
                vendor="V",
                running=True,
                processes=[
                    ProcessMatch(pid=pid, name=f"{rule_id}.exe", memory_mb=mb, private_mb=1.0)
                ],
                total_memory_mb=mb,
                total_private_mb=1.0,
            )
            for rule_id, name, pid, mb in (("a", "A", 811, current_a), ("b", "B", 812, current_b))
        ]

    page.set_statuses(build(900.0, 200.0))  # A 峰值 900
    page.set_statuses(build(80.0, 300.0))  # A 被清理到 80，峰值仍是 900
    page.sort.setCurrentIndex(page.sort.findData("peak"))

    assert page.tree.topLevelItem(0).text(1) == "A", "应按历史峰值排序而不是当前值"
    assert "会话峰值 900 MB" in page.tree.topLevelItem(0).toolTip(1)


def test_alert_popup_esc_dismisses_and_enter_cleans(main_window):
    """告警卡支持 Esc 关闭、Enter 立即回收——托盘弹出来的卡也要能用键盘关。"""
    from PySide6.QtCore import Qt

    from app.ui.components.alert import AlertPopup

    popup = AlertPopup("doubao", "豆包", 1247.0)
    seen = {"clean": [], "dismiss": []}
    popup.cleanClicked.connect(seen["clean"].append)
    popup.dismissClicked.connect(seen["dismiss"].append)
    try:
        QTest.keyClick(popup, Qt.Key_Escape)
        assert seen["dismiss"] == ["doubao"]
        QTest.keyClick(popup, Qt.Key_Return)
        assert seen["clean"] == ["doubao"]
        assert popup._clean_button.focusPolicy() != Qt.NoFocus, "主按钮必须能接键盘焦点"
    finally:
        popup.close()


def test_scan_timing_card_shows_stages_and_reuse(main_window):
    """扫描性能卡片要给出总耗时、各阶段占比，并区分「复用」与 0 ms。"""
    from app.core.scanner import ScanTimings

    page = main_window.settings_page
    timings = ScanTimings(
        enumerate_ms=2.0,
        cmdline_ms=4.0,
        match_ms=1.0,
        memory_ms=3.0,
        children_ms=2.0,
        unmatched_ms=0.0,
        summarize_ms=0.5,
        total_ms=12.5,
        processes=180,
        matched_processes=12,
        rules=18,
        running_agents=2,
        unmatched_reused=True,
    )

    page.update_scan_timings(timings)

    assert page.lbl_scan_total.text() == "12.5 ms"
    assert "180 个候选进程" in page.lbl_scan_meta.text()
    assert page.btn_copy_scan.isEnabled()
    _title, _bar, value = page._timing_rows["cmdline"]
    assert "4.0 ms" in value.text() and "32%" in value.text()
    _title, _bar, unmatched_value = page._timing_rows["unmatched"]
    assert unmatched_value.text() == "复用 · 0 ms"


def test_settings_sections_split(main_window):
    """设置页分三块：外观 / 运行 / 规则，卡片要落到各自的滚动页里。"""
    page = main_window.settings_page

    assert page.pages.count() == 3
    assert page.pages.widget(0).isAncestorOf(page.edt_accent), "外观控件应在第一页"
    assert page.pages.widget(1).isAncestorOf(page.sw_auto_scan), "监控开关应在第二页"
    assert page.pages.widget(2).isAncestorOf(page.rules_table), "规则表应在第三页"

    page.seg_section.setCurrentIndex(2, animate=False)
    page.seg_section.changed.emit(2)
    assert page.pages.currentIndex() == 2


def test_settings_last_section_is_remembered(config):
    """关掉再打开设置，应回到上次停的分区（默认仍是外观）。"""
    from app.ui.settings import SettingsPage

    page = SettingsPage(config)
    assert page.pages.currentIndex() == 0, "默认停在第一页"

    page.seg_section.setCurrentIndex(1, animate=False)
    page._switch_section(1)
    assert config.get("ui.settings_section") == 1

    again = SettingsPage(config)
    try:
        assert again.pages.currentIndex() == 1
        assert again.seg_section.currentIndex() == 1
    finally:
        again.deleteLater()


def test_settings_rules_section_is_not_width_capped(main_window):
    """规则区是六列表格，不封顶；外观与运行两块封顶 1120px。"""
    from PySide6.QtWidgets import QWidget

    from app.ui import tokens as tk

    page = main_window.settings_page
    cap = tk.current().sp(1120)

    def body_of(index: int) -> QWidget:
        scroll = page.pages.widget(index)
        assert scroll is not None
        found = scroll.findChild(QWidget, "PageBody")
        assert found is not None
        return found

    for index in (0, 1):
        assert body_of(index).maximumWidth() == cap
    assert body_of(2).maximumWidth() > cap


def test_settings_section_bar_is_keyboard_driven(main_window):
    """分段控件左右键切页：不用鼠标也能到规则页。"""
    from PySide6.QtCore import Qt

    page = main_window.settings_page
    page.seg_section.setFocus()
    QTest.keyClick(page.seg_section, Qt.Key_Right)
    QTest.keyClick(page.seg_section, Qt.Key_Right)
    assert page.pages.currentIndex() == 2


def test_alert_card_dwell_is_configurable(main_window):
    """停留时长按配置走；鼠标停在卡片上时不许自动收起。"""
    from PySide6.QtCore import QEvent

    from app.ui.components.alert import AlertPopup

    popup = AlertPopup("doubao", "豆包", 1247.0, dwell_sec=45)
    try:
        assert popup._close_timer.interval() == 45000, "写死 22 秒的毛病要没了"
        popup.enterEvent(QEvent(QEvent.Enter))
        assert not popup._close_timer.isActive(), "鼠标在卡上时不该继续倒计时"
        popup.leaveEvent(QEvent(QEvent.Leave))
        assert popup._close_timer.isActive(), "离开后要继续倒计时"
    finally:
        popup.close()


def test_alert_dwell_setting_has_row(main_window):
    """设置页要能改停留时长，而不是只有一个隐藏字段。"""
    from PySide6.QtWidgets import QLabel

    page = main_window.settings_page
    titles = {label.text() for label in page.pages.widget(1).findChildren(QLabel)}
    assert "提醒卡停留时长" in titles


def test_rules_search_filters_rows(main_window):
    """规则表搜索：过滤不改数据，清空后全部回来。"""
    page = main_window.settings_page
    table = page.rules_table
    total = table.rowCount()
    assert total >= 10

    page.edt_rule_search.setText("cursor")
    visible = [row for row in range(total) if not table.isRowHidden(row)]
    assert visible, "至少应命中 Cursor 这条"
    for row in visible:
        text = " ".join(table.item(row, column).text() for column in (1, 2, 3, 4)).lower()
        assert "cursor" in text
    assert page.lbl_rule_count.text() == f"{len(visible)} / {total} 条"

    page.edt_rule_search.setText("绝不可能命中的关键字")
    assert all(table.isRowHidden(row) for row in range(total))
    assert "无匹配" in page.lbl_rule_count.text()

    page.edt_rule_search.clear()
    assert not any(table.isRowHidden(row) for row in range(total))
    assert page.lbl_rule_count.text() == f"{total} / {total} 条"


def test_alert_card_mute_button_emits(main_window):
    """卡片上要有「不再提醒」，点了发信号而不是只关掉当前这张。"""
    from PySide6.QtCore import Qt

    from app.ui.components.alert import AlertPopup

    popup = AlertPopup("doubao", "豆包", 900.0)
    seen = []
    popup.muteClicked.connect(seen.append)
    try:
        assert "不再提醒" in popup._mute_button.text()
        QTest.mouseClick(popup._mute_button, Qt.LeftButton)
        assert seen == ["doubao"]
    finally:
        popup.close()


def test_alert_manager_session_mute_skips_and_resets(main_window):
    """本会话静音后不再弹；托盘「恢复提醒」能一次性撤销。"""
    alerts = main_window.alerts
    tray = main_window.tray_controller
    assert not tray.act_reset_mute.isEnabled()

    seen = []
    alerts.muteChanged.connect(seen.append)
    alerts._on_mute("doubao")

    assert "doubao" in alerts.muted
    assert seen[-1] == 1
    assert tray.act_reset_mute.isEnabled(), "有静音时托盘入口必须可用"

    assert alerts.clear_mutes() == 1
    assert alerts.muted == set()
    assert seen[-1] == 0
    assert not tray.act_reset_mute.isEnabled()


def test_tray_summary_tracks_scan(main_window):
    """托盘是窗口最小化后的唯一入口，必须能看出 Agent 现在吃了多少内存。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    window = main_window
    tray = window.tray_controller
    assert tray.act_summary.text() == "尚未扫描"

    window._on_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                running=True,
                processes=[
                    ProcessMatch(pid=7, name="Doubao.exe", memory_mb=880.0, private_mb=520.0),
                    ProcessMatch(
                        pid=8,
                        name="DoubaoHelper.exe",
                        memory_mb=120.0,
                        private_mb=80.0,
                        can_clean=False,
                    ),
                ],
                total_memory_mb=1000.0,
                total_private_mb=600.0,
            )
        ],
        12.0,
    )
    text = tray.act_summary.text()
    assert "1000 MB" in text
    assert "1 个受管应用" in text
    # 可回收只算能清理的进程：880 MB，不含标记为保留的 120 MB
    assert "可回收 880 MB" in text

    window._on_statuses([], 5.0)
    assert tray.act_summary.text() == "暂无受管应用运行"


def test_dashboard_export_button_enables_after_scan(main_window, monkeypatch, tmp_path):
    """控制台导出按钮：没扫描时禁用；扫描后可把当前结果写成 CSV。"""
    from app.core.scanner import AgentStatus, ProcessMatch
    from app.ui import dashboard as dash

    window = main_window
    page = window.dashboard
    assert page.btn_export.isEnabled() is False

    page.set_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                running=True,
                processes=[ProcessMatch(pid=7, name="Doubao.exe", memory_mb=64.0, private_mb=32.0)],
                total_memory_mb=64.0,
                total_private_mb=32.0,
            )
        ]
    )
    assert page.btn_export.isEnabled() is True

    target = tmp_path / "scan.csv"
    monkeypatch.setattr(dash.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "*.csv"))
    monkeypatch.setattr(dash.QMessageBox, "information", lambda *a, **k: None)
    page._export_scan()
    text = target.read_text(encoding="utf-8-sig")
    assert "豆包" in text and "Doubao.exe" in text


def test_scan_compare_dialog_lists_deltas(main_window) -> None:
    """对比窗口要能用两份 CSV 算出增减，并把阈值过滤生效。"""
    from pathlib import Path

    from app.core.scan_export import rows_from_statuses, write_csv
    from app.core.scanner import AgentStatus, ProcessMatch
    from app.ui.scan_compare_dialog import ScanCompareDialog

    tmp_root = Path(main_window.config.peaks_path).parent
    before = tmp_root / "cmp_before.csv"
    after = tmp_root / "cmp_after.csv"
    write_csv(
        rows_from_statuses(
            [
                AgentStatus(
                    rule_id="ide",
                    name="IDE",
                    running=True,
                    processes=[
                        ProcessMatch(pid=1, name="ide.exe", memory_mb=500.0, private_mb=300.0)
                    ],
                    total_memory_mb=500.0,
                    total_private_mb=300.0,
                )
            ]
        ),
        before,
    )
    write_csv(
        rows_from_statuses(
            [
                AgentStatus(
                    rule_id="ide",
                    name="IDE",
                    running=True,
                    processes=[
                        ProcessMatch(pid=2, name="ide.exe", memory_mb=1200.0, private_mb=900.0)
                    ],
                    total_memory_mb=1200.0,
                    total_private_mb=900.0,
                ),
                AgentStatus(
                    rule_id="video",
                    name="剪辑",
                    running=True,
                    processes=[
                        ProcessMatch(pid=3, name="video.exe", memory_mb=40.0, private_mb=20.0)
                    ],
                    total_memory_mb=40.0,
                    total_private_mb=20.0,
                ),
            ]
        ),
        after,
    )

    dialog = ScanCompareDialog(main_window)
    dialog.set_files(str(before), str(after))
    dialog._compare()
    assert dialog.tree.topLevelItemCount() == 2
    assert "IDE" in dialog.tree.topLevelItem(0).text(0)
    assert "+700.0 MB" in dialog.tree.topLevelItem(0).text(3)

    # 阈值 200 MB 只留下 IDE 这条（剪辑只涨了 40 MB）
    dialog.cmb_min.setCurrentIndex(2)
    assert dialog.tree.topLevelItemCount() == 1
    dialog.deleteLater()


def test_cleanup_settle_records_actual_drop(main_window):
    """清理后回读：用当前扫描结果对比清理前快照，落到 settles.json 并出现在记录页。"""
    from app.core.scanner import AgentStatus

    window = main_window
    ref_ts = 1_700_000_000.0
    window.config.add_history({"ts": ref_ts, "scope": "一键优化", "freed": 400.0})
    window.statuses = [
        AgentStatus(rule_id="doubao", name="豆包", running=True, total_memory_mb=200.0)
    ]
    window._complete_settle(
        {
            "ref_ts": ref_ts,
            "before": {"doubao": 500.0},
            "names": {"doubao": "豆包"},
            "freed": 400.0,
        }
    )
    rows = window.config.settle_store.load()
    assert rows and rows[0]["dropped_mb"] == 300
    assert rows[0]["rebound_mb"] == 100
    item = window.history_page.tree.topLevelItem(0)
    assert item.text(6) == "300 MB"


def test_muted_agent_is_skipped_on_next_scan(main_window, monkeypatch):
    """被静音的 Agent 即使仍然冗余，也不再参与弹窗判定。"""
    from types import SimpleNamespace

    alerts = main_window.alerts
    alerts._muted = {"doubao": "豆包"}
    alerts._show = lambda status: (_ for _ in ()).throw(AssertionError("不应弹窗"))

    redundant = SimpleNamespace(rule_id="doubao", name="豆包", is_redundant=lambda *a: True)
    snapshot = SimpleNamespace(percent=10.0)
    main_window.config.set("monitor.alert_enabled", True, autosave=False)

    alerts.check([redundant], snapshot)


def test_dashboard_seeds_cross_session_peak(main_window, tmp_path):
    """上次会话的峰值可以载入，但绝不允许覆盖本次观测到的更高值。"""
    from pathlib import Path

    from app.core.scanner import AgentStatus

    dash = main_window.dashboard
    dash.seed_peaks({"doubao": (9999.0, 1_700_000_000)})
    assert dash.session_peaks()["doubao"][0] == 9999.0

    dash.set_statuses(
        [AgentStatus(rule_id="doubao", name="豆包", running=True, total_memory_mb=120.0)]
    )
    assert dash.session_peaks()["doubao"][0] == 9999.0, "本次更低，不应把峰值改小"

    main_window._save_session_peaks()
    target = Path(main_window.config.peaks_path)
    assert target.exists(), "退出前应把峰值落盘"


def test_last_cleanup_text_includes_cost(main_window):
    """控制台「上次清理」要带代价，不能只说省了多少。"""
    window = main_window
    window.config.set("meta.last_cleanup_ts", 1_700_000_000, autosave=False)
    window.config.set("meta.last_cleanup_freed_mb", 812.0, autosave=False)
    window.config.add_history(
        {
            "ts": 1_700_000_000,
            "scope": "一键优化",
            "freed": 812.0,
            "refaults": 18432,
            "io_read": 3.2,
            "io_write": 0.4,
        }
    )

    text, tip = window._last_cleanup_text()

    assert "回读 18k 缺页" in text
    assert "3.6 MB 磁盘" in text
    assert "缺页 18,432 次" in tip


def test_last_cleanup_text_without_cost_is_honest(main_window):
    """旧记录没有代价字段时只显示释放量，并说明原因。"""
    window = main_window
    window.config.set("meta.last_cleanup_ts", 1_700_000_000, autosave=False)
    window.config.add_history({"ts": 1_700_000_000, "freed": 100.0})

    text, tip = window._last_cleanup_text()

    assert "回读" not in text
    assert "没有代价数据" in tip


def test_mute_chip_appears_and_recovers(main_window):
    """静音后侧栏要能看到「已静音 N 个提醒」，点一下恢复。"""
    window = main_window
    assert window.btn_muted.isHidden()

    window.alerts._on_mute("doubao")
    assert not window.btn_muted.isHidden()
    assert "已静音 1 个提醒" in window.btn_muted.text()

    window._on_reset_alert_mutes()
    assert window.btn_muted.isHidden()
    assert window.alerts.muted == set()


def test_agent_breakdown_maps_pids_to_agents(main_window):
    """逐 PID 释放量要按提交清理时的归属表汇总到 Agent。"""
    from types import SimpleNamespace

    window = main_window
    window._pid_owner = {
        11: ("doubao", "豆包"),
        12: ("doubao", "豆包"),
        13: ("cursor", "Cursor"),
    }
    result = SimpleNamespace(per_process_mb={11: 400.0, 12: 100.0, 13: 50.0, 14: 0.0})

    rows = window._agent_breakdown(result)

    assert [row["name"] for row in rows] == ["豆包", "Cursor"], "按释放量降序"
    assert rows[0]["mb"] == 500.0
    assert rows[0]["procs"] == 2
    assert rows[1]["mb"] == 50.0


def test_shortcuts_are_registered(main_window):
    """F5 / Ctrl+1..4 / Ctrl+, 必须真的挂在窗口上。"""
    from PySide6.QtGui import QKeySequence, QShortcut

    keys = {s.key().toString() for s in main_window.findChildren(QShortcut)}
    for expected in ("F5", "Ctrl+R", "Ctrl+1", "Ctrl+4", "Ctrl+,"):
        assert QKeySequence(expected).toString() in keys


def test_rule_dialog_covers_all_match_fields(main_window) -> None:
    """对话框要覆盖匹配器支持的全部字段（含单 Agent 限值），否则用户只能手改 rules.json。"""
    from app.ui.rule_dialog import RuleDialog

    rule = {
        "id": "x",
        "name": "X",
        "vendor": "V",
        "process_names": ["x.exe"],
        "exe_keywords": ["xdir"],
        "cmdline_keywords": ["x-cli"],
        "exclude_keywords": ["xy"],
        "enabled": True,
        "include_children": False,
        "alert_mb": 1234,
    }
    dialog = RuleDialog(rule=rule, parent=main_window)
    values = dialog.values()

    assert values["exe_keywords"] == ["xdir"]
    assert values["exclude_keywords"] == ["xy"]
    assert values["include_children"] is False
    assert values["alert_mb"] == 1234
    assert dialog.spin_limit.minimum() == 0 and dialog.spin_limit.maximum() == 32768

    fresh = RuleDialog(parent=main_window).values()
    assert fresh["alert_mb"] == 0, "新建规则默认跟随全局限值（0）"


def test_crash_banner_shows_and_actions_emit(main_window, qtbot) -> None:
    from PySide6.QtTest import QSignalSpy

    strip = main_window.status_strip
    strip.show_crash("上次启动于 2026-12-14 10:00:00（v0.25.1），没有正常退出")
    main_window.show()

    assert strip.crash_label.isVisibleTo(main_window)
    assert strip.crash_pack.isVisibleTo(main_window)
    assert strip.crash_log.isVisibleTo(main_window)
    assert strip.geometry().bottom() <= main_window.contentsRect().bottom(), (
        "状态条不能掉出窗口，否则崩溃提示会看不见"
    )
    main_window.resize(980, 640)
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()
    assert strip.geometry().bottom() <= main_window.contentsRect().bottom(), (
        "缩到最小尺寸时状态条也要留在窗口内"
    )
    assert "没有正常退出" in strip.crash_label.toolTip()

    pack_spy = QSignalSpy(strip.crashPackRequested)
    log_spy = QSignalSpy(strip.crashLogRequested)
    strip.crash_pack.click()
    strip.crash_log.click()
    assert pack_spy.count() == 1
    assert log_spy.count() == 1

    strip.hide_crash()
    assert strip.crash_label.isHidden()
    assert strip.crash_pack.isHidden()
    assert strip.crash_log.isHidden()


def test_crash_info_param_wires_banner(main_window) -> None:
    """构造函数收到崩溃现场时，启动阶段应直接把提示条挂出来。"""
    main_window._crash_info = {
        "version": "0.25.2",
        "pid": 123,
        "started_at": "2026-12-14T10:00:00+08:00",
    }
    main_window._show_crash_banner()
    main_window.show()

    strip = main_window.status_strip
    assert not strip.crash_label.isHidden()
    assert strip.crash_label.isVisibleTo(main_window)
    assert "v0.25.2" in strip.crash_label.toolTip()
    assert "PID 123" in strip.crash_label.toolTip()


def test_onboarding_shows_for_fresh_install(main_window) -> None:
    """新装默认简单模式：控制台用简单卡片，旧的三步上手卡不再重复出现。"""
    assert main_window.dashboard.onboarding_card.isHidden()
    assert not main_window.dashboard.simple_panel.isHidden()


def test_onboarding_dismiss_persists_to_config(main_window) -> None:
    window = main_window
    window.dashboard.btn_onboard_dismiss.click()

    assert window.dashboard.onboarding_card.isHidden()
    assert window.config.get("meta.onboarded") is True


def test_onboarding_is_hidden_for_existing_user(main_window) -> None:
    """已经有清理记录的老用户，不该每次升级都被新手提示挡一下。"""
    window = main_window
    window.config.set("meta.last_cleanup_ts", 1700000000.0)
    window.dashboard._refresh_onboarding()

    assert window.dashboard.onboarding_card.isHidden()


def test_settings_can_bring_back_onboarding(main_window) -> None:
    window = main_window
    window.dashboard._dismiss_onboarding()
    window._switch_page(2, show=True)

    window.settings_page.btn_show_guide.click()

    assert window.stack.currentIndex() == 0
    assert not window.dashboard.onboarding_card.isHidden()
    assert window.config.get("meta.onboarded") is False


def test_history_range_filters_stats_and_rows(main_window) -> None:
    """「最近 7 天」要同时改表格、总览和 Agent 汇总，而不是只藏几行。"""
    import time

    window = main_window
    now = time.time()
    for days, freed in ((1, 100.0), (10, 200.0), (40, 300.0)):
        window.config.add_history(
            {
                "ts": now - days * 86400,
                "scope": "一键优化",
                "freed": freed,
                "cleaned": 1,
                "refaults": 1,
                "agents": [{"id": "doubao", "name": "豆包", "mb": freed, "procs": 1}],
            }
        )
    page = window.history_page
    page.refresh()
    assert page.tree.topLevelItemCount() == 3

    page.seg_range.setCurrentIndex(1, animate=False)
    page._on_range_changed(1)
    assert page.tree.topLevelItemCount() == 1
    assert len(page._visible_records) == 1, "导出要跟随当前视图"
    assert "最近 7 天 · 1 次" in page.range_hint.text()
    assert page.agent_tree.topLevelItemCount() == 1

    page.seg_range.setCurrentIndex(0, animate=False)
    page._on_range_changed(0)
    assert page.tree.topLevelItemCount() == 3


def test_history_range_empty_state_explains_the_range(main_window) -> None:
    import time

    window = main_window
    window.config.add_history({"ts": time.time() - 40 * 86400, "scope": "一键优化", "freed": 10.0})
    page = window.history_page
    page.seg_range.setCurrentIndex(1, animate=False)
    page._on_range_changed(1)

    assert page.empty.head.text() == "最近 7 天没有清理记录"
    assert "全部" in page.empty.body.text()


def test_process_rows_show_match_reason(main_window) -> None:
    """展开 Agent 后，「进程 / 命中」列要直接说明这个进程为什么被算进来。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    page = main_window.dashboard
    page.set_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                vendor="字节跳动",
                running=True,
                processes=[
                    ProcessMatch(
                        pid=1001,
                        name="Doubao.exe",
                        memory_mb=120.0,
                        private_mb=200.0,
                        match_reason="进程名 doubao",
                    ),
                    ProcessMatch(
                        pid=1002,
                        name="msedgewebview2.exe",
                        memory_mb=80.0,
                        private_mb=90.0,
                        can_clean=False,
                        keep_hint="WebView 宿主",
                        match_reason="子进程 +1",
                    ),
                ],
                total_memory_mb=200.0,
                total_private_mb=290.0,
            )
        ]
    )
    top = page.tree.topLevelItem(0)
    assert top.text(3) == "2", "Agent 行的「进程」列仍是进程数"
    top.setExpanded(True)

    child = top.child(0)
    assert child.text(3) == "名字 doubao"
    assert child.toolTip(3) == "归属依据：进程名 doubao"
    assert top.child(1).text(3) == "子进程 +1"


def test_cleanup_estimate_uses_one_click_threshold(main_window) -> None:
    """预估必须和「一键优化」跳过小进程的口径一致，否则预估永远虚高。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    page = main_window.dashboard
    page.set_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                vendor="字节跳动",
                running=True,
                processes=[
                    ProcessMatch(pid=1, name="Doubao.exe", memory_mb=612.4, private_mb=900.0),
                    ProcessMatch(pid=2, name="Doubao.exe", memory_mb=388.1, private_mb=500.0),
                    ProcessMatch(
                        pid=3,
                        name="msedgewebview2.exe",
                        memory_mb=246.7,
                        private_mb=300.0,
                        can_clean=False,
                        keep_hint="WebView 宿主",
                    ),
                ],
                total_memory_mb=1000.5,
                total_private_mb=1700.0,
            )
        ]
    )
    assert "预计可释放 1000 MB" in page.lbl_estimate.text()
    assert "2 个进程" in page.lbl_estimate.text()

    main_window.config.set("cleanup.min_process_memory_mb", 500)
    page._update_estimate()
    assert "预计可释放 612 MB" in page.lbl_estimate.text()
    assert "1 个进程" in page.lbl_estimate.text()

    top = page.tree.topLevelItem(0)
    top.setExpanded(True)
    from PySide6.QtCore import Qt

    top.child(1).setCheckState(0, Qt.Unchecked)
    top.child(0).setCheckState(0, Qt.Checked)
    assert "已选 1 个进程" in page.btn_selected.toolTip()
    assert "612 MB" in page.btn_selected.toolTip()


def test_cleanup_estimate_respects_skip_ids(main_window) -> None:
    """跳过名单里的 Agent 不计入预估，也不进入一键优化。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    window = main_window
    page = window.dashboard
    statuses = [
        AgentStatus(
            rule_id="doubao",
            name="豆包",
            running=True,
            processes=[ProcessMatch(pid=1, name="Doubao.exe", memory_mb=612.0, private_mb=800.0)],
            total_memory_mb=612.0,
            total_private_mb=800.0,
        ),
        AgentStatus(
            rule_id="cursor",
            name="Cursor",
            running=True,
            processes=[ProcessMatch(pid=2, name="Cursor.exe", memory_mb=400.0, private_mb=520.0)],
            total_memory_mb=400.0,
            total_private_mb=520.0,
        ),
    ]
    page.set_statuses(statuses)
    assert "预计可释放 1012 MB" in page.lbl_estimate.text()

    window.config.set("cleanup.skip_rule_ids", ["doubao"])
    page.refresh_cleanup_estimate()
    assert "预计可释放 400 MB" in page.lbl_estimate.text()
    assert "已跳过 1 个应用" in page.lbl_estimate.text()
    assert "已跳过：豆包" in page.lbl_estimate.toolTip()

    window.statuses = statuses
    calls: list = []
    window._run_cleanup = (
        lambda pids, scope="清理", respect_min_size=True, respect_skip_list=False: calls.append(
            (list(pids), scope, respect_min_size)
        )
    )  # type: ignore[method-assign]
    window._clean_all()
    assert calls == [([(2, 0.0)], "一键优化", True)]


def test_cleanup_estimate_explains_disabled_working_set(main_window) -> None:
    from app.core.scanner import AgentStatus, ProcessMatch

    main_window.config.set("cleanup.process_working_set", False)
    page = main_window.dashboard
    page.set_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                running=True,
                processes=[
                    ProcessMatch(pid=1, name="Doubao.exe", memory_mb=600.0, private_mb=800.0)
                ],
            )
        ]
    )
    assert "进程工作集清理已关闭" in page.lbl_estimate.text()


def test_cleanup_digest_names_top_agents(main_window) -> None:
    digest = main_window._cleanup_digest(
        [
            {"name": "豆包", "mb": 552.4},
            {"name": "Cursor", "mb": 260.0},
        ]
    )
    assert digest == "豆包 552 MB、Cursor 260 MB"
    digest = main_window._cleanup_digest(
        [
            {"name": "豆包", "mb": 552.4},
            {"name": "Cursor", "mb": 260.0},
            {"name": "Claude Code", "mb": 88.0},
        ]
    )
    assert digest.endswith("等 3 个")


def test_rule_tester_dialog_explains_hit_and_keep(main_window) -> None:
    from app.ui.rule_tester import RuleTesterDialog

    dialog = RuleTesterDialog(
        [
            {
                "id": "doubao",
                "name": "豆包",
                "enabled": True,
                "process_names": ["Doubao.exe", "msedgewebview2.exe"],
            },
            {"id": "off", "name": "停用的工具", "enabled": False, "process_names": ["off.exe"]},
        ],
        parent=main_window,
    )
    dialog.edt_name.setText("Doubao.exe")
    assert "会归到「豆包」" in dialog.lbl_result.text()
    assert "进程名 Doubao.exe" in dialog.lbl_result.text()

    dialog.edt_name.setText("msedgewebview2.exe")
    assert "保留" in dialog.lbl_result.text()

    dialog.edt_name.setText("off.exe")
    assert "已禁用规则「停用的工具」" in dialog.lbl_result.text()

    dialog.edt_name.setText("nothing.exe")
    assert "不会命中任何 Agent" in dialog.lbl_result.text()


def test_backup_card_can_export_archive(main_window, monkeypatch, tmp_path):
    # v0.31.0：备份卡搬到 settings_backup.py，patch 目标随之移动；
    # 页面仍从 settings.SettingsPage 取，行为不变。
    from app.ui import settings_backup as settings_mod

    target = tmp_path / "backup.zip"

    class _Dialog:
        @staticmethod
        def getSaveFileName(*_args, **_kwargs):
            return str(target), "Zip 备份 (*.zip)"

    class _Box:
        @staticmethod
        def information(*_args, **_kwargs):
            return None

        @staticmethod
        def warning(*_args, **_kwargs):
            return None

    monkeypatch.setattr(settings_mod, "QFileDialog", _Dialog)
    monkeypatch.setattr(settings_mod, "QMessageBox", _Box)

    page = main_window.settings_page
    assert page.btn_backup.isEnabled()
    assert page.btn_restore.isEnabled()

    page._export_backup()
    assert target.is_file(), "导出按钮应真的落一个 zip"


def test_restore_backup_lets_go_of_instance_and_skips_save(main_window, monkeypatch):
    from app.ui import main_window as mw

    class _Server:
        closed = False

        def close(self):
            self.closed = True

    server = _Server()
    main_window._server = server
    scheduled = {}

    class _Timer:
        @staticmethod
        def singleShot(_ms, _context, callback):
            scheduled["quit"] = callback

    monkeypatch.setattr(mw, "QTimer", _Timer)
    monkeypatch.setattr(mw, "relaunch_plain", lambda: (True, "已重新启动"))

    main_window._on_backup_restored()

    assert main_window._skip_config_save is True
    assert server.closed is True
    assert "quit" in scheduled, "成功重启后应安排退出"


def test_restore_backup_restart_failure_keeps_save_blocked(main_window, monkeypatch):
    """重启失败时不能解锁保存：旧内存配置绝不能覆盖磁盘上刚恢复的新配置。"""
    from app.ui import main_window as mw

    class _Server:
        closed = False
        listened = ""

        def close(self):
            self.closed = True

        def listen(self, name):
            self.listened = name

    server = _Server()
    main_window._server = server
    main_window._server_name = "test-channel"
    warned = []
    monkeypatch.setattr(mw.QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a)))
    monkeypatch.setattr(mw, "relaunch_plain", lambda: (False, "exe locked"))
    restored_text = '{"marker": "restored"}'
    main_window.config.path.write_text(restored_text, encoding="utf-8")

    main_window._on_backup_restored()

    assert main_window._skip_config_save is True
    assert server.closed is True and server.listened == "test-channel"
    assert warned
    main_window.config.set("appearance.density", "compact")
    assert main_window.config.save() is False
    assert main_window.config.path.read_text(encoding="utf-8") == restored_text


def test_schedule_due_without_statuses_does_not_consume_slot(main_window, monkeypatch):
    calls = []
    monkeypatch.setattr(
        main_window.schedule_controller, "mark_run", lambda *a, **k: calls.append((a, k))
    )
    main_window.statuses = []
    main_window._on_schedule_due("time")
    assert calls == []
    assert float(main_window.config.get("meta.schedule_last_ts", 0) or 0) == 0


def test_schedule_due_without_cleanable_agents_non_admin_does_not_consume_slot(
    main_window, monkeypatch
):
    from types import SimpleNamespace

    calls = []
    monkeypatch.setattr(
        main_window.schedule_controller, "mark_run", lambda *a, **k: calls.append((a, k))
    )
    monkeypatch.setattr(main_window, "_schedule_pids", lambda: [])
    monkeypatch.setattr(main_window, "_is_admin", False)
    main_window.config.set("cleanup.system_cache_enabled", True, autosave=False)
    main_window.statuses = [SimpleNamespace(processes=[])]
    main_window._on_schedule_due("time")
    assert calls == []

    # 管理员 + 系统缓存开启：即使没有可清进程也可以执行 L2，此时才记账
    ran = []
    monkeypatch.setattr(main_window, "_is_admin", True)
    monkeypatch.setattr(
        main_window.cleanup_service,
        "run",
        lambda pids, options, scope, respect, **_kwargs: ran.append((pids, scope)) or True,
    )
    main_window._on_schedule_due("time")
    assert ran == [([], "定时清理")]
    assert len(calls) == 1


def test_settle_uses_process_freed_not_cache_freed(main_window, monkeypatch):
    """回读只比 Agent 工作集：settle 的 freed 必须用 reclaimed_mb，不能混入 L2 缓存。"""
    from app.core.memory import CleanupResult
    from app.ui import main_window as mw

    class _Timer:
        @staticmethod
        def singleShot(_ms, _context, _callback):
            pass

    monkeypatch.setattr(mw, "QTimer", _Timer)
    main_window._settle_before = {"doubao": 800.0}
    main_window._settle_names = {"doubao": "豆包"}

    mixed = CleanupResult(
        success=True,
        cleaned_processes=1,
        reclaimed_mb=300.0,
        cache_freed_mb=1500.0,
        freed_mb=1800.0,
        system_actions=["Standby列表"],
        per_process_mb={1: 300.0},
    )
    main_window._on_cleanup_finished(mixed, [1], "一键优化")
    pending = list(main_window._settle_pending.values())
    assert len(pending) == 1 and pending[0]["freed"] == 300.0
    result = main_window._settle_pending.pop(pending[0]["ref_ts"])
    from types import SimpleNamespace

    main_window.statuses = [SimpleNamespace(rule_id="doubao", running=True, total_memory_mb=500.0)]
    settled = main_window._complete_settle(result)
    assert settled is True
    record = main_window.config.history()[0]
    assert record["settle"]["freed_mb"] == 300.0
    assert record["settle"]["dropped_mb"] == 300.0
    assert record["settle"]["rebound_mb"] == 0.0

    # 纯 L2 清理（没有任何进程工作集释放）：不安排回读，避免虚假的 100% 回弹
    pure_l2 = CleanupResult(
        success=True,
        reclaimed_mb=0.0,
        cache_freed_mb=1500.0,
        freed_mb=1500.0,
        system_actions=["Standby列表"],
    )
    main_window._on_cleanup_finished(pure_l2, [], "一键优化")
    assert main_window._settle_pending == {}


def test_appearance_reset_restores_defaults(main_window, monkeypatch):
    """「恢复默认外观」：配置回出厂值，控件同步，且不误伤其它设置。"""
    from app.ui import settings_appearance as appearance_mod

    class _Box:
        Yes = 1
        No = 0

        @staticmethod
        def question(*_args, **_kwargs):
            return 1

    monkeypatch.setattr(appearance_mod, "QMessageBox", _Box)

    page = main_window.settings_page
    cfg = page.config
    cfg.set("ui.theme_mode", "light")
    cfg.set("ui.accent", "#F97316")
    cfg.set("ui.font_family", "Consolas")
    cfg.set("ui.font_scale", 130)
    cfg.set("ui.density", "compact")
    cfg.set("ui.motion_level", "off")
    cfg.set("cleanup.low_active_only", False)  # 外观之外的设置，不该被动

    page._reset_appearance()

    assert cfg.get("ui.theme_mode") == "light"
    assert str(cfg.get("ui.accent")).upper() == "#18181B"
    assert cfg.get("ui.font_family") == ""
    assert cfg.get("ui.font_scale") == 100
    assert cfg.get("ui.density") == "standard"
    assert cfg.get("ui.show_animations") is True
    assert cfg.get("ui.motion_level") == "full"
    assert cfg.get("cleanup.low_active_only") is False
    assert page.seg_mode.currentIndex() == 1
    assert page.seg_density.currentIndex() == 1
    assert page.seg_motion.currentIndex() == 0
    assert page.sld_scale.value() == 100
    assert page.lbl_scale.text() == "100%"


def test_appearance_reset_can_be_cancelled(main_window, monkeypatch):
    from app.ui import settings_appearance as appearance_mod

    class _Box:
        Yes = 1
        No = 0

        @staticmethod
        def question(*_args, **_kwargs):
            return 0

    monkeypatch.setattr(appearance_mod, "QMessageBox", _Box)

    page = main_window.settings_page
    page.config.set("ui.accent", "#F97316")
    page._reset_appearance()
    assert str(page.config.get("ui.accent")).upper() == "#F97316"
