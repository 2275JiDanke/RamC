"""report_dialog.py - 周报 / 月报窗口：这周到底清了谁、有没有用、值不值。

入口在控制台标题栏（列表图标）；打开后默认「本周」，可切到「本月」。
数据全部来自本地（history.jsonl / settles.json / trend.db / config），不联网。

v0.65.2 界面升级：顶部 ConsoleHeader 标题横幅 + 周期切换与导出动作胶囊；
概览卡改 GlassCard(hero) + 四枚 GlassWell 指标块；每日柱图加网格与圆角；
Top Agent 改紧凑无边框表并随行数自适应高度；建议采纳与定时清理并排双列。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.format import fmt_mb
from ..core.report import (
    PERIOD_INDEX,
    PERIOD_OPTIONS,
    REPORT_MONTH,
    REPORT_WEEK,
    AdviceRow,
    DailyRow,
    Report,
    advice_line,
    build_for_config,
    conclusion_text,
    default_export_name,
    redact_report,
    write_html,
    write_markdown,
)
from ..core.trend_store import TrendStore
from . import tokens as tk
from .components import (
    Card,
    ConsoleBackdrop,
    ConsoleHeader,
    GlassCard,
    Segmented,
    StatBlock,
    chip,
    divider,
    install_glass_scrollbar,
    t,
)


class DailyBars(QWidget):
    """每日「报告释放 vs 60 秒实测」成对柱图（QPainter 自绘，跟随主题）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rows: List[DailyRow] = []
        self.setMinimumHeight(178)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_rows(self, rows: List[DailyRow]) -> None:
        self._rows = list(rows)
        self.update()

    def rows(self) -> List[DailyRow]:
        return list(self._rows)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(560, 188)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        pad_left, pad_right, pad_top, pad_bottom = 58.0, 10.0, 10.0, 24.0
        plot = QRectF(
            pad_left,
            pad_top,
            max(40.0, rect.width() - pad_left - pad_right),
            max(40.0, rect.height() - pad_top - pad_bottom),
        )
        rows = self._rows
        if not rows:
            painter.setPen(QColor(token.text_faint))
            painter.setFont(token.font(11))
            painter.drawText(rect, Qt.AlignCenter, i18n.tr("暂无每日明细"))
            painter.end()
            return

        peak = max([max(row.freed_mb, row.dropped_mb) for row in rows] or [0.0])
        if peak <= 0:
            peak = 1.0

        # 细虚线网格：4 等分，让柱高更容易比较
        grid_pen = QPen(QColor(token.border), 1.0, Qt.DashLine)
        grid_pen.setDashPattern([2.0, 4.0])
        painter.setFont(token.font(10))
        for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
            y = plot.bottom() - plot.height() * tick
            if tick == 0.0:
                painter.setPen(QPen(QColor(token.border_strong), 1.0))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            else:
                painter.setPen(grid_pen)
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if tick in (0.0, 0.5, 1.0):
                painter.setPen(QColor(token.text_faint))
                label = "0" if tick == 0.0 else fmt_mb(peak * tick)
                painter.drawText(
                    QRectF(0, y - 7, pad_left - 8, 14),
                    Qt.AlignRight | Qt.AlignVCenter,
                    label,
                )

        soft = QColor(tk.mix(token.surface, token.accent, 0.32))
        strong = QColor(token.accent)
        count = len(rows)
        slot = plot.width() / count
        bar_w = max(4.0, min(11.0, slot * 0.28))
        step = 1 if count <= 9 else max(1, (count + 8) // 9)
        painter.setPen(Qt.NoPen)
        for index, row in enumerate(rows):
            center = plot.left() + slot * (index + 0.5)
            for offset, value, color in (
                (-bar_w - 1.5, row.freed_mb, soft),
                (1.5, row.dropped_mb, strong),
            ):
                height = plot.height() * max(0.0, min(1.0, value / peak))
                if height <= 0.3:
                    continue
                painter.setBrush(color)
                painter.drawRoundedRect(
                    QRectF(center + offset, plot.bottom() - height, bar_w, height),
                    min(2.4, bar_w / 2),
                    min(2.4, bar_w / 2),
                )
            if index % step == 0 or index == count - 1:
                painter.setPen(QColor(token.text_faint))
                painter.setFont(token.font(10))
                painter.drawText(
                    QRectF(center - slot / 2, plot.bottom() + 4, slot, 16),
                    Qt.AlignHCenter | Qt.AlignTop,
                    row.short,
                )
                painter.setPen(Qt.NoPen)
        painter.end()


class ReportDialog(QDialog):
    """周报 / 月报对话框：概览、每日柱图、Top Agent、建议采纳、定时清理与内存趋势。"""

    def __init__(
        self,
        config,
        trend_store: Optional[TrendStore] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.trend_store = trend_store
        self._kind = REPORT_WEEK
        self._report: Optional[Report] = None
        self.last_export_path: Optional[Path] = None

        self.setWindowTitle(i18n.tr("周报 / 月报"))
        self.setObjectName("AuiDialog")
        self.setMinimumSize(900, 660)
        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(22), token.sp(18), token.sp(22), token.sp(16))
        outer.setSpacing(token.sp(12))

        # 标题横幅：图标 + 标题；周期切换与导出按钮单独一行，窄窗口下不再互相遮挡
        self.header = ConsoleHeader(
            i18n.tr("清理周报"),
            i18n.tr("只统计本地清理记录与 60 秒回读；导出文件全部离线生成、已脱敏并带品牌水印"),
            icon_name="list",
            status_text=None,
        )
        self.lbl_title = self.header.title
        self.period_switch = Segmented(PERIOD_OPTIONS, 0)
        self.period_switch.changed.connect(self._on_kind_changed)
        self.btn_html = self._export_button(i18n.tr("导出 HTML"), self._on_export_html)
        self.btn_md = self._export_button(i18n.tr("导出 Markdown"), self._on_export_md)
        self.btn_png = self._export_button(i18n.tr("导出 PNG"), self._on_export_png)
        outer.addWidget(self.header)

        self.action_bar = QFrame()
        self.action_bar.setObjectName("GlassToolbar")
        bar = QHBoxLayout(self.action_bar)
        bar.setContentsMargins(token.sp(10), token.sp(6), token.sp(10), token.sp(6))
        bar.setSpacing(token.sp(8))
        bar.addWidget(self.period_switch, 0, Qt.AlignVCenter)
        bar.addStretch(1)
        for button in (self.btn_html, self.btn_md, self.btn_png):
            bar.addWidget(button, 0, Qt.AlignVCenter)
        outer.addWidget(self.action_bar)

        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._scroll_area.viewport().setAutoFillBackground(False)
        install_glass_scrollbar(self._scroll_area, Qt.Vertical)
        outer.addWidget(self._scroll_area, 1)

        self.sheet = ConsoleBackdrop()
        column = QVBoxLayout(self.sheet)
        column.setContentsMargins(0, token.sp(2), token.sp(6), token.sp(6))
        column.setSpacing(token.sp(12))
        self._scroll_area.setWidget(self.sheet)

        column.addWidget(self._build_summary_card())
        column.addWidget(self._build_daily_card())
        column.addWidget(self._build_top_card())
        lower = QHBoxLayout()
        lower.setContentsMargins(0, 0, 0, 0)
        lower.setSpacing(token.sp(12))
        lower.addWidget(self._build_advice_card(), 3)
        lower.addWidget(self._build_schedule_card(), 2)
        column.addLayout(lower)

        footer = QHBoxLayout()
        footer.setSpacing(token.sp(10))
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("Hint")
        self.lbl_status.setTextFormat(Qt.PlainText)
        self.lbl_status.setWordWrap(True)
        footer.addWidget(self.lbl_status)
        note = QLabel(i18n.tr("报告完全在本地生成：不联网、不上传任何数据。"))
        note.setTextFormat(Qt.PlainText)
        note.setObjectName("Hint")
        footer.addWidget(note)
        self.lbl_brand = QLabel(
            "◈ " + i18n.tr("RamC · 本地离线生成 · 路径与用户名已脱敏")
        )
        self.lbl_brand.setObjectName("Hint")
        self.lbl_brand.setTextFormat(Qt.PlainText)
        footer.addWidget(self.lbl_brand)
        footer.addStretch(1)
        self.btn_close = QPushButton(i18n.tr("关闭"))
        self.btn_close.setObjectName("ConsoleSecondary")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)
        outer.addLayout(footer)

        self._refresh()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    @staticmethod
    def _export_button(text: str, handler) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("ConsoleGhost")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(handler)
        return button

    def _build_summary_card(self) -> QWidget:
        token = t()
        card = GlassCard(spacing=12, padding=18, tone="hero", hover=False)
        row = QHBoxLayout()
        row.setSpacing(token.sp(8))
        self.chip_verdict = chip(i18n.tr("暂无记录"), "dim")
        row.addWidget(self.chip_verdict)
        self.lbl_period = QLabel("")
        self.lbl_period.setObjectName("Hint")
        self.lbl_period.setTextFormat(Qt.PlainText)
        row.addWidget(self.lbl_period)
        row.addStretch(1)
        eyebrow = QLabel(i18n.tr("结论"))
        eyebrow.setTextFormat(Qt.PlainText)
        eyebrow.setObjectName("Hint")
        row.addWidget(eyebrow)
        card.body.addLayout(row)

        self.lbl_conclusion = QLabel("")
        self.lbl_conclusion.setObjectName("ReportConclusion")
        self.lbl_conclusion.setWordWrap(True)
        self.lbl_conclusion.setTextFormat(Qt.PlainText)
        card.body.addWidget(self.lbl_conclusion)

        # 四枚指标块统一用 GlassWell 瓦片，数字等宽、语义色区分
        metrics = QHBoxLayout()
        metrics.setSpacing(token.sp(8))
        self.m_cleanups = self._metric(metrics, i18n.tr("清理次数"))
        self.m_freed = self._metric(metrics, i18n.tr("报告释放"))
        self.m_dropped = self._metric(metrics, i18n.tr("60 秒实测"), tone="accent")
        self.m_rate = self._metric(metrics, i18n.tr("有效回落率"))
        card.body.addLayout(metrics)

        card.body.addWidget(divider())
        self.lbl_cost = QLabel("")
        self.lbl_cost.setObjectName("Hint")
        self.lbl_cost.setWordWrap(True)
        self.lbl_cost.setTextFormat(Qt.PlainText)
        card.body.addWidget(self.lbl_cost)
        self.lbl_memory = QLabel("")
        self.lbl_memory.setObjectName("Hint")
        self.lbl_memory.setWordWrap(True)
        self.lbl_memory.setTextFormat(Qt.PlainText)
        card.body.addWidget(self.lbl_memory)
        self._summary_card = card
        return card

    def _metric(
        self, parent_layout: QHBoxLayout, caption: str, tone: str = "text"
    ) -> QLabel:
        token = t()
        block = StatBlock(caption, "—", parent=None, tile=True)
        block.value.setFont(token.font(18, 600, mono=True))
        if tone != "text":
            block.set_value("—", level=tone)
            block.refresh_theme()
        block.setMinimumWidth(token.sp(120))
        parent_layout.addWidget(block, 1)
        return block.value

    def _build_daily_card(self) -> QWidget:
        token = t()
        card = GlassCard(spacing=10, padding=18, hover=False)
        head = QHBoxLayout()
        head.setSpacing(token.sp(8))
        title = QLabel(i18n.tr("证据 · 每日明细"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        legend = QLabel(i18n.tr("浅色 = 报告释放 · 深色 = 60 秒实测回落"))
        legend.setTextFormat(Qt.PlainText)
        legend.setObjectName("Hint")
        head.addWidget(legend)
        card.body.addLayout(head)
        self.bars = DailyBars()
        self.bars.setMinimumWidth(token.sp(360))
        card.body.addWidget(self.bars)
        return card

    def _build_top_card(self) -> QWidget:
        token = t()
        card = GlassCard(spacing=10, padding=18, hover=False)
        head = QHBoxLayout()
        head.setSpacing(token.sp(8))
        title = QLabel(i18n.tr("证据 · Top Agent"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.lbl_top_hint = QLabel(i18n.tr("按报告清理量排序"))
        self.lbl_top_hint.setObjectName("Hint")
        self.lbl_top_hint.setTextFormat(Qt.PlainText)
        head.addWidget(self.lbl_top_hint)
        card.body.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setObjectName("ReportTree")
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(
            [
                i18n.tr("Agent"),
                i18n.tr("清理次数"),
                i18n.tr("报告清理"),
                i18n.tr("60 秒实测"),
                i18n.tr("有效率"),
            ]
        )
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setFrameShape(QFrame.NoFrame)
        self.tree.setMinimumHeight(token.sp(126))
        self.tree.setMaximumHeight(token.sp(260))
        self.tree.setFixedHeight(token.sp(150))
        header = self.tree.header()
        header.setFixedHeight(
            max(int(token.sp(34)), QFontMetrics(token.font(11, 600)).height() + int(token.sp(14)))
        )
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for index in range(1, 5):
            header.setSectionResizeMode(index, QHeaderView.ResizeToContents)
        card.body.addWidget(self.tree)
        self.lbl_top_empty = QLabel(i18n.tr("本期没有可归到具体 Agent 的清理释放记录。"))
        self.lbl_top_empty.setObjectName("Hint")
        self.lbl_top_empty.setTextFormat(Qt.PlainText)
        self.lbl_top_empty.setVisible(False)
        card.body.addWidget(self.lbl_top_empty)
        return card

    def _build_advice_card(self) -> QWidget:
        card = GlassCard(spacing=8, padding=18, hover=False)
        title = QLabel(i18n.tr("建议 · 跳过名单与建议采纳"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        card.body.addWidget(title)
        self.lbl_skip = QLabel("")
        self.lbl_skip.setObjectName("FieldDesc")
        self.lbl_skip.setWordWrap(True)
        self.lbl_skip.setTextFormat(Qt.PlainText)
        card.body.addWidget(self.lbl_skip)
        self.lbl_advice = QLabel("")
        self.lbl_advice.setObjectName("Hint")
        self.lbl_advice.setWordWrap(True)
        self.lbl_advice.setTextFormat(Qt.PlainText)
        self.lbl_advice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.body.addWidget(self.lbl_advice)
        self._advice_card = card
        return card

    def _build_schedule_card(self) -> QWidget:
        card = GlassCard(spacing=8, padding=18, hover=False)
        title = QLabel(i18n.tr("建议 · 定时清理"))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        card.body.addWidget(title)
        self.lbl_schedule = QLabel("")
        self.lbl_schedule.setObjectName("FieldDesc")
        self.lbl_schedule.setWordWrap(True)
        self.lbl_schedule.setTextFormat(Qt.PlainText)
        card.body.addWidget(self.lbl_schedule)
        self._schedule_card = card
        return card

    # ------------------------------------------------------------------
    # 数据刷新
    # ------------------------------------------------------------------
    def current_kind(self) -> str:
        return self._kind

    def report(self) -> Optional[Report]:
        return self._report

    def set_kind(self, kind: str) -> None:
        index = PERIOD_INDEX.get(kind, 0)
        self.period_switch.setCurrentIndex(index, animate=False)
        self._kind = REPORT_WEEK if index <= 0 else REPORT_MONTH
        self._refresh()

    def _on_kind_changed(self, index: int) -> None:
        self._kind = REPORT_WEEK if index <= 0 else REPORT_MONTH
        self._refresh()

    def _refresh(self) -> None:
        report = build_for_config(self.config, trend_store=self.trend_store, kind=self._kind)
        self._report = report
        self._render_report(report)

    def _render_report(self, report: Report) -> None:
        token = t()
        self.lbl_title.setText(i18n.tr(report.title))
        self.lbl_period.setText(report.period.localized_label())

        self.chip_verdict.setText(report.verdict_label)
        level = {
            "good": "accent",
            "partial": "warn",
            "rebound": "warn",
        }.get(report.verdict, "dim")
        self.chip_verdict.setObjectName(
            {"accent": "Chip", "warn": "ChipWarn"}.get(level, "ChipDim")
        )
        style = self.chip_verdict.style()
        if style is not None:
            style.unpolish(self.chip_verdict)
            style.polish(self.chip_verdict)

        self.lbl_conclusion.setText(conclusion_text(report))
        self.m_cleanups.setText(str(report.cleanups))
        self.m_freed.setText(fmt_mb(report.freed_mb))
        self.m_dropped.setText(fmt_mb(report.dropped_mb) if report.settled else "—")
        self.m_rate.setText(
            "—" if report.effective_pct is None else f"{report.effective_pct:.0f}%"
        )
        self.lbl_cost.setText(
            i18n.tr(
                "来源：{scope} · 代价：缺页 {refaults} 次 · 磁盘 {io} MB · 内存·时长（估算）：{saved}",
                scope=report.scope_text,
                refaults=f"{report.refaults:,}",
                io=f"{report.io_mb:.1f}",
                saved=report.saved_text,
            )
        )
        if report.memory is not None:
            self.lbl_memory.setText(
                i18n.tr("系统已用内存：{used}", used=report.memory.text)
            )
        else:
            self.lbl_memory.setText(
                i18n.tr("系统已用内存：{used}", used=i18n.tr("—（本期没有趋势采样）"))
            )

        self.bars.set_rows(report.daily)

        self.tree.clear()
        has_agents = bool(report.top_agents)
        self.tree.setVisible(has_agents)
        self.lbl_top_hint.setVisible(has_agents)
        self.lbl_top_empty.setVisible(not has_agents)
        if has_agents:
            rows = len(report.top_agents)
            row_h = max(int(token.sp(34)), QFontMetrics(token.font(12, 400)).height() + int(token.sp(14)))
            height = token.sp(38) + rows * row_h
            self.tree.setFixedHeight(
                max(token.sp(126), min(token.sp(300), height))
            )
        for row in report.top_agents:
            item = QTreeWidgetItem(
                [
                    row.name,
                    str(row.cleanups),
                    fmt_mb(row.cleaned_mb),
                    fmt_mb(row.dropped_mb),
                    row.drop_text,
                ]
            )
            for col in range(1, 5):
                item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            if row.drop_pct is not None:
                color = token.success if row.drop_pct >= 70 else (
                    token.warning if row.drop_pct >= 40 else token.danger
                )
                item.setForeground(4, QColor(color))
            self.tree.addTopLevelItem(item)

        self.lbl_skip.setText(
            i18n.tr("当前一键优化跳过名单：{n} 个 Agent。", n=report.skip_total)
        )
        if report.advice:
            self.lbl_advice.setVisible(True)
            lines = [
                i18n.tr(
                    "本期回弹偏高（60 秒有效回落率 < 70%）的 Agent 有 {total} 个，其中 {adopted} 个已加入跳过名单。",
                    total=report.advice_total,
                    adopted=report.advice_adopted,
                )
            ]
            lines.extend(self._advice_text(item) for item in report.advice)
            self.lbl_advice.setText("\n".join(lines))
        else:
            self.lbl_advice.setVisible(True)
            self.lbl_advice.setText(i18n.tr("本期没有回弹偏高的 Agent。"))

        self.lbl_schedule.setText(report.schedule.text)
        self.lbl_status.setStyleSheet("")
        self.lbl_status.setText("")

    @staticmethod
    def _advice_text(row: AdviceRow) -> str:
        return advice_line(row)

    def apply_theme(self) -> None:
        self.header.apply_theme()
        for card in self.findChildren(Card):
            card.apply_theme()
        for block in self.findChildren(StatBlock):
            block.apply_theme()
        self.bars.update()
        self._refresh()

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    @staticmethod
    def _default_dir() -> str:
        docs = Path.home() / "Documents"
        return str(docs if docs.exists() else Path.home())

    def _ask_path(self, ext: str, caption: str, file_filter: str) -> str:
        report = self._report
        name = default_export_name(report, ext) if report is not None else f"RamC-report.{ext}"
        chosen, _filter = QFileDialog.getSaveFileName(
            self, i18n.tr(caption), str(Path(self._default_dir()) / name), i18n.tr(file_filter)
        )
        return chosen

    def _show_status(self, text: str, error: bool = False) -> None:
        token = t()
        self.lbl_status.setStyleSheet(f"color: {token.danger if error else token.success};")
        self.lbl_status.setText(text)

    def export_html(self, path: str | Path) -> Path:
        if self._report is None:
            self._refresh()
        assert self._report is not None
        target = write_html(self._report, Path(path))
        self.last_export_path = target
        return target

    def export_markdown(self, path: str | Path) -> Path:
        if self._report is None:
            self._refresh()
        assert self._report is not None
        target = write_markdown(self._report, Path(path))
        self.last_export_path = target
        return target

    @staticmethod
    def _stamp_avatar(pixmap: QPixmap) -> None:
        """PNG 右下角打上品牌头像水印（半透明圆角 RC 徽标）。"""
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            width, height = pixmap.width(), pixmap.height()
            size = 34.0
            margin = 12.0
            rect = QRectF(width - size - margin, height - size - margin, size, size)
            painter.setOpacity(0.78)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#0e7490"))
            painter.drawRoundedRect(rect, 9.0, 9.0)
            font = painter.font()
            font.setPixelSize(13)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(rect, Qt.AlignCenter, "RC")
            painter.setOpacity(0.55)
            painter.setPen(QColor("#5b6b7f"))
            font.setPixelSize(10)
            font.setBold(False)
            painter.setFont(font)
            text_rect = QRectF(
                max(0.0, width - size - margin - 92.0),
                height - size - margin,
                86.0,
                size,
            )
            painter.drawText(text_rect, Qt.AlignRight | Qt.AlignVCenter, "RamC")
        finally:
            painter.end()

    def export_png(self, path: str | Path) -> Path:
        """把整张报告画布抓成 PNG：导出瞬间改用脱敏副本，并打上品牌头像水印。"""
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        if not self.isVisible():
            # 没显示时先按 sizeHint 撑开画布，离屏也能抓到完整内容
            hint = self.sheet.sizeHint()
            self.sheet.resize(max(860, hint.width()), max(400, hint.height()))
            self.sheet.ensurePolished()
            QApplication.processEvents()
        original = self._report
        try:
            if original is not None:
                self._render_report(redact_report(original))
                QApplication.processEvents()
            pixmap = self.sheet.grab()
            if not pixmap.isNull():
                self._stamp_avatar(pixmap)
        finally:
            if original is not None:
                self._render_report(original)
                QApplication.processEvents()
        if pixmap.isNull() or not pixmap.save(str(target), "PNG"):
            raise OSError(i18n.tr("无法写入 PNG：{path}", path=target))
        self.last_export_path = target
        return target

    def _on_export_html(self) -> None:
        chosen = self._ask_path("html", "导出 HTML 报告", "HTML 网页 (*.html)")
        if not chosen:
            return
        try:
            target = self.export_html(chosen)
        except OSError as exc:
            self._show_status(i18n.tr("导出失败：{exc}", exc=exc), error=True)
            return
        self._show_status(i18n.tr("已导出 HTML：{name}", name=target.name))

    def _on_export_md(self) -> None:
        chosen = self._ask_path("md", "导出 Markdown 报告", "Markdown 文本 (*.md)")
        if not chosen:
            return
        try:
            target = self.export_markdown(chosen)
        except OSError as exc:
            self._show_status(i18n.tr("导出失败：{exc}", exc=exc), error=True)
            return
        self._show_status(i18n.tr("已导出 Markdown：{name}", name=target.name))

    def _on_export_png(self) -> None:
        chosen = self._ask_path("png", "导出 PNG 报告", "PNG 图片 (*.png)")
        if not chosen:
            return
        try:
            target = self.export_png(chosen)
        except OSError as exc:
            self._show_status(i18n.tr("导出失败：{exc}", exc=exc), error=True)
            return
        self._show_status(i18n.tr("已导出 PNG：{name}", name=target.name))


def format_caption(report: Report) -> str:
    """给外部（脚本 / 测试）取「标题 · 周期」一行文案的小工具。"""
    return f"{i18n.tr(report.title)} · {report.period.localized_label()}"


__all__ = ["DailyBars", "ReportDialog", "format_caption"]