"""outcome.py - 控制台的「最近一次清理效果」对比卡与回弹曲线。"""

from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core import i18n
from ...core.outcome import (
    VERDICT_EMPTY,
    VERDICT_GOOD,
    VERDICT_PARTIAL,
    VERDICT_PENDING,
    VERDICT_REBOUND,
    Outcome,
    limited_skip_suggestion,
    skip_explanation,
)
from .base import Card, chip, t


def _verdict_label(outcome: Outcome) -> str:
    return i18n.tr(outcome.verdict_label) if outcome.verdict_label else ""


def _cost_text(outcome: Outcome) -> str:
    if not (outcome.refaults or outcome.io_mb):
        return i18n.tr("这次没有采样到缺页 / 磁盘代价")
    return i18n.tr(
        "代价：缺页 {refaults} 次 · 磁盘 {io} MB",
        refaults=f"{outcome.refaults:,}",
        io=f"{outcome.io_mb:.1f}",
    )


def _title_text(outcome: Outcome) -> str:
    if outcome.drop_pct is None:
        return i18n.tr("报告释放 {mb} MB", mb=f"{outcome.freed_mb:.0f}")
    return i18n.tr(
        "{freed} MB → {dropped} MB（{pct}% 留下）",
        freed=f"{outcome.freed_mb:.0f}",
        dropped=f"{outcome.dropped_mb:.0f}",
        pct=f"{outcome.drop_pct:.0f}",
    )


def breakdown_text(outcome: Outcome) -> str:
    """AP76 价值分解：有效回落 / 回填 / 代价 / 系统可用内存变化。"""
    if outcome.drop_pct is None:
        return ""
    if outcome.refaults or outcome.io_mb:
        cost = i18n.tr(
            "缺页 {n} 次 / 磁盘 {io} MB",
            n=f"{outcome.refaults:,}",
            io=f"{outcome.io_mb:.1f}",
        )
    else:
        cost = i18n.tr("未采样")
    if outcome.system_delta_mb is None:
        system = i18n.tr("未采样")
    else:
        before = outcome.system_avail_before_mb
        after = outcome.system_avail_after_mb
        delta = outcome.system_delta_mb
        delta_text = f"{delta:+.0f} MB"
        if before is not None and after is not None:
            system = i18n.tr(
                "{before} → {after} MB（{delta}）",
                before=f"{before:.0f}",
                after=f"{after:.0f}",
                delta=delta_text,
            )
        else:
            system = i18n.tr("变化 {delta}", delta=delta_text)
    return i18n.tr(
        "价值分解：有效回落 {eff} MB · 回填 {refill} MB · 代价 {cost} · 系统可用内存 {system}",
        eff=f"{outcome.dropped_mb:.0f}",
        refill=f"{outcome.refill_mb:.0f}",
        cost=cost,
        system=system,
    )


def _explain_text(outcome: Outcome) -> str:
    verdict = outcome.verdict
    if verdict == VERDICT_EMPTY:
        return i18n.translate_text(outcome.explanation)
    if verdict == VERDICT_PENDING:
        if outcome.drop_pct is None and outcome.freed_mb > 0:
            return i18n.tr(
                "已回收 {mb} MB，但还没有 60 秒回读结果；没有实测就不下「有效 / 回弹」的结论。",
                mb=f"{outcome.freed_mb:.0f}",
            )
        return i18n.translate_text(outcome.explanation)
    pct = outcome.drop_pct or 0.0
    extra = (
        i18n.tr("（回落超过报告值，含 Agent 自然退出）")
        if outcome.dropped_mb > outcome.freed_mb + 0.5
        else ""
    )
    rebound_note = i18n.tr(
        "回弹不是清理失败：应用重新工作时会把页面读回内存，这是 Windows 的正常行为；"
        "判断这次清理值不值，要看 60 秒后真正回落了多少。"
    )
    sep = "" if i18n.current_locale() == i18n.SOURCE_LOCALE else " "
    if verdict == VERDICT_GOOD:
        return (
            i18n.tr(
                "这次清理有效：60 秒后仍有 {pct}% 的释放量留在系统里{extra}。",
                pct=f"{pct:.0f}",
                extra=extra,
            )
            + sep
            + rebound_note
        )
    if verdict == VERDICT_PARTIAL:
        return (
            i18n.tr(
                "60 秒后约 {pct}% 的释放量保留下来，其余被应用重新取回{extra}。",
                pct=f"{pct:.0f}",
                extra=extra,
            )
            + sep
            + rebound_note
        )
    who = (
        i18n.tr("「{top}」", top=outcome.top_agent) if outcome.top_agent else i18n.tr("这些 Agent")
    )
    return (
        i18n.tr(
            "60 秒后只剩 {pct}% 的释放量，大部分被 {who} 重新取回{extra}。",
            pct=f"{pct:.0f}",
            who=who,
            extra=extra,
        )
        + sep
        + rebound_note
    )


