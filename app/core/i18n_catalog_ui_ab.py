"""i18n_catalog_ui_ab.py - 动态提示与错误文案补齐（AP91，v0.68.0）。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    ("限时跳过 7 天", "限時略過 7 天", "Skip for 7 days", "7 日間スキップ"),
    ("{count} / {max} 条", "{count} / {max} 條", "{count} / {max} entries", "{count} / {max} 件"),
    ("\u3000显示 {n} 条", "\u3000顯示 {n} 條", "\u3000Showing {n} rows", "\u3000{n} 件を表示"),
    ("失败", "失敗", "Failed", "失敗"),
    ("保存失败", "儲存失敗", "Save failed", "保存に失敗しました"),
    (
        " · 本轮淘汰 {n} 条",
        " · 本輪淘汰 {n} 條",
        " · {n} pruned this round",
        " · 今回の除外 {n} 件",
    ),
)
