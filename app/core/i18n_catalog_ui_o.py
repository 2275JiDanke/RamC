"""i18n_catalog_ui_o.py - v0.65.2 周报 / 通知中心 / 规则页 UI 升级新增文案。"""

from __future__ import annotations

ROWS = (
    ("松手恢复", "鬆手恢復", "Release to restore", "離して復元"),
    ("倒带撤销", "倒帶撤銷", "Rewind to undo", "巻き戻して取り消す"),
    ("松手删除", "鬆手刪除", "Release to delete", "離して削除"),
    ("即将删除", "即將刪除", "Deleting soon", "まもなく削除"),
    (
        "按住往回拖：松手时进度过半恢复，否则删除这条通知",
        "按住往回拖：鬆手時進度過半恢復，否則刪除這則通知",
        "Hold and drag back: release past halfway to restore, otherwise this notification is deleted",
        "押したまま戻す：半分を超えて離すと復元、それ以外はこの通知を削除",
    ),
    (
        "删除这条通知（点击后按住倒带条往回拖，过半松手可恢复）",
        "刪除這則通知（點擊後按住倒帶條往回拖，過半鬆手可恢復）",
        "Delete this notification (click, then hold and drag the rewind bar back; release past halfway to restore)",
        "この通知を削除（クリック後、巻き戻しバーを押したまま戻し、半分を超えて離すと復元）",
    ),
    (
        "打开通知中心后自动标为已读",
        "開啟通知中心後自動標為已讀",
        "Automatically marked as read when the notification center opens",
        "通知センターを開くと自動的に既読になります",
    ),
    (
        "暂无通知 · 仅保存在本机",
        "暫無通知 · 僅保存在本機",
        "No notifications · Stored locally only",
        "通知はありません · この端末にのみ保存",
    ),
    (
        "共 {n} 条 · 仅保存在本机",
        "共 {n} 條 · 僅保存在本機",
        "{n} notifications · Stored locally only",
        "全 {n} 件 · この端末にのみ保存",
    ),
    ("本期概览", "本期概覽", "This period", "今回の概要"),
    (
        "只统计本地清理记录与 60 秒回读；导出文件全部离线生成",
        "只統計本地清理記錄與 60 秒回讀；匯出檔案全部離線產生",
        "Summarizes local cleanup history and 60-second readbacks; exports are generated offline",
        "ローカルのクリーン履歴と 60 秒後の再測定のみを集計し、書き出しはすべてオフラインで生成します",
    ),
    ("按报告清理量排序", "按報告清理量排序", "Sorted by reported cleanup", "レポートの解放量順"),
    (
        "行顺序 = 匹配优先级",
        "行順序 = 匹配優先級",
        "Row order = match priority",
        "行順 = マッチ優先度",
    ),
    (
        "内置规则可禁用不可删除，自定义规则可自由增删改；排在前面的规则先命中。",
        "內建規則可停用不可刪除，自訂規則可自由增刪改；排在前面的規則先命中。",
        "Built-in rules can be disabled but not deleted; custom rules can be edited freely. Earlier rows match first.",
        "組み込みルールは無効化のみ可能で削除不可、カスタムルールは自由に編集できます。上の行が優先的に一致します。",
    ),
    ("规则列表", "規則列表", "Rule list", "ルール一覧"),
    (
        "拖拽整行或 Ctrl+↑/↓ 调整匹配优先级",
        "拖曳整行或 Ctrl+↑/↓ 調整匹配優先級",
        "Drag a row or press Ctrl+↑/↓ to change match priority",
        "行をドラッグするか Ctrl+↑/↓ でマッチ優先度を変更",
    ),
    (
        "拖拽整行排序 · Ctrl+↑/↓ 移动 · Ctrl+Z 撤销 · 双击「限值 MB」改单 Agent 限值",
        "拖曳整行排序 · Ctrl+↑/↓ 移動 · Ctrl+Z 撤銷 · 雙擊「限值 MB」改單一 Agent 限值",
        "Drag rows to reorder · Ctrl+↑/↓ to move · Ctrl+Z to undo · Double-click “Limit MB” to set a per-agent limit",
        "行をドラッグして並べ替え · Ctrl+↑/↓ で移動 · Ctrl+Z で元に戻す · 「上限 MB」をダブルクリックして個別上限を設定",
    ),
    (
        "没有匹配的规则，清空搜索框后再试。",
        "沒有符合的規則，清空搜尋框後再試。",
        "No matching rules. Clear the search box and try again.",
        "一致するルールがありません。検索ボックスを空にしてもう一度お試しください。",
    ),
)
