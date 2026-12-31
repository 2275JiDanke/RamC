"""startup_page.py - 启动项页（v0.56.0，阶段 C1）。

只读扫描注册表 Run、启动文件夹与登录任务；可切换项支持禁用和恢复。
禁用不删除原项：Run 项走 StartupApproved 状态，启动文件夹条目由自管清单
移动到禁用区，登录任务只读展示交给系统任务计划程序处理。
"""

from __future__ import annotations

import threading
from typing import List, Optional

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.startup_items import (
    FOLDER_FILTER_SOURCES,
    RUN_FILTER_SOURCES,
    TASK_FILTER_SOURCES,
    StartupItem,
    StartupManager,
    StartupScan,
    summarize,
)
from ..resources import vector
from . import tokens as tk
from .async_bridge import emit_if_alive
from .components import (
    ConsoleBackdrop,
    ConsoleHeader,
    EmptyState,
    GlassCard,
    Segmented,
    StatBlock,
    icon_button,
    layout_of,
)
from .error_guidance import with_next_step
from .safe_text import escape_qt_text
from .startup_impact_text import (
    impact_row_text,
    impact_summary_text,
    impact_tooltip,
)

FILTERS = ("全部", "注册表 Run", "启动文件夹", "登录任务")


def _note_text(note: str) -> str:
    """翻译启动项备注（任务状态是动态拼接的模板，先拆再套译文）。"""
    if note.startswith("状态：") and note.endswith(" · 任务计划程序只读"):
        state = note[len("状态：") : -len(" · 任务计划程序只读")]
        return i18n.tr("状态：{state} · 任务计划程序只读", state=state)
    return i18n.translate_text(note)


class _StartupScanBridge(QObject):
    done = Signal(object)
    failed = Signal(str)


def filter_items(items: List[StartupItem], index: int) -> List[StartupItem]:
    """按分段筛选返回条目；未知下标按全部处理。"""
    if index == 1:
        return [item for item in items if item.source in RUN_FILTER_SOURCES]
    if index == 2:
        return [item for item in items if item.source in FOLDER_FILTER_SOURCES]
    if index == 3:
        return [item for item in items if item.source in TASK_FILTER_SOURCES]
    return list(items)


