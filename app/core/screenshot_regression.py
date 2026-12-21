"""AP94：UI 截图回归判定核心。

不要求逐像素哈希一致（字体抗锯齿 / 小版本 Qt 会带来噪声），改为检查：
尺寸一致、非空画面、整体平均色差、8×6 区域平均色差、量化颜色数量比例。
空白页、主题失效、大片区域丢失等真实退化会被拦截，纯字体渲染差异可容忍。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

GRID_COLS = 8
GRID_ROWS = 6
SAMPLE_W = 64
SAMPLE_H = 48

MAX_MEAN_DELTA = 12.0
MAX_CELL_DELTA = 32.0
MIN_COLOR_RATIO = 0.35
MIN_LUMA_STD = 2.0


@dataclass(frozen=True)
class ImageStats:
    width: int
    height: int
    mean_rgb: Tuple[float, float, float]
    luma_std: float
    color_count: int
    cells: List[Tuple[float, float, float]]


@dataclass(frozen=True)
class ImageCompare:
    ok: bool
    reasons: Tuple[str, ...]


def _quant_key(red: int, green: int, blue: int) -> int:
    return ((red >> 4) << 8) | ((green >> 4) << 4) | (blue >> 4)


def analyze_image(image: QImage) -> ImageStats:
    if image.isNull():
        return ImageStats(0, 0, (0.0, 0.0, 0.0), 0.0, 0, [])
    scaled = image.scaled(
        SAMPLE_W,
        SAMPLE_H,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGB32)
    width, height = scaled.width(), scaled.height()
    total_r = total_g = total_b = 0
    luma_values: List[float] = []
    colors: set[int] = set()
    cell_w = max(1, width // GRID_COLS)
    cell_h = max(1, height // GRID_ROWS)
    cell_sums = [[[0, 0, 0, 0] for _ in range(GRID_COLS)] for _ in range(GRID_ROWS)]
    for y in range(height):
        row = y // cell_h
        if row >= GRID_ROWS:
            row = GRID_ROWS - 1
        for x in range(width):
            col = x // cell_w
            if col >= GRID_COLS:
                col = GRID_COLS - 1
            color = scaled.pixelColor(x, y)
            red, green, blue = color.red(), color.green(), color.blue()
            total_r += red
            total_g += green
            total_b += blue
            luma_values.append(0.2126 * red + 0.7152 * green + 0.0722 * blue)
            colors.add(_quant_key(red, green, blue))
            bucket = cell_sums[row][col]
            bucket[0] += red
            bucket[1] += green
            bucket[2] += blue
            bucket[3] += 1

    pixels = max(1, width * height)
    mean_rgb = (total_r / pixels, total_g / pixels, total_b / pixels)
    mean_luma = sum(luma_values) / max(1, len(luma_values))
    variance = sum((v - mean_luma) ** 2 for v in luma_values) / max(1, len(luma_values))
    cells: List[Tuple[float, float, float]] = []
    for row in range(GRID_ROWS):
        for col in range(GRID_COLS):
            red, green, blue, count = cell_sums[row][col]
            count = max(1, count)
            cells.append((red / count, green / count, blue / count))
    return ImageStats(
        width=image.width(),
        height=image.height(),
        mean_rgb=mean_rgb,
        luma_std=variance ** 0.5,
        color_count=len(colors),
        cells=cells,
    )


def compare_images(
    baseline: QImage,
    current: QImage,
    *,
    max_mean_delta: float = MAX_MEAN_DELTA,
    max_cell_delta: float = MAX_CELL_DELTA,
    min_color_ratio: float = MIN_COLOR_RATIO,
) -> ImageCompare:
    if baseline.isNull() or current.isNull():
        return ImageCompare(False, ("截图文件为空或无法读取",))
    if baseline.size() != current.size():
        return ImageCompare(
            False,
            (
                f"尺寸不一致：基线 {baseline.width()}×{baseline.height()}，"
                f"当前 {current.width()}×{current.height()}",
            ),
        )
    base = analyze_image(baseline)
    cur = analyze_image(current)
    reasons: List[str] = []
    if cur.luma_std < MIN_LUMA_STD:
        reasons.append(f"当前截图近似空白（亮度标准差 {cur.luma_std:.2f}）")
    mean_delta = max(
        abs(base.mean_rgb[i] - cur.mean_rgb[i]) for i in range(3)
    )
    if mean_delta > max_mean_delta:
        reasons.append(f"整体平均色差 {mean_delta:.1f} > {max_mean_delta:.1f}")
    cell_delta = 0.0
    for b_cell, c_cell in zip(base.cells, cur.cells, strict=False):
        for i in range(3):
            cell_delta = max(cell_delta, abs(b_cell[i] - c_cell[i]))
    if cell_delta > max_cell_delta:
        reasons.append(f"区域平均色差 {cell_delta:.1f} > {max_cell_delta:.1f}")
    max_colors = max(base.color_count, cur.color_count, 1)
    color_ratio = min(base.color_count, cur.color_count) / max_colors
    if color_ratio < min_color_ratio:
        reasons.append(
            f"量化颜色数量比例 {color_ratio:.2f} < {min_color_ratio:.2f}"
            f"（基线 {base.color_count}，当前 {cur.color_count}）"
        )
    return ImageCompare(ok=not reasons, reasons=tuple(reasons))


def compare_files(baseline_path, current_path) -> ImageCompare:
    baseline = QImage(str(baseline_path))
    current = QImage(str(current_path))
    return compare_images(baseline, current)