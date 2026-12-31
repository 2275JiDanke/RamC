"""i18n_catalog_ui_z.py - AP85 磁盘体验四语文案。"""

ROW_COUNT = 20

ROWS = (
    ("{n} 类白名单", "{n} 類白名單", "{n} allowlisted categories", "{n} カテゴリ（許可リスト）"),
    (
        "计划提醒：定期提醒我检查磁盘清理",
        "計畫提醒：定期提醒我檢查磁碟清理",
        "Scheduled reminder: periodically remind me to check disk cleanup",
        "予定リマインダー：ディスクのクリーンアップ確認を定期的に通知",
    ),
    (
        "只发送应用内通知提醒你检查磁盘清理，不会自动删除任何文件，也不会自动执行清理。",
        "只發送應用內通知提醒你檢查磁碟清理，不會自動刪除任何檔案，也不會自動執行清理。",
        "Sends only an in-app notification to remind you to check disk cleanup; it never deletes files or runs cleanup automatically.",
        "アプリ内通知のみでディスクのクリーンアップ確認を通知します。ファイルを自動で削除したり、クリーンアップを自動実行したりしません。",
    ),
    ("提醒间隔", "提醒間隔", "Reminder interval", "通知間隔"),
    ("{days} 天", "{days} 天", "{days} days", "{days} 日"),
    (
        "计划提醒未开启（只提醒，不自动删除任何文件）",
        "計畫提醒未開啟（只提醒，不自動刪除任何檔案）",
        "Scheduled reminder is off (reminder only, no automatic file deletion)",
        "予定リマインダーはオフです（通知のみ、ファイルの自動削除なし）",
    ),
    (
        "可回收预估：尚未扫描",
        "可回收預估：尚未掃描",
        "Reclaim estimate: not scanned yet",
        "回収見込み：未スキャン",
    ),
    (
        "上次清理：尚无记录",
        "上次清理：尚無記錄",
        "Last cleanup: no record yet",
        "前回のクリーンアップ：記録なし",
    ),
    (
        "计划提醒已到期：将发送应用内通知（只提醒，不自动删除）",
        "計畫提醒已到期：將傳送應用內通知（只提醒，不自動刪除）",
        "Scheduled reminder is due: an in-app notification will be sent (reminder only, no automatic deletion)",
        "予定リマインダーの期限です：アプリ内通知を送信します（通知のみ、自動削除なし）",
    ),
    (
        "下次提醒：{time}（只提醒，不自动删除）",
        "下次提醒：{time}（只提醒，不自動刪除）",
        "Next reminder: {time} (reminder only, no automatic deletion)",
        "次回通知：{time}（通知のみ、自動削除なし）",
    ),
    (
        "上次清理：{time} · 清理 {ok} 项，失败 {failed} 项，释放 {size}（优先移入回收站）",
        "上次清理：{time} · 清理 {ok} 項，失敗 {failed} 項，釋放 {size}（優先移至資源回收筒）",
        "Last cleanup: {time} · {ok} cleaned, {failed} failed, {size} freed (Recycle Bin preferred)",
        "前回のクリーンアップ：{time} · {ok} 件を削除、{failed} 件失敗、{size} を解放（ごみ箱を優先）",
    ),
    (
        "上次清理：{time} · 清理 {ok} 项，释放 {size}（优先移入回收站）",
        "上次清理：{time} · 清理 {ok} 項，釋放 {size}（優先移至資源回收筒）",
        "Last cleanup: {time} · {ok} cleaned, {size} freed (Recycle Bin preferred)",
        "前回のクリーンアップ：{time} · {ok} 件を削除、{size} を解放（ごみ箱を優先）",
    ),
    (
        "可回收预估：{size}（{n} 项）；已勾选预计释放 {selected}；默认移入回收站，清空回收站前不会真正腾出磁盘空间",
        "可回收預估：{size}（{n} 項）；已勾選預計釋放 {selected}；預設移至資源回收筒，清空資源回收筒前不會真正騰出磁碟空間",
        "Reclaim estimate: {size} ({n} items); selected estimate {selected}; items go to the Recycle Bin by default, so disk space is not freed until the Recycle Bin is emptied",
        "回収見込み：{size}（{n} 件）；選択分の見込み解放 {selected}；既定ではごみ箱へ移動するため、ごみ箱を空にするまでディスク容量は実際には増えません",
    ),
    (
        "可回收预估：{size}（{n} 项）；默认移入回收站，清空回收站前不会真正腾出磁盘空间",
        "可回收預估：{size}（{n} 項）；預設移至資源回收筒，清空資源回收筒前不會真正騰出磁碟空間",
        "Reclaim estimate: {size} ({n} items); items go to the Recycle Bin by default, so disk space is not freed until the Recycle Bin is emptied",
        "回収見込み：{size}（{n} 件）；既定ではごみ箱へ移動するため、ごみ箱を空にするまでディスク容量は実際には増えません",
    ),
    (
        "；扫描结果已截断，实际可回收空间可能更大",
        "；掃描結果已截斷，實際可回收空間可能更大",
        "; scan results were truncated, so actual reclaimable space may be larger",
        "。スキャン結果が切り詰められたため、実際の回収可能容量はさらに大きい可能性があります",
    ),
    (
        "可回收预估：0 B（0 项）",
        "可回收預估：0 B（0 項）",
        "Reclaim estimate: 0 B (0 items)",
        "回収見込み：0 B（0 件）",
    ),
    (
        "共发现 {n} 个大文件（≥{min} MB），合计 {size}，展示前 {shown} 个；已扫描 {scanned} 个文件（只读）",
        "共發現 {n} 個大檔案（≥{min} MB），合計 {size}，顯示前 {shown} 個；已掃描 {scanned} 個檔案（唯讀）",
        "Found {n} large files (≥{min} MB), {size} total, showing first {shown}; scanned {scanned} files (read-only)",
        "{n} 個の大きなファイル（≥{min} MB）を検出、合計 {size}、先頭 {shown} 個を表示；{scanned} ファイルをスキャン（読み取り専用）",
    ),
    (
        "发现 {n} 组重复文件（涉及 {files} 个文件），理论可省 {size}；展示前 {shown} 组（只读，不提供删除）",
        "發現 {n} 組重複檔案（涉及 {files} 個檔案），理論可省 {size}；顯示前 {shown} 組（唯讀，不提供刪除）",
        "Found {n} duplicate groups ({files} files), {size} theoretically saveable; showing first {shown} groups (read-only, no deletion)",
        "{n} 組の重複ファイル（{files} ファイル）を検出、理論上の節約量 {size}；先頭 {shown} 組を表示（読み取り専用、削除不可）",
    ),
    (
        "该检查磁盘清理了",
        "該檢查磁碟清理了",
        "Time to check disk cleanup",
        "ディスクのクリーンアップ時期です",
    ),
    (
        "已到磁盘清理提醒间隔；打开「磁盘清理」页扫描并按需手动勾选清理。只提醒，不会自动删除任何文件。",
        "已到磁碟清理提醒間隔；開啟「磁碟清理」頁掃描並依需要手動勾選清理。只提醒，不會自動刪除任何檔案。",
        "The disk cleanup reminder interval has elapsed; open the Disk Cleanup page to scan and manually select items. Reminder only, no files are deleted automatically.",
        "ディスクのクリーンアップ通知間隔が経過しました。「ディスクのクリーンアップ」ページでスキャンし、必要な項目を手動で選択してください。通知のみで、ファイルは自動削除されません。",
    ),
)
