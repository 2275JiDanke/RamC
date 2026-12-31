"""trend.py - 控制台的「内存趋势」卡：堆叠面积图 + 范围切换 + 泄漏嫌疑。

为什么是自绘而不是 QtCharts：打包配置里 QtCharts 是排除项（spec 的 UNUSED_QT），
且堆叠面积图只需要路径填充，QPainter 足够，不带来新的 Qt 模块依赖。

图表口径（与 insights.build_chart 对齐）：
  - 纵向自下而上：系统与其他（灰）→ 各 Agent 工作集（规则自带颜色）→ 其他 Agent；
  - 每一层高度按「该桶的均值」堆叠；程序没运行的时段没有采样点，
    在图上留白而不是直线连过去；
  - 纵轴顶值与刻度由 insights.nice_axis 给出（如 0 / 10 / 20 / 30 GB）。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...core import i18n
from ...core.format import fmt_mb, fmt_time
from ...core.insights import (
    EMPTY_CHART,
    RANGES,
    ChartData,
    RangeSpec,
    build_chart,
    nice_axis,
)
from ...core.trend_store import TrendStore
from .. import tokens as tk
from .base import Card, chip, t
from .controls import Segmented

_LEGEND_H = 20.0
_AXIS_H = 16.0
_LEFT_PAD = 56.0
_TOP_PAD = 8.0


class TrendChart(QWidget):
    """堆叠面积图：横轴为时间，纵轴为 MB；每层一个颜色，底部带图例。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._chart: ChartData = EMPTY_CHART
        self._colors: Dict[str, str] = {}
        self._gap_sec = 120.0
        self._placeholder = "暂无趋势数据"
        self.setMinimumHeight(184)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_chart(
        self,
        chart: ChartData,
        colors: Optional[Dict[str, str]] = None,
        gap_sec: float = 120.0,
        placeholder: str = "暂无趋势数据",
    ) -> None:
        self._chart = chart
        self._colors = dict(colors or {})
        self._gap_sec = max(1.0, float(gap_sec))
        self._placeholder = placeholder
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(560, 184)

    # ------------------------------------------------------------------
    # 数据 → 图层
    # ------------------------------------------------------------------
    def layers(self) -> List[Tuple[str, str, List[float]]]:
        """自下而上的图层：[(key, 名称, 每个点的高度 MB)]。"""
        chart = self._chart
        if chart.empty:
            return []
        rows: List[Tuple[str, str, List[float]]] = [
            ("sys", "系统与其他", [point.system_other_mb for point in chart.points])
        ]
        for index, rule_id in enumerate(chart.agent_ids):
            name = chart.agent_names[index] if index < len(chart.agent_names) else rule_id
            rows.append((rule_id, name, [point.agent_mb[index][1] for point in chart.points]))
        if any(point.other_agents_mb > 0 for point in chart.points):
            rows.append(("other", "其他 Agent", [point.other_agents_mb for point in chart.points]))
        return rows

    def layer_color(self, key: str) -> str:
        token = t()
        if key == "sys":
            return tk.mix(token.surface, token.border_strong, 0.85)
        if key == "other":
            return tk.mix(token.surface, token.spot, 0.45)
        value = self._colors.get(key) or ""
        return value if value.startswith("#") and len(value) == 7 else token.spot

    def _runs(self) -> List[List[int]]:
        """把点按「连续采样」切成若干段：中间断档（程序没跑）就另起一段。"""
        points = self._chart.points
        runs: List[List[int]] = []
        for index, point in enumerate(points):
            if runs and point.ts - points[runs[-1][-1]].ts <= self._gap_sec:
                runs[-1].append(index)
            else:
                runs.append([index])
        return runs

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        plot = QRectF(
            _LEFT_PAD,
            _TOP_PAD,
            max(40.0, rect.width() - _LEFT_PAD - 8.0),
            max(40.0, rect.height() - _TOP_PAD - _AXIS_H - _LEGEND_H),
        )

        chart = self._chart
        if chart.empty:
            painter.setPen(QColor(token.text_faint))
            painter.setFont(token.font(11))
            painter.drawText(
                QRectF(rect.left(), rect.top(), rect.width(), rect.height() - _LEGEND_H),
                Qt.AlignCenter,
                self._placeholder,
            )
            painter.end()
            return

        layers = self.layers()
        top, step = nice_axis(chart.max_mb)
        if top <= 0 or step <= 0:
            top, step = 1.0, 0.25

        def y_of(mb: float) -> float:
            return plot.bottom() - max(0.0, min(1.0, mb / top)) * plot.height()

        span = max(1, chart.end_ts - chart.start_ts)

        def x_of(ts: int) -> float:
            ratio = (ts - chart.start_ts) / span
            return plot.left() + max(0.0, min(1.0, ratio)) * plot.width()

        # 网格与纵轴刻度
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
            label = "0" if value <= 0 else fmt_mb(value)
            painter.drawText(
                QRectF(0, y - 7, _LEFT_PAD - 6, 14), Qt.AlignRight | Qt.AlignVCenter, label
            )
            value += step

        # 堆叠图层
        points = chart.points
        runs = self._runs()
        baseline = [0.0] * len(points)
        for key, _name, values in layers:
            color = QColor(self.layer_color(key))
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            for run in runs:
                if len(run) == 1:
                    index = run[0]
                    upper = baseline[index] + values[index]
                    if upper - baseline[index] > 0.5:
                        x = x_of(points[index].ts)
                        painter.fillRect(
                            QRectF(x - 1.5, y_of(upper), 3.0, y_of(baseline[index]) - y_of(upper)),
                            color,
                        )
                    continue
                path = QPainterPath()
                first = run[0]
                path.moveTo(x_of(points[first].ts), y_of(baseline[first] + values[first]))
                for index in run[1:]:
                    path.lineTo(x_of(points[index].ts), y_of(baseline[index] + values[index]))
                for index in reversed(run):
                    path.lineTo(x_of(points[index].ts), y_of(baseline[index]))
                path.closeSubpath()
                painter.fillPath(path, color)
            baseline = [base + value for base, value in zip(baseline, values, strict=False)]

        # 横轴两端时间
        painter.setFont(token.font(10))
        painter.setPen(QColor(token.text_faint))
        xfmt = "%H:%M" if span <= 86400 else "%m-%d"
        painter.drawText(
            QRectF(plot.left(), plot.bottom() + 2, 90, 14),
            Qt.AlignLeft,
            fmt_time(chart.start_ts, xfmt),
        )
        painter.drawText(
            QRectF(plot.right() - 90, plot.bottom() + 2, 90, 14), Qt.AlignRight, "现在"
        )

        # 图例：放不下就停，避免越界
        legend_y = rect.bottom() - _LEGEND_H + 2
        painter.setFont(token.font(11))
        metrics = QFontMetrics(painter.font())
        x = _LEFT_PAD
        for key, name, _values in layers:
            width = metrics.horizontalAdvance(name)
            if x + width + 22 > rect.right():
                break
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.layer_color(key)))
            painter.drawRoundedRect(QRectF(x, legend_y + 4, 8, 8), 2, 2)
            painter.setPen(QColor(token.text_dim))
            painter.drawText(
                QRectF(x + 12, legend_y, width + 4, 16), Qt.AlignLeft | Qt.AlignVCenter, name
            )
            x += width + 24
        painter.end()


