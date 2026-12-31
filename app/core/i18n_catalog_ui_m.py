"""i18n_catalog_ui_m.py - v0.65.0 UI 精修新增词条（规则轮盘 / 说明页卡片 / 玻璃标签）。

每行四元组：(简体中文源文案, zh-TW, en, ja)。
"""

from __future__ import annotations

from typing import Tuple

Rows = Tuple[str, str, str, str]

ROWS: Tuple[Rows, ...] = (
    (
        "操作轮盘",
        "操作輪盤",
        "Action wheel",
        "操作ホイール",
    ),
    (
        "打开垂直滚轮，集中选择添加、试算、导入导出等规则操作",
        "開啟垂直滾輪，集中選擇新增、試算、匯入匯出等規則操作",
        "Open a vertical wheel to pick rule actions such as add, test, import and export in one place.",
        "垂直ホイールを開き、追加・テスト・インポート・エクスポートなどのルール操作をまとめて選択します。",
    ),
    (
        "规则操作轮盘",
        "規則操作輪盤",
        "Rule action wheel",
        "ルール操作ホイール",
    ),
    (
        "选择要执行的规则操作",
        "選擇要執行的規則操作",
        "Choose a rule action",
        "実行するルール操作を選択",
    ),
    (
        "滚轮或拖动选择，点击中间项执行",
        "滾輪或拖曳選擇，點擊中間項執行",
        "Scroll or drag to choose, then click the center item to run.",
        "ホイールまたはドラッグで選択し、中央の項目をクリックして実行します。",
    ),
    (
        "选择一个主题",
        "選擇一個主題",
        "Choose a topic",
        "トピックを選択",
    ),
    (
        "悬停卡片会挤开相邻主题，点击展开完整说明",
        "懸停卡片會擠開相鄰主題，點擊展開完整說明",
        "Hover a card to expand it and show a brief summary; click to open the full guide.",
        "カードにカーソルを合わせると広がって概要を表示し、クリックすると詳しい説明を開きます。",
    ),
    (
        "点击查看完整说明",
        "點擊查看完整說明",
        "Click to open the full guide",
        "クリックして詳しい説明を開く",
    ),
    (
        "返回全部主题",
        "返回全部主題",
        "Back to all topics",
        "すべてのトピックに戻る",
    ),
    (
        "回到七个主题卡片总览",
        "回到七個主題卡片總覽",
        "Return to the overview of seven topic cards.",
        "7 つのトピックカードの一覧に戻ります。",
    ),
    (
        "说明主题卡片",
        "說明主題卡片",
        "Guide topic cards",
        "ガイドのトピックカード",
    ),
    (
        "确认清理选中的 {count} 个文件？",
        "確認清理選取的 {count} 個檔案？",
        "Clean up the {count} selected files?",
        "選択した {count} ファイルをクリーンしますか？",
    ),
    (
        "合计 {size} · 年龄阈值 {age} · 类别：{categories}",
        "合計 {size} · 年齡閾值 {age} · 類別：{categories}",
        "Total {size} · Age threshold {age} · Categories: {categories}",
        "合計 {size} · 経過日数のしきい値 {age} · 種別：{categories}",
    ),
    (
        "这些文件会优先移入系统回收站，可在回收站中还原。\n"
        "白名单根目录、用户目录本身与程序数据目录永远不会被当作清理目标；"
        "被占用的文件会跳过并列入失败原因。",
        "這些檔案會優先移入系統資源回收筒，可在資源回收筒中還原。\n"
        "白名單根目錄、使用者目錄本身與程式資料目錄永遠不會被當作清理目標；"
        "被佔用的檔案會略過並列入失敗原因。",
        "These files will be moved to the system Recycle Bin first when possible, where you can restore them.\n"
        "Allowlist roots, the user profile folder itself and the app data folder are never cleanup targets; "
        "files in use are skipped and listed as failure reasons.",
        "これらのファイルは可能な限りシステムのごみ箱へ移動され、ごみ箱から復元できます。\n"
        "許可リストのルート、ユーザー フォルダー自体、アプリ データ フォルダーはクリーン対象外です。"
        "使用中のファイルはスキップされ、失敗理由に表示されます。",
    ),
    (
        "{days} 天",
        "{days} 天",
        "{days} days",
        "{days} 日",
    ),
)
