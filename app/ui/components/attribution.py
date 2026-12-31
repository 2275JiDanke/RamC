"""attribution.py - 控制台「内存归因」卡（v0.68.0 / AP75）。

把单个 Agent 的工作集 / 私有提交时间线画在一起，并把事件（规则命中、新进程、
本地模型加载 / 卸载、清理、60 秒回读、场景切换）以竖线标在时间轴上；
下方列出按变化幅度排序的 Top 证据。文案只陈述「时间相邻」，不推断因果。
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...core import i18n
from ...core.attribution import (
    EVENT_ALL_KINDS,
    EVENT_CLEANUP,
    EVENT_LLM_LOAD,
    EVENT_LLM_UNLOAD,
    EVENT_PROCESS_NEW,
    EVENT_RULE_CHANGE,
    EVENT_SCENE_SWITCH,
    EVENT_SETTLE,
    AttributionReport,
    event_kind_label,
    format_evidence,
    summary_text,
)
from ...core.format import fmt_mb, fmt_time
from ...core.insights import RANGES, RangeSpec, nice_axis
from ...core.trend_store import AgentPoint, EventRecord, RecentAgent
from .. import tokens as tk
from .base import Card, chip, t
from .controls import Combo, Segmented

_LEFT_PAD = 54.0
_TOP_PAD = 10.0
_AXIS_H = 16.0
_LEGEND_H = 22.0


def event_color(kind: str, token: tk.Tokens) -> str:
    """事件标记颜色：只从主题令牌派生，避免在控件里写死色值。"""
    ok = getattr(token, "ok", token.spot)
    warning = getattr(token, "warning", token.spot)
    if kind == EVENT_RULE_CHANGE:
        return token.spot
    if kind == EVENT_PROCESS_NEW:
        return warning
    if kind == EVENT_LLM_LOAD:
        return tk.mix(warning, token.spot, 0.35)
    if kind == EVENT_LLM_UNLOAD:
        return tk.mix(warning, token.surface, 0.45)
    if kind == EVENT_CLEANUP:
        return ok
    if kind == EVENT_SETTLE:
        return tk.mix(ok, token.surface, 0.35)
    if kind == EVENT_SCENE_SWITCH:
        return token.text_dim
    return token.text_faint


class AttributionChart(QWidget):
    """工作集 / 私有提交双曲线 + 事件竖线标记；不依赖 QtCharts。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._samples: Tuple[AgentPoint, ...] = ()
        self._events: Tuple[EventRecord, ...] = ()
        self._since = 0
        self._until = 0
        self._placeholder = "暂无归因数据"
        self.setMinimumHeight(208)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_data(
        self,
        samples: Sequence[AgentPoint],
        events: Sequence[EventRecord],
        since: int,
        until: int,
        placeholder: str = "暂无归因数据",
    ) -> None:
        self._samples = tuple(samples)
        self._events = tuple(events)
        self._since = int(since)
        self._until = int(until)
        self._placeholder = placeholder
        self.update()

    def clear(self, placeholder: str = "暂无归因数据") -> None:
        self.set_data((), (), 0, 0, placeholder)

    def data(self) -> Tuple[Tuple[AgentPoint, ...], Tuple[EventRecord, ...]]:
        return self._samples, self._events

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(560, 208)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        _ = event
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        plot = QRectF(
            _LEFT_PAD,
            _TOP_PAD,
            max(40.0, rect.width() - _LEFT_PAD - 10.0),
            max(40.0, rect.height() - _TOP_PAD - _AXIS_H - _LEGEND_H),
        )
        if not self._samples:
            painter.setPen(QColor(token.text_faint))
            painter.setFont(token.font(11))
            painter.drawText(rect, Qt.AlignCenter, i18n.translate_text(self._placeholder))
            painter.end()
            return

        start = self._since or self._samples[0].ts
        end = self._until or self._samples[-1].ts
        span = max(1, end - start)
        max_value = max(
            [1.0] + [m for point in self._samples for m in (point.ws_mb, point.private_mb)]
        )
        top, step = nice_axis(max_value)
        if top <= 0 or step <= 0:
            top, step = 1.0, 0.25

        def y_of(mb: float) -> float:
            return plot.bottom() - max(0.0, min(1.0, mb / top)) * plot.height()

        def x_of(ts: int) -> float:
            ratio = (ts - start) / span
            return plot.left() + max(0.0, min(1.0, ratio)) * plot.width()

        painter.setFont(token.font(10))
        value = 0.0
        guard = 0
        while value <= top + 1e-6 and guard < 12:
            guard += 1
            y = y_of(value)
            painter.setPen(
                QPen(QColor(token.border), 1, Qt.SolidLine if value <= 0 else Qt.DashLine)
            )
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(token.text_faint))
            painter.drawText(
                QRectF(0, y - 7, _LEFT_PAD - 6, 14),
                Qt.AlignRight | Qt.AlignVCenter,
                "0" if value <= 0 else fmt_mb(value),
            )
            value += step

        # 事件竖线：先画在曲线下面，避免盖住走势
        drawn_events = [item for item in self._events if start <= item.ts <= end][-120:]
        for item in drawn_events:
            x = x_of(item.ts)
            color = QColor(event_color(item.kind, token))
            color.setAlpha(120)
            pen = QPen(color, 1.2, Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(event_color(item.kind, token)))
            painter.drawEllipse(QPointF(x, plot.top() + 4), 3.0, 3.0)

        # 两条曲线；点数过多时等距抽稀，但保留最后一个点
        samples = list(self._samples)
        if len(samples) > 900:
            stride = max(1, len(samples) // 800)
            samples = samples[::stride]
            if samples[-1].ts != self._samples[-1].ts:
                samples.append(self._samples[-1])
        runs = self._runs_for(samples)
        ws_color = QColor(token.spot)
        private_color = QColor(tk.mix(token.spot, token.text_dim, 0.58))

        # 工作集曲线 + 淡填充
        for run in runs:
            if len(run) == 1:
                point = samples[run[0]]
                painter.setPen(Qt.NoPen)
                painter.setBrush(ws_color)
                painter.drawEllipse(QPointF(x_of(point.ts), y_of(point.ws_mb)), 2.5, 2.5)
                continue
            path = QPainterPath()
            path.moveTo(x_of(samples[run[0]].ts), y_of(samples[run[0]].ws_mb))
            for index in run[1:]:
                path.lineTo(x_of(samples[index].ts), y_of(samples[index].ws_mb))
            fill = QPainterPath(path)
            fill.lineTo(x_of(samples[run[-1]].ts), plot.bottom())
            fill.lineTo(x_of(samples[run[0]].ts), plot.bottom())
            fill.closeSubpath()
            area = QColor(token.spot)
            area.setAlpha(22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(area)
            painter.drawPath(fill)
            painter.setPen(QPen(ws_color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        # 私有提交曲线（虚线）
        for run in runs:
            if len(run) == 1:
                point = samples[run[0]]
                painter.setPen(Qt.NoPen)
                painter.setBrush(private_color)
                painter.drawEllipse(QPointF(x_of(point.ts), y_of(point.private_mb)), 2.5, 2.5)
                continue
            path = QPainterPath()
            path.moveTo(x_of(samples[run[0]].ts), y_of(samples[run[0]].private_mb))
            for index in run[1:]:
                path.lineTo(x_of(samples[index].ts), y_of(samples[index].private_mb))
            painter.setPen(QPen(private_color, 1.8, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        painter.setFont(token.font(10))
        painter.setPen(QColor(token.text_faint))
        xfmt = "%H:%M" if span <= 86400 else "%m-%d"
        painter.drawText(
            QRectF(plot.left(), plot.bottom() + 2, 90, 14),
            Qt.AlignLeft,
            fmt_time(start, xfmt),
        )
        painter.drawText(
            QRectF(plot.right() - 90, plot.bottom() + 2, 90, 14),
            Qt.AlignRight,
            i18n.tr("现在"),
        )

        # 图例：工作集 / 私有提交 + 出现的事件类型（最多 7 类，放不下就截断）
        legend_y = rect.bottom() - _LEGEND_H + 3
        painter.setFont(token.font(10))
        x = _LEFT_PAD
        entries: List[Tuple[str, str]] = [
            (i18n.tr("工作集"), token.spot),
            (i18n.tr("私有提交"), tk.mix(token.spot, token.text_dim, 0.58)),
        ]
        kinds_present = [
            kind for kind in EVENT_ALL_KINDS if any(item.kind == kind for item in self._events)
        ]
        entries.extend((event_kind_label(kind), event_color(kind, token)) for kind in kinds_present)
        metrics = painter.fontMetrics()
        for label, color_hex in entries:
            width = metrics.horizontalAdvance(label)
            if x + width + 18 > rect.right():
                break
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color_hex))
            painter.drawEllipse(QRectF(x, legend_y + 3, 8, 8))
            painter.setPen(QColor(token.text_dim))
            painter.drawText(
                QRectF(x + 11, legend_y, width + 4, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                label,
            )
            x += width + 22
        painter.end()

    def _runs_for(self, samples: Sequence[AgentPoint]) -> List[List[int]]:
        if not samples:
            return []
        gap = 180 if len(samples) > 1 else 0
        runs: List[List[int]] = []
        for index, point in enumerate(samples):
            if runs and point.ts - samples[runs[-1][-1]].ts <= gap:
                runs[-1].append(index)
            else:
                runs.append([index])
        return runs


class AttributionCard(Card):
    """内存归因卡：Agent 选择 + 时间范围 + 叠加时间线 + Top 证据。"""

    agentChanged = Signal(str)
    rangeChanged = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, spacing=10)
        token = t()
        self._agents: List[RecentAgent] = []
        self._report: Optional[AttributionReport] = None

        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(8))
        self.lbl_title = QLabel("内存归因")
        self.lbl_title.setObjectName("CardTitle")
        self.lbl_title.setWordWrap(True)
        title_row.addWidget(self.lbl_title)
        self.chip_state = chip("等待采样", "dim")
        title_row.addWidget(self.chip_state)
        title_row.addStretch(1)
        self.range_switch = Segmented([spec.label for spec in RANGES], 1)
        self.range_switch.changed.connect(self._on_range_changed)
        if token.font_scale >= 1.3:
            head_v = QVBoxLayout()
            head_v.setSpacing(token.sp(8))
            head_v.addLayout(title_row)
            head_v.addWidget(self.range_switch, 0, Qt.AlignLeft)
            self.body.addLayout(head_v)
        else:
            title_row.addWidget(self.range_switch)
            head_h = QHBoxLayout()
            head_h.addLayout(title_row)
            self.body.addLayout(head_h)

        picker = QHBoxLayout()
        picker.setSpacing(token.sp(8))
        self.lbl_agent = QLabel("归因对象")
        self.lbl_agent.setObjectName("FieldLabel")
        picker.addWidget(self.lbl_agent)
        self.agent_combo = Combo()
        self.agent_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.agent_combo.setMinimumWidth(token.sp(180))
        self.agent_combo.currentIndexChanged.connect(self._on_agent_changed)
        picker.addWidget(self.agent_combo, 1)
        self.body.addLayout(picker)

        self.chart = AttributionChart()
        self.body.addWidget(self.chart)

        self.lbl_summary = QLabel("等待采样")
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setObjectName("FieldDesc")
        self.lbl_summary.setWordWrap(True)
        self.body.addWidget(self.lbl_summary)

        self.lbl_events = QLabel("")
        self.lbl_events.setTextFormat(Qt.PlainText)
        self.lbl_events.setObjectName("Hint")
        self.lbl_events.setWordWrap(True)
        self.body.addWidget(self.lbl_events)

        self.lbl_evidence_title = QLabel("Top 证据（仅时间相邻，不代表因果）")
        self.lbl_evidence_title.setTextFormat(Qt.PlainText)
        self.lbl_evidence_title.setObjectName("FieldLabel")
        self.lbl_evidence_title.setWordWrap(True)
        self.body.addWidget(self.lbl_evidence_title)

        self.lbl_evidence = QLabel("")
        self.lbl_evidence.setTextFormat(Qt.PlainText)
        self.lbl_evidence.setObjectName("Hint")
        self.lbl_evidence.setWordWrap(True)
        self.body.addWidget(self.lbl_evidence)

    def current_index(self) -> int:
        return self.range_switch.currentIndex()

    def current_spec(self) -> RangeSpec:
        return RANGES[self.current_index()]

    def current_agent_id(self) -> str:
        data = self.agent_combo.currentData()
        return str(data) if data is not None else ""

    def current_agent_name(self) -> str:
        rid = self.current_agent_id()
        for agent in self._agents:
            if agent.rule_id == rid:
                return agent.name
        return rid

    def report(self) -> Optional[AttributionReport]:
        return self._report

    def chip_text(self) -> str:
        return self.chip_state.text()

    def _on_range_changed(self, index: int) -> None:
        _ = index
        self.rangeChanged.emit(self.range_switch.currentIndex())

    def _on_agent_changed(self, index: int) -> None:
        if index < 0:
            return
        rid = self.current_agent_id()
        if rid:
            self.agentChanged.emit(rid)

    def _set_chip(self, text: str, level: str) -> None:
        self.chip_state.setText(i18n.translate_text(text))
        self.chip_state.setObjectName({"accent": "Chip", "warn": "ChipWarn"}.get(level, "ChipDim"))
        style = self.chip_state.style()
        if style is not None:
            style.unpolish(self.chip_state)
            style.polish(self.chip_state)

    def set_agents(self, agents: Sequence[RecentAgent], selected_id: str = "") -> str:
        """重建 Agent 下拉候选；保留当前选中项（若仍存在），返回最终选中 rule_id。"""
        self._agents = list(agents)
        self.agent_combo.blockSignals(True)
        try:
            self.agent_combo.clear()
            for agent in self._agents:
                text = f"{agent.name} · {fmt_mb(agent.ws_mb)}"
                self.agent_combo.addItem(text, agent.rule_id)
            target = selected_id or self.current_agent_id()
            index = self.agent_combo.findData(target)
            if index < 0 and self._agents:
                index = 0
            if index >= 0:
                self.agent_combo.setCurrentIndex(index)
        finally:
            self.agent_combo.blockSignals(False)
        self.agent_combo.setEnabled(bool(self._agents))
        return self.current_agent_id()

    def set_report(self, report: AttributionReport) -> None:
        self._report = report
        self.chart.set_data(
            report.samples,
            report.events,
            report.since_ts,
            report.until_ts,
            "窗口内没有采样",
        )
        self.lbl_summary.setText(summary_text(report))
        if report.event_counts:
            counts = " · ".join(
                f"{event_kind_label(kind)} {count}" for kind, count in report.event_counts
            )
            self.lbl_events.setText(i18n.tr("事件记录：{counts}", counts=counts))
        else:
            self.lbl_events.setText(i18n.tr("窗口内没有事件记录"))
        if report.evidence:
            lines = [format_evidence(item, report.span_sec) for item in report.evidence]
            self.lbl_evidence.setText("\n".join(lines))
            self.lbl_evidence.setVisible(True)
            self._set_chip(i18n.tr("有 {n} 条证据", n=len(report.evidence)), "accent")
        else:
            if not report.samples:
                self.lbl_evidence.setText(i18n.tr("先积累至少 2 个采样点，再来看时间线证据"))
                self._set_chip(i18n.tr("等待采样"), "dim")
            else:
                self.lbl_evidence.setText(i18n.tr("窗口内没有达到展示阈值的变化或相邻事件"))
                self._set_chip(i18n.tr("仅有观测"), "dim")
            self.lbl_evidence.setVisible(True)

    def set_unavailable(self, reason: str) -> None:
        self._report = None
        self.chart.clear("暂无归因数据")
        self.lbl_summary.setText(reason)
        self.lbl_events.setText("")
        self.lbl_evidence.setText("")
        self._set_chip(i18n.tr("等待采样"), "dim")

    def apply_theme(self) -> None:
        super().apply_theme()
        if hasattr(self, "chart"):
            self.chart.update()
