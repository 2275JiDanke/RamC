
"""help_guides.py - 帮助页「关键流程 · 一步一图」面板（纯 Qt 控件）。"""

from __future__ import annotations

from typing import List, Optional, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import help_guides
from ..core.help_guides import GuideFlow, GuideStep
from ..resources.help_art import render_step_art
from . import tokens as tk
from .safe_text import escape_qt_text


def _plain_label(text: str = "", object_name: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    if object_name:
        label.setObjectName(object_name)
    return label


def _clear_layout(layout) -> None:
    """移除并立即脱离父控件，避免语言切换后旧文案残留到控件树。"""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        else:
            child = item.layout()
            if child is not None:
                _clear_layout(child)
                child.deleteLater()


class GuideFlowButton(QPushButton):
    """流程切换按钮：点击切换，左右方向键 / Home / End 也可切换。"""

    moveRequested = Signal(int)

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.flow_count = 0
        self.flow_index = 0
        self.setFocusPolicy(Qt.StrongFocus)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        key = event.key()
        if self.flow_count > 0 and key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            if key == Qt.Key_Home:
                target = 0
            elif key == Qt.Key_End:
                target = self.flow_count - 1
            elif key == Qt.Key_Left:
                target = (self.flow_index - 1) % self.flow_count
            else:
                target = (self.flow_index + 1) % self.flow_count
            self.moveRequested.emit(target)
            event.accept()
            return
        super().keyPressEvent(event)


class HelpGuidePanel(QFrame):
    """4 条关键流程 × 4 个步骤的「一步一图」面板。"""

    def __init__(self, tokens: tk.Tokens, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._flows: List[GuideFlow] = []
        self._current = 0
        self._locale = "zh-CN"
        self.setObjectName("GuidePanel")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(tokens.sp(20), tokens.sp(16), tokens.sp(20), tokens.sp(18))
        self.outer.setSpacing(tokens.sp(10))

        head = QHBoxLayout()
        head.setSpacing(tokens.sp(10))
        self.lbl_title = _plain_label("", "CardTitle")
        head.addWidget(self.lbl_title)
        self.lbl_hint = _plain_label("")
        self.lbl_hint.setObjectName("Hint")
        self.lbl_hint.setWordWrap(True)
        head.addWidget(self.lbl_hint, 1, Qt.AlignVCenter)
        self.outer.addLayout(head)

        self.flow_row = QHBoxLayout()
        self.flow_row.setSpacing(tokens.sp(8))
        self.outer.addLayout(self.flow_row)

        self.steps_row = QHBoxLayout()
        self.steps_row.setSpacing(tokens.sp(10))
        self.outer.addLayout(self.steps_row)

        self.flow_buttons: List[QPushButton] = []
        self.step_cards: List[QFrame] = []
        self.step_art_labels: List[QLabel] = []
        self.step_title_labels: List[QLabel] = []
        self.step_detail_labels: List[QLabel] = []

    # ---------- 数据 ----------
    @property
    def flows(self) -> Sequence[GuideFlow]:
        return tuple(self._flows)

    @property
    def current_flow_index(self) -> int:
        return self._current

    def set_flows(self, locale: str, tokens: tk.Tokens) -> None:
        """按当前语言与主题重建流程按钮与步骤插图。"""
        self._tokens = tokens
        self._locale = locale
        self._flows = list(help_guides.guide_flows(locale))
        text = help_guides.panel_text(locale)
        self.setAccessibleName(text["title"])
        self.lbl_title.setText(text["title"])
        self.lbl_hint.setText(text["hint"])
        self._current = min(self._current, max(0, len(self._flows) - 1))
        self._rebuild_flow_buttons()
        self._show_current_flow()

    def _rebuild_flow_buttons(self) -> None:
        _clear_layout(self.flow_row)
        self.flow_buttons = []
        count = len(self._flows)
        for index, flow in enumerate(self._flows):
            button = GuideFlowButton(flow.title)
            button.setObjectName("GuideFlow")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(escape_qt_text(flow.summary))
            button.setAccessibleDescription(flow.summary)
            button.flow_count = count
            button.flow_index = index
            button.clicked.connect(lambda _checked=False, i=index: self.select_flow(i))
            button.moveRequested.connect(self._focus_flow)
            self.flow_row.addWidget(button)
            self.flow_buttons.append(button)
        self.flow_row.addStretch(1)

    def _focus_flow(self, index: int) -> None:
        """方向键切换流程并把焦点留在新按钮上，形成完整键盘闭环。"""
        self.select_flow(index)
        if 0 <= index < len(self.flow_buttons):
            self.flow_buttons[index].setFocus(Qt.FocusReason.TabFocusReason)

    def select_flow(self, index: int) -> None:
        if not (0 <= index < len(self._flows)):
            return
        self._current = index
        self._show_current_flow()

    def _show_current_flow(self) -> None:
        for i, button in enumerate(self.flow_buttons):
            button.setChecked(i == self._current)
        _clear_layout(self.steps_row)
        self.step_cards = []
        self.step_art_labels = []
        self.step_title_labels = []
        self.step_detail_labels = []
        if not (0 <= self._current < len(self._flows)):
            return
        flow = self._flows[self._current]
        self.setAccessibleDescription(flow.summary)
        text = help_guides.panel_text(self._locale)
        for index, step in enumerate(flow.steps):
            card = self._build_step_card(index, step, text["step_label"])
            self.steps_row.addWidget(card, 1)

    def _build_step_card(self, index: int, step: GuideStep, art_label_template: str) -> QFrame:
        tokens = self._tokens
        card = QFrame()
        card.setObjectName("GuideStep")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setMinimumWidth(tokens.sp(190))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(tokens.sp(12), tokens.sp(10), tokens.sp(12), tokens.sp(12))
        layout.setSpacing(tokens.sp(6))

        image = QLabel()
        image.setTextFormat(Qt.PlainText)
        image.setAlignment(Qt.AlignCenter)
        pixmap = QPixmap.fromImage(render_step_art(step.art, tokens))
        scaled = pixmap.scaled(
            tokens.sp(232),
            tokens.sp(126),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        image.setPixmap(scaled)
        image.setFixedHeight(tokens.sp(128))
        image.setAccessibleName(
            f"{art_label_template.format(number=f'{index + 1:02d}')}: {step.title}"
        )
        image.setAccessibleDescription(step.detail)
        layout.addWidget(image)

        number = _plain_label(f"{index + 1:02d}", "GuideStepNumber")
        layout.addWidget(number)
        title = _plain_label(step.title, "CardTitle")
        title.setWordWrap(True)
        layout.addWidget(title)
        detail = _plain_label(step.detail)
        detail.setObjectName("FieldDesc")
        detail.setWordWrap(True)
        layout.addWidget(detail, 1)

        self.step_cards.append(card)
        self.step_art_labels.append(image)
        self.step_title_labels.append(title)
        self.step_detail_labels.append(detail)
        return card

    def apply_theme(self, tokens: Optional[tk.Tokens] = None) -> None:
        """主题 / 字号切换：允许主题注册表无参重放，也允许调用方显式传 token。"""
        token = tokens if tokens is not None else tk.current()
        self._tokens = token
        self.outer.setContentsMargins(token.sp(20), token.sp(16), token.sp(20), token.sp(18))
        self.outer.setSpacing(token.sp(10))
        self.flow_row.setSpacing(token.sp(8))
        self.steps_row.setSpacing(token.sp(10))
        self.set_flows(self._locale, token)
