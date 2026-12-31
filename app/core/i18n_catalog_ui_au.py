"""i18n_catalog_ui_au.py - beta0.0.23 配色主题画廊与外观细化文案。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "配色主题",
        "配色主題",
        "Color theme",
        "カラーテーマ",
    ),
    (
        "每套配色同时带出主色、高亮点与极轻表面染色；点击「应用」统一换肤，也可在下方输入自定义主色",
        "每套配色同時帶出主色、高亮點與極輕表面染色；點擊「套用」統一換膚，也可在下方輸入自訂主色",
        "Each theme sets an accent, a highlight color and a subtle surface tint. Click Apply to switch, or enter a custom accent below",
        "各テーマはメインカラー・ハイライト・ごく淡い背景色をまとめて設定します。「適用」で切り替え、下の欄でカスタムメインカラーも入力できます",
    ),
    (
        "自定义颜色",
        "自訂顏色",
        "Custom color",
        "カスタムカラー",
    ),
    (
        "配色主题，主色 {accent}，高亮点 {spot}",
        "配色主題，主色 {accent}，高亮點 {spot}",
        "Color theme, accent {accent}, highlight {spot}",
        "カラーテーマ、メインカラー {accent}、ハイライト {spot}",
    ),
)