class TrendCard(Card):
    """内存趋势卡：标题 + 状态徽标 + 1 小时 / 24 小时 / 7 天切换 + 图 + 洞察。"""

    rangeChanged = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, spacing=10)
        token = t()

        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(8))
        title = QLabel("内存趋势")
        title.setObjectName("CardTitle")
        title.setWordWrap(True)
        title_row.addWidget(title)
        self.chip_state = chip("积累中", "dim")
        title_row.addWidget(self.chip_state)
        title_row.addStretch(1)
        self.range_switch = Segmented([spec.label for spec in RANGES], 1)
        self.range_switch.changed.connect(self.rangeChanged)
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

        self.chart = TrendChart()
        self.body.addWidget(self.chart)

        self.lbl_summary = QLabel("—")
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setObjectName("FieldDesc")
        self.lbl_summary.setWordWrap(True)
        self.body.addWidget(self.lbl_summary)

        self.lbl_suspects = QLabel("")
        self.lbl_suspects.setTextFormat(Qt.PlainText)
        self.lbl_suspects.setObjectName("Hint")
        self.lbl_suspects.setWordWrap(True)
        self.lbl_suspects.setVisible(False)
        self.body.addWidget(self.lbl_suspects)
        self._has_suspects = False

    def current_index(self) -> int:
        return self.range_switch.currentIndex()

    def _set_chip(self, text: str, level: str) -> None:
        self.chip_state.setText(i18n.translate_text(text))
        self.chip_state.setObjectName({"accent": "Chip", "warn": "ChipWarn"}.get(level, "ChipDim"))
        style = self.chip_state.style()
        if style is not None:
            style.unpolish(self.chip_state)
            style.polish(self.chip_state)

    def set_chart(
        self,
        chart: ChartData,
        summary: str,
        suspect_lines: List[str],
        colors: Optional[Dict[str, str]] = None,
        gap_sec: float = 120.0,
        placeholder: str = "暂无趋势数据",
    ) -> None:
        self.chart.set_chart(chart, colors, gap_sec, placeholder)
        self.lbl_summary.setText(summary)
        count = len(suspect_lines)
        if count:
            self.lbl_suspects.setText("\n".join(suspect_lines))
            self.lbl_suspects.setVisible(True)
            self.lbl_suspects.setStyleSheet(f"color: {t().warning};")
            self._set_chip(i18n.tr("疑似 {n} 个 Agent", n=count), "warn")
        else:
            self.lbl_suspects.setVisible(False)
            if len(chart.points) >= 3:
                self._set_chip(i18n.tr("未发现只涨不落"), "accent")
            else:
                self._set_chip(i18n.tr("积累中"), "dim")
        self._has_suspects = bool(count)

    def set_unavailable(self, reason: str) -> None:
        """趋势关闭 / 库不可用时：图留空并说清原因，而不是装作没有数据。"""
        self.chart.set_chart(EMPTY_CHART, {}, 120.0, i18n.tr("趋势未启用"))
        self.lbl_summary.setText(reason)
        self.lbl_suspects.setVisible(False)
        self._set_chip(i18n.tr("未启用"), "dim")

    def apply_theme(self) -> None:
        super().apply_theme()
        if hasattr(self, "chart"):
            self.chart.update()
            if self._has_suspects:
                self.lbl_suspects.setStyleSheet(f"color: {t().warning};")


def chart_for_store(
    store: TrendStore,
    spec: RangeSpec,
    now: float,
    top_n: int = 4,
) -> ChartData:
    """查询并拼装指定范围的图表数据；集中一处方便主窗口与测试复用。"""
    since = now - spec.span_sec
    system_rows = store.system_buckets(since, spec.bucket_sec)
    agent_rows = store.agent_buckets(since, spec.bucket_sec)
    return build_chart(system_rows, agent_rows, spec, now, top_n=top_n)
