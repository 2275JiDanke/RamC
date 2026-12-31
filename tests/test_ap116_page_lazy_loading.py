"""AP116：切页占位、分片构建、刷新节流与按页语言翻译回归。"""

from __future__ import annotations

from app.core import i18n


def test_visible_first_switch_shows_placeholder_then_builds_async(main_window, qtbot) -> None:
    window = main_window
    window.show()
    qtbot.wait(20)
    assert window._help_page is None

    window._switch_page(3)
    assert window.stack.currentIndex() == 3
    assert window._help_page is None
    placeholder = window._page_placeholders.get(3)
    assert placeholder is not None
    assert placeholder.objectName() == "PagePlaceholder"
    assert not placeholder.isHidden()

    qtbot.waitUntil(lambda: window._help_page is not None, timeout=2000)
    assert 3 not in window._page_placeholders
    assert window.help_page.guide_panel.flow_buttons


def test_settings_deferred_sections_build_in_chunks_and_install(main_window, qtbot) -> None:
    window = main_window
    window.show()
    qtbot.wait(20)

    window._switch_page(2)
    assert window.stack.currentIndex() == 2
    assert window._settings_page is None
    assert 2 in window._page_placeholders

    qtbot.waitUntil(lambda: window._settings_page is not None, timeout=5000)
    assert window._pending_settings_page is None
    assert 2 not in window._page_placeholders
    page = window.settings_page
    assert not page._deferred_sections_pending
    assert not page._deferred_steps
    assert page.seg_runtime.count() == len(page._runtime_tabs)
    assert all(page._runtime_bodies[name].count() > 0 for name in page._runtime_tabs)
    assert page.rules_table.rowCount() > 0
    assert hasattr(page, "rules_action_dock")


def test_settings_finish_deferred_now_builds_all_sections(config) -> None:
    from app.ui.settings import SettingsPage

    page = SettingsPage(config, defer_sections=True)
    finished: list[bool] = []
    page.buildFinished.connect(lambda: finished.append(True))
    assert page._deferred_sections_pending
    page.finish_deferred_now()
    assert not page._deferred_sections_pending
    assert finished == [True]
    assert page.rules_table.rowCount() > 0
    page.deleteLater()


def test_page_refresh_is_deferred_and_throttled(main_window, qtbot) -> None:
    window = main_window
    window.ensure_page_ready(1)
    page = window.history_page
    calls: list[int] = []
    page.refresh = lambda: calls.append(1)  # type: ignore[method-assign]

    window._switch_page(1)
    assert calls == []
    qtbot.wait(20)
    assert calls == [1]

    window._switch_page(0)
    window._switch_page(1)
    qtbot.wait(20)
    assert calls == [1], "同一页短时间重复切入应被节流"

    window._page_refresh_at[1] = 0.0
    window._switch_page(0)
    window._switch_page(1)
    qtbot.wait(20)
    assert calls == [1, 1]


def test_language_switch_marks_hidden_built_pages_dirty(main_window, qtbot) -> None:
    window = main_window
    window.show()
    window._switch_page(2)
    qtbot.waitUntil(lambda: window._settings_page is not None, timeout=5000)
    page = window.settings_page
    assert page.header.title.text() == "设置"

    i18n.set_language("en")
    try:
        window._on_language_applied("en")
        assert 2 not in window._dirty_locale_pages
        assert page.header.title.text() == i18n.translate_text("设置")
        assert 0 in window._dirty_locale_pages
        assert window._dirty_locale_pages == {0}
        window._switch_page(0)
        assert 0 not in window._dirty_locale_pages
        assert window.dashboard.search.placeholderText() == i18n.translate_text(
            "搜索受管应用或进程"
        )
    finally:
        i18n.set_language("zh-CN")
        window._on_language_applied("zh-CN")