class StartupPage(QWidget):
    statusMessage = Signal(str)

    def __init__(
        self, manager: Optional[StartupManager] = None, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.manager = manager or StartupManager()
        self._scan = StartupScan(items=[], warnings=[])
        self._filter_index = 0
        self._scan_running = False
        self._scan_done = False
        self._scan_error_message: Optional[str] = None
        self._scan_bridge = _StartupScanBridge(self)
        self._scan_bridge.done.connect(self._on_scan_done)
        self._scan_bridge.failed.connect(self._on_scan_failed)
        token = tk.current()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        outer.setSpacing(token.sp(14))

        self.header = ConsoleHeader(
            "启动项",
            "只读扫描注册表 Run、启动文件夹与登录任务；禁用不删原项，可一键恢复",
            icon_name="power",
            status_text="只读扫描 · 可恢复",
            status_tone="paused",
        )
        self.btn_refresh = icon_button(
            "refresh",
            "重新扫描启动项",
            icon_size=token.sp(16),
            box=34,
            level="accent",
            object_name="ConsoleIcon",
        )
        self.btn_refresh.clicked.connect(lambda: self.refresh())
        self.header.add_action(self.btn_refresh)

        self.btn_restore_all = QPushButton("全部恢复")
        self.btn_restore_all.setObjectName("ConsoleSecondary")
        self.btn_restore_all.setCursor(Qt.PointingHandCursor)
        self.btn_restore_all.setToolTip("恢复本页所有已禁用且可切换的启动项")
        self.btn_restore_all.clicked.connect(self._restore_all)
        self.header.add_action(self.btn_restore_all)
        outer.addWidget(self.header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)

        content = ConsoleBackdrop()
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(2), token.sp(10), token.sp(10), token.sp(14))
        body.setSpacing(token.sp(18))
        scroll.setWidget(content)

        summary = GlassCard(spacing=14, padding=22, tone="hero")
        summary_head = QHBoxLayout()
        summary_head.setSpacing(token.sp(10))
        summary_title = QLabel("启动项总览")
        summary_title.setObjectName("CardTitle")
        summary_head.addWidget(summary_title)
        summary_head.addStretch(1)
        summary.body.addLayout(summary_head)
        stats_row = QHBoxLayout()
        stats_row.setSpacing(token.sp(12))
        self.stat_total = StatBlock("启动项总数", "—", "项", tile=True)
        self.stat_enabled = StatBlock("已启用", "—", "项", tile=True)
        self.stat_disabled = StatBlock("已禁用", "—", "项", tile=True)
        self.stat_readonly = StatBlock("只读项", "—", "项", tile=True)
        for stat in (
            self.stat_total,
            self.stat_enabled,
            self.stat_disabled,
            self.stat_readonly,
        ):
            stats_row.addWidget(stat, 1)
        summary.body.addLayout(stats_row)
        self.summary_hint = QLabel("正在准备扫描…")
        self.summary_hint.setTextFormat(Qt.PlainText)
        self.summary_hint.setObjectName("Hint")
        self.summary_hint.setWordWrap(True)
        summary.body.addWidget(self.summary_hint)
        self.lbl_impact_summary = QLabel(i18n.tr("影响评估：尚未扫描"))
        self.lbl_impact_summary.setTextFormat(Qt.PlainText)
        self.lbl_impact_summary.setObjectName("Hint")
        self.lbl_impact_summary.setWordWrap(True)
        self.lbl_impact_summary.setToolTip(
            i18n.tr(
                "仅只读统计当前运行进程的内存占位与开机后启动时刻；"
                "启动耗时仅在系统提供可靠数据时显示。建议仅供参考，"
                "不会自动修改任何启动项。"
            )
        )
        summary.body.addWidget(self.lbl_impact_summary)
        self.lbl_warnings = QLabel("")
        self.lbl_warnings.setTextFormat(Qt.PlainText)
        self.lbl_warnings.setObjectName("WarnBanner")
        self.lbl_warnings.setWordWrap(True)
        self.lbl_warnings.setVisible(False)
        summary.body.addWidget(self.lbl_warnings)
        body.addWidget(summary)

        list_card = GlassCard(spacing=12, padding=18, hover=False)
        list_head = QHBoxLayout()
        list_head.setSpacing(token.sp(10))
        list_title = QLabel("全部启动项")
        list_title.setObjectName("CardTitle")
        list_head.addWidget(list_title)
        self.lbl_list_count = QLabel(i18n.tr("0 项"))
        self.lbl_list_count.setTextFormat(Qt.PlainText)
        self.lbl_list_count.setObjectName("ChipDim")
        self.lbl_list_count.setAlignment(Qt.AlignCenter)
        fm_head = QFontMetrics(token.font(11, 500))
        self.lbl_list_count.setFixedHeight(max(token.sp(24), fm_head.height() + token.sp(6)))
        list_head.addWidget(self.lbl_list_count, 0, Qt.AlignVCenter)
        list_head.addStretch(1)
        filter_cluster = QFrame()
        filter_cluster.setObjectName("GlassToolbar")
        filter_toolbar = QHBoxLayout(filter_cluster)
        filter_toolbar.setContentsMargins(token.sp(6), token.sp(4), token.sp(6), token.sp(4))
        filter_toolbar.setSpacing(token.sp(6))
        self.seg_filter = Segmented(list(FILTERS), 0)
        self.seg_filter.changed.connect(self._on_filter_changed)
        filter_toolbar.addWidget(self.seg_filter)
        list_head.addWidget(filter_cluster)
        list_card.body.addLayout(list_head)

        self.view_stack = QStackedWidget()
        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["名称", "来源", "状态", "命令 / 位置", "备注", "操作"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.setMinimumHeight(token.sp(360))
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tree.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header_view = self.tree.header()
        header_view.setFixedHeight(
            max(token.sp(36), QFontMetrics(token.font(11, 600)).height() + token.sp(14))
        )
        header_view.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header_view.setStretchLastSection(False)
        for column in range(6):
            header_view.setSectionResizeMode(column, QHeaderView.Interactive)
        header_view.setMinimumSectionSize(token.sp(56))
        self.view_stack.addWidget(self.tree)

        self.empty = EmptyState(
            "power",
            "没有找到启动项",
            "当前筛选下没有注册表 Run、启动文件夹或登录任务条目。",
        )
        self.view_stack.addWidget(self.empty)
        list_card.body.addWidget(self.view_stack, 1)
        body.addWidget(list_card, 1)

        # 首次进入页面、后台扫描尚未完成时也先按当前语言把表头列宽撑开，
        # 避免沿用 QTreeWidget 默认 100px 列宽把 Command / Location 裁成半截。
        init_token = tk.current()
        fm_head = QFontMetrics(self.tree.header().font())
        for column, header in enumerate(
            i18n.tr(text) for text in ("名称", "来源", "状态", "命令 / 位置", "备注", "操作")
        ):
            self.tree.setColumnWidth(column, fm_head.horizontalAdvance(header) + init_token.sp(34))

        self._update_restore_button()

    # ---- 扫描与渲染 ----
    def refresh(self, include_tasks: bool = True) -> None:
        app = QApplication.instance()
        if app is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._scan = self.manager.scan(include_tasks=include_tasks)
        finally:
            if app is not None:
                QApplication.restoreOverrideCursor()
        self._scan_done = True
        self._scan_error_message = None
        self._render()

    def refresh_async(self) -> None:
        """后台扫描启动项：登录任务查询可能要几秒，不能卡住切页。"""
        if self._scan_running:
            return
        self._scan_running = True
        self._scan_error_message = None
        self.btn_refresh.setEnabled(False)
        self.summary_hint.setText(i18n.tr("正在扫描启动项（含登录任务）…"))
        manager = self.manager
        bridge = self._scan_bridge

        def work() -> None:
            try:
                result = manager.scan(include_tasks=True)
            except Exception as exc:  # noqa: BLE001 - 后台线程必须回报错误
                emit_if_alive(bridge, "failed", str(exc))
                return
            emit_if_alive(bridge, "done", result)

        threading.Thread(target=work, name="res-startup-scan", daemon=True).start()

    def _on_scan_done(self, scan: StartupScan) -> None:
        self._scan_running = False
        self._scan_done = True
        self._scan_error_message = None
        self.btn_refresh.setEnabled(True)
        self._scan = scan
        self._render()

    def _on_scan_failed(self, message: str) -> None:
        self._scan_running = False
        self._scan_error_message = message
        self.btn_refresh.setEnabled(True)
        self.summary_hint.setText(
            with_next_step(
                i18n.tr("启动项扫描失败：{message}", message=message), "startup_scan_failed"
            )
        )

    def apply_theme(self) -> None:
        """主题/字号切换后刷新图标、间距与行样式（图标颜色创建时烘焙）。"""
        token = tk.current()
        layout_of(self).setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        layout_of(self).setSpacing(token.sp(14))
        self.header.apply_theme()
        icon_sz = token.sp(16)
        icon_color = token.spot_text if token.flat else token.accent
        self.btn_refresh.setIcon(vector.icon("refresh", icon_color, icon_sz))
        self.btn_refresh.setIconSize(QSize(icon_sz, icon_sz))
        self.lbl_list_count.setFixedHeight(
            max(token.sp(24), QFontMetrics(token.font(11, 500)).height() + token.sp(6))
        )
        self._render()

    def retranslate_dynamic(self) -> None:
        """运行期切换语言后按当前语言重算统计、筛选、表头列宽与警示文案。"""
        # 表头文案会被 UiSupportFilter 翻译，但列宽必须按新语言重新度量；
        # 否则扫描尚未结束时（如首次进入页面）会沿用中文表头算出的窄列宽。
        self._render()

    def _on_filter_changed(self, index: int) -> None:
        self._filter_index = index
        self._render()

    def visible_items(self) -> List[StartupItem]:
        return filter_items(self._scan.items, self._filter_index)

    def _render(self) -> None:
        counts = summarize(self._scan.items)
        unit = i18n.tr("项")
        self.stat_total.set_value(str(counts["total"]), unit)
        self.stat_enabled.set_value(str(counts["enabled"]), unit)
        self.stat_disabled.set_value(str(counts["disabled"]), unit)
        self.stat_readonly.set_value(str(counts["readonly"]), unit)
        if self._scan_running:
            self.summary_hint.setText(i18n.tr("正在扫描启动项（含登录任务）…"))
            self.lbl_impact_summary.setText(i18n.tr("影响评估：扫描中…"))
        elif self._scan_error_message is not None:
            self.summary_hint.setText(
                with_next_step(
                    i18n.tr("启动项扫描失败：{message}", message=self._scan_error_message),
                    "startup_scan_failed",
                )
            )
            self.lbl_impact_summary.setText(i18n.tr("影响评估：扫描失败，未评估"))
        else:
            self.summary_hint.setText(
                i18n.tr(
                    "扫描范围：HKCU / HKLM Run（含 32 位）、当前用户与所有用户启动文件夹、登录任务；"
                    "本程序自启项请在「设置 → 运行」中管理"
                )
            )
            self.lbl_impact_summary.setText(
                impact_summary_text([item.id for item in self._scan.items], self._scan.impacts)
            )
        if self._scan.warnings:
            self.lbl_warnings.setText(
                i18n.tr("注意：{items}", items="；".join(self._scan.warnings[:4]))
            )
            self.lbl_warnings.setVisible(True)
        else:
            self.lbl_warnings.clear()
            self.lbl_warnings.setVisible(False)

        items = self.visible_items()
        self.lbl_list_count.setText(i18n.tr("{n} 项", n=len(items)))
        token = tk.current()
        fm_title = QFontMetrics(token.font(12, 600))
        fm_body = QFontMetrics(token.font(11, 400))
        fm_mono = QFontMetrics(token.font(11, 400, mono=True))
        # 表头实际按 QHeaderView 当前字体绘制（可能受全局字体 / 缩放 / 样式覆盖影响），
        # 列宽度量必须使用同一字体，否则外层字体变大时表头会被裁切。
        fm_head = QFontMetrics(self.tree.header().font())
        self.lbl_list_count.setFixedHeight(max(token.sp(24), fm_body.height() + token.sp(6)))
        row_h = max(token.sp(42), fm_body.height() + token.sp(18))
        self.tree.header().setFixedHeight(max(token.sp(36), fm_head.height() + token.sp(14)))
        headers = [
            i18n.tr(text) for text in ("名称", "来源", "状态", "命令 / 位置", "备注", "操作")
        ]
        col_widths = [fm_head.horizontalAdvance(h) + token.sp(34) for h in headers]
        for item in items:
            state_text = i18n.tr("已启用" if item.enabled else "已禁用")
            original_note = _note_text(item.note) if item.note else ""
            impact = self._scan.impacts.get(item.id)
            note_text = impact_row_text(original_note or "—", impact)
            action_text = i18n.tr(
                "只读" if not item.can_toggle else ("恢复" if not item.enabled else "禁用")
            )
            values = [
                (0, item.name, fm_title, 180, 360),
                (1, i18n.translate_text(item.source_label), fm_body, 150, 280),
                (2, state_text, fm_body, 96, 220),
                (3, item.command or "—", fm_mono, 260, 760),
                (4, note_text, fm_body, 180, 520),
                (5, action_text, fm_body, 112, 180),
            ]
            for col, text, fm, lo, hi in values:
                need = fm.horizontalAdvance(text) + token.sp(30)
                col_widths[col] = max(col_widths[col], max(token.sp(lo), min(token.sp(hi), need)))
        for column in range(6):
            self.tree.setColumnWidth(column, int(col_widths[column]))

        self.tree.clear()
        for item in items:
            state_text = i18n.tr("已启用" if item.enabled else "已禁用")
            original_note = _note_text(item.note) if item.note else ""
            impact = self._scan.impacts.get(item.id)
            note_text = impact_row_text(original_note or "—", impact)
            row = QTreeWidgetItem(
                [
                    item.name,
                    i18n.translate_text(item.source_label),
                    state_text,  # 文字保留给无障碍/测试，透明前景避免从胶囊边缘露出
                    item.command or "—",
                    note_text,
                    "",
                ]
            )
            row.setToolTip(0, escape_qt_text(item.id))
            row.setTextAlignment(2, Qt.AlignCenter)
            row.setToolTip(1, escape_qt_text(i18n.translate_text(item.source_label)))
            row.setToolTip(2, escape_qt_text(state_text))
            row.setToolTip(
                3, escape_qt_text(f"{item.command}\n" + i18n.tr("位置：{path}", path=item.location))
            )
            row.setToolTip(4, escape_qt_text(impact_tooltip(impact, original_note) or "—"))
            row.setFont(0, token.font(12, 600))
            row.setForeground(0, QColor(token.text))
            row.setFont(1, token.font(11, 400))
            row.setForeground(1, QColor(token.text_dim))
            row.setForeground(2, QColor(0, 0, 0, 0))
            row.setFont(3, token.font(11, 400, mono=True))
            row.setForeground(3, QColor(token.text_dim))
            row.setFont(4, token.font(11, 400))
            row.setForeground(
                4,
                QColor(token.text_dim if (item.note or impact is not None) else token.text_faint),
            )
            self.tree.addTopLevelItem(row)
            for column in range(6):
                row.setSizeHint(column, QSize(0, row_h))
            self.tree.setItemWidget(row, 2, self._status_widget(item))
            self.tree.setItemWidget(row, 5, self._action_widget(item))
        self.view_stack.setCurrentIndex(0 if items else 1)
        self._update_restore_button()

    def _status_widget(self, item: StartupItem) -> QWidget:
        """状态列：启用为浅绿胶囊、禁用为中性灰胶囊。"""
        token = tk.current()
        fm = QFontMetrics(token.font(11, 500))
        holder = QWidget()
        box = QHBoxLayout(holder)
        box.setContentsMargins(token.sp(2), token.sp(4), token.sp(2), token.sp(4))
        box.setAlignment(Qt.AlignCenter)
        text = i18n.tr("已启用" if item.enabled else "已禁用")
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setObjectName("StatusOn" if item.enabled else "StatusOff")
        label.setAlignment(Qt.AlignCenter)
        label.setFixedHeight(max(token.sp(24), fm.height() + token.sp(8)))
        label.setMinimumWidth(max(token.sp(60), fm.horizontalAdvance(text) + token.sp(24)))
        label.setToolTip(
            i18n.tr("该项会随系统登录自动启动")
            if item.enabled
            else i18n.tr("已禁用：原项未删除，可随时恢复")
        )
        box.addWidget(label)
        return holder

    def _action_widget(self, item: StartupItem) -> QWidget:
        token = tk.current()
        fm = QFontMetrics(token.font(12, 500))
        holder = QWidget()
        holder.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        box = QHBoxLayout(holder)
        box.setContentsMargins(token.sp(2), token.sp(4), token.sp(2), token.sp(4))
        box.setAlignment(Qt.AlignCenter)
        if not item.can_toggle:
            text = i18n.tr("只读")
            label = QLabel(text)
            label.setTextFormat(Qt.PlainText)
            label.setObjectName("StatusReadonly")
            label.setAlignment(Qt.AlignCenter)
            label.setFixedHeight(max(token.sp(24), fm.height() + token.sp(8)))
            label.setMinimumWidth(max(token.sp(64), fm.horizontalAdvance(text) + token.sp(24)))
            label.setToolTip(
                escape_qt_text(
                    i18n.translate_text(item.note or "") or i18n.tr("由系统任务计划程序管理")
                )
            )
            box.addWidget(label)
            holder.setMinimumWidth(max(token.sp(90), label.minimumWidth() + token.sp(4)))
            return holder
        text = i18n.tr("恢复" if not item.enabled else "禁用")
        button = QPushButton(text)
        button.setObjectName("RowPillAccent" if not item.enabled else "RowPill")
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedHeight(max(token.sp(26), fm.height() + token.sp(8)))
        button.setMinimumWidth(max(token.sp(58), fm.horizontalAdvance(text) + token.sp(28)))
        button.setToolTip(
            i18n.tr("恢复该启动项")
            if not item.enabled
            else i18n.tr(
                "禁用后不删除原项：Run 写系统 StartupApproved 状态，启动文件夹文件移到禁用区"
            )
        )
        button.clicked.connect(lambda _checked=False, it=item: self._toggle(it))
        box.addWidget(button)
        holder.setMinimumWidth(max(token.sp(90), button.minimumWidth() + token.sp(4)))
        return holder

    def _toggle(self, item: StartupItem) -> None:
        target = not item.enabled
        ok, message = self.manager.set_enabled(item, target)
        self.statusMessage.emit(message)
        if ok:
            self.refresh()

    def _restore_all(self) -> None:
        ok_count, fail_count, messages = self.manager.restore_all(self._scan.items)
        if ok_count == 0 and fail_count == 0:
            self.statusMessage.emit(messages[0] if messages else "没有可恢复的启动项")
            return
        summary = f"已恢复 {ok_count} 项"
        if fail_count:
            summary += f"，{fail_count} 项失败：{messages[-1]}"
        self.statusMessage.emit(summary)
        self.refresh()

    def _update_restore_button(self) -> None:
        has_disabled = any((not item.enabled) and item.can_toggle for item in self._scan.items)
        self.btn_restore_all.setEnabled(has_disabled)
