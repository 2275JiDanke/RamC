"""AP41 / v0.60.0：界面语言（i18n）与无障碍基础回归测试。"""

from __future__ import annotations

import pytest

from app.core import i18n
from app.core.config import Config
from app.core.i18n_catalog import CATALOG


@pytest.fixture(autouse=True)
def _isolate_i18n():
    """每个用例前后都恢复默认语言，避免污染其它界面测试。"""
    i18n.reset()
    i18n.set_system_locale_override(None)
    yield
    i18n.reset()
    i18n.set_system_locale_override(None)


# ---------------------------------------------------------------------------
# 核心：偏好解析、系统探测、目录完整性
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("system", "system"),
        ("SYSTEM", "system"),
        ("zh-CN", "zh-CN"),
        ("zh-tw", "zh-TW"),
        ("EN", "en"),
        ("ja", "ja"),
        ("", "system"),
        (None, "system"),
        ("fr-FR", "system"),
        (123, "system"),
    ],
)
def test_normalize_preference(raw, expected):
    assert i18n.normalize_preference(raw) == expected


@pytest.mark.parametrize(
    ("system_tag", "expected"),
    [
        ("zh_CN", "zh-CN"),
        ("zh_SG", "zh-CN"),
        ("zh_TW", "zh-TW"),
        ("zh_HK", "zh-TW"),
        ("zh-Hant", "zh-TW"),
        ("en_US", "en"),
        ("ja_JP", "ja"),
        ("de_DE", "en"),
        ("", "en"),
    ],
)
def test_resolve_locale_follows_system(system_tag, expected):
    assert i18n.resolve_locale("system", system_tag) == expected


def test_resolve_locale_explicit_wins_over_system():
    assert i18n.resolve_locale("ja", "en_US") == "ja"
    assert i18n.resolve_locale("zh-TW", "zh_CN") == "zh-TW"


def test_set_language_and_detect_override():
    i18n.set_system_locale_override("zh_TW")
    assert i18n.set_language("system") == "zh-TW"
    assert i18n.current_locale() == "zh-TW"
    assert i18n.current_preference() == "system"

    assert i18n.set_language("en") == "en"
    assert i18n.current_locale() == "en"
    assert i18n.current_preference() == "en"

    # 非法偏好回退「跟随系统」，跟随的是 override 的系统语言
    assert i18n.set_language("fr") == "zh-TW"


def test_detect_system_locale_uses_override_or_known_locale():
    i18n.set_system_locale_override("ja_JP")
    assert i18n.detect_system_locale() == "ja"
    i18n.set_system_locale_override(None)
    assert i18n.detect_system_locale() in i18n.SUPPORTED_LOCALES


def test_catalog_is_complete_for_all_supported_locales():
    missing = i18n.catalog_missing_locales()
    assert missing == []
    assert len(CATALOG) >= 80
    for key, entry in CATALOG.items():
        assert str(key).strip()
        for code in ("zh-TW", "en", "ja"):
            value = entry.get(code, "")
            assert isinstance(value, str) and value.strip(), f"{code}:{key}"


def test_tr_fallback_format_and_multiline():
    assert i18n.set_language("zh-CN") == "zh-CN"
    assert i18n.tr("控制台") == "控制台"
    assert i18n.tr("未登记的新文案") == "未登记的新文案"

    i18n.set_language("en")
    assert i18n.tr("控制台") == "Console"
    assert i18n.tr("{running} 个 Agent · 占用 {memory}", running=2, memory="1.2 GB") == (
        "2 agents · Using 1.2 GB"
    )
    # 占位符参数不匹配时不抛异常，保留已翻译模板
    assert i18n.tr("{running} 个 Agent · 占用 {memory}", wrong=1) == (
        "{running} agents · Using {memory}"
    )
    # 多行 tooltip 逐行翻译
    assert i18n.translate_text("工作区\n控制台") == "Workspace\nConsole"
    # 未知多行保持原样
    assert i18n.translate_text("第一行\n第二行") == "第一行\n第二行"

    i18n.set_language("ja")
    assert i18n.tr("设置") == "設定"
    assert i18n.tr("控制台") == "コンソール"
    i18n.set_language("zh-TW")
    assert i18n.tr("设置") == "設定"
    assert i18n.tr("磁盘清理") == "磁碟清理"


