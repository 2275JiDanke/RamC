"""
vector.py - 内置矢量图标库

做法：把图标存成 24x24 描边路径（Lucide 风格的路径数据），构建期由
`tools/gen_icon_masks.py` 渲染成 96px 白色 PNG 遮罩并写入 `icon_masks.py`；
运行时只解码遮罩、按主题色着色并缓存。这样不依赖 QtSvg 在长时间进程里
反复构造 QSvgRenderer，也避免 pytest 多窗口场景下的 0xC0000005。

为什么不用位图/emoji：
  - 位图在高 DPI 下会糊，且换主题色要重出一套图；
  - emoji 在不同机器字形不一，属于界面「AI 味」的典型特征。
描边矢量可以任意着色、任意缩放，与设计令牌完全解耦。

约定：path 数据统一按 24x24 画布、stroke-width 1.8、圆头圆角，保证一组图标视觉一致。
"""

from __future__ import annotations

import base64
from typing import Dict, Tuple

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap

from .icon_masks import _MASKS_B64

# name -> 描边路径
PATHS: Dict[str, str] = {
    "bolt": "M13 2 3 14h9l-1 8 10-12h-9l1-8z",
    "gauge": "M12 14 6.5 8.5M3.3 19a10 10 0 1 1 17.4 0",
    "clock": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7.5v4.8l3 1.8",
    "history": "M3 12a9 9 0 1 0 2.6-6.4M3 3.5V8h4.5M12 7.5v4.8l4 2",
    "sliders": "M4 8h5.5M14.5 8H20M4 16h9.5M18.5 16H20M12 6a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM16 14a2 2 0 1 1 0 4 2 2 0 0 1 0-4z",
    "help": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.2 9.3a3 3 0 0 1 5.8 1c0 2-3 2.5-3 4M12 17.2h.01",
    "refresh": "M20.5 12a8.5 8.5 0 1 1-2.5-6M20.5 3.5V9H15",
    "search": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2",
    "plus": "M12 5v14M5 12h14",
    "trash": "M4 7h16M9.5 7V4.8h5V7M6.8 7l.9 13h8.6l.9-13M10.2 11v5.5M13.8 11v5.5",
    "edit": "M12 20h9M16.4 3.6a2 2 0 0 1 2.9 2.9L7.5 18.3 3 20l1.7-4.5z",
    "chevron-down": "m6 9.5 6 6 6-6",
    "chevron-right": "m9.5 18 6-6-6-6",
    "check": "M20 6.5 9.2 17.3 4 12.1",
    "x": "M18 6 6 18M6 6l12 12",
    "minus": "M5 12h14",
    "square": "M6 6h12v12H6z",
    "restore": "M9.5 9.5h10v10h-10zM4.5 14.5V4.5h10",
    "cpu": "M6 6h12v12H6zM9.5 9.5h5v5h-5zM9 3v2.5M15 3v2.5M9 18.5V21M15 18.5V21M3 9h2.5M3 15h2.5M18.5 9H21M18.5 15H21",
    "memory": "M4 8h16v9H4zM4 12h16M8 17v3M12 17v3M16 17v3",
    "shield": "M12 21.6s7.6-3.6 7.6-9.4V5.4L12 2.4 4.4 5.4v6.8c0 5.8 7.6 9.4 7.6 9.4z",
    "alert": "M10.3 4 2.1 18a2 2 0 0 0 1.7 3h16.4a2 2 0 0 0 1.7-3L13.7 4a2 2 0 0 0-3.4 0zM12 9.2v4M12 16.6h.01",
    "sparkles": "M12 3.2 13.8 8 18.6 9.8 13.8 11.6 12 16.4 10.2 11.6 5.4 9.8 10.2 8zM18.5 15.5l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z",
    "sun": "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.2 5.2l1.4 1.4M17.4 17.4l1.4 1.4M18.8 5.2l-1.4 1.4M6.6 17.4l-1.4 1.4",
    "moon": "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
    "monitor": "M3 5h18v11H3zM8.5 20h7M12 16v4",
    "type": "M4 7V4h16v3M9 20h6M12 4v16",
    "rows": "M4 7h16M4 12h16M4 17h16",
    "activity": "M22 12h-4l-3 8.5L9 3.5 6 12H2",
    "bell": "M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0",
    "terminal": "m4 17 6-6-6-6M12.5 19H20",
    "power": "M12 3v9M18.4 6.6a9 9 0 1 1-12.8 0",
    "play": "m8 5 11 7-11 7z",
    "pause": "M9.5 5v14M14.5 5v14",
    "filter": "M3 5h18l-7 8v6l-4 2v-8z",
    "info": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 11v5.5M12 7.8h.01",
    "layers": "m12 3 9 5-9 5-9-5zM3 13l9 5 9-5",
    "download": "M12 3v12M7 10.5l5 5 5-5M4 21h16",
    "list": "M8.5 6H20M8.5 12H20M8.5 18H20M4 6h.01M4 12h.01M4 18h.01",
    "folder": "M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.5h8A1.5 1.5 0 0 1 20 10v7.5a1.5 1.5 0 0 1-1.5 1.5h-14A1.5 1.5 0 0 1 3 17.5z",
    "target": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM12 11.2v1.6",
    "user": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 4-6.2 8-6.2s8 2.2 8 6.2",
    "droplet": "M12 2.8 6.5 9.2a7.5 7.5 0 1 0 11 0z",
}

_SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="{size}" height="{size}" '
    'fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="{path}"/></svg>'
)

_pixmap_cache: Dict[Tuple[object, ...], QPixmap] = {}
_mask_cache: Dict[str, QImage] = {}


def _dpr() -> float:
    """当前屏幕的设备像素比；离屏 / 无屏幕时退回 1.0。"""
    try:
        app = QGuiApplication.instance()
        if app is not None:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                return max(1.0, float(screen.devicePixelRatio()))
    except Exception:  # noqa: BLE001
        pass
    return 1.0


def _mask_image(name: str) -> QImage:
    """取预渲染的白色描边遮罩。

    运行时不再构造 QSvgRenderer：在 pytest 反复建窗、换肤的长时间进程里，
    PySide6/QtSvg 的反复构造出现过 0xC0000005。图标在构建期已生成 PNG 遮罩，
    这里只解码一次并缓存，再由 QPainter 着色，启动也更快。
    """
    cached = _mask_cache.get(name)
    if cached is not None:
        return cached
    encoded = _MASKS_B64.get(name) or _MASKS_B64["info"]
    image = QImage.fromData(base64.b64decode(encoded))
    if image.isNull():
        image = QImage(24, 24, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
    _mask_cache[name] = image
    return image


def _tinted_image(name: str, color: str, pixel: int) -> QImage:
    """把白色遮罩缩放到目标像素并染成主题色。"""
    mask = _mask_image(name)
    scaled = mask.scaled(
        pixel,
        pixel,
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )
    image = QImage(pixel, pixel, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.drawImage(0, 0, scaled)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor(color))
    painter.end()
    return image


def icon_pixmap(name: str, color: str, size: int = 18, stroke: float = 1.8) -> QPixmap:
    """渲染单色图标。颜色传主题令牌中的值即可随主题变化。

    图标遮罩构建期固定 1.8 描边，`stroke` 仅为兼容调用签名保留，不参与缓存键；
    缓存键包含当前 DPR，多屏缩放切换后不会复用旧密度的模糊位图。
    """
    del stroke
    dpr = _dpr()
    key = (name, color, int(size), round(dpr, 2))
    cached = _pixmap_cache.get(key)
    if cached is not None:
        return cached
    pixel = max(1, int(round(int(size) * dpr)))
    image = _tinted_image(name, color, pixel)
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(dpr)
    _pixmap_cache[key] = pixmap
    return pixmap


def icon(name: str, color: str, size: int = 18, stroke: float = 1.8) -> QIcon:
    return QIcon(icon_pixmap(name, color, size, stroke))


def bar_pixmap(color: str, width: int = 3, height: int = 14) -> QPixmap:
    """状态竖条：表示「正在运行」，比圆点更不容易被误认成复选框。"""
    dpr = _dpr()
    key = ("__bar__", color, int(width), int(height), round(dpr, 2))
    cached = _pixmap_cache.get(key)
    if cached is not None:
        return cached
    pixel_w = max(2, int(round(width * dpr)))
    pixel_h = max(4, int(round(height * dpr)))
    image = QImage(pixel_w, pixel_h, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    from PySide6.QtGui import QColor

    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    radius = pixel_w / 2
    painter.drawRoundedRect(QRectF(0, 0, pixel_w, pixel_h), radius, radius)
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(dpr)
    _pixmap_cache[key] = pixmap
    return pixmap


def dot_pixmap(color: str, size: int = 8, hollow: bool = False) -> QPixmap:
    """状态圆点：实心表示运行中，空心表示未运行。"""
    dpr = _dpr()
    key = (f"__dot_{'hollow' if hollow else 'solid'}__", color, int(size), round(dpr, 2))
    cached = _pixmap_cache.get(key)
    if cached is not None:
        return cached
    pixel = max(4, int(round(size * dpr)))
    image = QImage(pixel, pixel, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = painter.pen()
    from PySide6.QtGui import QColor, QPen

    pen = QPen(QColor(color))
    pen.setWidthF(max(1.0, pixel * 0.18))
    painter.setPen(pen)
    if hollow:
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(pixel * 0.16, pixel * 0.16, pixel * 0.68, pixel * 0.68))
    else:
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(pixel * 0.14, pixel * 0.14, pixel * 0.72, pixel * 0.72))
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(dpr)
    _pixmap_cache[key] = pixmap
    return pixmap


def brand_pixmap(
    size: int = 40, bg: str = "#111823", fg: str = "#22D3EE", stroke: str = "#1B2632"
) -> QPixmap:
    """品牌标识：圆角方块 + 闪电，用于标题栏与关于页。"""
    dpr = _dpr()
    key = ("__brand__", f"{bg}|{fg}|{stroke}", int(size), round(dpr, 2))
    cached = _pixmap_cache.get(key)
    if cached is not None:
        return cached
    pixel = max(12, int(round(int(size) * dpr)))
    scale = pixel / 40.0
    image = QImage(pixel, pixel, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(stroke))
    pen.setWidthF(max(1.0, 1.4 * scale))
    painter.setPen(pen)
    painter.setBrush(QColor(bg))
    painter.drawRoundedRect(
        QRectF(2 * scale, 2 * scale, 36 * scale, 36 * scale),
        11 * scale,
        11 * scale,
    )
    painter.drawImage(0, 0, _tinted_image("__brand_bolt__", fg, pixel))
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(dpr)
    _pixmap_cache[key] = pixmap
    return pixmap


def clear_cache() -> None:
    _pixmap_cache.clear()
