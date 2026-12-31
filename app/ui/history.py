"""
history.py - 清理记录页

留存最近 120 次清理，用「时间 + 范围 + 进程数 + 释放量 + 代价」回答
「上次清理是什么时候、到底清了多少、清完又被读回来多少」，
避免用户只能凭记忆判断效果。
"""

from __future__ import annotations

import html
import math
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import eco, i18n
from ..core.advice import LEVEL_HOT, Advice, build_advice, evaluate_advice
from ..core.config import Config
from ..core.history_store import (
    SCOPE_FILTERS,
    classify_scope,
    display_scope,
    scope_label,
    write_csv_rows,
)
from ..core.outcome import build_outcome
from ..core.skip_advisor import build_skip_metrics
from ..resources import vector
from . import tokens as tk
from .components import (
    Combo,
    ConsoleBackdrop,
    ConsoleHeader,
    EmptyState,
    GlassCard,
    Segmented,
    StatBlock,
    icon_button,
    layout_of,
)
from .components.outcome import breakdown_text
from .error_guidance import with_next_step
from .safe_text import escape_qt_text

# 趋势图最多取多少次清理：再多柱子就细到看不清，也没必要
TREND_POINTS = 20

# 时间范围：标签 -> 天数（None = 全部）
RANGE_ITEMS = (("全部", None), ("最近 7 天", 7), ("最近 30 天", 30))


def _split_mb(mb: float) -> Tuple[str, str]:
    """返回（数值文本，单位），避免拿 '123 MB' 这种字符串再 split。"""
    if mb >= 1024:
        return f"{mb / 1024:.2f}", "GB"
    return f"{mb:.0f}", "MB"


def _safe_float(value: object, default: float = 0.0) -> float:
    """把历史记录里的任意字段安全转成有限 float；坏数据返回 default。"""
    try:
        number = float(str(value if value not in (None, "") else 0))
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(_safe_float(value, float(default)))
    except (TypeError, ValueError, OverflowError):
        return default


def _fmt_timestamp(timestamp: float) -> str:
    if not timestamp or timestamp <= 0:
        return "—"
    try:
        return time.strftime("%m-%d %H:%M:%S", time.localtime(timestamp))
    except (OSError, OverflowError, ValueError):
        return "—"


def _cost_pair(record: Dict) -> Tuple[float, float]:
    """一条记录的（重新缺页次数，磁盘读写 MB）。旧记录或脏数据返回 (0, 0)。"""
    faults = _safe_float(record.get("refaults", 0))
    io_mb = _safe_float(record.get("io_read", 0)) + _safe_float(record.get("io_write", 0))
    return faults, io_mb


def cost_series(records: List[Dict], limit: int = TREND_POINTS) -> List[Tuple[float, float]]:
    """按**时间正序**返回最近 limit 次的代价数据（records 本身是新→旧）。"""
    newest = [record for record in records if isinstance(record, dict)][: max(1, limit)]
    return [_cost_pair(record) for record in reversed(newest)]


def _compact(value: float) -> str:
    """表格里放得下的缺页数：12345 → 12.3k。"""
    if value >= 10000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}"


def agent_totals(records: List[Dict]) -> List[Dict]:
    """按 Agent 汇总清理记录，按累计释放量降序。

    只统计带 `agents` 明细的记录（v0.4.9 起）；一条记录里同一个 Agent 可能占多行
    （多个进程），这里合并成一条，`count` 记「出现在几次清理里」而不是进程数。
    """
    totals: Dict[str, Dict] = {}
    for record in records:
        rows = record.get("agents") if isinstance(record, dict) else None
        if not isinstance(rows, list):
            continue
        seen: set = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("id") or row.get("name") or "?")
            mb = _safe_float(row.get("mb", 0), float("nan"))
            if not math.isfinite(mb):
                continue
            entry = totals.get(key)
            if entry is None:
                entry = {
                    "id": key,
                    "name": str(row.get("name") or key),
                    "count": 0,
                    "mb": 0.0,
                    "procs": 0,
                }
                totals[key] = entry
            entry["mb"] += mb
            entry["procs"] += _safe_int(row.get("procs", 0))
            if key not in seen:
                entry["count"] += 1
                seen.add(key)
    return sorted(totals.values(), key=lambda entry: -entry["mb"])


def records_with_agents(records: List[Dict]) -> int:
    """有多少条记录带 Agent 明细；用于提示「旧记录不参与汇总」。"""
    return sum(1 for record in records if isinstance(record.get("agents"), list))


def weekly_totals(records: List[Dict], now: Optional[float] = None) -> List[Dict]:
    """按自然周（周一至周日）汇总，最新的周在前。

    周键用 ISO 年 + 周号而不是「时间戳 // 7 天」，跨年那一周不会被劈成两半。
    只返回有记录的周，不补空周——120 条记录铺不出完整日历，补空反而更难读。
    """
    reference = datetime.fromtimestamp(now if now is not None else time.time())
    current_key = reference.isocalendar()[:2]
    previous_key = (reference.date() - timedelta(days=7)).isocalendar()[:2]
    buckets: Dict[Tuple[int, int], Dict] = {}

    for record in records:
        if not isinstance(record, dict):
            continue
        try:
            timestamp = _safe_float(record.get("ts", 0))
            mb = _safe_float(record.get("freed", 0))
        except (TypeError, ValueError):
            continue
        if timestamp <= 0:
            continue
        try:
            moment = datetime.fromtimestamp(timestamp)
        except (OSError, OverflowError, ValueError):
            continue
        iso = moment.isocalendar()
        key = (iso[0], iso[1])
        entry = buckets.get(key)
        if entry is None:
            entry = {"key": key, "count": 0, "mb": 0.0, "faults": 0.0, "io": 0.0, "agents": {}}
            buckets[key] = entry
        entry["count"] += 1
        entry["mb"] += mb
        faults, io_mb = _cost_pair(record)
        entry["faults"] += faults
        entry["io"] += io_mb
        for row in record.get("agents") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or row.get("id") or "?")
            agent_mb = _safe_float(row.get("mb", 0), float("nan"))
            if not math.isfinite(agent_mb):
                continue
            slot = entry["agents"].setdefault(name, {"name": name, "mb": 0.0, "procs": 0})
            slot["mb"] += agent_mb
            slot["procs"] += _safe_int(row.get("procs", 0))

    weeks: List[Dict] = []
    for key, entry in buckets.items():
        start = date.fromisocalendar(key[0], key[1], 1)
        end = start + timedelta(days=6)
        if key == current_key:
            label = i18n.tr("本周 {range}", range=f"{start:%m-%d}~{end:%m-%d}")
        elif key == previous_key:
            label = i18n.tr("上周 {range}", range=f"{start:%m-%d}~{end:%m-%d}")
        elif start.year != reference.year:
            label = f"{start:%Y-%m-%d}~{end:%m-%d}"
        else:
            label = f"{start:%m-%d}~{end:%m-%d}"
        count = int(entry["count"])
        agents = sorted(entry["agents"].values(), key=lambda row: -row["mb"])
        weeks.append(
            {
                "key": key,
                "label": label,
                "range_text": f"{start:%Y-%m-%d} ~ {end:%Y-%m-%d}",
                "start_text": f"{start:%Y-%m-%d}",
                "end_text": f"{end:%Y-%m-%d}",
                "count": count,
                "mb": entry["mb"],
                "avg_mb": entry["mb"] / count if count else 0.0,
                "faults_avg": entry["faults"] / count if count else 0.0,
                "io_avg": entry["io"] / count if count else 0.0,
                "agents": agents,
                "is_current": key == current_key,
                "is_previous": key == previous_key,
            }
        )
    return sorted(weeks, key=lambda entry: entry["key"], reverse=True)


