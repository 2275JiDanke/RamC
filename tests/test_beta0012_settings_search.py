"""beta0.0.12 Phase B：设置页模糊搜索（AP-174）与滚动/确认收口（AP-175）。"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from app.core import i18n, onboarding
from app.core.settings_search import (
    SettingsSearchEntry,
    SettingsSearchIndex,
    damerau_levenshtein,
    normalize_text,
    query_variants,
)


def _sample_entries() -> list[SettingsSearchEntry]:
    return [
        SettingsSearchEntry(
            id="a",
            section="运行",
            subtab="基本",
            card="常规",
            row="开机后延迟开始监控",
            description="开机后等待一段时间再开始自动清理",
            values=("No delay", "30 seconds", "1 minute", "5 minutes"),
        ),
        SettingsSearchEntry(
            id="b",
            section="运行",
            subtab="基本",
            card="常规",
            row="显示系统托盘图标",
            description="在通知区域显示托盘图标",
            values=("Tray icon",),
        ),
        SettingsSearchEntry(
            id="c",
            section="外观",
            card="主题与配色",
            row="主题色",
            description="主色与强调色",
            values=("Accent color",),
        ),
        SettingsSearchEntry(
            id="d",
            section="运行",
            subtab="清理",
            card="清理策略",
            row="清理系统文件缓存",
            description="清空系统缓存",
            values=("System cache",),
        ),
        SettingsSearchEntry(
            id="e",
            section="运行",
            subtab="告警",
            card="监控与告警",
            row="扫描性能",
            description="扫描频率与耗时预算",
            values=("Scan interval",),
        ),
        SettingsSearchEntry(
            id="f",
            section="外観",
            card="表示設定",
            row="テーマカラー",
            description="テーマの配色",
        ),
    ]


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("延迟", "a"),
        ("开机延迟", "a"),
        ("延时", "a"),  # 同义错字
        ("tray", "b"),
        ("托盤", "b"),  # 繁体
        ("theme", "c"),
        ("テーマカラー", "f"),  # 日文
        ("清理策略", "d"),
        ("扫描频率", "e"),
        ("cache", "d"),  # 英文值
    ],
)
def test_search_engine_keyword_matrix(query: str, expected_id: str) -> None:
    hits = SettingsSearchIndex(_sample_entries()).search(query)
    assert hits, query
    assert hits[0].entry.id == expected_id


def test_search_engine_handles_typos_reorder_and_traditional() -> None:
    index = SettingsSearchIndex(_sample_entries())
    # 邻位颠倒 / 少字 / 多字
    assert index.search("tary")[0].entry.id == "b"
    assert index.search("清理缓存")[0].entry.id == "d"
    hits = index.search("清理系充文件缓存")
    assert hits and hits[0].entry.row == "清理系统文件缓存"
    # 乱序字符仍能命中（覆盖率低于连续子串）
    hits = index.search("缓存清理")
    assert hits and hits[0].entry.id == "d"
    # 繁简折叠
    assert normalize_text("設定") == "设定"
    assert normalize_text("監視頻率") == "监视频率"
    assert damerau_levenshtein("thello", "hello") == 1


def test_search_engine_short_query_and_empty() -> None:
    index = SettingsSearchIndex(_sample_entries())
    assert index.search("") == []
    assert index.search("清") == []
    assert index.search("a") == []
    assert "delay" in query_variants("延时")
    assert "托盘" in query_variants("tray")


def test_ap174_ui_search_navigation_highlight_and_shortcuts(main_window, qtbot) -> None:
    page = main_window.settings_page
    from PySide6.QtGui import QKeySequence

    assert QKeySequence(page._search_shortcut.key()).toString() == "Ctrl+F"
    page._focus_settings_search()
    assert page.search_edit.isEnabled() and page.search_edit.isReadOnly() is False

    page.search_edit.setText("开机延迟")
    page._run_settings_search()
    assert not page.search_panel.isHidden()
    assert page._search_hits and page._search_hits[0].entry.row == "开机后延迟开始监控"
    first_widget = page.search_list.itemWidget(page.search_list.item(0))
    assert first_widget is not None

    # 跳转到「运行 → 基本」并短暂高亮
    page._close_settings_search(clear=True)
    page.search_edit.setText("延时")
    page._run_settings_search()
    hit_id = page._search_hits[0].entry.id
    assert page._activate_search_row(0) is True
    assert page.pages.currentIndex() == 1
    assert page._runtime_stack.currentIndex() == 0
    assert page.search_panel.isHidden()
    assert page.search_edit.text() == ""
    target = page._search_targets[hit_id]
    qtbot.wait(80)
    assert target["widget"].styleSheet() != ""
    qtbot.wait(1250)
    assert target["widget"].styleSheet() == ""


def test_ap174_ui_empty_hint_single_char_and_no_result(main_window) -> None:
    page = main_window.settings_page
    page.search_edit.setText("清")
    page._run_settings_search()
    assert page.search_list.isHidden()
    assert "选择分类" in page.search_summary.text()

    page.search_edit.setText("zzzzqqqq")
    page._run_settings_search()
    assert page.search_list.isHidden()
    assert "没有找到匹配设置" in page.search_summary.text()
    assert "清理" in page.search_summary.text()

    page.search_edit.setText("")
    page._run_settings_search()
    assert page.search_panel.isHidden()


def test_ap174_ui_advanced_hint_and_auto_switch(main_window) -> None:
    page = main_window.settings_page
    cfg = main_window.config
    original = onboarding.current_mode(cfg)
    onboarding.set_mode(cfg, onboarding.MODE_SIMPLE)
    page.apply_experience_mode()
    try:
        page.search_edit.setText("启用自动扫描")
        page._run_settings_search()
        assert page._search_hits and page._search_hits[0].entry.mode == "advanced"
        item_widget = page.search_list.itemWidget(page.search_list.item(0))
        labels = [label.text() for label in item_widget.findChildren(type(page.search_summary))]
        assert any("高级模式可见" in text for text in labels)
        page._activate_search_row(0)
        assert onboarding.current_mode(cfg) == onboarding.MODE_ADVANCED
        assert page.pages.currentIndex() == 1
    finally:
        onboarding.set_mode(cfg, original)
        page.apply_experience_mode()


def test_ap174_ui_policy_badge_and_escape(main_window, monkeypatch, qtbot) -> None:
    page = main_window.settings_page
    monkeypatch.setattr(type(page.config), "is_managed", lambda _self, key: key == "update.channel")
    page.search_edit.setText("更新通道")
    page._run_settings_search()
    assert page._search_hits
    item_widget = page.search_list.itemWidget(page.search_list.item(0))
    labels = [label.text() for label in item_widget.findChildren(type(page.search_summary))]
    assert any("由企业策略管理" in text for text in labels)

    page.search_edit.setFocus()
    qtbot.keyClick(page.search_edit, Qt.Key_Escape)
    assert page.search_edit.text() == ""
    assert page.search_panel.isHidden()


def test_ap174_search_retranslates_four_languages(main_window) -> None:
    page = main_window.settings_page
    old = i18n.current_preference()
    try:
        for lang, expected in (
            ("zh-CN", "搜索设置"),
            ("zh-TW", "搜尋設定"),
            ("en", "Search settings"),
            ("ja", "設定を検索"),
        ):
            i18n.set_language(lang)
            page.retranslate_search_texts()
            assert expected in page.search_edit.placeholderText()
            assert page._ensure_search_index().search("延迟")
    finally:
        i18n.set_language(old)
        page.retranslate_search_texts()


def test_ap174_search_results_rebuild_lifecycle(main_window, qtbot) -> None:
    """真实事件循环下连续重建搜索结果：每次新建控件，不复用旧 itemWidget。"""
    page = main_window.settings_page
    for query in ("延迟", "托盘", "theme", "清理", "延迟"):
        page.search_edit.setText(query)
        page._run_settings_search()
        assert page.search_list.count() == len(page._search_hits)
        qtbot.wait(25)
    page._close_settings_search(clear=True)
    qtbot.wait(25)
    assert page.search_list.count() == 0


def test_ap175_scene_preset_requires_confirmation(main_window, monkeypatch) -> None:
    page = main_window.settings_page
    calls: list[int] = []
    monkeypatch.setattr(page, "_on_scene_preset_changed", lambda index: calls.append(index))

    class _FakeMessageBox:
        Question = 1
        AcceptRole = 2
        RejectRole = 3

        def __init__(self, _parent=None):
            self._clicked = "cancel"

        def setIcon(self, *_args, **_kwargs):
            return None

        def setWindowTitle(self, *_args, **_kwargs):
            return None

        def setText(self, *_args, **_kwargs):
            return None

        def addButton(self, text, _role):
            return text

        def setDefaultButton(self, _button):
            return None

        def exec(self):
            return 0

        def clickedButton(self):
            return self._clicked

    # 取消：不套用且分段控件回到当前预设
    import app.ui.settings_scene_confirm as confirm_mod
    from app.core import scene_presets

    monkeypatch.setattr(confirm_mod, "QMessageBox", _FakeMessageBox)
    before = page.seg_scene_preset.currentIndex()
    page._on_scene_preset_requested(1)
    assert calls == []
    assert page.seg_scene_preset.currentIndex() == before

    # 自定义：无需确认，直接走原处理
    keys = list(scene_presets.PRESET_ORDER)
    page._on_scene_preset_requested(keys.index(scene_presets.CUSTOM_KEY))
    assert calls == [keys.index(scene_presets.CUSTOM_KEY)]
