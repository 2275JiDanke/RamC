"""base.py - 基础容器与排版件：卡片、分隔线、标签、标题区、设置行、空状态。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    QSize,
    Qt,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...resources import vector
from .. import tokens as tk
from ..safe_text import escape_qt_text


def t() -> tk.Tokens:
    return tk.current()


def layout_of(widget: QWidget) -> QLayout:
    """取控件已有的布局。

    `QWidget.layout()` 在类型上是 Optional（还没有布局时返回 None），于是每次
    换肤都要写 `layout = self.layout(); if layout is not None: ...`。页面在
    `__init__` 里一定建过布局，所以这里把「一定有」这个事实收成一个函数，
    真没有时给一条能看懂的报错，而不是抛 AttributeError。
    """
    layout = widget.layout()
    if layout is None:
        raise RuntimeError(f"{type(widget).__name__} 还没有布局，无法调整边距")
    return layout


class Card(QFrame):
    """内容卡片：统一圆角、描边与内边距。"""

    def __init__(
        self, parent: Optional[QWidget] = None, padding: Optional[int] = None, spacing: int = 14
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._pad_raw = 22 if padding is None else padding
        self._space_raw = spacing
        self.body = QVBoxLayout(self)
        self.apply_theme()

    def apply_theme(self) -> None:
        token = t()
        pad = token.sp(self._pad_raw)
        self.body.setContentsMargins(pad, pad, pad, pad)
        self.body.setSpacing(token.sp(self._space_raw))


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    line.setFixedHeight(1)
    line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return line


def chip(text: str, level: str = "accent") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName({"accent": "Chip", "warn": "ChipWarn"}.get(level, "ChipDim"))
    label.setAlignment(Qt.AlignCenter)
    return label


def icon_label(name: str, color: str, size: int = 16) -> QLabel:
    label = QLabel()
    label.setPixmap(vector.icon_pixmap(name, color, size))
    label.setFixedSize(size, size)
    label.setScaledContents(True)
    return label


def icon_button(
    name: str,
    tooltip: str,
    icon_size: int = 18,
    box: int = 34,
    level: str = "dim",
    object_name: str = "IconBtn",
) -> QPushButton:
    token = t()
    button = QPushButton()
    button.setObjectName(object_name)
    color = {"dim": token.text_dim, "accent": token.spot_text, "text": token.text}[level]
    button.setIcon(vector.icon(name, color, icon_size))
    button.setIconSize(QSize(icon_size, icon_size))
    button.setFixedSize(token.sp(box), token.sp(box))
    button.setToolTip(escape_qt_text(tooltip))
    # 纯图标按钮没有可见文字：无障碍名称直接用 tooltip，读屏器与自动化测试都靠它
    button.setAccessibleName(tooltip.splitlines()[0].strip() if tooltip else "")
    button.setAccessibleDescription(tooltip)
    button.setCursor(Qt.PointingHandCursor)
    return button


class PageHeader(QWidget):
    """页面标题区：左侧标题+说明，右侧操作区。"""

    def __init__(self, title: str, subtitle: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(12))

        self._bar = QFrame()
        self._bar.setObjectName("AccentBar")
        self._bar.setFixedWidth(token.sp(3))
        self._bar.setMinimumHeight(token.sp(30))
        row.addWidget(self._bar)

        column = QVBoxLayout()
        column.setSpacing(token.sp(4))
        self.title = QLabel(title)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setObjectName("PageTitle")
        self.subtitle = QLabel(subtitle)
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setObjectName("PageSub")
        column.addWidget(self.title)
        column.addWidget(self.subtitle)
        row.addLayout(column)
        row.addStretch(1)

        # 别叫 self.actions：QWidget.actions() 是方法，同名会把它遮蔽掉（mypy 也会报）
        self.action_row = QHBoxLayout()
        self.action_row.setSpacing(token.sp(10))
        row.addLayout(self.action_row)

    def add_action(self, widget: QWidget) -> QWidget:
        self.action_row.addWidget(widget)
        return widget

    def set_subtitle(self, text: str) -> None:
        self.subtitle.setText(text)


class SettingRow(QWidget):
    """设置项：左侧标题+说明，右侧控件。"""

    def __init__(
        self,
        title: str,
        desc: str = "",
        control: Optional[QWidget] = None,
        parent: Optional[QWidget] = None,
        stacked: bool = False,
    ) -> None:
        super().__init__(parent)
        token = t()
        self.setObjectName("SettingRow")
        self._stacked = bool(stacked)
        # 行与行之间靠一条极淡的分隔线断开：旧版整卡行间距只有 5px，
        # 十来个开关连成一片，扫视时很难对齐标题与开关
        self.setAttribute(Qt.WA_StyledBackground, True)
        # stacked=True：标题/说明在上、控件独占下一行（v0.65.1）。
        # 窄列里的宽分段控件（如英文 Reduced motion）会把说明挤成逐词换行，
        # 改成上下排布后各语言都不再被挤窄。
        # Phase U：字号放大到 130% 以上时所有设置行自动改为上下排布，
        # 长标题与宽控件不再互相挤压；默认字号下保持原来的左右结构。
        self._auto_stacked = (not self._stacked) and token.font_scale >= 1.3
        effective_stacked = self._stacked or self._auto_stacked
        if effective_stacked:
            vrow = QVBoxLayout(self)
            vrow.setContentsMargins(0, token.sp(10), 0, token.sp(10))
            vrow.setSpacing(token.sp(8))
            row: QHBoxLayout | QVBoxLayout = vrow
        else:
            hrow = QHBoxLayout(self)
            hrow.setContentsMargins(0, token.sp(9), 0, token.sp(9))
            hrow.setSpacing(token.sp(24))
            row = hrow
        self._row = row

        column = QVBoxLayout()
        column.setSpacing(token.sp(2))
        self.title = QLabel(title)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setObjectName("FieldLabel")
        self.title.setWordWrap(True)
        column.addWidget(self.title)
        if desc:
            desc_label = QLabel(desc)
            desc_label.setTextFormat(Qt.PlainText)
            desc_label.setObjectName("FieldDesc")
            desc_label.setWordWrap(True)
            column.addWidget(desc_label)
        if effective_stacked:
            row.addLayout(column)
        else:
            row.addLayout(column, 1)
        if control is not None:
            # 读屏器优先念 SettingRow 的标题而不是「开关 / 按钮」；
            # 控件自己已经带明确名称或描述（例如 SwatchRow）时不覆盖。
            try:
                if not control.accessibleName().strip():
                    control.setAccessibleName(title)
                if desc and not control.accessibleDescription().strip():
                    control.setAccessibleDescription(desc)
            except Exception:  # noqa: BLE001 - 个别包装容器未实现无障碍接口时忽略
                pass
            if effective_stacked:
                row.addWidget(control, 0, Qt.AlignLeft | Qt.AlignVCenter)
            else:
                row.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)

    def apply_theme(self) -> None:
        token = t()
        if self._stacked or self._auto_stacked:
            self._row.setContentsMargins(0, token.sp(10), 0, token.sp(10))
        else:
            self._row.setContentsMargins(0, token.sp(9), 0, token.sp(9))
            self._row.setSpacing(token.sp(24))


class EmptyState(QWidget):
    """空状态：图标 + 标题 + 说明，避免出现一片空白。"""

    def __init__(self, icon: str, title: str, desc: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = t()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, token.sp(36), 0, token.sp(36))
        column.setSpacing(token.sp(8))
        column.setAlignment(Qt.AlignCenter)

        mark = icon_label(icon, token.text_faint, token.sp(28))
        mark.setFixedSize(token.sp(28), token.sp(28))
        column.addWidget(mark, 0, Qt.AlignHCenter)

        self.head = QLabel(title)
        self.head.setTextFormat(Qt.PlainText)
        self.head.setObjectName("FieldLabel")
        self.head.setAlignment(Qt.AlignCenter)
        column.addWidget(self.head)

        self.body = QLabel(desc)
        self.body.setTextFormat(Qt.PlainText)
        self.body.setObjectName("Hint")
        self.body.setAlignment(Qt.AlignCenter)
        self.body.setWordWrap(True)
        column.addWidget(self.body)

    def set_text(self, title: str, desc: str) -> None:
        """空状态的文案要能跟着条件变（例如切了时间范围 / Agent 过滤）。"""
        self.head.setText(title)
        self.body.setText(desc)
