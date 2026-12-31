"""i18n_catalog_ui_u.py - AP80 时段基线异常四语文案。"""

ROW_COUNT = 9

ROWS = (
    (
        "时段基线异常提醒",
        "時段基線異常提醒",
        "Time-slot baseline anomaly alerts",
        "時間帯ベースライン異常通知",
    ),
    (
        "用本地趋势库学习每个 Agent 每天各小时段的常态；至少积累 3 天历史后，"
        "只有占用同时达到基线的 1.5 倍且高出 150 MB 才提醒。可随时关闭，不影响其他告警",
        "用本地趨勢庫學習每個 Agent 每天各小時段的常態；至少累積 3 天歷史後，"
        "只有佔用同時達到基線的 1.5 倍且高出 150 MB 才提醒。可隨時關閉，不影響其他告警",
        "Learns each Agent's normal usage for every hour of the day from the local "
        "trend database. After at least 3 days of history, it alerts only when usage is "
        "both 1.5x the baseline and at least 150 MB higher. Turn it off anytime without "
        "affecting other alerts",
        "ローカルのトレンドデータベースから、各 Agent の時間帯ごとの通常値を学習します。"
        "3 日分以上の履歴がたまった後、使用量が基準値の 1.5 倍かつ 150 MB 以上高い場合だけ通知します。"
        "いつでもオフにでき、他の通知には影響しません",
    ),
    (
        "基线异常冷却",
        "基線異常冷卻",
        "Baseline anomaly cooldown",
        "ベースライン異常クールダウン",
    ),
    (
        "偏离时段基线",
        "偏離時段基線",
        "Deviates from time-slot baseline",
        "時間帯ベースラインから逸脱",
    ),
    (
        "{name} 当前 {gb} GB，明显高于 {hour} 点时段基线 {base} MB。",
        "{name} 目前 {gb} GB，明顯高於 {hour} 點時段基線 {base} MB。",
        "{name} is using {gb} GB, well above its {hour}:00 time-slot baseline of {base} MB.",
        "{name} は現在 {gb} GB で、{hour} 時台のベースライン {base} MB を大きく上回っています。",
    ),
    (
        "高于触发阈值 {threshold} MB；可能是任务变重或内存未释放，建议先查看详情。",
        "高於觸發閾值 {threshold} MB；可能是任務變重或記憶體未釋放，建議先查看詳情。",
        "Above the trigger threshold of {threshold} MB; the task may have grown heavier or "
        "memory is not being released. Check details before reclaiming.",
        "トリガーしきい値 {threshold} MB を超えています。処理が重くなったかメモリが解放されていない可能性があるため、"
        "先に詳細を確認してください。",
    ),
    (
        "时段基线提醒：{name}",
        "時段基線提醒：{name}",
        "Time-slot baseline alert: {name}",
        "時間帯ベースライン通知：{name}",
    ),
    (
        "「{name}」偏离时段基线",
        "「{name}」偏離時段基線",
        "“{name}” deviates from its time-slot baseline",
        "「{name}」が時間帯ベースラインから逸脱しました",
    ),
    (
        "当前 {now} MB，{hour} 点基线 {base} MB（{ratio} 倍，阈值 {threshold} MB）。",
        "目前 {now} MB，{hour} 點基線 {base} MB（{ratio} 倍，閾值 {threshold} MB）。",
        "Current usage {now} MB vs. {hour}:00 baseline {base} MB ({ratio}x, threshold {threshold} MB).",
        "現在 {now} MB、{hour} 時台のベースライン {base} MB（{ratio} 倍、しきい値 {threshold} MB）。",
    ),
)
