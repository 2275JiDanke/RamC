"""AP42 / v0.61.0：C6 第二批业务页面国际化回归测试。"""

from __future__ import annotations

import pytest

from app.core import i18n
from app.core.i18n_catalog import CATALOG
from app.core.i18n_catalog_ui import UI_CATALOG
from app.core.i18n_catalog_ui_a import ROWS as ROWS_A
from app.core.i18n_catalog_ui_b import ROWS as ROWS_B
from app.core.i18n_catalog_ui_c import ROWS as ROWS_C
from app.core.i18n_catalog_ui_d import ROWS as ROWS_D
from app.core.i18n_catalog_ui_e import ROWS as ROWS_E


@pytest.fixture(autouse=True)
def _isolate_i18n():
    i18n.reset()
    i18n.set_system_locale_override(None)
    yield
    i18n.reset()
    i18n.set_system_locale_override(None)


def test_ui_catalog_shards_are_complete_and_nonempty():
    total = 0
    for rows in (ROWS_A, ROWS_B, ROWS_C, ROWS_D, ROWS_E):
        assert rows, "翻译分片不应为空"
        total += len(rows)
        for row in rows:
            assert len(row) == 4, f"译文行应为 4 元组：{row!r}"
            zh, tw, en, ja = row
            assert zh and zh.strip(), "源文 key 不能为空"
            assert tw and en and ja, f"缺少译文：{zh!r}"
    assert total >= 400
    assert len(UI_CATALOG) >= 380
    for zh, translations in UI_CATALOG.items():
        assert set(translations) == {"zh-TW", "en", "ja"}
        assert all(v.strip() for v in translations.values()), zh


def test_catalog_merges_ui_shard_without_overwriting_first_batch():
    # 首批强约束条目保留原译文
    assert CATALOG["控制台"]["en"] == "Console"
    assert CATALOG["设置"]["en"] == "Settings"
    for zh, translations in UI_CATALOG.items():
        assert CATALOG[zh] == translations


def test_catalog_covers_missing_ui_strings_inventory():
    """设置 RAMC_MISSING_UI_STRINGS 清单路径时，核对高置信静态文案是否已全部入库。"""
    import os
    from pathlib import Path

    configured = os.environ.get("RAMC_MISSING_UI_STRINGS", "").strip()
    path = Path(configured) if configured else None
    if path is None or not path.exists():
        pytest.skip("未提供 missing_ui_strings.txt 清单（RAMC_MISSING_UI_STRINGS）")
    missing = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        text = raw.strip()
        if not text or text.startswith("#") or "\t" not in text:
            continue
        source = text.split("\t", 1)[1].strip()
        if source and source not in CATALOG:
            missing.append(source)
    assert not missing, f"清单仍有未入库文案：{missing[:10]}"


@pytest.mark.parametrize(
    "key",
    [
        "控制台",
        "内存趋势",
        "占用 {pct}%",
        "提交 {pct}%",
        "句柄 {n}",
        "疑似 {n} 个 Agent",
        "当前没有忽略任何进程",
        "当前没有跳过任何 Agent",
        "当前探测目标：{targets}；在控制台「本地模型」卡查看并一键卸载",
        "清理范围",
    ],
)
def test_tr_translates_business_and_dynamic_templates(key):
    i18n.set_language("en")
    out = i18n.tr(key)
    assert out and out != key
    assert any("一" <= ch <= "龥" for ch in out) is False


def test_tr_formats_dynamic_templates():
    i18n.set_language("en")
    assert i18n.tr("占用 {pct}%", pct="69") == "Usage 69%"
    assert i18n.tr("句柄 {n}", n="140,393") == "Handles 140,393"
    assert "3" in i18n.tr("疑似 {n} 个 Agent", n=3)


def test_translate_widget_tree_list_and_table_headers(qtbot):
    from PySide6.QtWidgets import QListWidget, QTableWidget, QWidget

    from app.ui.i18n_ui import translate_widget_tree

    i18n.set_language("en")
    root = QWidget()
    qtbot.addWidget(root)
    lst = QListWidget(root)
    lst.addItem("内存趋势")
    lst.addItem("清理范围")
    table = QTableWidget(1, 2, root)
    table.setHorizontalHeaderLabels(["启用", "名称"])

    changed = translate_widget_tree(root)
    assert changed >= 4
    assert lst.item(0).text() == "Memory trend"
    assert table.horizontalHeaderItem(0).text() == "Enabled"
    # 幂等
    assert translate_widget_tree(root) == 0


def test_help_guide_notice_for_non_source_locales(config):
    from app.ui import tokens as tk
    from app.ui.help_i18n import guide_notice

    tokens = tk.Tokens(config)
    assert guide_notice("zh-CN", tokens) == ""
    en = guide_notice("en", tokens)
    assert "Quick start" in en or "quick" in en.lower()
    assert "Console" in en
    tw = guide_notice("zh-TW", tokens)
    assert "控制台" in tw
    ja = guide_notice("ja", tokens)
    assert "コンソール" in ja


def test_settings_dynamic_empty_states_translate():
    from app.ui.settings_cleanup import SettingsCleanupMixin
    from app.ui.settings_monitor import SettingsMonitorMixin

    assert callable(SettingsCleanupMixin.refresh_cleanup_skip)
    assert callable(SettingsMonitorMixin.refresh_unmatched_ignore)
    i18n.set_language("en")
    assert i18n.tr("当前没有忽略任何进程") == "No processes are ignored"


def test_main_window_english_business_pages_have_no_static_chinese(config, qtbot):
    """英文模式下懒加载业务页面的静态控件不应残留常见中文文案。"""
    from PySide6.QtWidgets import QAbstractButton, QGroupBox, QLabel

    from app.ui import tokens as tk
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    config.set("ui.language", "en")
    i18n.set_language("en")
    tk.set_current(tk.Tokens(config))
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        window._build_settings_page()
        assert window._settings_page is not None
        texts = []
        for w in window._settings_page.findChildren(QLabel):
            texts.append(w.text())
        for w in window._settings_page.findChildren(QAbstractButton):
            texts.append(w.text())
        for w in window._settings_page.findChildren(QGroupBox):
            texts.append(w.title())
        joined = "\n".join(texts)
        assert "清理范围" not in joined
        assert "监控与告警" not in joined
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()