def test_language_options_use_native_names_and_translate_system():
    zh = dict(i18n.language_options("zh-CN"))
    assert zh["system"] == "跟随系统"
    assert zh["en"] == "English"
    assert zh["ja"] == "日本語"
    assert zh["zh-TW"] == "繁體中文"

    en = dict(i18n.language_options("en"))
    assert en["system"] == "System"
    # 语言名使用原生写法，不随界面语言翻译
    assert en["zh-CN"] == "简体中文"


# ---------------------------------------------------------------------------
# 配置：ui.language 默认值、持久化与设置页下拉
# ---------------------------------------------------------------------------
def test_config_language_default_and_persistence(tmp_path):
    path = str(tmp_path / "config.json")
    cfg = Config(path)
    assert cfg.get("ui.language") == "system"
    assert cfg.set("ui.language", "ja") is True
    assert Config(path).get("ui.language") == "ja"
    # schema 的 choices 仍然生效：非法值回退到默认值 system
    assert cfg.set("ui.language", "fr") is True
    assert cfg.get("ui.language") == "system"


def test_appearance_page_language_combo_applies_immediately(tmp_path, qtbot):
    from app.ui import tokens as tk
    from app.ui.settings import SettingsPage

    path = str(tmp_path / "config.json")
    cfg = Config(path)
    tk.set_current(tk.Tokens(cfg))
    page = SettingsPage(cfg)
    qtbot.addWidget(page)
    combo = page.cmb_language
    assert [combo.itemData(i) for i in range(combo.count())] == list(i18n.LANGUAGE_CHOICES)
    assert combo.currentData() == "system"

    index = combo.findData("en")
    assert index >= 0
    # 下拉只选择待应用语言，不直接落盘/要求重启
    with qtbot.waitSignal(page.statusMessage, timeout=1000) as pending:
        page._on_language_changed(index)
    assert "应用" in pending.args[0] and "重启" not in pending.args[0]
    assert cfg.get("ui.language") == "system"
    assert ComboBoxIndexHelper.set_and_apply(page, index, qtbot) == "en"
    assert cfg.get("ui.language") == "en"
    assert Config(path).get("ui.language") == "en"
    assert i18n.current_locale() == "en"


class ComboBoxIndexHelper:
    @staticmethod
    def set_and_apply(page, index, qtbot):  # noqa: ANN001 - 测试辅助
        page.cmb_language.setCurrentIndex(index)
        with qtbot.waitSignal(page.languageApplied, timeout=1000):
            with qtbot.waitSignal(page.statusMessage, timeout=1000) as applied:
                page._apply_language()
        assert "重启" not in applied.args[0]
        return str(page.cmb_language.currentData())


# ---------------------------------------------------------------------------
# 界面树翻译：静态控件、tooltip、菜单、懒加载页面
# ---------------------------------------------------------------------------
def test_translate_widget_tree_translates_static_widgets(qtbot):
    from PySide6.QtWidgets import QLabel, QLineEdit, QMenu, QPushButton, QWidget

    from app.ui.i18n_ui import translate_widget_tree

    i18n.set_language("en")
    root = QWidget()
    qtbot.addWidget(root)
    label = QLabel("控制台", root)
    button = QPushButton("设置", root)
    edit = QLineEdit(root)
    edit.setPlaceholderText("搜索")
    label.setToolTip("工作区")
    menu = QMenu(root)
    action = menu.addAction("立即优化(&O)")

    changed = translate_widget_tree(root)
    assert changed >= 5
    assert label.text() == "Console"
    assert button.text() == "Settings"
    assert edit.placeholderText() == "Search"
    assert label.toolTip() == "Workspace"
    assert action.text() == "Optimize now(&O)"

    # 同一棵树重复翻译幂等（不会把英文再当中文 key）
    assert translate_widget_tree(root) == 0
    assert label.text() == "Console"


