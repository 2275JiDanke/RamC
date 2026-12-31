"""i18n_ui.py - 界面树的静态文案翻译（配合 core/i18n.py 使用）。

不要求每个控件都改成 `tr(...)`：窗口构造完成后调用 `translate_widget_tree()`，
把静态 QLabel / 按钮 / 输入提示 / tooltip / 菜单里的中文源文案按目录替换。
运行期切换语言时再次调用同一入口：首次翻译会把原文记录在控件动态属性
（`_i18n_src_*`）或条目数据里，后续切换始终从原文重译，因此可以
zh-CN → en → ja → zh-TW 反复切换而不需要重启程序。

动态更新保护：控件/条目一旦被业务代码改成与缓存原文、上一次译文都不同的
文本，就视为动态文案，后续语言切换不再用旧静态原文把它覆盖回去；各页面
再通过 `retranslate_dynamic()` 按当前语言重算动态内容。
动态拼接的状态消息不强行翻译，避免把用户数据（进程名、路径）误当文案。
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QTableWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from ..core import i18n
from .safe_text import escape_qt_text

# 原文缓存：Qt 动态属性（控件级）与条目数据角色（列表/表格/树）
_SRC_ROLE = int(Qt.ItemDataRole.UserRole) + 77
_SRC_TIP_ROLE = _SRC_ROLE + 1
_LAST_ROLE = _SRC_ROLE + 2
_LAST_TIP_ROLE = _SRC_ROLE + 3
_ATTR_TEXT = "_i18n_src_text"
_ATTR_TIP = "_i18n_src_tip"
_ATTR_A11Y = "_i18n_src_a11y"
# 上一次由翻译树写入的译文，用来区分「仍是静态文案」与「业务代码动态更新」
_LAST_SUFFIX = "_i18n_last"


def _translated(text: str) -> str:
    if not text:
        return text
    return i18n.translate_text(text)


@contextmanager
def _item_signals_blocked(widget: Any) -> Iterator[None]:
    """翻译条目时屏蔽视图信号：setData 会发 itemChanged，触发业务写盘/重建。"""
    previous = widget.blockSignals(True)
    try:
        yield
    finally:
        widget.blockSignals(previous)


def _static_source(obj: Any, attr: str, current: str) -> Optional[str]:
    """返回可继续翻译的静态原文；若控件已被业务代码动态改写则返回 None。

    判定顺序：
      - 还没有原文缓存：首次翻译，把当前文案当原文存下来；
      - 当前文案等于原文，或等于上一次由这里写入的译文：仍是同一份静态文案；
      - 其它情况：业务代码已经改过文案（例如扫描结果、模型名、计数），
        不能再用旧原文覆盖，交给页面的 retranslate_dynamic 按当前语言重算。
    """
    stored = obj.property(attr)
    if stored is None:
        obj.setProperty(attr, current)
        return current
    source = str(stored)
    if current == source:
        return source
    last = obj.property(attr + _LAST_SUFFIX)
    if last is not None and current == str(last):
        return source
    return None


def _mark_synced(obj: Any, attr: str, value: str) -> None:
    obj.setProperty(attr + _LAST_SUFFIX, value)


def _item_static_source(
    item: Any,
    source_role: int,
    last_role: int,
    current: str,
    column: Optional[int] = None,
) -> Optional[str]:
    """列表/表格/树条目版本的 `_static_source`；树条目需额外传 column。"""
    if column is None:
        raw = item.data(source_role)
    else:
        raw = item.data(column, source_role)
    if raw is None:
        if column is None:
            item.setData(source_role, current)
        else:
            item.setData(column, source_role, current)
        return current
    source = str(raw)
    if current == source:
        return source
    last = item.data(last_role) if column is None else item.data(column, last_role)
    if last is not None and current == str(last):
        return source
    return None


def _set_text(
    widget: Any,
    getter_name: str,
    setter_name: str,
    changed: list[str],
    label: str,
    attr: str,
    translator: Callable[[str], str] = _translated,
) -> None:
    getter = getattr(widget, getter_name, None)
    setter = getattr(widget, setter_name, None)
    if not callable(getter) or not callable(setter):
        return
    old = str(getter() or "")
    if not old:
        return
    source = _static_source(widget, attr, old)
    if source is None:
        return
    new = translator(source)
    if new == old:
        _mark_synced(widget, attr, new)
        return
    try:
        setter(new)
    except Exception:  # noqa: BLE001 - 个别控件只读时跳过，不影响其余文案
        return
    _mark_synced(widget, attr, new)
    changed.append(label)


def _translate_tree_item(item: QTreeWidgetItem, columns: int, changed: list[str]) -> None:
    for column in range(columns):
        old = item.text(column) or ""
        if old:
            source = _item_static_source(item, _SRC_ROLE, _LAST_ROLE, old, column)
            if source is not None:
                new = _translated(source)
                item.setData(column, _LAST_ROLE, new)
                if new != old:
                    item.setText(column, new)
                    changed.append("tree-item")
        old_tip = item.toolTip(column) or ""
        if old_tip:
            source_tip = _item_static_source(item, _SRC_TIP_ROLE, _LAST_TIP_ROLE, old_tip, column)
            if source_tip is not None:
                new_tip = _translated(source_tip)
                item.setData(column, _LAST_TIP_ROLE, new_tip)
                if escape_qt_text(new_tip) != old_tip:
                    item.setToolTip(column, escape_qt_text(new_tip))
                    changed.append("tree-tip")
    for index in range(item.childCount()):
        child = item.child(index)
        if child is not None:
            _translate_tree_item(child, columns, changed)


def translate_widget_tree(root: QWidget) -> int:
    """翻译一棵已构建的界面树，返回被替换的属性数量。"""
    widgets = [root, *root.findChildren(QWidget)]
    changed: list[str] = []
    for widget in widgets:
        retranslate = getattr(widget, "retranslate", None)
        if callable(retranslate) and not hasattr(widget, "_source_text"):
            try:
                retranslate()
                changed.append("custom")
            except Exception:  # noqa: BLE001 - 单个自绘控件刷新失败不影响其余文案
                pass
        _set_text(
            widget, "windowTitle", "setWindowTitle", changed, "window-title", _ATTR_TEXT + "_win"
        )
        if isinstance(widget, QLabel):
            _set_text(widget, "text", "setText", changed, "label", _ATTR_TEXT)
        elif isinstance(widget, QAbstractButton):
            _set_text(
                widget,
                "text",
                "setText",
                changed,
                "button",
                _ATTR_TEXT,
                i18n.translate_button_text,
            )
        elif isinstance(widget, QGroupBox):
            _set_text(widget, "title", "setTitle", changed, "group", _ATTR_TEXT)
        elif isinstance(widget, QLineEdit):
            _set_text(
                widget, "placeholderText", "setPlaceholderText", changed, "placeholder", _ATTR_TEXT
            )
        elif isinstance(widget, QComboBox):
            for index in range(widget.count()):
                old = widget.itemText(index) or ""
                if not old:
                    continue
                raw = widget.itemData(index, _SRC_ROLE)
                if raw is None:
                    widget.setItemData(index, old, _SRC_ROLE)
                    source = old
                else:
                    source = str(raw)
                    if old != source:
                        last = widget.itemData(index, _LAST_ROLE)
                        if last is None or old != str(last):
                            continue
                new = _translated(source)
                widget.setItemData(index, new, _LAST_ROLE)
                if new != old:
                    widget.setItemText(index, new)
                    changed.append("combo-item")
        elif isinstance(widget, QAbstractSpinBox):
            _set_text(widget, "suffix", "setSuffix", changed, "spin-suffix", _ATTR_TEXT + "_suf")
            _set_text(widget, "prefix", "setPrefix", changed, "spin-prefix", _ATTR_TEXT + "_pre")
            old_special = str(widget.specialValueText() or "")
            if old_special:
                source_special = _static_source(widget, _ATTR_TEXT + "_special", old_special)
                if source_special is not None:
                    new_special = i18n.translate_spin_text(source_special)
                    _mark_synced(widget, _ATTR_TEXT + "_special", new_special)
                    if new_special != old_special:
                        widget.setSpecialValueText(new_special)
                        changed.append("spin-special")
        if isinstance(widget, QMessageBox):
            _set_text(
                widget,
                "informativeText",
                "setInformativeText",
                changed,
                "msg-info",
                _ATTR_TEXT + "_info",
            )
        # tooltip 所有控件都可能带（标题栏窗口按钮、图标按钮、状态标签）
        _set_text(widget, "toolTip", "setToolTip", changed, "tooltip", _ATTR_TIP)
        old_name = widget.accessibleName() or ""
        if old_name:
            source_name = _static_source(widget, _ATTR_A11Y, old_name)
            if source_name is not None:
                translated_name = _translated(source_name)
                _mark_synced(widget, _ATTR_A11Y, translated_name)
                if translated_name != old_name:
                    widget.setAccessibleName(translated_name)
        if isinstance(widget, QListWidget):
            with _item_signals_blocked(widget):
                for index in range(widget.count()):
                    list_item = widget.item(index)
                    old = list_item.text() or ""
                    if not old:
                        continue
                    source_list = _item_static_source(list_item, _SRC_ROLE, _LAST_ROLE, old)
                    if source_list is None:
                        continue
                    new = _translated(source_list)
                    list_item.setData(_LAST_ROLE, new)
                    if new != old:
                        list_item.setText(new)
                        changed.append("list-item")
        elif isinstance(widget, QTableWidget):
            with _item_signals_blocked(widget):
                for column in range(widget.columnCount()):
                    table_header = widget.horizontalHeaderItem(column)
                    if table_header is None:
                        continue
                    old = table_header.text() or ""
                    if not old:
                        continue
                    source_th = _item_static_source(table_header, _SRC_ROLE, _LAST_ROLE, old)
                    if source_th is None:
                        continue
                    new = _translated(source_th)
                    table_header.setData(_LAST_ROLE, new)
                    if new != old:
                        table_header.setText(new)
                        changed.append("table-header")
                for row in range(widget.rowCount()):
                    for column in range(widget.columnCount()):
                        cell = widget.item(row, column)
                        if cell is None:
                            continue
                        old_cell = cell.text() or ""
                        if old_cell:
                            source_cell = _item_static_source(cell, _SRC_ROLE, _LAST_ROLE, old_cell)
                            if source_cell is not None:
                                new_cell = _translated(source_cell)
                                cell.setData(_LAST_ROLE, new_cell)
                                if new_cell != old_cell:
                                    cell.setText(new_cell)
                                    changed.append("table-cell")
                        old_cell_tip = cell.toolTip() or ""
                        if old_cell_tip:
                            source_cell_tip = _item_static_source(
                                cell, _SRC_TIP_ROLE, _LAST_TIP_ROLE, old_cell_tip
                            )
                            if source_cell_tip is not None:
                                new_cell_tip = _translated(source_cell_tip)
                                cell.setData(_LAST_TIP_ROLE, new_cell_tip)
                                if escape_qt_text(new_cell_tip) != old_cell_tip:
                                    cell.setToolTip(escape_qt_text(new_cell_tip))
                                    changed.append("table-cell-tip")
        elif isinstance(widget, QTreeWidget):
            columns = widget.columnCount()
            with _item_signals_blocked(widget):
                tree_header = widget.headerItem()
                if tree_header is not None:
                    for column in range(columns):
                        old = tree_header.text(column) or ""
                        if not old:
                            continue
                        source_tree = _item_static_source(
                            tree_header, _SRC_ROLE, _LAST_ROLE, old, column
                        )
                        if source_tree is None:
                            continue
                        new = _translated(source_tree)
                        tree_header.setData(column, _LAST_ROLE, new)
                        if new != old:
                            tree_header.setText(column, new)
                            changed.append("tree-header")
                for index in range(widget.topLevelItemCount()):
                    tree_item = widget.topLevelItem(index)
                    if tree_item is not None:
                        _translate_tree_item(tree_item, columns, changed)
        elif isinstance(widget, QTabWidget):
            for index in range(widget.count()):
                old = widget.tabText(index) or ""
                if not old:
                    continue
                attr = f"{_ATTR_TEXT}_tab_{index}"
                source_tab = _static_source(widget, attr, old)
                if source_tab is None:
                    continue
                new = _translated(source_tab)
                _mark_synced(widget, attr, new)
                if new != old:
                    widget.setTabText(index, new)
                    changed.append("tab")
        if callable(retranslate) and hasattr(widget, "_source_text"):
            try:
                retranslate()
                changed.append("custom")
            except Exception:  # noqa: BLE001
                pass
        if isinstance(widget, QMenu):
            for action in widget.actions():
                old_text = action.text() or ""
                if old_text:
                    source_text = _static_source(action, _ATTR_TEXT, old_text)
                    if source_text is not None:
                        new_text = _translated(source_text)
                        _mark_synced(action, _ATTR_TEXT, new_text)
                        if new_text != old_text:
                            action.setText(new_text)
                            changed.append("menu")
                old_tip = action.toolTip() or ""
                if old_tip:
                    source_tip = _static_source(action, _ATTR_TIP, old_tip)
                    if source_tip is not None:
                        new_tip = _translated(source_tip)
                        _mark_synced(action, _ATTR_TIP, new_tip)
                        if escape_qt_text(new_tip) != old_tip:
                            action.setToolTip(escape_qt_text(new_tip))
                            changed.append("menu-tip")
    return len(changed)


def _translate_message_args(
    args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[list[Any], dict[str, Any]]:
    items = list(args)
    translated_kwargs = dict(kwargs)
    if len(items) >= 3:
        items[1] = _translated(str(items[1]))
        items[2] = _translated(str(items[2]))
    else:
        for key in ("title", "text"):
            if isinstance(translated_kwargs.get(key), str):
                translated_kwargs[key] = _translated(translated_kwargs[key])
    return items, translated_kwargs


def _install_message_box_translation() -> None:
    """让 QMessageBox 静态消息框的标题与正文自动经过目录 / 模板翻译。"""
    for method_name in ("information", "warning", "critical", "question"):
        original = getattr(QMessageBox, method_name)
        if getattr(original, "_ramc_i18n", False):
            continue

        def make_wrapper(orig: Callable[..., Any]) -> Callable[..., Any]:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                items, translated_kwargs = _translate_message_args(args, kwargs)
                return orig(*items, **translated_kwargs)

            setattr(wrapper, "_ramc_i18n", True)  # noqa: B010
            return wrapper

        setattr(QMessageBox, method_name, staticmethod(make_wrapper(original)))


_install_message_box_translation()
