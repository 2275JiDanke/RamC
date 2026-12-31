"""i18n_catalog_ui_x.py - AP83 智能跳过名单、限时恢复与量化指标四语文案。"""

ROW_COUNT = 19

ROWS = (
    (
        "7 天后自动恢复一键优化，无需手动撤销；到期前仍可随时点「恢复一键优化」",
        "7 天後自動恢復一鍵最佳化，無需手動撤銷；到期前仍可隨時點「恢復一鍵最佳化」",
        'Automatically restore one-click optimize after 7 days; no manual undo needed, and you can still click "Restore to one-click optimize" anytime before expiry',
        "7 日後にワンクリック最適化を自動的に復元します。手動での取り消しは不要で、期限前でもいつでも「ワンクリック最適化に復帰」を押せます",
    ),
    (
        "「{name}」已限时跳过 {days} 天，到期自动恢复",
        "「{name}」已限時略過 {days} 天，到期自動恢復",
        '"{name}" skipped in one-click optimize for {days} days; auto-restores on expiry',
        "「{name}」を {days} 日間、期間限定でスキップ対象にしました。期限と同時に自動復元されます",
    ),
    (
        "将把「{name}」限时加入一键优化跳过名单 {days} 天：到期后自动恢复，期间定时与一键优化不再清理它，手动勾选清理仍然生效，也可随时点「恢复一键优化」。\n\n{evidence}",
        "將把「{name}」限時加入一鍵最佳化略過名單 {days} 天：到期後自動恢復，期間定時與一鍵最佳化不再清理它，手動勾選清理仍然生效，也可隨時點「恢復一鍵最佳化」。\n\n{evidence}",
        'Add "{name}" to the one-click optimize skip list for {days} days: it auto-restores on expiry; scheduled and one-click cleanups will skip it during this period, manual selection still cleans it, and you can click "Restore to one-click optimize" anytime.\n\n{evidence}',
        "「{name}」を {days} 日間、ワンクリック最適化のスキップ対象に追加します。期限後に自動復元され、期間中は定期・ワンクリック最適化でクリーンされません。手動選択は有効で、「ワンクリック最適化に復帰」でいつでも取り消せます。\n\n{evidence}",
    ),
    (
        "建议按多轮 60 秒回读的平均有效率判断；若被建议的 Agent 最近一次回读已 ≥70% 有效，记为一次可能误报。该指标仅用于评估建议质量，不会自动撤销建议或已设置的动作。跳过建议采纳率只统计「清了也白清」（平均回落 < 40%）的建议；清理有效率为全部带回读记录的实测回落 / 报告释放。",
        "建議按多輪 60 秒回讀的平均有效率判斷；若被建議的 Agent 最近一次回讀已 ≥70% 有效，記為一次可能誤報。該指標僅用於評估建議品質，不會自動撤銷建議或已設定的動作。略過建議採納率只統計「清了也白清」（平均回落 < 40%）的建議；清理有效率為全部帶回讀記錄的實測回落 / 報告釋放。",
        'Suggestions use the average effectiveness across multiple 60-second read-backs; if the latest read-back is ≥70% effective, it counts as a possible false positive. The metric only evaluates suggestion quality and never automatically revokes advice or configured actions. Skip-suggestion adoption only counts "cleaned in vain" (average drop < 40%) suggestions; cleanup effectiveness is the measured drop divided by reported freed memory across all read-back records.',
        "提案は複数回の 60 秒読み戻しの平均有効率で判定します。対象 Agent の直近の読み戻しが ≥70% 有効な場合は「誤検知の可能性」として数えます。この指標は提案品質の評価のみに使い、提案や設定済みの操作を自動的に取り消しません。スキップ提案の採用率は「クリーンしても意味がない」（平均低下 < 40%）提案のみを集計し、クリーン有効率は読み戻しのある全記録の実測低下 / 報告解放量です。",
    ),
    (
        "确认限时跳过 {days} 天？",
        "確認限時略過 {days} 天？",
        "Skip for {days} days?",
        "{days} 日間の期間限定スキップにしますか？",
    ),
    (
        "该 Agent 已限时跳过至 {when}，点此立即恢复",
        "該 Agent 已限時略過至 {when}，點此立即恢復",
        "This Agent is skipped until {when}; click to restore now",
        "この Agent は {when} まで期間限定でスキップ中です。クリックで今すぐ復元",
    ),
    (
        "误报检查：最近一次已有效 {recent}/{total}（{pct}%） · 跳过建议采纳 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次带回读）",
        "誤報檢查：最近一次已有效 {recent}/{total}（{pct}%） · 略過建議採納 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次帶回讀）",
        "False-positive check: latest effective {recent}/{total} ({pct}%) · Skip suggestion adoption {adopted}/{recommended} ({adoption}) · Cleanup effectiveness {effective} ({settled} read-backs)",
        "誤検知チェック：直近の有効 {recent}/{total}（{pct}%） · スキップ提案の採用 {adopted}/{recommended}（{adoption}） · クリーン有効率 {effective}（読み戻し {settled} 回）",
    ),
    (
        "限时跳过已到期，已自动恢复：{names}",
        "限時略過已到期，已自動恢復：{names}",
        "Timed skips expired and were restored automatically: {names}",
        "期間限定スキップの期限が切れたため自動復元しました：{names}",
    ),
    (
        "本期回弹偏高（60 秒有效回落率 < 70%）的 Agent 有 {total} 个，其中 {adopted} 个已加入跳过名单（采纳率 {pct}%）。",
        "本期回彈偏高（60 秒有效回落率 < 70%）的 Agent 有 {total} 個，其中 {adopted} 個已加入略過名單（採納率 {pct}%）。",
        "{total} Agents had high rebound this period (60-second effective drop < 70%); {adopted} are on the skip list (adoption {pct}%).",
        "今期は反発が高い（60 秒有効低下率 < 70%）Agent が {total} 個、うち {adopted} 個がスキップリストに追加済みです（採用率 {pct}%）。",
    ),
    (
        "限时跳过：{name}（{when} 自动恢复）",
        "限時略過：{name}（{when} 自動恢復）",
        "Timed skip: {name} (auto-restores {when})",
        "期間限定スキップ：{name}（{when} に自動復元）",
    ),
    (
        "限时，{when} 自动恢复",
        "限時，{when} 自動恢復",
        "Timed, auto-restores {when}",
        "期間限定、{when} に自動復元",
    ),
    (
        "到期自动恢复：{when}",
        "到期自動恢復：{when}",
        "Auto-restores at: {when}",
        "期限到来で自動復元：{when}",
    ),
    (
        "已按时间恢复 {n} 个到期的跳过项",
        "已按時間恢復 {n} 個到期的略過項",
        "Restored {n} expired skipped Agents by time",
        "期限切れのスキップ項目を {n} 個、時間で復元しました",
    ),
    (
        "已按时间自动恢复 {n} 个到期的跳过项",
        "已按時間自動恢復 {n} 個到期的略過項",
        "Automatically restored {n} expired skipped Agents by time",
        "期限切れのスキップ項目を {n} 個、時間で自動復元しました",
    ),
    ("恢复已到期", "恢復已到期", "Restore expired", "期限切れを復元"),
    (
        "按时间恢复：把已经到期的限时跳过移出名单并落盘",
        "按時間恢復：把已經到期的限時略過移出名單並落盤",
        "Restore by time: remove expired timed skips from the list and save",
        "時間で復元：期限切れの期間限定スキップをリストから外して保存します",
    ),
    ("永久有效", "永久有效", "Permanent", "無期限"),
    (
        "没有已到期的限时跳过项",
        "沒有已到期的限時略過項",
        "No expired timed skips",
        "期限切れの期間限定スキップはありません",
    ),
    (
        "跳过建议采纳 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次带回读） · 当前跳过 {skipped} 个",
        "略過建議採納 {adopted}/{recommended}（{adoption}） · 清理有效率 {effective}（{settled} 次帶回讀） · 目前略過 {skipped} 個",
        "Skip suggestion adoption {adopted}/{recommended} ({adoption}) · Cleanup effectiveness {effective} ({settled} read-backs) · {skipped} currently skipped",
        "スキップ提案の採用 {adopted}/{recommended}（{adoption}） · クリーン有効率 {effective}（読み戻し {settled} 回） · 現在 {skipped} 個スキップ中",
    ),
)
