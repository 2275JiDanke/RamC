"""beta0.1.0 四语界面回归：长译文换行、对话框宽度、动态条目翻译与警告本地化。"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QLineEdit

from app.core import i18n


@pytest.fixture(autouse=True)
def _restore_locale():
    previous = i18n.current_preference()
    yield
    i18n.set_language(previous)


def test_welcome_scene_buttons_wrap_long_translations(config, qtbot) -> None:
    from app.ui.welcome_dialog import WelcomeDialog

    for locale in ("en", "ja"):
        i18n.set_language(locale)
        dialog = WelcomeDialog(config, scene_recommender=lambda _cfg: "study")
        qtbot.addWidget(dialog)
        dialog.resize(860, 720)
        dialog.show()
        dialog.stack.setCurrentIndex(3)
        QApplication.processEvents()
        for button in dialog.scene_buttons.values():
            metrics = QFontMetrics(button.font())
            wrapped = metrics.boundingRect(
                QRect(0, 0, max(40, button.width() - 32), 1000),
                int(Qt.TextWordWrap),
                button.text(),
            )
            assert wrapped.height() <= button.height() - 12
            assert button.height() >= 54
        dialog.close()
        dialog.deleteLater()
        QApplication.processEvents()


def test_rule_dialog_placeholders_fit_all_locales(qtbot) -> None:
    from app.ui.i18n_ui import translate_widget_tree
    from app.ui.rule_dialog import RuleDialog

    for locale in ("zh-CN", "zh-TW", "en", "ja"):
        i18n.set_language(locale)
        dialog = RuleDialog(None)
        qtbot.addWidget(dialog)
        dialog.resize(900, dialog.sizeHint().height())
        dialog.show()
        translate_widget_tree(dialog)
        QApplication.processEvents()
        assert dialog.minimumWidth() >= 580
        for line_edit in dialog.findChildren(QLineEdit):
            placeholder = line_edit.placeholderText()
            if not placeholder or line_edit.width() <= 0:
                continue
            text_width = QFontMetrics(line_edit.font()).horizontalAdvance(placeholder)
            assert text_width <= line_edit.width() - 44, (locale, placeholder, line_edit.width())
        dialog.close()
        dialog.deleteLater()
        QApplication.processEvents()


def test_ignore_dialog_localizes_entry_and_combo_width(qtbot) -> None:
    from app.ui.i18n_ui import translate_widget_tree
    from app.ui.ignore_dialog import IgnoreListDialog

    i18n.set_language("en")
    dialog = IgnoreListDialog(["path:C:\\Temp\\demo.exe"])
    qtbot.addWidget(dialog)
    dialog.show()
    translate_widget_tree(dialog)
    QApplication.processEvents()
    assert dialog.lst_entries.item(0).text() == "Path · c:\\temp\\demo.exe"
    assert "路径" not in dialog.lst_entries.item(0).text()
    combo = dialog.cmb_kind
    assert combo.currentText() == "Process name"
    assert combo.width() >= QFontMetrics(combo.font()).horizontalAdvance(combo.currentText()) + 30
    dialog.close()
    dialog.deleteLater()
    QApplication.processEvents()


def test_startup_headers_fit_before_scan_finishes(qtbot) -> None:
    from app.ui.i18n_ui import translate_widget_tree
    from app.ui.startup_page import StartupPage

    i18n.set_language("en")
    page = StartupPage()
    qtbot.addWidget(page)
    page.resize(1100, 760)
    page.show()
    translate_widget_tree(page)
    QApplication.processEvents()
    header = page.tree.header()
    item = page.tree.headerItem()
    assert item is not None
    metrics = QFontMetrics(header.font())
    for column in range(page.tree.columnCount()):
        header_text = item.text(column)
        width = header.sectionSize(column)
        assert metrics.horizontalAdvance(header_text) + 6 <= width, (column, header_text, width)
    page.close()
    page.deleteLater()
    QApplication.processEvents()


def test_disk_warning_localizes_windows_error_phrases() -> None:
    from app.ui.disk_page import _localized_warnings

    raw = "无法读取 C:\\windows\\Temp：[WinError 5] 拒绝访问。: 'C:\\windows\\Temp'"
    i18n.set_language("en")
    english = _localized_warnings([raw], 4)
    assert "Cannot read C:\\windows\\Temp" in english
    assert "Access denied." in english
    assert "拒绝访问" not in english

    i18n.set_language("ja")
    japanese = _localized_warnings([raw], 4)
    assert "アクセスが拒否されました。" in japanese
    assert "拒绝访问" not in japanese

    i18n.set_language("zh-TW")
    traditional = _localized_warnings([raw], 4)
    assert "存取被拒。" in traditional
    assert "拒绝访问" not in traditional


def test_custom_painted_empty_states_are_translated() -> None:
    keys = ("还没有带代价数据的记录", "暂无回读曲线")
    for locale in ("zh-TW", "en", "ja"):
        i18n.set_language(locale)
        for key in keys:
            translated = i18n.tr(key)
            assert translated and translated != key, (locale, key, translated)
