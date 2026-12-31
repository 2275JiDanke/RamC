"""i18n_catalog_ui_ad.py - 无障碍与高对比设置补齐（AP92，v0.68.0）。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "高对比模式",
        "高對比模式",
        "High contrast mode",
        "ハイ コントラスト モード",
    ),
    (
        "自动跟随 Windows 高对比设置；开启时强制使用高对比配色并关闭动效",
        "自動跟隨 Windows 高對比設定；開啟時強制使用高對比配色並關閉動效",
        "Follow the Windows high contrast setting automatically; On forces the high-contrast palette and turns off motion",
        "Windows のハイ コントラスト設定に自動で従います。「オン」はハイ コントラスト配色を強制し、モーションをオフにします",
    ),
    ("开启", "開啟", "On", "オン"),
    (
        "系统已开启「减少动效」：动画已自动关闭",
        "系統已開啟「減少動效」：動畫已自動關閉",
        "Reduced motion is enabled in Windows: animations are turned off automatically",
        "システムで「視覚効果のアニメーション」が無効です：アニメーションは自動でオフになりました",
    ),
    (
        "高对比模式已生效：已切换为黑底黄字高对比配色并关闭动效",
        "高對比模式已生效：已切換為黑底黃字高對比配色並關閉動效",
        "High contrast mode is active: black background, yellow highlights, high-contrast borders, motion off",
        "ハイ コントラスト モードが有効です：黒背景・黄色ハイライト・高コントラスト枠に切り替え、モーションをオフにしました",
    ),
    (
        "已跟随系统辅助功能设置：未启用高对比或减少动效",
        "已跟隨系統輔助功能設定：未啟用高對比或減少動效",
        "Following system accessibility settings: neither high contrast nor reduced motion is enabled",
        "システムのユーザー補助設定に従っています：ハイ コントラストもモーション軽減も有効ではありません",
    ),
    (
        "清理 {name} 的工作集",
        "清理 {name} 的工作集",
        "Clean working set for {name}",
        "{name} のワーキング セットをクリーン",
    ),
)
