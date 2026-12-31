"""i18n_catalog_ui_ap.py - beta0.0.12 AP-174 设置页模糊搜索四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "搜索设置（Ctrl+F）",
        "搜尋設定（Ctrl+F）",
        "Search settings (Ctrl+F)",
        "設定を検索（Ctrl+F）",
    ),
    (
        "搜索设置",
        "搜尋設定",
        "Search settings",
        "設定を検索",
    ),
    (
        "按 Ctrl+F 聚焦；↑↓ 选择，回车跳转，Esc 清空关闭",
        "按 Ctrl+F 聚焦；↑↓ 選擇，Enter 跳轉，Esc 清空關閉",
        "Ctrl+F to focus; ↑↓ to select, Enter to jump, Esc to clear and close",
        "Ctrl+F でフォーカス、↑↓ で選択、Enter で移動、Esc でクリアして閉じる",
    ),
    (
        "搜索结果",
        "搜尋結果",
        "Search results",
        "検索結果",
    ),
    (
        "输入至少 2 个字，或选择分类：清理 / 监控 / 外观 / 语言 / 规则 / 更新 / 备份 / 诊断",
        "輸入至少 2 個字，或選擇分類：清理 / 監控 / 外觀 / 語言 / 規則 / 更新 / 備份 / 診斷",
        "Type at least 2 characters, or pick a category: cleanup / monitoring / appearance / language / rules / updates / backup / diagnostics",
        "2 文字以上入力するか、カテゴリを選択：クリーン / 監視 / 外観 / 言語 / ルール / 更新 / バックアップ / 診断",
    ),
    (
        "没有找到匹配设置，试试：清理 / 监控 / 外观 / 语言 / 规则 / 更新 / 备份 / 诊断",
        "找不到符合的設定，試試：清理 / 監控 / 外觀 / 語言 / 規則 / 更新 / 備份 / 診斷",
        "No matching settings. Try: cleanup / monitoring / appearance / language / rules / updates / backup / diagnostics",
        "一致する設定がありません。お試しください：クリーン / 監視 / 外観 / 言語 / ルール / 更新 / バックアップ / 診断",
    ),
    (
        "找到 {count} 项设置 · ↑↓ 选择，回车跳转，Esc 关闭",
        "找到 {count} 項設定 · ↑↓ 選擇，Enter 跳轉，Esc 關閉",
        "Found {count} settings · ↑↓ to select, Enter to jump, Esc to close",
        "{count} 件の設定が見つかりました · ↑↓ で選択、Enter で移動、Esc で閉じる",
    ),
    (
        "高级模式可见",
        "進階模式可見",
        "Visible in Advanced mode",
        "詳細モードで表示",
    ),
    (
        "由企业策略管理",
        "由企業原則管理",
        "Managed by organization policy",
        "組織ポリシーで管理",
    ),
    (
        "未找到该设置",
        "找不到該設定",
        "Setting not found",
        "設定が見つかりません",
    ),
    (
        "已切换到高级模式以显示该设置",
        "已切換至進階模式以顯示該設定",
        "Switched to Advanced mode to show this setting",
        "この設定を表示するため詳細モードに切り替えました",
    ),
    (
        "套用场景预设",
        "套用場景預設",
        "Apply scene preset",
        "シーンプリセットを適用",
    ),
    (
        "将套用「{name}」预设：{summary}。确定要覆盖当前相关设置吗？",
        "將套用「{name}」預設：{summary}。確定要覆蓋目前相關設定嗎？",
        "Apply the “{name}” preset: {summary}. Overwrite the related current settings?",
        "「{name}」プリセット（{summary}）を適用します。関連する現在の設定を上書きしますか？",
    ),
    (
        "套用",
        "套用",
        "Apply",
        "適用",
    ),
    (
        "取消",
        "取消",
        "Cancel",
        "キャンセル",
    ),
)
