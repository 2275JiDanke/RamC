"""i18n_catalog_ui_r.py - 清理价值 2.0（v0.68.0 / AP76）新增文案。"""

from __future__ import annotations

ROWS = (
    (
        "缺页 {n} 次 / 磁盘 {io} MB",
        "缺頁 {n} 次 / 磁碟 {io} MB",
        "Page faults {n} / disk {io} MB",
        "ページフォールト {n} 回 / ディスク {io} MB",
    ),
    ("未采样", "未採樣", "Not sampled", "未サンプリング"),
    (
        "{before} → {after} MB（{delta}）",
        "{before} → {after} MB（{delta}）",
        "{before} → {after} MB ({delta})",
        "{before} → {after} MB（{delta}）",
    ),
    ("变化 {delta}", "變化 {delta}", "Change {delta}", "変化 {delta}"),
    (
        "价值分解：有效回落 {eff} MB · 回填 {refill} MB · 代价 {cost} · 系统可用内存 {system}",
        "價值分解：有效回落 {eff} MB · 回填 {refill} MB · 代價 {cost} · 系統可用記憶體 {system}",
        "Value breakdown: effective drop {eff} MB · refill {refill} MB · cost {cost} · system available memory {system}",
        "価値内訳：有効な低下 {eff} MB · 再充填 {refill} MB · コスト {cost} · システム利用可能メモリ {system}",
    ),
    (
        "依据：{cleanups} 次带回读清理共 {cleaned}，实测有效回落 {effective}（{pct}%），约 {wasted} 被回填；最近一次回落 {latest}%。分档阈值：<40% 建议跳过、40–70% 建议省内存模式、≥70% 不提醒。",
        "依據：{cleanups} 次帶回讀清理共 {cleaned}，實測有效回落 {effective}（{pct}%），約 {wasted} 被回填；最近一次回落 {latest}%。分檔閾值：<40% 建議跳過、40–70% 建議省記憶體模式、≥70% 不提醒。",
        "Basis: {cleanups} cleanups with recheck cleaned {cleaned}, measured effective drop {effective} ({pct}%), about {wasted} refilled; latest drop {latest}%. Thresholds: <40% suggest skip, 40–70% suggest eco mode, >=70% no advice.",
        "根拠：再確認付きのクリーンアップ {cleanups} 回で計 {cleaned}、実測の有効低下 {effective}（{pct}%）、約 {wasted} が再充填。直近の低下 {latest}%。しきい値：40% 未満はスキップ推奨、40–70% は省メモリモード推奨、70% 以上は通知しません。",
    ),
    (
        "误报检查：最近一次已有效 {recent}/{total}（{pct}%）",
        "誤報檢查：最近一次已有效 {recent}/{total}（{pct}%）",
        "False-positive check: latest run effective {recent}/{total} ({pct}%)",
        "誤検知チェック：直近で有効 {recent}/{total}（{pct}%）",
    ),
    (
        "建议按多轮 60 秒回读的平均有效率判断；若被建议的 Agent 最近一次回读已 ≥70% 有效，记为一次可能误报。该指标仅用于评估建议质量，不会自动撤销建议或已设置的动作。",
        "建議按多輪 60 秒回讀的平均有效率判斷；若被建議的 Agent 最近一次回讀已 ≥70% 有效，記為一次可能誤報。該指標僅用於評估建議品質，不會自動撤銷建議或已設定的動作。",
        "Advice uses the average effectiveness across multiple 60 s rechecks; if an advised Agent's latest recheck is already >=70% effective, it is counted as a possible false positive. This metric only evaluates advice quality and never auto-revokes advice or applied actions.",
        "アドバイスは複数回の 60 秒再確認の平均有効率で判断します。対象 Agent の直近の再確認が 70% 以上有効なら、誤検知の可能性として数えます。この指標は助言の品質評価専用で、助言や適用済み操作を自動で取り消しません。",
    ),
    ("恢复一键优化", "恢復一鍵優化", "Restore to one-click optimize", "ワンクリック最適化に復帰"),
    ("一键优化跳过", "一鍵優化跳過", "Skip in one-click optimize", "ワンクリック最適化でスキップ"),
    (
        "该 Agent 已在一键优化跳过名单中，点此恢复",
        "該 Agent 已在一鍵優化跳過名單中，點此恢復",
        "This Agent is on the one-click skip list; click to restore",
        "この Agent はワンクリック最適化のスキップ対象です。クリックで復帰",
    ),
    (
        "一键优化会跳过该 Agent；手动勾选清理仍然生效",
        "一鍵優化會跳過該 Agent；手動勾選清理仍然生效",
        "One-click optimize will skip this Agent; manual selection still cleans it",
        "ワンクリック最適化ではこの Agent をスキップします。手動選択でのクリーンアップは有効です",
    ),
    ("恢复默认调度", "恢復預設排程", "Restore default scheduling", "既定のスケジューリングに戻す"),
    ("开启省内存模式", "開啟省記憶體模式", "Enable eco mode", "省メモリモードを有効化"),
    (
        "该 Agent 已有 {n} 个进程处于省内存模式；点此恢复默认调度（可撤销）",
        "該 Agent 已有 {n} 個處理程序處於省記憶體模式；點此恢復預設排程（可撤銷）",
        "{n} processes of this Agent are in eco mode; click to restore default scheduling (undoable)",
        "この Agent の {n} 個のプロセスが省メモリモードです。クリックで既定のスケジューリングに戻します（取り消し可能）",
    ),
    (
        "省内存模式（实验）未开启：请先到 设置 → 清理策略 打开；它只减少调度机会，不减少内存占用",
        "省記憶體模式（實驗）未開啟：請先到 設定 → 清理策略 開啟；它只減少排程機會，不減少記憶體佔用",
        "Eco mode (experimental) is off: turn it on in Settings -> Cleanup policy; it only reduces scheduling opportunities, not memory use",
        "省メモリモード（実験）は無効です：設定 → クリーンアップ方針 で有効にしてください。スケジューリング機会を減らすだけで、メモリ使用量は減りません",
    ),
    (
        "对当前运行进程开启省内存模式（实验）：只减少调度机会，不减少内存占用；可点此恢复默认调度",
        "對目前執行中的處理程序開啟省記憶體模式（實驗）：只減少排程機會，不減少記憶體佔用；可點此恢復預設排程",
        "Enable eco mode (experimental) for running processes: reduces scheduling opportunities only, not memory use; undo here by restoring default scheduling",
        "実行中のプロセスに省メモリモード（実験）を有効化：スケジューリング機会のみ減らし、メモリ使用量は減りません。ここから既定のスケジューリングに戻せます",
    ),
    (
        "确认加入一键优化跳过名单？",
        "確認加入一鍵優化跳過名單？",
        "Add to the one-click optimize skip list?",
        "ワンクリック最適化のスキップ対象に追加しますか？",
    ),
    (
        "将把「{name}」加入一键优化跳过名单：定时与一键优化不再清理它，手动勾选清理仍然生效，可随时在建议卡点击「恢复一键优化」撤销。\n\n{evidence}",
        "將把「{name}」加入一鍵優化跳過名單：定時與一鍵優化不再清理它，手動勾選清理仍然生效，可隨時在建議卡點擊「恢復一鍵優化」撤銷。\n\n{evidence}",
        'Add "{name}" to the one-click optimize skip list: scheduled and one-click cleanups will skip it, manual selection still cleans it, and you can undo anytime via "Restore to one-click optimize" in the advice card.\n\n{evidence}',
        "「{name}」をワンクリック最適化のスキップ対象に追加します：定期およびワンクリック最適化ではクリーンアップされず、手動選択は有効です。アドバイスカードの「ワンクリック最適化に復帰」でいつでも取り消せます。\n\n{evidence}",
    ),
    ("省内存模式未开启", "省記憶體模式未開啟", "Eco mode is off", "省メモリモードは無効です"),
    (
        "请先到 设置 → 清理策略 打开「省内存模式（实验）」，再回来应用建议。",
        "請先到 設定 → 清理策略 開啟「省記憶體模式（實驗）」，再回來套用建議。",
        'Turn on "Eco mode (experimental)" in Settings -> Cleanup policy, then come back to apply the advice.',
        "設定 → クリーンアップ方針 で「省メモリモード（実験）」を有効にしてから、もう一度アドバイスを適用してください。",
    ),
    (
        "确认开启省内存模式？",
        "確認開啟省記憶體模式？",
        "Enable eco mode?",
        "省メモリモードを有効にしますか？",
    ),
    (
        "将对「{name}」当前运行的进程开启省内存模式（实验）：只减少调度机会，不减少内存占用；可在建议卡点击「恢复默认调度」撤销。\n\n{evidence}",
        "將對「{name}」目前執行中的處理程序開啟省記憶體模式（實驗）：只減少排程機會，不減少記憶體佔用；可在建議卡點擊「恢復預設排程」撤銷。\n\n{evidence}",
        'Enable eco mode (experimental) for "{name}" running processes: reduces scheduling opportunities only, not memory use; undo via "Restore default scheduling" in the advice card.\n\n{evidence}',
        "「{name}」の実行中プロセスに省メモリモード（実験）を有効にします：スケジューリング機会のみ減らし、メモリ使用量は減りません。アドバイスカードの「既定のスケジューリングに戻す」で取り消せます。\n\n{evidence}",
    ),
)