def test_translate_widget_tree_noop_for_source_locale(qtbot):
    from PySide6.QtWidgets import QLabel, QWidget

    from app.ui.i18n_ui import translate_widget_tree

    i18n.set_language("zh-CN")
    root = QWidget()
    qtbot.addWidget(root)
    label = QLabel("控制台", root)
    assert translate_widget_tree(root) == 0
    assert label.text() == "控制台"


def test_main_window_english_shell_and_accessibility(config, qtbot):
    from PySide6.QtWidgets import QPushButton

    from app.ui import tokens as tk
    from app.ui.main_window import MainWindow

    config.set("monitor.auto_scan", False)
    config.set("ui.language", "en")
    i18n.set_language("en")
    tk.set_current(tk.Tokens(config))
    window = MainWindow(config)
    qtbot.addWidget(window)
    try:
        nav_texts = [button.text() for button in window.nav_buttons]
        assert "Console" in nav_texts
        assert "Settings" in nav_texts
        assert "Help" in nav_texts
        assert "控制台" not in nav_texts
        assert window.title_bar._min.accessibleName() == "Minimize"
        assert window.title_bar._theme_button.accessibleName() == "Toggle dark / light theme"
        # 侧栏与标题栏里的纯图标按钮也不允许空 accessibleName
        for button in window.findChildren(QPushButton):
            assert button.accessibleName().strip(), f"按钮缺少无障碍名称：{button.toolTip()!r}"
        # 打开设置页确认懒加载页面也接入翻译
        window._build_settings_page()
        assert window._settings_page is not None
        assert window._settings_page.cmb_language.itemText(0) == "System"
    finally:
        window._quitting = True
        window._settle_watchdog.stop()
        window.schedule_controller.stop()
        window.scan_service.stop()
        window.scan_service.shutdown()
        window.cleanup_service.shutdown()
        window.close()
        window.deleteLater()


# ---------------------------------------------------------------------------
# 无障碍：名称补齐、SettingRow、焦点样式
# ---------------------------------------------------------------------------
def test_ensure_accessible_names_fills_interactive_controls(qtbot):
    from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPushButton, QSlider, QWidget

    from app.ui.accessibility import ensure_accessible_names

    root = QWidget()
    qtbot.addWidget(root)
    icon = QPushButton(root)
    icon.setToolTip("刷新列表")
    plain_icon = QPushButton(root)
    text_button = QPushButton("&保存", root)
    line = QLineEdit(root)
    line.setPlaceholderText("搜索")
    combo = QComboBox(root)
    combo.addItem("A")
    slider = QSlider(root)
    check = QCheckBox("启用", root)

    ensure_accessible_names(root)
    assert icon.accessibleName() == "刷新列表"
    assert icon.accessibleDescription() == "刷新列表"
    assert plain_icon.accessibleName() == "按钮"
    assert text_button.accessibleName() == "保存"
    assert line.accessibleName() == "搜索"
    assert combo.accessibleName() == "下拉选择"
    assert slider.accessibleName() == "滑块"
    assert check.accessibleName() == "启用"

    # 已存在名称不覆盖
    icon.setAccessibleName("自定义")
    ensure_accessible_names(root)
    assert icon.accessibleName() == "自定义"


def test_setting_row_names_control_from_title(qtbot):
    from app.ui.components.base import SettingRow
    from app.ui.components.controls import Switch

    switch = Switch(False)
    row = SettingRow("界面动效", "关闭后不再使用过渡动画", switch)
    qtbot.addWidget(row)
    assert switch.accessibleName() == "界面动效"
    assert switch.accessibleDescription() == "关闭后不再使用过渡动画"


