"""
icons.py - 程序图标（窗口 / 任务栏 / 托盘 / exe）

与 vector.py 的分工：
  vector.py 面向界面内的小图标（可任意着色、任意尺寸）；
  本文件面向系统级图标（taskbar、tray、exe 资源），用 Pillow 超采样绘制，
  保证在 16/24/32/48/64/256 各档位都清晰。

渐变与描边全部由主色派生，所以换主题色时图标同步变化，不需要重发资源。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Tuple

from PIL import Image, ImageDraw
from PySide6.QtGui import QIcon, QImage, QPixmap

# 闪电多边形（24x24 画布坐标），与 vector.py 的 bolt 路径同形
_BOLT_24: Tuple[Tuple[float, float], ...] = (
    (13.0, 2.0),
    (3.0, 14.0),
    (12.0, 14.0),
    (11.0, 22.0),
    (21.0, 10.0),
    (12.0, 10.0),
)


def _hex_to_rgb(value: str) -> Tuple[int, int, int]:
    text = str(value).lstrip("#")
    if len(text) != 6:
        return (34, 211, 238)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return (34, 211, 238)


def _mix(
    first: Tuple[int, int, int], second: Tuple[int, int, int], ratio: float
) -> Tuple[int, int, int]:
    return tuple(int(round(first[i] + (second[i] - first[i]) * ratio)) for i in range(3))  # type: ignore[return-value]


def _relative_luminance(rgb: Tuple[int, int, int]) -> float:
    channels = []
    for value in rgb:
        c = value / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first: Tuple[int, int, int], second: Tuple[int, int, int]) -> float:
    """WCAG 相对对比度；系统图标必须与深色底板拉开差距，避免 16px 下发黑。"""
    l1 = _relative_luminance(first)
    l2 = _relative_luminance(second)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


_ICON_BASE_RGB: Tuple[int, int, int] = (17, 24, 35)
_TRAY_OUTLINE_RGB: Tuple[int, int, int] = (10, 14, 20)
_ICON_FALLBACK_RGB: Tuple[int, int, int] = (250, 250, 250)


def _ensure_contrast(
    rgb: Tuple[int, int, int], background: Tuple[int, int, int]
) -> Tuple[int, int, int]:
    if contrast_ratio(rgb, background) >= 4.5:
        return rgb
    return _ICON_FALLBACK_RGB


def _bolt_points(size: int, scale: float = 1.0, offset: float = 0.0) -> list:
    half = size / 2
    return [
        (
            half + (x / 24.0 - 0.5) * size * (0.62 * scale) + offset,
            half + (y / 24.0 - 0.5) * size * (0.62 * scale) + offset,
        )
        for x, y in _BOLT_24
    ]


def create_icon_image(
    size: int = 64, accent: str = "#22D3EE", state: str = "normal"
) -> Image.Image:
    """
    生成圆角方块品牌图标（窗口 / exe 用）。
    state: normal / alert / busy / idle
    """
    # 大尺寸图标用 2x 超采样即可，避免 256px 图标在 1024px 画布上做无谓重采样
    scale = 2 if size >= 128 else 4
    s = size * scale
    accent_rgb = _hex_to_rgb(accent)
    if state == "alert":
        accent_rgb = (251, 113, 133)
    elif state == "busy":
        accent_rgb = (251, 191, 36)
    elif state == "idle":
        accent_rgb = (140, 156, 174)
    # 浅色主题默认墨白主色 #18181B 与近黑底板几乎同色，会把整个图标变成黑块；
    # 低于对比度门槛时改用亮白闪电，保证任何主题/壁纸下都看得清。
    accent_rgb = _ensure_contrast(accent_rgb, _ICON_BASE_RGB)

    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    margin = int(s * 0.03)
    radius = int(s * 0.24)
    # 底色用近黑的蓝调，避免与系统浅色任务栏混在一起
    base = (17, 24, 35, 255)
    draw.rounded_rectangle(
        [margin, margin, s - margin, s - margin],
        radius=radius,
        fill=base,
        outline=_mix((17, 24, 35), accent_rgb, 0.45) + (255,),
        width=max(2, int(s * 0.018)),
    )
    # 顶部主色渐晕：线性渐变叠加圆角蒙版，避免出现横向硬边
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [margin, margin, s - margin, s - margin], radius=radius, fill=255
    )
    ramp = Image.linear_gradient("L").resize((s, s), Image.BILINEAR)
    strength = ramp.point(lambda value: int(58 * max(0.0, 1.0 - value / 132.0) ** 1.7))
    glow = Image.new("RGBA", (s, s), accent_rgb + (0,))
    glow.putalpha(Image.composite(strength, Image.new("L", (s, s), 0), mask))
    image = Image.alpha_composite(image, glow)
    draw = ImageDraw.Draw(image)

    draw.polygon(_bolt_points(s, scale=1.0), fill=accent_rgb + (255,))
    return image.resize((size, size), Image.LANCZOS)


def create_tray_image(
    size: int = 32, accent: str = "#22D3EE", state: str = "normal"
) -> Image.Image:
    """托盘图标：只保留闪电，保证 16px 下依然可辨识。"""
    scale = 8
    s = size * scale
    accent_rgb = _hex_to_rgb(accent)
    if state == "alert":
        accent_rgb = (251, 113, 133)
    elif state == "busy":
        accent_rgb = (251, 191, 36)
    elif state == "idle":
        accent_rgb = (140, 156, 174)
    # 深色描边 + 深色闪电在深色任务栏上会糊成一团；同样做对比度兜底。
    accent_rgb = _ensure_contrast(accent_rgb, _TRAY_OUTLINE_RGB)

    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # 描一圈深色轮廓，让图标在任何任务栏底色上都立得住
    draw.polygon(_bolt_points(s, scale=1.16), fill=(10, 14, 20, 210))
    draw.polygon(_bolt_points(s, scale=1.0), fill=accent_rgb + (255,))
    return image.resize((size, size), Image.LANCZOS)


def _to_pixmap(image: Image.Image) -> QPixmap:
    """PIL RGBA 图像直接转 QPixmap，跳过 PNG 编解码开销。"""
    rgba = image.convert("RGBA")
    width, height = rgba.size
    data = rgba.tobytes("raw", "RGBA")
    qimage = QImage(data, width, height, width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())


@lru_cache(maxsize=32)
def app_icon(accent: str = "#22D3EE", state: str = "normal") -> QIcon:
    """窗口图标：提供多档尺寸，任务栏与 Alt-Tab 都清晰；按主色/状态缓存。"""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(_to_pixmap(create_icon_image(size, accent, state)))
    return icon


@lru_cache(maxsize=32)
def tray_icon(accent: str = "#22D3EE", state: str = "normal") -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48):
        icon.addPixmap(_to_pixmap(create_tray_image(size, accent, state)))
    return icon
