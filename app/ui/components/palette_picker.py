"""palette_picker.py - 精选配色主题画廊（beta0.0.23）。

替代只显示色点的 SwatchRow：每张卡片给出「迷你窗口预览 + 主题名 + 主色十六进制」，
让用户在点「应用」前就能看出配色主题、背景层次与高亮点的组合效果。

- 纯自绘、颜色全部来自 ``tokens.current()`` 与 ``tokens.THEME_PALETTES``，主题切换后自动刷新；
- 支持鼠标、Tab 焦点、方向键 / Home / End 切换焦点、空格 / 回车选中；
- 无障碍名与说明随语言切换由 ``retranslate()`` 刷新。
"""

from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QSizePolicy, QWidget

from ...core import i18n
from .. import tokens as tk
from ..safe_text import escape_qt_text


class _PaletteCard(QAbstractButton):
    """单张配色主题卡片。"""

    def __init__(self, palette: Dict[str, str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.palette_data = dict(palette)
        self.palette_id = str(palette.get("id") or "")
        self.setCheckable(True)
        # 选中互斥由 PaletteGallery 统一维护：Qt 的 autoExclusive 会阻止清空选中
        # （自定义主色 / auto 状态需要画廊无选中项），因此这里不启用。
        self.setAutoExclusive(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self._hover = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(150)
        self.setFixedHeight(82)
        self.retranslate()

    # ---------- 文案 / 无障碍 ----------
    def _display_name(self) -> str:
        return i18n.tr(str(self.palette_data.get("name") or self.palette_id))

    def _description(self) -> str:
        accent = str(self.palette_data.get("accent") or "")
        spot = str(self.palette_data.get("spot_light") or accent)
        return i18n.tr(
            "配色主题，主色 {accent}，高亮点 {spot}",
            accent=accent,
            spot=spot,
        )

    def retranslate(self) -> None:
        name = self._display_name()
        self.setAccessibleName(name)
        self.setAccessibleDescription(self._description())
        self.setToolTip(escape_qt_text(f"{name} · {self.palette_data.get('accent', '')}"))
        self.update()

    # ---------- 尺寸 ----------
    def sizeHint(self) -> QSize:
        return QSize(190, 82)

    # ---------- 鼠标 / 键盘 ----------
    def enterEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        token = tk.current()
        dark = bool(getattr(token, "is_dark", False))
        surfaces = tk.palette_tinted_surfaces(self.palette_data, dark)
        preview_bg = surfaces.get("bg", token.bg)
        preview_surface = surfaces.get("surface", token.surface)
        preview_border = surfaces.get("border", token.border)
        accent = str(self.palette_data.get("accent") or token.accent)
        spot = str(self.palette_data.get("spot_dark" if dark else "spot_light") or token.spot)
        text_color = surfaces.get("text", token.text)
        dim_color = surfaces.get("text_dim", token.text_dim)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = 10.0

        # 卡片底
        if self.isChecked():
            bg_color = QColor(token.spot_soft)
            border_color = QColor(token.spot)
            border_width = 2.0
        elif self._hover:
            bg_color = QColor(token.surface_hover)
            border_color = QColor(token.spot_line)
            border_width = 1.5
        else:
            bg_color = QColor(token.surface)
            border_color = QColor(token.border)
            border_width = 1.0
        if self.hasFocus() and not self.isChecked():
            border_color = QColor(token.spot)
            border_width = 1.5
        painter.setBrush(bg_color)
        painter.setPen(QPen(border_color, border_width))
        painter.drawRoundedRect(rect, radius, radius)

        # 左侧迷你窗口预览
        preview = QRectF(rect.left() + 10.0, rect.top() + 15.0, 52.0, 48.0)
        painter.setBrush(QColor(preview_bg))
        painter.setPen(QPen(QColor(preview_border), 1.0))
        painter.drawRoundedRect(preview, 6.0, 6.0)
        # 迷你顶栏（主色）
        header = QRectF(preview.left() + 1.0, preview.top() + 1.0, preview.width() - 2.0, 11.0)
        clip = QPainterPath()
        clip.addRoundedRect(preview, 6.0, 6.0)
        painter.save()
        painter.setClipPath(clip)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(accent))
        painter.drawRect(header)
        # 顶栏三颗小圆点
        painter.setBrush(QColor(tk.readable_on(accent)))
        for index in range(3):
            painter.setOpacity(0.75 - index * 0.12)
            painter.drawEllipse(
                QRectF(header.left() + 5.0 + index * 6.0, header.top() + 3.5, 4.0, 4.0)
            )
        painter.setOpacity(1.0)
        # 迷你内容区：侧栏 / 卡片 / 高亮胶囊
        painter.setBrush(QColor(preview_surface))
        painter.drawRoundedRect(
            QRectF(preview.left() + 4.0, preview.top() + 17.0, 13.0, 25.0), 2.5, 2.5
        )
        painter.setBrush(QColor(spot))
        painter.drawRoundedRect(
            QRectF(preview.left() + 21.0, preview.top() + 17.0, 26.0, 8.0), 3.0, 3.0
        )
        painter.setBrush(QColor(preview_border))
        painter.drawRoundedRect(
            QRectF(preview.left() + 21.0, preview.top() + 29.0, 18.0, 4.0), 2.0, 2.0
        )
        painter.drawRoundedRect(
            QRectF(preview.left() + 21.0, preview.top() + 36.0, 22.0, 4.0), 2.0, 2.0
        )
        painter.restore()

        # 右侧主题名 + 主色 hex + 双色点
        name_font = QFont(self.font())
        base_pt = name_font.pointSizeF() if name_font.pointSizeF() > 0 else 10.0
        name_font.setPointSizeF(max(8.5, min(10.0, base_pt - 0.7)))
        name_font.setWeight(QFont.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor(text_color))
        text_left = preview.right() + 8.0
        # 仅选中卡片为右上角勾选徽标预留空间，其余卡片把宽度留给较长的日 / 英文主题名。
        reserve = 20.0 if self.isChecked() else 6.0
        name_rect = QRectF(text_left, rect.top() + 13.0, rect.right() - text_left - reserve, 20.0)
        name_text = painter.fontMetrics().elidedText(
            self._display_name(), Qt.ElideRight, int(name_rect.width())
        )
        painter.drawText(name_rect, int(Qt.AlignLeft | Qt.AlignVCenter), name_text)

        hex_font = QFont(self.font())
        hex_font.setPointSizeF(max(7.5, name_font.pointSizeF() - 1.5))
        painter.setFont(hex_font)
        painter.setPen(QColor(dim_color))
        hex_rect = QRectF(text_left, rect.top() + 36.0, rect.right() - text_left - 6.0, 16.0)
        painter.drawText(hex_rect, int(Qt.AlignLeft | Qt.AlignVCenter), accent)

        # 底部双色点：主色 + 高亮点
        dot_y = rect.top() + 60.0
        painter.setPen(QPen(QColor(preview_border), 1.0))
        painter.setBrush(QColor(accent))
        painter.drawEllipse(QRectF(text_left, dot_y, 9.0, 9.0))
        painter.setBrush(QColor(spot))
        painter.drawEllipse(QRectF(text_left + 13.0, dot_y, 9.0, 9.0))

        # 选中角标
        if self.isChecked():
            badge_r = 7.0
            cx = rect.right() - 15.0
            cy = rect.top() + 15.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(token.spot))
            painter.drawEllipse(QRectF(cx - badge_r, cy - badge_r, badge_r * 2, badge_r * 2))
            check = QPainterPath()
            check.moveTo(cx - 3.2, cy + 0.2)
            check.lineTo(cx - 0.8, cy + 2.6)
            check.lineTo(cx + 3.4, cy - 2.4)
            painter.setPen(
                QPen(
                    QColor(tk.readable_on(token.spot)), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin
                )
            )
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(check)

        painter.end()


class PaletteGallery(QWidget):
    """4 列 × 2 行的配色主题画廊，``changed`` 发出选中的主题 id。"""

    changed = Signal(str)

    def __init__(
        self,
        palettes: Optional[List[Dict[str, str]]] = None,
        current: str = "ink",
        columns: int = 4,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._palettes = [dict(item) for item in (palettes or tk.THEME_PALETTES)]
        self._cards: List[_PaletteCard] = []
        self._current = ""
        self._columns = max(1, int(columns))

        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)
        for index, palette in enumerate(self._palettes):
            card = _PaletteCard(palette, self)
            card.clicked.connect(lambda _checked=False, c=card: self._on_card_clicked(c))
            self._cards.append(card)
            layout.addWidget(card, index // self._columns, index % self._columns)

        self.set_current(current)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    # ---------- 公共 API ----------
    def palettes(self) -> List[Dict[str, str]]:
        return [dict(item) for item in self._palettes]

    def current_id(self) -> str:
        return self._current

    def set_current(self, palette_id: str) -> None:
        """同步选中状态，不发 changed 信号；未知 / auto 时清空选中。"""
        target = str(palette_id or "").strip().lower()
        found = any(card.palette_id == target for card in self._cards)
        self._current = target if found else ""
        for card in self._cards:
            card.setChecked(card.palette_id == self._current)
            card.update()

    def card_for(self, palette_id: str) -> Optional[_PaletteCard]:
        for card in self._cards:
            if card.palette_id == palette_id:
                return card
        return None

    def retranslate(self) -> None:
        for card in self._cards:
            card.retranslate()

    # ---------- 内部 ----------
    def _on_card_clicked(self, card: _PaletteCard) -> None:
        changed = card.palette_id != self._current
        self._current = card.palette_id
        for item in self._cards:
            item.setChecked(item.palette_id == self._current)
            item.update()
        if changed:
            self.changed.emit(self._current)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        """方向键 / Home / End 在卡片间移动焦点。"""
        focus = self.focusWidget()
        if focus in self._cards:
            index = self._cards.index(focus)
            rows = max(1, (len(self._cards) + self._columns - 1) // self._columns)
            col = index % self._columns
            row = index // self._columns
            key = event.key()
            if key == Qt.Key_Left:
                col = (col - 1) % self._columns
            elif key == Qt.Key_Right:
                col = (col + 1) % self._columns
            elif key == Qt.Key_Up:
                row = (row - 1) % rows
            elif key == Qt.Key_Down:
                row = (row + 1) % rows
            elif key == Qt.Key_Home:
                index = 0
                self._cards[index].setFocus(Qt.TabFocusReason)
                event.accept()
                return
            elif key == Qt.Key_End:
                index = len(self._cards) - 1
                self._cards[index].setFocus(Qt.TabFocusReason)
                event.accept()
                return
            else:
                super().keyPressEvent(event)
                return
            target = min(row * self._columns + col, len(self._cards) - 1)
            self._cards[target].setFocus(Qt.TabFocusReason)
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["PaletteGallery"]