def weekly_export_rows(weeks: List[Dict]) -> Tuple[List[str], List[List[object]]]:
    """把周汇总转成 CSV 表头与行（从旧到新，和逐条记录导出保持同一时间方向）。"""
    header = [
        i18n.tr("周开始"),
        i18n.tr("周结束"),
        i18n.tr("次数"),
        i18n.tr("释放(MB)"),
        i18n.tr("平均每次(MB)"),
        i18n.tr("平均缺页(次)"),
        i18n.tr("平均磁盘读写(MB)"),
        i18n.tr("主要 Agent"),
    ]
    rows: List[List[object]] = []
    for entry in reversed(weeks):
        agents = " / ".join(
            f"{row['name']} {float(row['mb']):.0f}MB" for row in entry["agents"][:3]
        )
        rows.append(
            [
                entry["start_text"],
                entry["end_text"],
                int(entry["count"]),
                round(float(entry["mb"]), 2),
                round(float(entry["avg_mb"]), 2),
                round(float(entry["faults_avg"]), 1),
                round(float(entry["io_avg"]), 2),
                agents,
            ]
        )
    return header, rows


class CostTrend(QWidget):
    """极简柱状趋势：每根柱子 = 一次清理的重新缺页次数。

    为什么不画折线：缺页量级跨度大（几十到几万），折线在小尺寸里会被压成
    一条贴着底边的直线；柱状从基线起算，低值也看得见。
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._points: List[Tuple[float, float]] = []
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_series(self, points: List[Tuple[float, float]]) -> None:
        self._points = list(points)
        self.update()

    def apply_theme(self) -> None:
        self.setMinimumHeight(tk.current().sp(96))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        """Aui clean 柱状趋势：淡网格 + 细圆角柱，峰值用墨色突出。"""
        token = tk.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(token.sp(2), token.sp(8), -token.sp(2), 0)
        base_y = rect.bottom() - token.sp(10)
        usable = base_y - rect.top() - token.sp(10)

        # 三条极淡的水平参考线，给柱子一个高度参照但不抢眼
        grid_pen = QPen(QColor(token.border), 1)
        grid_pen.setStyle(Qt.DotLine)
        painter.setPen(grid_pen)
        for step in (0.33, 0.66):
            y = int(round(base_y - usable * step))
            painter.drawLine(rect.left(), y, rect.right(), y)
        painter.setPen(QPen(QColor(token.border), 1))
        painter.drawLine(rect.left(), base_y, rect.right(), base_y)

        if not self._points:
            painter.setPen(QColor(token.text_faint))
            painter.setFont(token.font(11, 400))
            painter.drawText(rect, Qt.AlignCenter, i18n.tr("还没有带代价数据的记录"))
            return

        faults_values = [faults for faults, _io in self._points]
        peak = max(faults_values)
        peak_index = faults_values.index(peak) if peak > 0 else -1
        slot = rect.width() / max(1, len(self._points))
        bar_w = max(4.0, min(slot * 0.42, 16.0))
        soft = QColor(tk.mix(token.spot, token.surface, 0.68))
        strong = QColor(token.spot)
        faint = QColor(token.border_strong)
        for index, (faults, _io) in enumerate(self._points):
            if peak <= 0 or faults <= 0:
                height = max(2.0, token.sp(2))
            else:
                height = max(faults / peak * usable, 3.0)
            left = rect.left() + slot * index + (slot - bar_w) / 2
            if index == peak_index:
                painter.setBrush(strong)
            elif faults > 0:
                painter.setBrush(soft)
            else:
                painter.setBrush(faint)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(
                QRectF(left, base_y - height, bar_w, height), bar_w / 2, bar_w / 2
            )

        painter.setPen(QColor(token.text_faint))
        painter.setFont(token.font(10, 500, mono=True))
        painter.drawText(
            QRectF(rect.left(), rect.top(), rect.width(), token.sp(12)),
            Qt.AlignRight,
            f"峰值 {_compact(peak)} 次",
        )


class HistoryPage(QWidget):
    cleared = Signal()
    exported = Signal(str)  # 导出成功后的绝对路径（主窗口可据此提示）
    cleanupSkipChanged = Signal()  # 建议卡里加入/移出「一键优化跳过名单」
    ecoApplyRequested = Signal(str)  # AP76：建议卡请求开启省内存模式
    ecoRestoreRequested = Signal(str)  # AP76：建议卡请求恢复默认调度
    statusMessage = Signal(str)

    def __init__(self, config: Config, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        token = tk.current()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        outer.setSpacing(token.sp(16))

        self.header = ConsoleHeader(
            "记录",
            "最近 120 次清理的时间、范围、释放量与代价",
            icon_name="history",
            status_text="本地留存 · 120 条",
            status_tone="paused",
        )
        outer.addWidget(self.header)

        self.btn_export = icon_button(
            "download",
            "导出 CSV",
            icon_size=token.sp(16),
            box=34,
            object_name="ConsoleIcon",
        )
        self.btn_export.setToolTip(
            "导出当前筛选下的明细记录（跟随时间范围与 Agent 筛选，不受时间序/按周影响）"
        )
        self.btn_export.clicked.connect(self._on_export)
        self.header.add_action(self.btn_export)

        self.btn_clear = icon_button(
            "trash",
            "清空全部记录",
            icon_size=token.sp(16),
            box=34,
            object_name="ConsoleIcon",
        )
        self.btn_clear.clicked.connect(self._on_clear)
        self.header.add_action(self.btn_clear)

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

        summary = GlassCard(spacing=16, padding=22, tone="hero")
        summary_head = QHBoxLayout()
        summary_head.setSpacing(token.sp(10))
        summary_title = QLabel("清理总览")
        summary_title.setObjectName("CardTitle")
        summary_head.addWidget(summary_title)
        summary_head.addStretch(1)
        self.range_hint = QLabel("统计范围：全部记录")
        self.range_hint.setTextFormat(Qt.PlainText)
        self.range_hint.setObjectName("Hint")
        summary_head.addWidget(self.range_hint)
        summary.body.addLayout(summary_head)
        row = QHBoxLayout()
        row.setSpacing(token.sp(12))
        self.stat_count = StatBlock("累计清理次数", "0", "次", tile=True)
        self.stat_freed = StatBlock("累计释放", "0", "MB", tile=True)
        self.stat_avg = StatBlock("平均单次释放", "0", "MB", tile=True)
        for stat in (self.stat_count, self.stat_freed, self.stat_avg):
            row.addWidget(stat, 1)
        summary.body.addLayout(row)
        body.addWidget(summary)

        # 回读数据已经够判断「清了也白清」：把结论放在最上面，
        # 用户不必自己拿 20 条记录按 Agent 相加。
        self.advice_card = GlassCard(spacing=10, padding=18)
        advice_head = QHBoxLayout()
        advice_head.setSpacing(token.sp(12))
        advice_title = QLabel("清理建议")
        advice_title.setObjectName("CardTitle")
        advice_head.addWidget(advice_title)
        advice_head.addStretch(1)
        self.lbl_advice_count = QLabel()
        self.lbl_advice_count.setTextFormat(Qt.PlainText)
        self.lbl_advice_count.setObjectName("ChipWarn")
        self.lbl_advice_count.setAlignment(Qt.AlignCenter)
        self.lbl_advice_count.setFixedHeight(token.sp(24))
        advice_head.addWidget(self.lbl_advice_count, 0, Qt.AlignVCenter)
        self.advice_card.body.addLayout(advice_head)
        self.lbl_advice_quality = QLabel()
        self.lbl_advice_quality.setTextFormat(Qt.PlainText)
        self.lbl_advice_quality.setObjectName("Hint")
        self.lbl_advice_quality.setWordWrap(True)
        self.advice_card.body.addWidget(self.lbl_advice_quality)
        self.advice_rows = QVBoxLayout()
        self.advice_rows.setSpacing(token.sp(8))
        self.advice_card.body.addLayout(self.advice_rows)
        self._advice_labels: List[QLabel] = []
        self._advice_hints: List[QLabel] = []
        body.addWidget(self.advice_card)

        # 代价趋势：只报「省了多少」会让人一直清下去，把「清完又被读回多少」画出来，
        # 用户才能判断这次清理到底值不值（缺页高、磁盘读写也高 = 纯亏）。
        trend_card = GlassCard(spacing=14, padding=20)
        trend_title_row = QHBoxLayout()
        trend_title_row.setSpacing(token.sp(10))
        trend_title = QLabel("清理代价趋势")
        trend_title.setObjectName("CardTitle")
        trend_title_row.addWidget(trend_title)
        trend_hint = QLabel(f"最近 {TREND_POINTS} 次清理的重新缺页次数与磁盘读写")
        trend_hint.setTextFormat(Qt.PlainText)
        trend_hint.setObjectName("Hint")
        trend_title_row.addWidget(trend_hint)
        trend_title_row.addStretch(1)
        trend_card.body.addLayout(trend_title_row)
        trend_head = QHBoxLayout()
        trend_head.setSpacing(token.sp(12))
        self.stat_trend_avg = StatBlock(f"近 {TREND_POINTS} 次平均缺页", "0", "次", tile=True)
        self.stat_trend_peak = StatBlock("最贵的一次", "0", "次", tile=True)
        self.stat_trend_io = StatBlock("平均磁盘读写", "0.0", "MB", tile=True)
        for stat in (self.stat_trend_avg, self.stat_trend_peak, self.stat_trend_io):
            trend_head.addWidget(stat, 1)
        trend_card.body.addLayout(trend_head)
        self.trend = CostTrend()
        trend_card.body.addWidget(self.trend)
        body.addWidget(trend_card)

        list_card = GlassCard(spacing=12, padding=18, hover=False)
        list_head = QHBoxLayout()
        list_head.setSpacing(token.sp(10))
        list_title = QLabel("清理明细")
        list_title.setObjectName("CardTitle")
        list_head.addWidget(list_title)
        self.lbl_records_count = QLabel("0 条")
        self.lbl_records_count.setTextFormat(Qt.PlainText)
        self.lbl_records_count.setObjectName("ChipDim")
        self.lbl_records_count.setAlignment(Qt.AlignCenter)
        self.lbl_records_count.setFixedHeight(token.sp(24))
        list_head.addWidget(self.lbl_records_count, 0, Qt.AlignVCenter)
        list_head.addStretch(1)
        filter_cluster = QFrame()
        filter_cluster.setObjectName("GlassToolbar")
        filter_toolbar = QHBoxLayout(filter_cluster)
        filter_toolbar.setContentsMargins(token.sp(6), token.sp(4), token.sp(6), token.sp(4))
        filter_toolbar.setSpacing(token.sp(6))
        self.seg_range = Segmented([label for label, _days in RANGE_ITEMS], 0)
        self.seg_range.changed.connect(self._on_range_changed)
        filter_toolbar.addWidget(self.seg_range)
        # 来源筛选：定时清理上线后「这条是谁触发的」才有区分度——手动清的贵、
        # 一键优化的量大、定时的没人看着。下拉比再塞一个分段控件省地方。
        self.combo_source = Combo()
        for key, label in SCOPE_FILTERS:
            self.combo_source.addItem(i18n.tr(label), key)
        self.combo_source.setToolTip(
            i18n.tr("按来源筛选明细：一键优化 / 定时清理 / 提醒清理 / 选中清理")
        )
        self.combo_source.setMinimumWidth(token.sp(112))
        self.combo_source.currentIndexChanged.connect(self._on_source_changed)
        filter_toolbar.addWidget(self.combo_source)
        self.seg_view = Segmented(["时间序", "按 Agent", "按周"], 0)
        self.seg_view.changed.connect(self._on_view_changed)
        filter_toolbar.addWidget(self.seg_view)
        list_head.addWidget(filter_cluster)
        list_card.body.addLayout(list_head)

        self.view_stack = QStackedWidget()
        list_card.body.addWidget(self.view_stack, 1)

        # ---- 视图一：时间序 ----
        time_view = QWidget()
        time_box = QVBoxLayout(time_view)
        time_box.setContentsMargins(0, 0, 0, 0)
        time_box.setSpacing(token.sp(8))

        # 从「按 Agent」双击进来时，这里显示当前过滤条件与出口；
        # 不隐藏表格，也不改上方总览——总览回答「一共清了多少」，这里回答「谁贡献的」
        self.filter_bar = QWidget()
        self.filter_bar.setObjectName("AdviceRow")
        filter_row = QHBoxLayout(self.filter_bar)
        filter_row.setContentsMargins(token.sp(12), token.sp(6), token.sp(8), token.sp(6))
        filter_row.setSpacing(token.sp(8))
        self.filter_label = QLabel()
        self.filter_label.setTextFormat(Qt.PlainText)
        self.filter_label.setObjectName("Hint")
        filter_row.addWidget(self.filter_label)
        self.btn_clear_filter = QPushButton("显示全部")
        self.btn_clear_filter.setObjectName("RowPillAccent")
        self.btn_clear_filter.setCursor(Qt.PointingHandCursor)
        self.btn_clear_filter.setFixedHeight(token.sp(26))
        self.btn_clear_filter.clicked.connect(self.clear_agent_filter)
        filter_row.addWidget(self.btn_clear_filter)
        filter_row.addStretch(1)
        self.filter_bar.setVisible(False)
        time_box.addWidget(self.filter_bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["时间", "范围", "进程", "释放", "代价", "层级", "实测"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.setMinimumHeight(token.sp(320))
        header_view = self.tree.header()
        header_view.setFixedHeight(token.sp(36))
        header_view.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header_view.setSectionResizeMode(0, QHeaderView.Fixed)
        header_view.setSectionResizeMode(1, QHeaderView.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.Fixed)
        header_view.setSectionResizeMode(3, QHeaderView.Fixed)
        header_view.setSectionResizeMode(4, QHeaderView.Fixed)
        header_view.setSectionResizeMode(5, QHeaderView.Fixed)
        header_view.setSectionResizeMode(6, QHeaderView.Fixed)
        self.tree.setColumnWidth(0, token.sp(130))
        self.tree.setColumnWidth(2, token.sp(64))
        self.tree.setColumnWidth(3, token.sp(110))
        self.tree.setColumnWidth(4, token.sp(84))
        self.tree.setColumnWidth(5, token.sp(76))
        self.tree.setColumnWidth(6, token.sp(92))
        time_box.addWidget(self.tree, 1)

        self.view_stack.addWidget(time_view)

        # ---- 视图二：按 Agent 汇总 ----
        agent_view = QWidget()
        agent_box = QVBoxLayout(agent_view)
        agent_box.setContentsMargins(0, 0, 0, 0)
        agent_box.setSpacing(token.sp(8))

        self.agent_hint = QLabel()
        self.agent_hint.setTextFormat(Qt.PlainText)
        self.agent_hint.setObjectName("Hint")
        self.agent_hint.setWordWrap(True)
        agent_box.addWidget(self.agent_hint)

        self.agent_tree = QTreeWidget()
        self.agent_tree.setColumnCount(5)
        self.agent_tree.setHeaderLabels(["Agent", "次数", "累计释放", "平均每次", "占比"])
        self.agent_tree.setRootIsDecorated(False)
        self.agent_tree.setSelectionMode(QTreeWidget.NoSelection)
        self.agent_tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.agent_tree.setMinimumHeight(token.sp(300))
        self.agent_tree.setToolTip("双击某行：在「时间序」里只看该 Agent 参与的清理")
        self.agent_tree.itemDoubleClicked.connect(self._on_agent_activated)
        agent_head = self.agent_tree.header()
        agent_head.setFixedHeight(token.sp(36))
        agent_head.setSectionResizeMode(0, QHeaderView.Stretch)
        for index in range(1, 5):
            agent_head.setSectionResizeMode(index, QHeaderView.Fixed)
        self.agent_tree.setColumnWidth(1, token.sp(64))
        self.agent_tree.setColumnWidth(2, token.sp(120))
        self.agent_tree.setColumnWidth(3, token.sp(110))
        self.agent_tree.setColumnWidth(4, token.sp(80))
        agent_box.addWidget(self.agent_tree, 1)
        self.view_stack.addWidget(agent_view)

        # ---- 视图三：按周汇总 ----
        week_view = QWidget()
        week_box = QVBoxLayout(week_view)
        week_box.setContentsMargins(0, 0, 0, 0)
        week_box.setSpacing(token.sp(8))

        self.week_hint = QLabel()
        self.week_hint.setTextFormat(Qt.PlainText)
        self.week_hint.setObjectName("Hint")
        self.week_hint.setWordWrap(True)
        week_box.addWidget(self.week_hint)

        self.week_tree = QTreeWidget()
        self.week_tree.setColumnCount(5)
        self.week_tree.setHeaderLabels(["周（周一起）", "次数", "释放", "平均每次", "平均缺页"])
        self.week_tree.setRootIsDecorated(False)
        self.week_tree.setSelectionMode(QTreeWidget.NoSelection)
        self.week_tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.week_tree.setMinimumHeight(token.sp(300))
        self.week_tree.setToolTip("双击某一周：在「时间序」只看这几天的清理明细")
        self.week_tree.itemDoubleClicked.connect(self._on_week_activated)
        week_head = self.week_tree.header()
        week_head.setFixedHeight(token.sp(36))
        week_head.setSectionResizeMode(0, QHeaderView.Stretch)
        for index in range(1, 5):
            week_head.setSectionResizeMode(index, QHeaderView.Fixed)
        self.week_tree.setColumnWidth(1, token.sp(64))
        self.week_tree.setColumnWidth(2, token.sp(120))
        self.week_tree.setColumnWidth(3, token.sp(110))
        self.week_tree.setColumnWidth(4, token.sp(100))
        week_box.addWidget(self.week_tree, 1)
        self.view_stack.addWidget(week_view)

        self.empty = EmptyState(
            "history",
            "还没有清理记录",
            "在控制台执行一次清理后，这里会记录时间、范围与释放量",
        )
        list_card.body.addWidget(self.empty)
        body.addWidget(list_card, 1)

        self._agent_filter: Optional[Tuple[str, str]] = None
        self._week_filter: Optional[Tuple[str, str, str]] = None
        self._source_filter: str = "all"
        self._range_days: Optional[int] = None
        self._visible_records: List[Dict] = []
        self.refresh()

    # ------------------------------------------------------------------
    def apply_theme(self) -> None:
        token = tk.current()
        layout_of(self).setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        layout_of(self).setSpacing(token.sp(16))
        # 头部图标用当前主题色重绘：QIcon 的颜色在创建时烘焙，切主题不会自动翻色
        self.header.apply_theme()
        icon_sz = token.sp(16)
        self.btn_export.setIcon(vector.icon("download", token.text_dim, icon_sz))
        self.btn_export.setIconSize(QSize(icon_sz, icon_sz))
        self.btn_clear.setIcon(vector.icon("trash", token.text_dim, icon_sz))
        self.btn_clear.setIconSize(QSize(icon_sz, icon_sz))
        self.lbl_advice_count.setFixedHeight(token.sp(24))
        self.lbl_records_count.setFixedHeight(token.sp(24))
        # 卡片换肤由 ThemeRegistry 遍历触发，这里只负责表格列宽与内容重排
        self.tree.setColumnWidth(0, token.sp(130))
        self.tree.setColumnWidth(2, token.sp(64))
        self.tree.setColumnWidth(3, token.sp(110))
        self.tree.setColumnWidth(4, token.sp(84))
        self.tree.setColumnWidth(5, token.sp(76))
        self.tree.setColumnWidth(6, token.sp(92))
        self.agent_tree.setColumnWidth(1, token.sp(64))
        self.agent_tree.setColumnWidth(2, token.sp(120))
        self.agent_tree.setColumnWidth(3, token.sp(110))
        self.agent_tree.setColumnWidth(4, token.sp(80))
        self.week_tree.setColumnWidth(1, token.sp(64))
        self.week_tree.setColumnWidth(2, token.sp(120))
        self.week_tree.setColumnWidth(3, token.sp(110))
        self.week_tree.setColumnWidth(4, token.sp(100))
        self.refresh()

    def retranslate_dynamic(self) -> None:
        """语言切换后按当前语言重算筛选条、统计、建议与三张表格。"""
        for index, (_key, label) in enumerate(SCOPE_FILTERS):
            self.combo_source.setItemText(index, i18n.tr(label))
        self.refresh()

    def refresh(self) -> None:
        token = tk.current()
        records_all: List[Dict] = [
            record for record in self.config.history() if isinstance(record, dict)
        ]
        records_scoped = [record for record in records_all if self._in_range(record)]
        # 过滤目标被清空后（例如一键清空历史）自动退出过滤，避免停在空白页
        if self._agent_filter is not None and not any(
            self._matches_filter(record) for record in records_all
        ):
            self._agent_filter = None
        if self._week_filter is not None and not any(
            self._matches_week(record) for record in records_all
        ):
            self._week_filter = None
        self._update_filter_bar(records_scoped)
        filtered = (
            self._agent_filter is not None
            or self._week_filter is not None
            or self._source_filter != "all"
        )
        # 「按 Agent / 按周」汇总与导出、筛选提示统一使用 records：
        records = (
            [record for record in records_scoped if self._matches_filter(record)]
            if filtered
            else records_scoped
        )
        self._visible_records = records
        visible = bool(records)
        self.view_stack.setVisible(visible)
        self.empty.setVisible(not visible)
        if not visible:
            self._set_empty_text(records_all, records_scoped)
        self.btn_clear.setEnabled(bool(records_all))
        hint = self._range_text(len(records_scoped))
        if self._source_filter != "all":
            hint += i18n.tr(
                "；明细只看「{source}」（{n} 条）",
                source=i18n.translate_text(scope_label(self._source_filter)),
                n=len(records),
            )
        self.range_hint.setText(hint)
        self.lbl_records_count.setText(i18n.tr("{n} 条", n=len(records)))

        total_freed = sum(_safe_float(record.get("freed", 0)) for record in records_scoped)
        count = len(records_scoped)
        self.stat_count.set_value(str(count))
        total_value, total_unit = _split_mb(total_freed)
        self.stat_freed.set_value(total_value, total_unit, "accent" if total_freed > 0 else "text")
        average = total_freed / count if count else 0.0
        self.stat_avg.set_value(f"{average:.0f}", "MB")

        # ---- 清理建议（只在有回读样本且回弹偏高时出现） ----
        items = build_advice(records_scoped)
        self.advice_card.setVisible(bool(items))
        if items:
            self.lbl_advice_count.setText(i18n.tr("{n} 个 Agent 回弹偏高", n=len(items)))
            quality = evaluate_advice(records_scoped)
            skip_metrics = build_skip_metrics(records_scoped, self.config.cleanup_skip_ids())
            self.lbl_advice_quality.setText(
                i18n.tr(
                    "误报检查：最近一次已有效 {recent}/{total}（{pct}%） · 跳过建议采纳 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次带回读）",
                    recent=quality.recent_effective,
                    total=quality.advised,
                    pct=f"{quality.false_positive_pct:.0f}",
                    adopted=skip_metrics.adopted,
                    recommended=skip_metrics.recommended,
                    adoption=skip_metrics.adoption_text,
                    effective=skip_metrics.effective_text,
                    settled=skip_metrics.cleanup_count,
                )
            )
            self.lbl_advice_quality.setToolTip(
                i18n.tr(
                    "建议按多轮 60 秒回读的平均有效率判断；若被建议的 Agent 最近一次回读已 ≥70% 有效，记为一次可能误报。该指标仅用于评估建议质量，不会自动撤销建议或已设置的动作。跳过建议采纳率只统计「清了也白清」（平均回落 < 40%）的建议；清理有效率为全部带回读记录的实测回落 / 报告释放。"
                )
            )
            self._render_advice(items[:3])
        else:
            self.lbl_advice_quality.setText("")
            self._clear_advice_rows()

        # ---- 代价趋势 ----
        points = cost_series(records_scoped)
        self.trend.set_series(points)
        faults_list = [faults for faults, _io in points]
        io_list = [io_mb for _faults, io_mb in points]
        avg_faults = sum(faults_list) / len(faults_list) if faults_list else 0.0
        peak_faults = max(faults_list) if faults_list else 0.0
        avg_io = sum(io_list) / len(io_list) if io_list else 0.0
        self.stat_trend_avg.set_value(_compact(avg_faults))
        self.stat_trend_peak.set_value(_compact(peak_faults))
        self.stat_trend_io.set_value(f"{avg_io:.1f}")

        self.tree.clear()
        for record in records:
            item = QTreeWidgetItem()
            timestamp = _safe_float(record.get("ts", 0))
            item.setText(0, _fmt_timestamp(timestamp))
            item.setText(1, display_scope(record.get("scope", "清理")))
            # 进程列显示实际清理数，请求数放进提示里，避免"点了 1 个进程却显示 5"的困惑
            cleaned = record.get("cleaned")
            requested = record.get("pids", 0)
            item.setText(2, str(cleaned if cleaned is not None else requested))
            freed = _safe_float(record.get("freed", 0))
            freed_value, freed_unit = _split_mb(freed)
            item.setText(3, f"{freed_value} {freed_unit}")
            faults, io_mb = _cost_pair(record)
            item.setText(4, f"{_compact(faults)}" if (faults or io_mb) else "—")
            item.setText(5, str(record.get("level", "L1")))
            settle = record.get("settle") if isinstance(record.get("settle"), dict) else None
            dropped = 0.0
            if settle:
                dropped = _safe_float(settle.get("dropped_mb", 0))
                item.setText(6, f"{dropped:.0f} MB")
            else:
                item.setText(6, "—")
            cleaned_count = cleaned if cleaned is not None else requested
            tip = (
                i18n.tr(
                    "请求 {requested} 个进程 · 清理 {cleaned} 个 · 跳过 {skipped} 个",
                    requested=requested,
                    cleaned=cleaned_count,
                    skipped=record.get("skipped", 0),
                )
                + "\n"
                + i18n.tr(
                    "工作集 {rss} MB · 缓存 {cache} MB",
                    rss=record.get("reclaimed", 0),
                    cache=record.get("cache", 0),
                )
                + "\n"
                + i18n.tr(
                    "系统动作：{action}",
                    action=i18n.translate_text(str(record.get("system") or "无")),
                )
            )
            if settle:
                reported = _safe_float(settle.get("freed_mb", 0))
                rebound = _safe_float(settle.get("rebound_mb", 0))
                settle_line = i18n.tr(
                    "60 秒回读：实测回落 {dropped:.0f} MB（报告 {reported:.0f} MB",
                    dropped=dropped,
                    reported=reported,
                )
                if rebound > 0:
                    settle_line += i18n.tr("，回弹 {rebound:.0f} MB", rebound=rebound)
                tip += "\n" + settle_line + "）"
                breakdown = breakdown_text(build_outcome(record))
                if breakdown:
                    tip += f"\n{breakdown}"
            # v0.4.1 起记录里带代价（缺页 / 磁盘读写），旧记录没有这些字段就不显示
            cost = self._cost_text(record)
            if cost:
                tip += f"\n{cost}"
            item.setToolTip(0, escape_qt_text(tip))
            item.setToolTip(1, escape_qt_text(tip))
            item.setToolTip(4, escape_qt_text(tip))

            item.setFont(0, token.font(11, 400, mono=True))
            item.setForeground(0, QColor(token.text_dim))
            item.setFont(1, token.font(12, 600))
            item.setForeground(1, QColor(token.text))
            item.setFont(2, token.font(11, 400, mono=True))
            item.setForeground(2, QColor(token.text_dim))
            item.setFont(3, token.font(12, 700, mono=True))
            item.setForeground(3, QColor(token.spot_text if freed > 0 else token.text_faint))
            item.setFont(4, token.font(10, 400, mono=True))
            item.setForeground(4, QColor(token.text_dim if faults else token.text_faint))
            item.setFont(5, token.font(10, 500, mono=True))
            item.setForeground(5, QColor(token.text_faint))
            item.setFont(6, token.font(11, 600 if settle else 400, mono=True))
            item.setForeground(
                6, QColor(token.text if settle and dropped > 0 else token.text_faint)
            )
            item.setToolTip(
                6,
                escape_qt_text(
                    i18n.tr("清理 60 秒后自动复扫：实际比清理前少了多少（含自然退出）")
                    + "\n"
                    + i18n.tr(
                        "实测回落 {dropped:.0f} MB" if settle else "这条没有回读结果",
                        dropped=dropped,
                    )
                ),
            )
            for column in (2, 3, 4, 6):
                item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            for column in range(7):
                item.setSizeHint(column, QSize(0, token.sp(40)))
            self.tree.addTopLevelItem(item)

        self._fill_agents(records)
        self._fill_weeks(records)

    # ------------------------------------------------------------------
    # 清理建议：结论 + 可执行动作
    # ------------------------------------------------------------------
    def _clear_advice_rows(self) -> None:
        while self.advice_rows.count():
            entry = self.advice_rows.takeAt(0)
            if entry is None:
                break
            widget = entry.widget()
            if widget is not None:
                widget.deleteLater()
        self._advice_labels.clear()
        self._advice_hints.clear()

    def _render_advice(self, items: List[Advice]) -> None:
        """AP76：建议卡给出可解释依据 + 需确认、可撤销的跳过 / 省内存动作。"""
        self._clear_advice_rows()
        token = tk.current()
        colors = {LEVEL_HOT: token.danger, "warm": token.warning}
        eco_supported, eco_reason = eco.is_supported()
        eco_enabled = bool(self.config.get("eco.enabled", False))
        try:
            eco_counts = eco.count_by_rule(self.config.eco_store.entries())
        except Exception:
            eco_counts = {}
        for item in items:
            row_widget = QWidget()
            row_widget.setObjectName("AdviceRow")
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(token.sp(12), token.sp(8), token.sp(10), token.sp(8))
            row.setSpacing(token.sp(8))

            text_col = QVBoxLayout()
            text_col.setSpacing(token.sp(2))
            label = QLabel()
            label.setWordWrap(True)
            label.setTextFormat(Qt.RichText)
            label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            label.setText(
                f'<span style="color:{html.escape(str(colors.get(item.level, token.text_dim)))};">●</span> '
                f'<span style="color:{html.escape(str(token.text_dim))};">{html.escape(i18n.translate_text(item.text))}</span>'
            )
            text_col.addWidget(label)
            hint = QLabel(item.explain_text)
            hint.setWordWrap(True)
            hint.setTextFormat(Qt.PlainText)
            hint.setObjectName("Hint")
            text_col.addWidget(hint)
            self._advice_hints.append(hint)
            row.addLayout(text_col, 1)

            buttons_col = QVBoxLayout()
            buttons_col.setSpacing(token.sp(4))

            skipped = self.config.is_cleanup_skipped(item.rule_id)
            skip_button = QPushButton(i18n.tr("恢复一键优化" if skipped else "一键优化跳过"))
            skip_button.setObjectName("RowPillAccent" if not skipped else "RowPill")
            skip_button.setCursor(Qt.PointingHandCursor)
            skip_button.setFixedHeight(token.sp(26))
            skip_button.setEnabled(bool(item.rule_id))
            skip_tip = i18n.tr("一键优化会跳过该 Agent；手动勾选清理仍然生效")
            if skipped:
                skip_tip = i18n.tr("该 Agent 已在一键优化跳过名单中，点此恢复")
                until = self.config.cleanup_skip_until(item.rule_id)
                if until is not None:
                    expire = time.strftime("%Y-%m-%d %H:%M", time.localtime(until))
                    skip_tip = i18n.tr("该 Agent 已限时跳过至 {when}，点此立即恢复", when=expire)
            skip_button.setToolTip(escape_qt_text(skip_tip))
            if skipped:
                skip_button.clicked.connect(
                    lambda _checked=False, rule_id=item.rule_id: self._toggle_cleanup_skip(
                        rule_id, False
                    )
                )
            else:
                skip_button.clicked.connect(
                    lambda _checked=False, advice=item: self._confirm_cleanup_skip(advice)
                )
            buttons_col.addWidget(skip_button)

            if not skipped:
                temp_button = QPushButton(i18n.tr("限时跳过 7 天"))
                temp_button.setObjectName("RowPill")
                temp_button.setCursor(Qt.PointingHandCursor)
                temp_button.setFixedHeight(token.sp(26))
                temp_button.setEnabled(bool(item.rule_id))
                temp_button.setToolTip(
                    i18n.tr(
                        "7 天后自动恢复一键优化，无需手动撤销；到期前仍可随时点「恢复一键优化」"
                    )
                )
                temp_button.clicked.connect(
                    lambda _checked=False, advice=item: self._confirm_temporary_skip(advice, 7)
                )
                buttons_col.addWidget(temp_button)

            applied_count = int(eco_counts.get(item.rule_id, 0) or 0)
            eco_button = QPushButton(
                i18n.tr("恢复默认调度" if applied_count > 0 else "开启省内存模式")
            )
            eco_button.setObjectName("RowPill" if applied_count > 0 else "RowPillAccent")
            eco_button.setCursor(Qt.PointingHandCursor)
            eco_button.setFixedHeight(token.sp(26))
            eco_button.setEnabled(bool(item.rule_id) and (applied_count > 0 or eco_supported))
            if applied_count > 0:
                eco_tip = i18n.tr(
                    "该 Agent 已有 {n} 个进程处于省内存模式；点此恢复默认调度（可撤销）",
                    n=applied_count,
                )
            elif not eco_supported:
                eco_tip = eco_reason
            elif not eco_enabled:
                eco_tip = i18n.tr(
                    "省内存模式（实验）未开启：请先到 设置 → 清理策略 打开；它只减少调度机会，不减少内存占用"
                )
            else:
                eco_tip = i18n.tr(
                    "对当前运行进程开启省内存模式（实验）：只减少调度机会，不减少内存占用；可点此恢复默认调度"
                )
            eco_button.setToolTip(escape_qt_text(eco_tip))
            if applied_count > 0:
                eco_button.clicked.connect(
                    lambda _checked=False, rule_id=item.rule_id: self._restore_eco(rule_id)
                )
            else:
                eco_button.clicked.connect(
                    lambda _checked=False, advice=item: self._confirm_eco_apply(advice)
                )
            buttons_col.addWidget(eco_button)
            row.addLayout(buttons_col, 0)
            self.advice_rows.addWidget(row_widget)
            self._advice_labels.append(label)

    def _confirm_cleanup_skip(self, item: Advice) -> None:
        answer = QMessageBox.question(
            self,
            i18n.tr("确认加入一键优化跳过名单？"),
            escape_qt_text(
                i18n.tr(
                    "将把「{name}」加入一键优化跳过名单：定时与一键优化不再清理它，手动勾选清理仍然生效，可随时在建议卡点击「恢复一键优化」撤销。\n\n{evidence}",
                    name=item.name,
                    evidence=item.explain_text,
                )
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self._toggle_cleanup_skip(item.rule_id, True)

    def _confirm_temporary_skip(self, item: Advice, days: int = 7) -> None:
        """AP83：确认限时跳过；到期后由主窗口 / 设置页自动恢复，期间也可手动撤销。"""
        answer = QMessageBox.question(
            self,
            escape_qt_text(i18n.tr("确认限时跳过 {days} 天？", days=days)),
            escape_qt_text(
                i18n.tr(
                    "将把「{name}」限时加入一键优化跳过名单 {days} 天：到期后自动恢复，期间定时与一键优化不再清理它，手动勾选清理仍然生效，也可随时点「恢复一键优化」。\n\n{evidence}",
                    name=item.name,
                    days=days,
                    evidence=item.explain_text,
                )
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self._toggle_cleanup_skip(item.rule_id, True, days=days)

    def _confirm_eco_apply(self, item: Advice) -> None:
        if not bool(self.config.get("eco.enabled", False)):
            QMessageBox.information(
                self,
                i18n.tr("省内存模式未开启"),
                i18n.tr("请先到 设置 → 清理策略 打开「省内存模式（实验）」，再回来应用建议。"),
            )
            return
        answer = QMessageBox.question(
            self,
            i18n.tr("确认开启省内存模式？"),
            escape_qt_text(
                i18n.tr(
                    "将对「{name}」当前运行的进程开启省内存模式（实验）：只减少调度机会，不减少内存占用；可在建议卡点击「恢复默认调度」撤销。\n\n{evidence}",
                    name=item.name,
                    evidence=item.explain_text,
                )
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.ecoApplyRequested.emit(item.rule_id)
            self.refresh()

    def _restore_eco(self, rule_id: str) -> None:
        self.ecoRestoreRequested.emit(rule_id)
        self.refresh()

    @property
    def advice_text(self) -> str:
        """当前建议卡的纯文本（含可解释依据），便于测试与无障碍复制。"""
        lines: List[str] = []
        for index, label in enumerate(self._advice_labels):
            lines.append(label.text())
            if index < len(self._advice_hints):
                lines.append(self._advice_hints[index].text())
        return "\n".join(lines)

    def _toggle_cleanup_skip(
        self, rule_id: str, skipped: bool, days: Optional[float] = None
    ) -> None:
        rule = self.config.get_rule(rule_id)
        name = str(rule.get("name") or rule_id) if rule else rule_id
        if not self.config.set_cleanup_skip(rule_id, skipped, days=days):
            self.statusMessage.emit(f"「{name}」跳过名单保存失败，请稍后重试")
            return
        if skipped and days is not None:
            self.statusMessage.emit(
                i18n.tr(
                    "「{name}」已限时跳过 {days} 天，到期自动恢复",
                    name=name,
                    days=f"{days:g}",
                )
            )
        else:
            action = "已加入" if skipped else "已移出"
            self.statusMessage.emit(f"「{name}」{action}一键优化跳过名单")
        self.refresh()
        self.cleanupSkipChanged.emit()

    # ------------------------------------------------------------------
    # 时间范围
    # ------------------------------------------------------------------
    def _on_range_changed(self, index: int) -> None:
        if 0 <= index < len(RANGE_ITEMS):
            self._range_days = RANGE_ITEMS[index][1]
            self.refresh()

    def _in_range(self, record: Dict) -> bool:
        if self._range_days is None:
            return True
        timestamp = _safe_float(record.get("ts", 0))
        return timestamp >= time.time() - self._range_days * 86400

    def _range_text(self, count: int) -> str:
        if self._range_days is None:
            return i18n.tr("统计范围：全部记录 · {count} 次", count=count)
        return i18n.tr(
            "统计范围：最近 {days} 天 · {count} 次",
            days=self._range_days,
            count=count,
        )

    def _set_empty_text(self, records_all: List[Dict], records_scoped: List[Dict]) -> None:
        if not records_all:
            self.empty.set_text(
                i18n.tr("还没有清理记录"),
                i18n.tr("在控制台执行一次清理后，这里会记录时间、范围与释放量"),
            )
        elif not records_scoped:
            self.empty.set_text(
                i18n.tr("最近 {days} 天没有清理记录", days=self._range_days),
                i18n.tr("切换到「全部」可以查看更早的记录"),
            )
        elif self._week_filter is not None:
            self.empty.set_text(
                i18n.tr("{label} 没有清理记录", label=self._week_filter[2]),
                i18n.tr("点上方「显示全部」退出这一周，或切换时间范围"),
            )
        elif self._source_filter != "all":
            self.empty.set_text(
                i18n.tr("没有「{source}」的记录", source=scope_label(self._source_filter)),
                i18n.tr("换一个来源，或在右上角切回「全部来源」"),
            )
        elif self._agent_filter is not None:
            self.empty.set_text(
                i18n.tr("这个范围没有 {name} 的记录", name=self._agent_filter[1]),
                i18n.tr("点上方「显示全部」退出 Agent 筛选，或切换时间范围"),
            )
        else:
            self.empty.set_text(
                i18n.tr("没有可显示的记录"),
                i18n.tr("调整时间范围或筛选条件后再看"),
            )

    def _fill_agents(self, records: List[Dict]) -> None:
        """「按 Agent」视图：谁最费、几次、平均多少、占总量多少。"""
        token = tk.current()
        totals = agent_totals(records)
        total_mb = sum(entry["mb"] for entry in totals)
        self.agent_tree.clear()
        for entry in totals:
            item = QTreeWidgetItem()
            item.setText(0, str(entry["name"]))
            item.setData(0, Qt.UserRole, entry["id"])
            item.setText(1, str(entry["count"]))
            value, unit = _split_mb(entry["mb"])
            item.setText(2, f"{value} {unit}")
            count = int(entry["count"]) or 1
            avg_value, avg_unit = _split_mb(entry["mb"] / count)
            item.setText(3, f"{avg_value} {avg_unit}")
            share = (entry["mb"] / total_mb * 100) if total_mb else 0.0
            item.setText(4, f"{share:.0f}%")
            item.setToolTip(
                0,
                escape_qt_text(
                    i18n.tr(
                        "{name}：清理 {count} 次、{procs} 个进程\n累计释放 {mb:.1f} MB，平均每次 {avg:.1f} MB",
                        name=entry["name"],
                        count=entry["count"],
                        procs=entry["procs"],
                        mb=entry["mb"],
                        avg=entry["mb"] / count,
                    )
                ),
            )
            item.setFont(0, token.font(12, 600))
            item.setForeground(0, QColor(token.text))
            for column in (1, 2, 3, 4):
                item.setFont(column, token.font(11, 500, mono=True))
                item.setForeground(column, QColor(token.text_dim))
                item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            item.setForeground(2, QColor(token.spot_text if entry["mb"] > 0 else token.text_faint))
            for column in range(5):
                item.setSizeHint(column, QSize(0, token.sp(38)))
            self.agent_tree.addTopLevelItem(item)

        detailed = records_with_agents(records)
        if not records:
            message = i18n.tr("执行一次清理后，这里会按 Agent 汇总释放量")
        else:
            total_value, total_unit = _split_mb(total_mb)
            range_prefix = i18n.tr("最近 {n} 天：", n=self._range_days) if self._range_days else ""
            base = i18n.tr(
                "{prefix}{n} 次清理带 Agent 明细，合计 {value} {unit}；「次数」指出现在几次清理里（同次多进程只算一次），占比按本表合计计算。",
                prefix=range_prefix,
                n=detailed,
                value=total_value,
                unit=total_unit,
            )
            if detailed == 0:
                message = i18n.tr("这些记录都早于 v0.4.9，没有 Agent 明细；下次清理起开始记录。")
            elif detailed < len(records):
                message = base + i18n.tr(
                    " 另有 {n} 次旧记录没有明细，未计入。", n=len(records) - detailed
                )
            else:
                message = base + i18n.tr(" 双击某行可在「时间序」里只看该 Agent。")
        self.agent_hint.setText(message)

    def _fill_weeks(self, records: List[Dict]) -> None:
        """「按周」视图：把逐条记录压成自然周，回答长期在变好还是变差。"""
        token = tk.current()
        weeks = weekly_totals(records)
        self.week_tree.clear()

        for entry in weeks:
            item = QTreeWidgetItem()
            item.setText(0, str(entry["label"]))
            item.setText(1, str(entry["count"]))
            value, unit = _split_mb(entry["mb"])
            item.setText(2, f"{value} {unit}")
            avg_value, avg_unit = _split_mb(entry["avg_mb"])
            item.setText(3, f"{avg_value} {avg_unit}")
            faults_avg = float(entry["faults_avg"])
            io_avg = float(entry["io_avg"])
            item.setText(
                4,
                i18n.tr("{value} 次", value=_compact(faults_avg))
                if (faults_avg or io_avg)
                else "—",
            )

            lines = [
                i18n.tr("{range} · {n} 次清理", range=entry["range_text"], n=entry["count"]),
                i18n.tr(
                    "释放 {mb:.1f} MB，平均每次 {avg:.1f} MB",
                    mb=entry["mb"],
                    avg=entry["avg_mb"],
                ),
            ]
            if faults_avg or io_avg:
                lines.append(
                    i18n.tr(
                        "平均代价：缺页 {faults:.0f} 次 · 磁盘读写 {io:.1f} MB",
                        faults=faults_avg,
                        io=io_avg,
                    )
                )
            if entry["agents"]:
                top = entry["agents"][:3]
                lines.append(
                    i18n.tr(
                        "主要 Agent：{names}",
                        names=i18n.join_list(f"{row['name']} {row['mb']:.0f} MB" for row in top),
                    )
                )
            tip = "\n".join(lines)
            week_tip = tip + "\n" + i18n.tr("双击这一周：只看这几天的明细")
            item.setData(0, Qt.UserRole, (entry["start_text"], entry["end_text"], entry["label"]))
            item.setToolTip(0, escape_qt_text(week_tip))
            item.setToolTip(4, escape_qt_text(week_tip))

            item.setFont(0, token.font(12, 600 if entry["is_current"] else 500))
            item.setForeground(0, QColor(token.spot_text if entry["is_current"] else token.text))
            for column in (1, 2, 3, 4):
                item.setFont(column, token.font(11, 500, mono=True))
                item.setForeground(column, QColor(token.text_dim))
                item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            item.setForeground(2, QColor(token.spot_text if entry["mb"] > 0 else token.text_faint))
            for column in range(5):
                item.setSizeHint(column, QSize(0, token.sp(38)))
            self.week_tree.addTopLevelItem(item)

        if not weeks:
            self.week_hint.setText(i18n.tr("当前范围没有可汇总的清理记录。"))
            return
        current = next((entry for entry in weeks if entry["is_current"]), None)
        previous = next((entry for entry in weeks if entry["is_previous"]), None)
        current_count = int(current["count"]) if current else 0
        current_mb = float(current["mb"]) if current else 0.0
        value, unit = _split_mb(current_mb)
        prefix_parts = []
        if self._agent_filter:
            prefix_parts.append(self._agent_filter[1])
        if self._week_filter:
            prefix_parts.append(self._week_filter[2])
        prefix = i18n.tr("仅看 {items}：", items=" · ".join(prefix_parts)) if prefix_parts else ""
        if current:
            hint = prefix + i18n.tr(
                "本周 {count} 次，释放 {value} {unit}",
                count=current_count,
                value=value,
                unit=unit,
            )
        else:
            hint = prefix + i18n.tr("本周还没有清理记录")

        if previous:
            delta_mb = current_mb - float(previous["mb"])
            delta_count = current_count - int(previous["count"])
            if abs(delta_mb) < 0.5 and delta_count == 0:
                change = i18n.tr("与上周持平")
            else:
                change_mb, change_unit = _split_mb(abs(delta_mb))
                sign = "+" if delta_mb > 0 else "-"
                change = i18n.tr(
                    "较上周 {sign}{value} {unit}", sign=sign, value=change_mb, unit=change_unit
                )
                if delta_count:
                    change += i18n.tr("、{delta:+d} 次", delta=delta_count)
            hint += i18n.tr("；{change}", change=change)
        elif current:
            hint += i18n.tr("；上周没有记录，暂无可比数据")

        if len(weeks) > 1:
            peak = max(weeks, key=lambda entry: entry["mb"])
            peak_value, peak_unit = _split_mb(float(peak["mb"]))
            hint += i18n.tr(
                "；当前范围共 {n} 个自然周，最高为 {label} {value} {unit}。",
                n=len(weeks),
                label=peak["label"],
                value=peak_value,
                unit=peak_unit,
            )
        else:
            hint += i18n.tr("；当前范围只有这 1 个自然周。")
        self.week_hint.setText(hint + i18n.tr(" 周从周一开始计；双击某周可看明细。"))

    def _on_view_changed(self, index: int) -> None:
        if 0 <= index < self.view_stack.count():
            self.view_stack.setCurrentIndex(index)
        if index == 2:
            self.btn_export.setToolTip(i18n.tr("导出按周汇总 CSV（跟随时间范围与 Agent 筛选）"))
        elif index == 1:
            self.btn_export.setToolTip(
                i18n.tr("导出当前筛选下的明细记录（按 Agent 汇总不带入 CSV）")
            )
        else:
            self.btn_export.setToolTip(
                i18n.tr("导出当前筛选下的明细记录（跟随时间范围与 Agent 筛选）")
            )

    # ------------------------------------------------------------------
    # 按 Agent 下钻：从汇总行跳回时间序，只看这个 Agent 参与过的清理
    # ------------------------------------------------------------------
    def filter_week(self, start_text: str, end_text: str, label: str) -> None:
        """从「按周」双击进来：时间序只看这一周，可与 Agent 筛选叠加。"""
        self._week_filter = (str(start_text), str(end_text), label)
        self.seg_view.setCurrentIndex(0, animate=False)
        self._on_view_changed(0)
        self.refresh()

    def _on_week_activated(self, item: QTreeWidgetItem) -> None:
        payload = item.data(0, Qt.UserRole)
        if isinstance(payload, (tuple, list)) and len(payload) == 3:
            self.filter_week(str(payload[0]), str(payload[1]), str(payload[2]))

    def filter_agent(self, rule_id: str, name: str) -> None:
        self._agent_filter = (rule_id, name)
        self.seg_view.setCurrentIndex(0, animate=False)
        self._on_view_changed(0)
        self.refresh()

    def clear_agent_filter(self) -> None:
        if self._agent_filter is None and self._week_filter is None:
            return
        self._agent_filter = None
        self._week_filter = None
        self.refresh()

    def set_source_filter(self, kind: str) -> None:
        """按来源筛选明细；`all` 恢复全部。供测试与将来的快捷入口调用。"""
        target = kind if kind in dict(SCOPE_FILTERS) else "all"
        index = next(
            (
                i
                for i in range(self.combo_source.count())
                if self.combo_source.itemData(i) == target
            ),
            0,
        )
        if self.combo_source.currentIndex() == index:
            self._source_filter = target
            self.refresh()
        else:
            self.combo_source.setCurrentIndex(index)

    def _on_source_changed(self, index: int) -> None:
        kind = self.combo_source.itemData(index)
        self._source_filter = str(kind or "all")
        self.refresh()

    def _matches_week(self, record: Dict) -> bool:
        if self._week_filter is None:
            return True
        timestamp = _safe_float(record.get("ts", 0))
        start_text, end_text, _label = self._week_filter
        try:
            day = datetime.fromtimestamp(timestamp).date()
            start = date.fromisoformat(start_text)
            end = date.fromisoformat(end_text)
        except (OSError, ValueError, OverflowError):
            return False
        return start <= day <= end

    def _matches_source(self, record: Dict) -> bool:
        if self._source_filter == "all":
            return True
        return classify_scope(record.get("scope")) == self._source_filter

    def _matches_filter(self, record: Dict) -> bool:
        if not self._matches_week(record):
            return False
        if not self._matches_source(record):
            return False
        if self._agent_filter is None:
            return True
        rule_id = self._agent_filter[0]
        entries = record.get("agents")
        if not isinstance(entries, list):
            return False
        return any(
            isinstance(entry, dict)
            and entry.get("id") == rule_id
            and _safe_float(entry.get("mb", 0)) > 0
            for entry in entries
        )

    def _update_filter_bar(self, records: List[Dict]) -> None:
        if self._agent_filter is None and self._week_filter is None:
            self.filter_bar.setVisible(False)
            return
        parts: List[str] = []
        if self._agent_filter is not None:
            parts.append(self._agent_filter[1])
        if self._week_filter is not None:
            parts.append(self._week_filter[2])
        hits = [record for record in records if self._matches_filter(record)]
        freed = sum(_safe_float(record.get("freed", 0)) for record in hits)
        value, unit = _split_mb(freed)
        scope_note = i18n.tr("当前时间范围") if self._range_days else i18n.tr("全部记录")
        # 释放量是「整次清理」的口径（含同次的其他 Agent），不能说成这个 Agent 的功劳
        self.filter_label.setText(
            i18n.tr(
                "仅看 {items}：涉及 {n} 次清理，整次合计释放 {value} {unit}（含同次其他 Agent；下方总览按{scope}统计）",
                items=" · ".join(parts),
                n=len(hits),
                value=value,
                unit=unit,
                scope=scope_note,
            )
        )
        self.filter_bar.setVisible(True)

    def _on_agent_activated(self, item: QTreeWidgetItem) -> None:
        rule_id = item.data(0, Qt.UserRole)
        if rule_id:
            self.filter_agent(str(rule_id), item.text(0))

    @staticmethod
    def _cost_text(record: dict) -> str:
        """把代价字段拼成一行；旧记录（没有这些键）返回空串。"""
        refaults = _safe_int(record.get("refaults", 0))
        read_mb = _safe_float(record.get("io_read", 0))
        write_mb = _safe_float(record.get("io_write", 0))
        if not (refaults or read_mb or write_mb):
            return ""
        return i18n.tr(
            "代价：缺页 {refaults} 次 · 磁盘读写 {read:.1f}/{write:.1f} MB",
            refaults=refaults,
            read=read_mb,
            write=write_mb,
        )

    def _on_export(self) -> None:
        records = self._visible_records
        weekly = self.seg_view.currentIndex() == 2
        weeks = weekly_totals(records) if weekly else []
        if weekly and not weeks:
            QMessageBox.information(
                self,
                i18n.tr("导出周报"),
                i18n.tr("当前筛选下没有可导出的自然周；切换时间范围后再试。"),
            )
            return
        if not weekly and not records:
            QMessageBox.information(
                self,
                i18n.tr("导出 CSV"),
                i18n.tr("当前筛选下没有可导出的明细记录；切换时间范围或点「显示全部」后再试。"),
            )
            return

        stamp = time.strftime("%Y%m%d-%H%M", time.localtime())
        if weekly:
            default_name = f"RamC-weekly-{stamp}.csv"
            caption = i18n.tr("导出按周汇总")
        else:
            default_name = f"RamC-history-{stamp}.csv"
            caption = i18n.tr("导出清理历史")
        path, _filter = QFileDialog.getSaveFileName(
            self, caption, default_name, i18n.tr("CSV 文件 (*.csv)")
        )
        if not path:
            return
        try:
            if weekly:
                header, rows = weekly_export_rows(weeks)
                saved = str(write_csv_rows(Path(path), header, rows))
                summary = i18n.tr("{n} 个自然周的汇总", n=len(weeks))
            else:
                saved = self.config.export_history_csv(path, records)
                summary = i18n.tr("{n} 条明细记录", n=len(records))
        except OSError as exc:
            QMessageBox.warning(
                self,
                i18n.tr("导出失败"),
                escape_qt_text(
                    with_next_step(i18n.tr("写文件失败：{exc}", exc=exc), "history_export_failed")
                ),
            )
            return
        self.exported.emit(saved)
        QMessageBox.information(
            self,
            i18n.tr("导出完成"),
            escape_qt_text(i18n.tr("已导出{summary}到：\n{saved}", summary=summary, saved=saved)),
        )

    def _on_clear(self) -> None:
        if not self.config.history():
            return
        if (
            QMessageBox.question(
                self,
                i18n.tr("确认清空"),
                i18n.tr("确定清空全部清理历史？此操作不可撤销（配置与规则不受影响）。"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if not self.config.clear_history():
            QMessageBox.warning(
                self,
                i18n.tr("清空失败"),
                with_next_step(i18n.tr("写入历史文件失败，记录仍然保留。"), "history_clear_failed"),
            )
            return
        self.refresh()
        self.cleared.emit()