def test_theme_stylesheet_has_visible_focus_rules(config):
    from app.ui import tokens as tk
    from app.ui.theme import build_stylesheet

    token = tk.Tokens(config)
    qss = build_stylesheet(token)
    assert "QPushButton#NavItem:focus" in qss
    assert "QPushButton#Primary:focus" in qss
    assert "QTreeView:focus" in qss
    assert "QSlider:focus::groove:horizontal" in qss
    # 输入控件焦点使用 2px 高亮描边（默认简约主题为紫色 spot），而不是只改颜色
    assert f"border: 2px solid {token.focus};" in qss


# ---------------------------------------------------------------------------
# 自定义控件键盘：Segmented / SwatchRow
# ---------------------------------------------------------------------------
def test_segmented_keyboard_home_end_and_accessible_description(qtbot):
    from PySide6.QtCore import Qt

    from app.ui.components.controls import Segmented

    seg = Segmented(["深色", "浅色", "跟随系统"], 0)
    qtbot.addWidget(seg)
    assert seg.accessibleDescription() == "深色 (1/3)"
    changes: list[int] = []
    seg.changed.connect(changes.append)

    qtbot.keyClick(seg, Qt.Key_Right)
    assert seg.currentIndex() == 1
    assert seg.accessibleDescription() == "浅色 (2/3)"
    qtbot.keyClick(seg, Qt.Key_End)
    assert seg.currentIndex() == 2
    qtbot.keyClick(seg, Qt.Key_Home)
    assert seg.currentIndex() == 0
    qtbot.keyClick(seg, Qt.Key_Left)
    assert seg.currentIndex() == 0  # 已在最左，不越界、不发多余信号
    assert changes == [1, 2, 0]


def test_segmented_translates_options_at_construction(qtbot):
    from app.ui.components.controls import Segmented

    i18n.set_language("en")
    seg = Segmented(["紧凑", "标准", "舒适"], 1)
    qtbot.addWidget(seg)
    assert seg.accessibleDescription() == "Standard (2/3)"


def test_swatch_row_keyboard_selection_and_accessible_name(qtbot):
    from PySide6.QtCore import Qt

    from app.ui.components.controls import SwatchRow

    presets = [
        {"name": "极光青", "hex": "#22D3EE"},
        {"name": "电光蓝", "hex": "#3B82F6"},
        {"name": "霓虹紫", "hex": "#8B5CF6"},
    ]
    sw = SwatchRow(presets, presets[0]["hex"])
    qtbot.addWidget(sw)
    assert sw.accessibleName() == "极光青 #22D3EE"
    assert sw.accessibleDescription() == "1/3"
    picked: list[str] = []
    sw.changed.connect(picked.append)

    qtbot.keyClick(sw, Qt.Key_Right)
    assert sw.accessibleName() == "电光蓝 #3B82F6"
    qtbot.keyClick(sw, Qt.Key_End)
    assert sw.accessibleName() == "霓虹紫 #8B5CF6"
    qtbot.keyClick(sw, Qt.Key_Home)
    assert sw.accessibleDescription() == "1/3"
    assert picked == ["#3B82F6", "#8B5CF6", "#22D3EE"]


def test_swatch_row_accessible_name_translates(qtbot):
    from app.ui.components.controls import SwatchRow

    i18n.set_language("en")
    sw = SwatchRow([{"name": "极光青", "hex": "#22D3EE"}], "#22D3EE")
    qtbot.addWidget(sw)
    assert sw.accessibleName() == "Aurora Cyan #22D3EE"


def test_switch_keyboard_still_toggles(qtbot):
    from PySide6.QtCore import Qt

    from app.ui.components.controls import Switch

    sw = Switch(False)
    qtbot.addWidget(sw)
    toggles: list[bool] = []
    sw.toggled.connect(toggles.append)
    qtbot.keyClick(sw, Qt.Key_Space)
    assert sw.isChecked() is True
    qtbot.keyClick(sw, Qt.Key_Return)
    assert sw.isChecked() is False
    assert toggles == [True, False]