def _suggest_text(outcome: Outcome) -> str:
    verdict = outcome.verdict
    if verdict == VERDICT_EMPTY:
        return i18n.translate_text(outcome.suggestion)
    if verdict == VERDICT_PENDING:
        if outcome.drop_pct is None and outcome.freed_mb > 0:
            return i18n.tr("回读完成后这里会自动更新；纯系统缓存清理不会安排回读。")
        return i18n.translate_text(outcome.suggestion)
    if verdict == VERDICT_GOOD:
        return i18n.tr("这次清理有效，可以继续按当前频率清理。")
    if verdict == VERDICT_PARTIAL:
        return i18n.tr("回弹明显：等 Agent 空闲时再清，或降低该 Agent 的清理频率。")
    who = (
        i18n.tr("「{top}」", top=outcome.top_agent) if outcome.top_agent else i18n.tr("这些 Agent")
    )
    return i18n.tr(
        "可把 {who} 加入「一键优化跳过名单」减少无效清理，或在告警卡上「稍后提醒」等它空闲。",
        who=who,
    )


class ReboundCurve(QWidget):
    """回弹率折线：纵轴 0–100%，横轴为最近若干次带回读的清理。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._points: List[Tuple[float, float]] = []
        self.setMinimumHeight(74)
        self.setMinimumWidth(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_points(self, points: List[Tuple[float, float]]) -> None:
        self._points = list(points)
        self.update()

    def clear(self) -> None:
        self._points = []
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(220, 74)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        token = t()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(4, 8, -4, -14)

        # 参考线：40% 与 70% 分档阈值
        for pct in (40.0, 70.0):
            y = rect.bottom() - rect.height() * pct / 100.0
            painter.setPen(QPen(QColor(token.border), 1, Qt.DashLine))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        if not self._points:
            painter.setPen(QColor(token.text_faint))
            painter.drawText(rect, Qt.AlignCenter, i18n.tr("暂无回读曲线"))
            painter.end()
            return

        count = len(self._points)
        coords: List[QPointF] = []
        for index, (_ts, pct) in enumerate(self._points):
            x = rect.left() if count == 1 else rect.left() + rect.width() * index / (count - 1)
            y = rect.bottom() - rect.height() * max(0.0, min(100.0, pct)) / 100.0
            coords.append(QPointF(x, y))

        line_color = QColor(token.spot)
        if count >= 2:
            path = QPainterPath(coords[0])
            for point in coords[1:]:
                path.lineTo(point)
            area = QPainterPath(path)
            area.lineTo(coords[-1].x(), rect.bottom())
            area.lineTo(coords[0].x(), rect.bottom())
            area.closeSubpath()
            gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
            soft = QColor(line_color)
            soft.setAlpha(60)
            gradient.setColorAt(0.0, soft)
            soft.setAlpha(8)
            gradient.setColorAt(1.0, soft)
            painter.fillPath(area, gradient)

            painter.setPen(QPen(line_color, 2))
            painter.drawPath(path)

        painter.setPen(Qt.NoPen)
        painter.setBrush(line_color)
        for index, point in enumerate(coords):
            if index == count - 1:
                painter.setBrush(
                    QColor(token.success if self._points[-1][1] >= 70 else token.warning)
                )
                painter.drawEllipse(point, 3.6, 3.6)
            else:
                painter.drawEllipse(point, 2.2, 2.2)

        painter.setPen(QColor(token.text_faint))
        font = token.font(10)
        painter.setFont(font)
        painter.drawText(
            QRectF(rect.left(), rect.bottom() + 2, 80, 14),
            Qt.AlignLeft,
            i18n.tr("早"),
        )
        painter.drawText(
            QRectF(rect.right() - 80, rect.bottom() + 2, 80, 14),
            Qt.AlignRight,
            i18n.tr("最近"),
        )
        painter.end()


class OutcomeCard(Card):
    """清理结果对比卡：报告 → 60 秒实测 → 回弹 + 结论 + 人话解释。"""

    skipRequested = Signal(str)  # beta0.0.9（AP157）：应用 rule_id，限时跳过 24 小时

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, spacing=10)
        token = t()
        self.setObjectName("Card")

        head = QHBoxLayout()
        head.setSpacing(token.sp(8))
        title = QLabel("最近一次清理效果")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self.chip_verdict = chip("等待回读", "accent")
        head.addWidget(self.chip_verdict)
        head.addStretch(1)
        self.lbl_caption = QLabel("")
        self.lbl_caption.setTextFormat(Qt.PlainText)
        self.lbl_caption.setObjectName("Hint")
        head.addWidget(self.lbl_caption)
        self.body.addLayout(head)

        row = QHBoxLayout()
        row.setSpacing(token.sp(18))
        stats = QVBoxLayout()
        stats.setSpacing(token.sp(6))
        self.lbl_title = QLabel("—")
        self.lbl_title.setTextFormat(Qt.PlainText)
        self.lbl_title.setObjectName("Mono")
        self.lbl_title.setFont(token.font(19, 600, mono=True))
        stats.addWidget(self.lbl_title)

        metric_row = QHBoxLayout()
        metric_row.setSpacing(token.sp(18))
        self.lbl_freed = self._metric(metric_row, "报告释放")
        self.lbl_dropped = self._metric(metric_row, "60 秒实测")
        self.lbl_rebound = self._metric(metric_row, "回弹")
        metric_row.addStretch(1)
        stats.addLayout(metric_row)
        self.lbl_cost = QLabel("")
        self.lbl_cost.setObjectName("Hint")
        stats.addWidget(self.lbl_cost)
        self.lbl_breakdown = QLabel("")
        self.lbl_breakdown.setTextFormat(Qt.PlainText)
        self.lbl_breakdown.setObjectName("Hint")
        self.lbl_breakdown.setWordWrap(True)
        stats.addWidget(self.lbl_breakdown)
        self.lbl_skip_reason = QLabel("")
        self.lbl_skip_reason.setTextFormat(Qt.PlainText)
        self.lbl_skip_reason.setObjectName("Hint")
        self.lbl_skip_reason.setWordWrap(True)
        stats.addWidget(self.lbl_skip_reason)
        row.addLayout(stats, 1)

        self.curve = ReboundCurve()
        row.addWidget(self.curve, 1)
        self.body.addLayout(row)

        self.lbl_explain = QLabel("")
        self.lbl_explain.setTextFormat(Qt.PlainText)
        self.lbl_explain.setObjectName("FieldDesc")
        self.lbl_explain.setWordWrap(True)
        self.body.addWidget(self.lbl_explain)

        self.lbl_suggest = QLabel("")
        self.lbl_suggest.setTextFormat(Qt.PlainText)
        self.lbl_suggest.setObjectName("Hint")
        self.lbl_suggest.setWordWrap(True)
        self.body.addWidget(self.lbl_suggest)
        self.btn_skip_limited = QPushButton("")
        self.btn_skip_limited.setObjectName("Ghost")
        self.btn_skip_limited.setCursor(Qt.PointingHandCursor)
        self.btn_skip_limited.clicked.connect(self._emit_skip)
        self.btn_skip_limited.setVisible(False)
        self.body.addWidget(self.btn_skip_limited)

        self._series: List[Tuple[float, float]] = []
        self._top_agent_id = ""
        self.set_outcome(None, [])

    def _metric(self, parent_layout: QHBoxLayout, caption: str) -> QLabel:
        token = t()
        box = QVBoxLayout()
        box.setSpacing(token.sp(2))
        value = QLabel("—")
        value.setObjectName("Mono")
        value.setFont(token.font(15, 600, mono=True))
        box.addWidget(value)
        label = QLabel(caption)
        label.setTextFormat(Qt.PlainText)
        label.setObjectName("Hint")
        box.addWidget(label)
        parent_layout.addLayout(box)
        return value

    def _emit_skip(self) -> None:
        if self._top_agent_id:
            self.skipRequested.emit(self._top_agent_id)

    def apply_theme(self) -> None:
        super().apply_theme()
        token = t()
        if hasattr(self, "lbl_title"):
            self.lbl_title.setFont(token.font(19, 600, mono=True))
            self.curve.update()

    def set_outcome(self, outcome: Optional[Outcome], series: List[Tuple[float, float]]) -> None:
        self._series = list(series)
        if outcome is None:
            self.setVisible(False)
            self.btn_skip_limited.setVisible(False)
            self._top_agent_id = ""
            return
        self.setVisible(True)
        self._top_agent_id = outcome.top_agent_id
        token = t()
        self.chip_verdict.setText(_verdict_label(outcome))
        level = {
            VERDICT_GOOD: "accent",
            VERDICT_PARTIAL: "warn",
            VERDICT_REBOUND: "warn",
        }.get(outcome.verdict, "dim")
        self.chip_verdict.setObjectName(
            "Chip" if level == "accent" else ("ChipWarn" if level == "warn" else "ChipDim")
        )
        style = self.chip_verdict.style()
        if style is not None:
            style.unpolish(self.chip_verdict)
            style.polish(self.chip_verdict)
        self.lbl_caption.setText(_cost_text(outcome))

        if outcome.drop_pct is None:
            self.lbl_freed.setText(f"{outcome.freed_mb:.0f} MB")
            self.lbl_dropped.setText("—")
            self.lbl_rebound.setText("—")
            self.lbl_rebound.setStyleSheet(f"color: {token.text_faint};")
        else:
            self.lbl_freed.setText(f"{outcome.freed_mb:.0f} MB")
            self.lbl_dropped.setText(f"{outcome.dropped_mb:.0f} MB")
            self.lbl_rebound.setText(f"{outcome.rebound_mb:.0f} MB")
            color = (
                token.success
                if outcome.verdict == VERDICT_GOOD
                else (token.warning if outcome.verdict == VERDICT_PARTIAL else token.danger)
            )
            if outcome.verdict == VERDICT_REBOUND:
                color = token.warning
            self.lbl_rebound.setStyleSheet(f"color: {color};")
        self.lbl_title.setText(_title_text(outcome))
        self.lbl_breakdown.setText(breakdown_text(outcome))
        reason = skip_explanation(outcome)
        self.lbl_skip_reason.setText(
            i18n.tr("为什么跳过：{reason}", reason=i18n.translate_text(reason)) if reason else ""
        )
        self.lbl_skip_reason.setVisible(bool(reason))
        self.lbl_explain.setText(_explain_text(outcome))
        self.lbl_suggest.setText(i18n.tr("下一步：{msg}", msg=_suggest_text(outcome)))
        skip_text = limited_skip_suggestion(outcome)
        self.btn_skip_limited.setText(i18n.translate_text(skip_text) if skip_text else "")
        self.btn_skip_limited.setVisible(bool(skip_text and outcome.top_agent_id))
        self.curve.set_points(self._series)
