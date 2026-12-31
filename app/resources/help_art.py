"""help_art.py - 帮助页关键流程分步插图（程序化绘制，无外部素材文件）。

每张插图不是重复的图标贴图，而是一幅轻量的「界面动作示意」：左侧用
列表行高亮当前要操作的对象，右侧用主题色徽章点出动作图标，底部用
进度节点表示 4 步流程走到第几步。绘制结果随当前主题令牌变化，深浅
模式切换后重新生成，不写入缓存文件。
"""

from __future__ import annotations

from typing import Dict, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen

from . import vector

# key -> (图标名, 高亮行 0..2, 底部当前步 0..3, 变体 0..2)
_ART_SPECS: Dict[str, Tuple[str, int, int, int]] = {
    "scan": ("refresh", 0, 0, 0),
    "select": ("check", 1, 1, 1),
    "clean": ("sparkles", 2, 2, 2),
    "verify": ("history", 0, 3, 1),
    "open-settings": ("sliders", 0, 0, 2),
    "add-rule": ("plus", 1, 1, 0),
    "match": ("search", 2, 2, 1),
    "save-rule": ("check", 0, 3, 2),
    "disk-scan": ("folder", 0, 0, 1),
    "disk-select": ("check", 1, 1, 2),
    "disk-recycle": ("trash", 2, 2, 0),
    "disk-last": ("clock", 0, 3, 2),
    "pack-open": ("folder", 1, 0, 0),
    "pack-preview": ("search", 2, 1, 1),
    "pack-trust": ("shield", 0, 2, 2),
    "pack-confirm": ("check", 1, 3, 1),
}


def step_art_keys() -> Tuple[str, ...]:
    return tuple(_ART_SPECS)


def key_for_pack_confirm() -> str:
    return "pack-confirm"


def _rounded(painter: QPainter, rect: QRectF, radius: float, brush, pen=None) -> None:
    painter.setBrush(brush)
    painter.setPen(pen if pen is not None else Qt.NoPen)
    painter.drawRoundedRect(rect, radius, radius)


def render_step_art(key: str, tokens, width: int = 440, height: int = 240) -> QImage:
    """按当前主题令牌绘制一张分步示意图，返回 QImage。

    未知 key 回退到第一张（scan），不抛异常，保证帮助页永远有图可显示。
    """
    icon_name, active_row, current_step, variant = _ART_SPECS.get(key, _ART_SPECS["scan"])
    image = QImage(int(width), int(height), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    w, h = float(width), float(height)
    pad = 10.0
    card = QRectF(pad, pad, w - pad * 2, h - pad * 2)
    radius = 18.0
    accent = QColor(tokens.accent)
    is_dark = bool(tokens.is_dark)

    # 卡片底与柔和渐变
    gradient = QLinearGradient(card.topLeft(), card.bottomRight())
    gradient.setColorAt(0.0, QColor(tokens.surface_alt))
    gradient.setColorAt(1.0, QColor(tokens.surface))
    _rounded(
        painter,
        card,
        radius,
        gradient,
        QPen(QColor(tokens.border), 1.2),
    )

    # 顶部「窗口」三点
    dot_color = QColor(tokens.text_faint)
    dot_color.setAlpha(150)
    for i in range(3):
        painter.setBrush(dot_color)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QRectF(card.left() + 18 + i * 12, card.top() + 16, 6, 6))

    # 顶栏分隔线
    line_color = QColor(tokens.border)
    line_color.setAlpha(170)
    painter.setPen(QPen(line_color, 1.0))
    painter.drawLine(
        QPointF(card.left() + 14, card.top() + 34), QPointF(card.right() - 14, card.top() + 34)
    )

    # 左侧列表行（3 行），高亮 active_row
    list_left = card.left() + 18
    list_top = card.top() + 48
    row_w = card.width() * 0.52
    row_h = 30.0
    row_gap = 9.0
    for row in range(3):
        top = list_top + row * (row_h + row_gap)
        row_rect = QRectF(list_left, top, row_w, row_h)
        active = row == active_row
        if active:
            fill = QColor(accent)
            fill.setAlpha(40 if is_dark else 30)
            border = QColor(accent)
            border.setAlpha(160)
            _rounded(painter, row_rect, 9.0, fill, QPen(border, 1.3))
        else:
            _rounded(
                painter, row_rect, 9.0, QColor(tokens.surface), QPen(QColor(tokens.border), 1.0)
            )
        # 行内小方块 + 两条占位文本线
        box = QRectF(row_rect.left() + 9, row_rect.top() + 9, 12, 12)
        box_color = QColor(accent if active else tokens.border_strong)
        box_color.setAlpha(210 if active else 150)
        _rounded(painter, box, 3.5, box_color)
        text_color = QColor(tokens.text if active else tokens.text_faint)
        text_color.setAlpha(190 if active else 110)
        painter.setPen(Qt.NoPen)
        painter.setBrush(text_color)
        first_w = row_w * (0.42 if row != 1 else 0.55)
        painter.drawRoundedRect(QRectF(box.right() + 9, row_rect.top() + 7, first_w, 5), 2.5, 2.5)
        second_w = row_w * (0.26 if row != 2 else 0.36)
        painter.drawRoundedRect(QRectF(box.right() + 9, row_rect.top() + 17, second_w, 4), 2.0, 2.0)
        # 高亮行右侧的小勾
        if active:
            check = vector.icon_pixmap("check", tokens.accent, 16)
            painter.drawPixmap(
                int(row_rect.right() - 24),
                int(row_rect.top() + (row_h - 16) / 2),
                check,
            )

    # 右侧动作徽章
    badge_d = min(card.height() * 0.46, 88.0)
    bx = card.right() - 22 - badge_d
    by = card.top() + 52 + (variant - 1) * 6
    badge_rect = QRectF(bx, by, badge_d, badge_d)
    halo = QColor(accent)
    halo.setAlpha(32 if is_dark else 24)
    painter.setBrush(halo)
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(badge_rect.adjusted(-8, -8, 8, 8))
    badge_fill = QColor(accent)
    badge_fill.setAlpha(230)
    painter.setBrush(badge_fill)
    portrait = icon_name in ("clock", "shield", "plus")
    painter.drawRoundedRect(
        badge_rect,
        badge_d * (0.5 if not portrait else 0.28),
        badge_d * (0.5 if not portrait else 0.28),
    )
    icon_px = vector.icon_pixmap(icon_name, "#FFFFFF", int(badge_d * 0.5))
    painter.drawPixmap(
        int(badge_rect.center().x() - icon_px.width() / 2),
        int(badge_rect.center().y() - icon_px.height() / 2),
        icon_px,
    )

    # 底部 4 步进度节点
    track_y = card.bottom() - 26
    track_left = card.left() + 24
    track_right = card.right() - 24
    node_r = 6.0
    painter.setPen(QPen(QColor(tokens.border), 2.2))
    painter.drawLine(QPointF(track_left + node_r, track_y), QPointF(track_right - node_r, track_y))
    steps = 4
    for i in range(steps):
        cx = track_left + node_r + (track_right - track_left - node_r * 2) * i / (steps - 1)
        if i <= current_step:
            painter.setBrush(accent)
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QPointF(cx, track_y), node_r, node_r)
        else:
            painter.setBrush(QColor(tokens.surface))
            painter.setPen(QPen(QColor(tokens.border_strong), 1.6))
            painter.drawEllipse(QPointF(cx, track_y), node_r - 0.8, node_r - 0.8)

    painter.end()
    return image
