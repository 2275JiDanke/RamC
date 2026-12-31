"""settings_search.py - 设置页模糊搜索界面控制（beta0.0.12 / AP-174）。

纯匹配逻辑在 `app.core.settings_search`；本模块负责：
- 在设置页顶部放搜索框（Ctrl+F 或 / 聚焦），120ms 防抖；
- 从所有分区（含延迟构建分区）收集设置行/卡片元数据，构建本地索引；
- 结果面板按相关度展示标题高亮、面包屑、模式/策略徽标；
- 回车/点击跳转到对应分区与运行子页，滚动并短暂高亮目标 1.2 秒。
"""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Tuple, cast

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n, onboarding
from ..core.settings_search import (
    MAX_QUERY_CHARS,
    SettingsSearchEntry,
    SettingsSearchIndex,
    normalize_text,
    query_variants,
)
from . import tokens as tk
from .components import GlassCard, SettingRow

_ADVANCED_CARD_TITLES = frozenset(
    (
        "企业策略",
        "监控与告警",
        "扫描性能",
        "场景避让",
        "定时清理",
        "备份",
        "自检",
        "诊断包",
    )
)
_SECTION_SOURCES = ("外观", "运行", "规则")


class SettingsSearchMixin:
    """设置页搜索框、结果面板、索引收集与跳转高亮。"""

    config: Any
    pages: Any
    seg_section: Any
    seg_runtime: Any
    _section_toolbar: Any
    _runtime_stack: Any
    _runtime_tabs: List[str]
    statusMessage: Any
    behaviorChanged: Any

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------
    def _init_settings_search(self) -> None:
        token = tk.current()
        host = cast(Any, self)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("SettingsSearch")
        self.search_edit.setPlaceholderText(i18n.tr("搜索设置（Ctrl+F）"))
        self.search_edit.setAccessibleName(i18n.tr("搜索设置"))
        self.search_edit.setMaxLength(MAX_QUERY_CHARS)
        self.search_edit.setClearButtonEnabled(True)
        # 高度随字号增长：旧实现固定 sp(34)，160% 字号会把输入文字裁掉
        edit_metrics = self.search_edit.fontMetrics()
        self.search_edit.setMinimumHeight(max(token.sp(34), edit_metrics.height() + token.sp(12)))
        placeholder_w = edit_metrics.horizontalAdvance(self.search_edit.placeholderText())
        # 预留清除按钮 + 左右内边距：旧值 sp(40) 在英 / 日 / 繁中下会把占位符尾字挤掉。
        self.search_edit.setMinimumWidth(max(token.sp(150), placeholder_w + token.sp(56)))
        self.search_edit.setMaximumWidth(token.sp(320))
        self.search_edit.setToolTip(i18n.tr("按 Ctrl+F 聚焦；↑↓ 选择，回车跳转，Esc 清空关闭"))
        row = getattr(self, "_toolbar_row", None)
        if row is not None:
            row.addWidget(self.search_edit)
        else:
            layout = self._section_toolbar.layout()
            if layout is not None:
                layout.addWidget(self.search_edit)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        self.search_edit.installEventFilter(host)

        self._search_debounce = QTimer(host)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(120)
        self._search_debounce.timeout.connect(self._run_settings_search)

        self._search_index: Optional[SettingsSearchIndex] = None
        self._search_targets: Dict[str, Dict[str, Any]] = {}
        self._search_hits: List[Any] = []
        self._search_highlight_token = 0
        self._search_highlight_clear: Optional[Any] = None

        self.search_panel = QFrame(host)
        self.search_panel.setObjectName("SettingsSearchPanel")
        self.search_panel.setVisible(False)
        panel_layout = QVBoxLayout(self.search_panel)
        panel_layout.setContentsMargins(token.sp(12), token.sp(10), token.sp(12), token.sp(10))
        panel_layout.setSpacing(token.sp(6))
        self.search_summary = QLabel("")
        self.search_summary.setObjectName("Hint")
        self.search_summary.setTextFormat(Qt.PlainText)
        self.search_summary.setWordWrap(True)
        panel_layout.addWidget(self.search_summary)
        self.search_list = QListWidget()
        self.search_list.setObjectName("SettingsSearchList")
        self.search_list.setAccessibleName(i18n.tr("搜索结果"))
        self.search_list.setFocusPolicy(Qt.StrongFocus)
        self.search_list.setUniformItemSizes(False)
        self.search_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.search_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.search_list.setSpacing(token.sp(2))
        self.search_list.itemClicked.connect(self._on_search_item_clicked)
        self.search_list.itemActivated.connect(self._on_search_item_clicked)
        self.search_list.installEventFilter(host)
        panel_layout.addWidget(self.search_list)

        self._search_shortcut = QShortcut(QKeySequence("Ctrl+F"), host)
        self._search_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self._search_shortcut.activated.connect(self._focus_settings_search)

    # ------------------------------------------------------------------
    # 键盘与事件
    # ------------------------------------------------------------------
    def eventFilter(self, obj: Any, event: QEvent) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.KeyPress:
            return False
        key = getattr(event, "key", lambda: 0)()
        if obj is self.search_edit:
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._activate_search_row(0)
                return True
            if key == Qt.Key_Down and self.search_list.count() > 0:
                self.search_list.setCurrentRow(max(0, self.search_list.currentRow()))
                self.search_list.setFocus()
                return True
            if key == Qt.Key_Escape:
                self._close_settings_search(clear=True)
                return True
        elif obj is self.search_list:
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._activate_search_row(self.search_list.currentRow())
                return True
            if key == Qt.Key_Escape:
                self._close_settings_search(clear=True)
                self.search_edit.setFocus()
                return True
        return False

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802
        if event.key() == Qt.Key_Slash and not (
            event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
        ):
            self._focus_settings_search()
            event.accept()
            return
        QWidget.keyPressEvent(cast(Any, self), event)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        QWidget.resizeEvent(cast(Any, self), event)
        if hasattr(self, "search_panel") and self.search_panel.isVisible():
            self._position_search_panel()

    # ------------------------------------------------------------------
    # 搜索流程
    # ------------------------------------------------------------------
    def _focus_settings_search(self) -> None:
        self.search_edit.setFocus(Qt.ShortcutFocusReason)
        self.search_edit.selectAll()

    def _close_settings_search(self, *, clear: bool) -> None:
        if hasattr(self, "_search_debounce"):
            self._search_debounce.stop()
        if clear:
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        if hasattr(self, "search_panel"):
            self.search_panel.setVisible(False)
        if hasattr(self, "search_list"):
            self.search_list.clear()
        self._search_hits = []

    def _on_search_text_changed(self, _text: str) -> None:
        self._search_debounce.start()

    def _ensure_search_index(self) -> SettingsSearchIndex:
        if self._search_index is not None:
            return self._search_index
        pending = getattr(self, "_deferred_sections_pending", False)
        if pending:
            finish = getattr(self, "finish_deferred_now", None)
            if callable(finish):
                finish()
        entries, targets = self._collect_search_entries()
        self._search_targets = targets
        self._search_index = SettingsSearchIndex(entries)
        return self._search_index

    def _invalidate_search_index(self) -> None:
        self._search_index = None
        self._search_targets = {}

    def _collect_search_entries(
        self,
    ) -> Tuple[List[SettingsSearchEntry], Dict[str, Dict[str, Any]]]:
        entries: List[SettingsSearchEntry] = []
        targets: Dict[str, Dict[str, Any]] = {}
        counter = 0
        seen_widgets = set()
        rows = self.findChildren(SettingRow)
        for row in rows:
            if row in seen_widgets:
                continue
            seen_widgets.add(row)
            card = self._ancestor_card(row)
            if card is None:
                continue
            section_idx, subtab_idx = self._locate_search_section(row)
            if section_idx < 0:
                continue
            card_source, card_display = self._card_title_texts(card)
            row_source = self._source_text(row.title)
            row_display = row.title.text()
            desc_label = self._row_desc_label(row)
            desc_source = self._source_text(desc_label) if desc_label is not None else ""
            desc_display = desc_label.text() if desc_label is not None else ""
            row_text = row_source or row_display
            if not row_text:
                continue
            card_text = card_source or card_display
            section = _SECTION_SOURCES[section_idx] if section_idx < len(_SECTION_SOURCES) else ""
            subtab = (
                self._runtime_tabs[subtab_idx]
                if section_idx == 1 and 0 <= subtab_idx < len(self._runtime_tabs)
                else ""
            )
            mode = "advanced" if card_text in _ADVANCED_CARD_TITLES else "always"
            policy_key = self._row_policy_key(row)
            values = self._row_search_values(row, desc_label)
            if row_display and row_display != row_text:
                values = (row_display, *values)
            if desc_display and desc_display != desc_source:
                values = (*values, desc_display)
            counter += 1
            entry_id = f"setting:{counter}:{section_idx}:{row_text}"
            entry = SettingsSearchEntry(
                id=entry_id,
                section=section,
                subtab=subtab,
                card=card_text,
                row=row_text,
                description=desc_source,
                values=tuple(dict.fromkeys(v for v in values if v)),
                mode=mode,
                policy_key=policy_key,
            )
            entries.append(entry)
            targets[entry_id] = {
                "widget": row,
                "section": section_idx,
                "runtime": subtab_idx if section_idx == 1 else None,
                "mode": mode,
                "policy_key": policy_key,
            }
        # 没有 SettingRow 的卡片（例如规则页概览）也提供卡片级入口
        for card in self.findChildren(GlassCard):
            if card.findChildren(SettingRow):
                continue
            card_source, card_display = self._card_title_texts(card)
            title = card_source or card_display
            if not title:
                continue
            section_idx, subtab_idx = self._locate_search_section(card)
            if section_idx < 0:
                continue
            section = _SECTION_SOURCES[section_idx]
            subtab = (
                self._runtime_tabs[subtab_idx]
                if section_idx == 1 and 0 <= subtab_idx < len(self._runtime_tabs)
                else ""
            )
            mode = "advanced" if title in _ADVANCED_CARD_TITLES else "always"
            counter += 1
            entry_id = f"card:{counter}:{section_idx}:{title}"
            values = (card_display,) if card_display and card_display != title else ()
            entry = SettingsSearchEntry(
                id=entry_id,
                section=section,
                subtab=subtab,
                card=title,
                row=title,
                values=values,
                mode=mode,
            )
            entries.append(entry)
            targets[entry_id] = {
                "widget": card,
                "section": section_idx,
                "runtime": subtab_idx if section_idx == 1 else None,
                "mode": mode,
                "policy_key": "",
            }
        return entries, targets

    def _run_settings_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            self._hide_search_panel()
            return
        if len(normalize_text(query).replace(" ", "")) < 2:
            self._show_search_hint(
                i18n.tr(
                    "输入至少 2 个字，或选择分类：清理 / 监控 / 外观 / 语言 / 规则 / 更新 / 备份 / 诊断"
                )
            )
            return
        index = self._ensure_search_index()
        hits = index.search(query, limit=20)
        self._search_hits = hits
        self.search_list.clear()
        if not hits:
            self.search_summary.setText(
                i18n.tr(
                    "没有找到匹配设置，试试：清理 / 监控 / 外观 / 语言 / 规则 / 更新 / 备份 / 诊断"
                )
            )
            self.search_list.setVisible(False)
            self._show_search_panel()
            return
        self.search_list.setVisible(True)
        self.search_summary.setText(
            i18n.tr(
                "找到 {count} 项设置 · ↑↓ 选择，回车跳转，Esc 关闭",
                count=len(hits),
            )
        )
        simple = onboarding.current_mode(self.config) == onboarding.MODE_SIMPLE
        for hit in hits:
            entry: SettingsSearchEntry = hit.entry
            item = QListWidgetItem()
            item.setData(Qt.UserRole, entry.id)
            badge_parts = []
            if entry.mode == "advanced" and simple:
                badge_parts.append(i18n.tr("高级模式可见"))
            if entry.policy_key and self.config.is_managed(entry.policy_key):
                badge_parts.append(i18n.tr("由企业策略管理"))
            widget = self._build_search_result_widget(query, entry, " · ".join(badge_parts))
            item.setSizeHint(widget.sizeHint())
            self.search_list.addItem(item)
            self.search_list.setItemWidget(item, widget)
        self.search_list.setCurrentRow(0)
        self._show_search_panel()

    def _show_search_hint(self, text: str) -> None:
        self._search_hits = []
        self.search_list.clear()
        self.search_list.setVisible(False)
        self.search_summary.setText(text)
        self._show_search_panel()

    def _show_search_panel(self) -> None:
        self.search_panel.adjustSize()
        self._position_search_panel()
        self.search_panel.setVisible(True)
        self.search_panel.raise_()

    def _hide_search_panel(self) -> None:
        self._search_hits = []
        if hasattr(self, "search_list"):
            self.search_list.clear()
            self.search_list.setVisible(True)
        if hasattr(self, "search_panel"):
            self.search_panel.setVisible(False)

    def _position_search_panel(self) -> None:
        token = tk.current()
        width = max(self.search_edit.width(), token.sp(460))
        width = min(width, max(token.sp(320), self.width() - token.sp(32)))
        anchor = self.search_edit.mapTo(
            cast(Any, self), QPoint(0, self.search_edit.height() + token.sp(6))
        )
        x = max(token.sp(12), min(anchor.x(), self.width() - width - token.sp(12)))
        rows = max(1, min(self.search_list.count(), 7)) if self.search_list.isVisible() else 0
        content_height = token.sp(44) + rows * token.sp(56) + token.sp(24)
        height = min(self.search_panel.sizeHint().height(), max(token.sp(96), content_height))
        height = min(height, max(token.sp(120), self.height() - anchor.y() - token.sp(16)))
        self.search_panel.setGeometry(x, anchor.y(), width, height)

    # ------------------------------------------------------------------
    # 结果渲染与跳转
    # ------------------------------------------------------------------
    def _build_search_result_widget(
        self, query: str, entry: SettingsSearchEntry, badge: str
    ) -> QWidget:
        token = tk.current()
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(token.sp(8), token.sp(5), token.sp(8), token.sp(5))
        layout.setSpacing(token.sp(2))
        title = QLabel(self._highlight_search_text(entry.row, query))
        title.setObjectName("SearchResultTitle")
        title.setTextFormat(Qt.RichText)
        title.setWordWrap(True)
        layout.addWidget(title)
        parts = []
        for part in entry.breadcrumb_parts()[1:]:
            parts.append(i18n.tr(part) if part else part)
        crumbs = " › ".join(parts)
        if badge:
            crumbs = f"{crumbs} · {badge}" if crumbs else badge
        meta = QLabel(crumbs)
        meta.setObjectName("Hint")
        meta.setTextFormat(Qt.PlainText)
        meta.setWordWrap(True)
        layout.addWidget(meta)
        return widget

    @staticmethod
    def _highlight_search_text(text: str, query: str) -> str:
        # 在原文字符串上定位区间，再逐段 html.escape：不能先 escape 再 find，
        # 否则查询 "amp" / "lt" 等会命中 &amp; / &lt; 实体内部，把 HTML 结构切坏。
        original = str(text or "")
        folded = original.lower()
        if len(folded) != len(original):
            folded = original.casefold()
        if len(folded) != len(original):
            return html.escape(original)
        terms = [normalize_text(q) for q in query_variants(query)]
        terms = sorted({term for term in terms if len(term) >= 2}, key=len, reverse=True)
        spans: List[Tuple[int, int]] = []
        for term in terms:
            term_fold = term.lower()
            if len(term_fold) != len(term):
                term_fold = term.casefold()
            start = 0
            while term_fold:
                pos = folded.find(term_fold, start)
                if pos < 0:
                    break
                end = pos + len(term_fold)
                if not any(a <= pos and end <= b for a, b in spans):
                    spans.append((pos, end))
                start = end
        if not spans:
            return html.escape(original)
        spans.sort()
        merged: List[List[int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        out = []
        cursor = 0
        for start, end in merged:
            out.append(html.escape(original[cursor:start]))
            out.append(f"<b>{html.escape(original[start:end])}</b>")
            cursor = end
        out.append(html.escape(original[cursor:]))
        return "".join(out)

    def _on_search_item_clicked(self, item: QListWidgetItem) -> None:
        if item is None:
            return
        row = self.search_list.row(item)
        self._activate_search_row(row)

    def _activate_search_row(self, row: int) -> bool:
        if not self._search_hits:
            return False
        if row < 0:
            row = 0
        if row >= len(self._search_hits):
            return False
        entry = self._search_hits[row].entry
        target = self._search_targets.get(entry.id)
        if not target:
            self.statusMessage.emit(i18n.tr("未找到该设置"))
            return False
        if (
            entry.mode == "advanced"
            and onboarding.current_mode(self.config) == onboarding.MODE_SIMPLE
            and onboarding.set_mode(self.config, onboarding.MODE_ADVANCED)
        ):
            apply_mode = getattr(self, "apply_experience_mode", None)
            if callable(apply_mode):
                apply_mode()
            self.behaviorChanged.emit()
            self.statusMessage.emit(i18n.tr("已切换到高级模式以显示该设置"))
        section = int(target.get("section", 0))
        runtime = target.get("runtime")
        if section == 1 and isinstance(runtime, int):
            self.seg_runtime.setCurrentIndex(runtime, animate=False)
            self._switch_runtime_tab(runtime)
        if section != self.pages.currentIndex():
            self.seg_section.setCurrentIndex(section, animate=False)
            self._switch_section(section)
        widget = target.get("widget")
        self._close_settings_search(clear=True)
        if widget is not None:
            QTimer.singleShot(0, widget, lambda w=widget: self._reveal_search_target(w))
        return True

    def _clear_search_highlight(self) -> None:
        clear = getattr(self, "_search_highlight_clear", None)
        self._search_highlight_clear = None
        if callable(clear):
            try:
                clear()
            except RuntimeError:
                return

    def _reveal_search_target(self, widget: QWidget) -> None:
        try:
            scroll = widget.parentWidget()
            while scroll is not None and not isinstance(scroll, QScrollArea):
                scroll = scroll.parentWidget()
            if isinstance(scroll, QScrollArea):
                scroll.ensureWidgetVisible(widget, 0, tk.current().sp(90))
        except RuntimeError:
            return
        # 先清掉上一次高亮：只靠 token 会让旧定时器在“1.2 秒内连续跳转两次”时
        # 因 token 不匹配直接 return，旧目标的背景色就一直留在界面上。
        self._clear_search_highlight()
        token = tk.current()
        self._search_highlight_token += 1
        token_id = self._search_highlight_token
        try:
            object_name = widget.objectName() or "QWidget"
            background = token.spot_soft
            widget.setStyleSheet(
                f"QWidget#{object_name} {{ background-color: {background}; "
                f"border-radius: {token.sp(8)}px; }}"
            )
            widget.update()
        except RuntimeError:
            return

        def clear() -> None:
            if token_id != self._search_highlight_token:
                return
            if getattr(self, "_search_highlight_clear", None) is clear:
                self._search_highlight_clear = None
            try:
                widget.setStyleSheet("")
                widget.update()
            except RuntimeError:
                return

        self._search_highlight_clear = clear
        QTimer.singleShot(1200, widget, clear)

    def retranslate_search_texts(self) -> None:
        """语言切换后刷新搜索框文案并重建索引（若已建立）。"""
        if not hasattr(self, "search_edit"):
            return
        self.search_edit.setPlaceholderText(i18n.tr("搜索设置（Ctrl+F）"))
        self.search_edit.setAccessibleName(i18n.tr("搜索设置"))
        self.search_edit.setToolTip(i18n.tr("按 Ctrl+F 聚焦；↑↓ 选择，回车跳转，Esc 清空关闭"))
        self.search_list.setAccessibleName(i18n.tr("搜索结果"))
        self._invalidate_search_index()
        if self.search_edit.text().strip():
            self._run_settings_search()

    # ------------------------------------------------------------------
    # 元数据辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _source_text(label: Optional[QLabel]) -> str:
        if label is None:
            return ""
        source = label.property("_i18n_src_text")
        if source:
            return str(source)
        return label.text() or ""

    def _ancestor_card(self, widget: QWidget) -> Optional[GlassCard]:
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, GlassCard):
                return parent
            parent = parent.parentWidget()
        return None

    def _card_title_texts(self, card: GlassCard) -> Tuple[str, str]:
        for label in card.findChildren(QLabel):
            if label.objectName() == "CardTitle" and label.text():
                return self._source_text(label), label.text()
        return "", ""

    @staticmethod
    def _row_desc_label(row: SettingRow) -> Optional[QLabel]:
        for label in row.findChildren(QLabel):
            if label.objectName() == "FieldDesc":
                return label
        return None

    @staticmethod
    def _row_policy_key(row: SettingRow) -> str:
        for child in row.findChildren(QWidget):
            key = child.property("settingsKey")
            if key:
                return str(key)
        return ""

    def _row_search_values(self, row: SettingRow, desc_label: Optional[QLabel]) -> Tuple[str, ...]:
        values: List[str] = []
        for combo in row.findChildren(QComboBox):
            for i in range(combo.count()):
                text = combo.itemText(i)
                if text and len(text) <= 60:
                    values.append(text)
        for button in row.findChildren(QAbstractButton):
            text = button.text()
            if text and len(text) <= 60 and button.objectName() not in ("IconBtn",):
                values.append(text)
        for line in row.findChildren(QLineEdit):
            text = line.placeholderText()
            if text and len(text) <= 60:
                values.append(text)
        for label in row.findChildren(QLabel):
            if label is desc_label or label is row.title:
                continue
            text = label.text()
            if text and len(text) <= 60 and label.objectName() not in ("FieldLabel", "FieldDesc"):
                values.append(text)
        return tuple(dict.fromkeys(values))

    def _locate_search_section(self, widget: QWidget) -> Tuple[int, int]:
        for idx in range(self.pages.count()):
            page = self.pages.widget(idx)
            if page is not None and (page is widget or page.isAncestorOf(widget)):
                if idx == 1:
                    for tab_idx in range(self._runtime_stack.count()):
                        tab_widget = self._runtime_stack.widget(tab_idx)
                        if tab_widget is not None and (
                            tab_widget is widget or tab_widget.isAncestorOf(widget)
                        ):
                            return 1, tab_idx
                    return 1, -1
                return idx, -1
        return -1, -1
