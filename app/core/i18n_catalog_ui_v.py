"""i18n_catalog_ui_v.py - AP81 自适应默认值四语文案。"""

ROW_COUNT = 28

ROWS = (
    (
        "机械硬盘",
        "機械硬碟",
        "Mechanical hard drive",
        "ハードディスク",
    ),
    (
        "磁盘类型未识别",
        "磁碟類型未識別",
        "Disk type not detected",
        "ディスク種類を判別できません",
    ),
    (
        "笔记本（电池供电）",
        "筆記型電腦（電池供電）",
        "Laptop (on battery)",
        "ノートPC（バッテリー駆動）",
    ),
    (
        "笔记本（接电源）",
        "筆記型電腦（接上電源）",
        "Laptop (plugged in)",
        "ノートPC（電源接続）",
    ),
    (
        "台式机",
        "桌上型電腦",
        "Desktop",
        "デスクトップ",
    ),
    (
        "检测到：{tier} GB 内存 · {disk} · {device}",
        "偵測到：{tier} GB 記憶體 · {disk} · {device}",
        "Detected: {tier} GB RAM · {disk} · {device}",
        "検出：{tier} GB メモリ · {disk} · {device}",
    ),
    (
        "推荐：告警阈值 {alert} MB · 单 Agent 限值 {limit} MB · 告警冷却 {acd} 秒 · "
        "单 Agent 冷却 {lcd} 秒 · 扫描每 {scan} 秒 · 小进程阈值 {minp} MB · "
        "定时冷却 {scd} 分钟 · 定时频率每天 {freq} 次",
        "推薦：告警閾值 {alert} MB · 單 Agent 限值 {limit} MB · 告警冷卻 {acd} 秒 · "
        "單 Agent 冷卻 {lcd} 秒 · 掃描每 {scan} 秒 · 小程式閾值 {minp} MB · "
        "定時冷卻 {scd} 分鐘 · 定時頻率每天 {freq} 次",
        "Recommended: alert threshold {alert} MB · per-Agent limit {limit} MB · "
        "alert cooldown {acd} s · per-Agent cooldown {lcd} s · scan every {scan} s · "
        "small-process threshold {minp} MB · schedule cooldown {scd} min · "
        "schedule frequency {freq}x per day",
        "推奨：アラートしきい値 {alert} MB · 単一 Agent 上限 {limit} MB · "
        "アラートクールダウン {acd} 秒 · 単一 Agent クールダウン {lcd} 秒 · "
        "スキャン間隔 {scan} 秒 · 小さなプロセスのしきい値 {minp} MB · "
        "定期実行クールダウン {scd} 分 · 1 日の定期実行回数 {freq} 回",
    ),
    (
        "按 {tier} GB 内存档推荐",
        "依 {tier} GB 記憶體檔位推薦",
        "Recommended for the {tier} GB memory tier",
        "{tier} GB メモリ帯向けの推奨値",
    ),
    (
        " · 已按机械硬盘放宽扫描与定时间隔",
        " · 已依機械硬碟放寬掃描與定時間隔",
        " · scan and schedule intervals relaxed for a mechanical hard drive",
        " · ハードディスクに合わせてスキャンと定期実行の間隔を緩めています",
    ),
    (
        " · 已按电池供电放宽扫描与定时间隔",
        " · 已依電池供電放寬掃描與定時間隔",
        " · scan and schedule intervals relaxed on battery power",
        " · バッテリー駆動に合わせてスキャンと定期実行の間隔を緩めています",
    ),
    (
        "当前：推荐默认值",
        "目前：推薦預設值",
        "Current: recommended defaults",
        "現在：推奨既定値",
    ),
    (
        "当前：官方默认值",
        "目前：官方預設值",
        "Current: official defaults",
        "現在：公式既定値",
    ),
    (
        "当前：自定义（与推荐值和官方默认都不同）",
        "目前：自訂（與推薦值和官方預設都不同）",
        "Current: custom (differs from both recommended and official defaults)",
        "現在：カスタム（推奨値と公式既定値のどちらとも異なります）",
    ),
    (
        "自适应默认",
        "自適應預設",
        "Adaptive defaults",
        "アダプティブ既定値",
    ),
    (
        "按这台电脑的内存、磁盘类型和供电方式推荐一组更合适的默认值；"
        "不会开启定时清理，也不改你的规则与名单",
        "依這台電腦的記憶體、磁碟類型與供電方式推薦一組更合適的預設值；"
        "不會開啟定時清理，也不改你的規則與名單",
        "Recommends more suitable defaults based on this computer's memory, disk type, "
        "and power source. It does not turn on scheduled cleanup or change your rules "
        "and lists",
        "この PC のメモリ、ディスクの種類、電源状態に合わせて、より適切な既定値を提案します。"
        "定期クリーニングを有効にしたり、ルールやリストを変更したりすることはありません",
    ),
    (
        "一键采用推荐",
        "一鍵採用推薦",
        "Apply recommended",
        "推奨値を適用",
    ),
    (
        "恢复官方默认",
        "恢復官方預設",
        "Restore official defaults",
        "公式既定値に戻す",
    ),
    (
        "把阈值、冷却、扫描间隔、小进程阈值与定时频率恢复为官方默认值；"
        "企业策略接管的项会保持策略值",
        "把閾值、冷卻、掃描間隔、小程式閾值與定時頻率恢復為官方預設值；"
        "企業策略接管的項目會保持策略值",
        "Restores thresholds, cooldowns, scan interval, small-process threshold, and "
        "schedule frequency to the official defaults. Items managed by enterprise policy "
        "keep their policy values",
        "しきい値、クールダウン、スキャン間隔、小さなプロセスのしきい値、定期実行の頻度を"
        "公式既定値に戻します。企業ポリシーで管理中の項目はポリシーの値を維持します",
    ),
    (
        "按这台电脑自动调一组默认值？",
        "依這台電腦自動調整一組預設值？",
        "Tune a set of defaults for this computer?",
        "この PC に合わせて既定値を自動調整しますか？",
    ),
    (
        "先用默认",
        "先用預設",
        "Keep defaults",
        "既定値のままにする",
    ),
    (
        "采用后立即生效，之后可在设置页恢复官方默认",
        "採用後立即生效，之後可在設定頁恢復官方預設",
        "Applies immediately; you can restore the official defaults later in Settings",
        "適用後すぐに反映されます。後から設定ページで公式既定値に戻せます",
    ),
    (
        "已保留官方默认值，可在 设置 → 监控与告警 随时采用推荐值",
        "已保留官方預設值，可在 設定 → 監控與告警 隨時採用推薦值",
        "Official defaults kept. You can apply the recommended values anytime in "
        "Settings → Monitoring & alerts",
        "公式既定値を維持しました。設定 → 監視とアラート からいつでも推奨値を適用できます",
    ),
    (
        "保存配置失败，未能记录你的选择",
        "儲存設定失敗，未能記錄你的選擇",
        "Failed to save the configuration; your choice was not recorded",
        "設定の保存に失敗したため、選択を記録できませんでした",
    ),
    (
        "保存配置失败，自适应默认值未生效",
        "儲存設定失敗，自適應預設值未生效",
        "Failed to save the configuration; adaptive defaults were not applied",
        "設定の保存に失敗したため、アダプティブ既定値は反映されませんでした",
    ),
    (
        "已采用自适应推荐默认值（更新 {count} 项）",
        "已採用自適應推薦預設值（更新 {count} 項）",
        "Applied adaptive recommended defaults ({count} items updated)",
        "アダプティブ推奨既定値を適用しました（{count} 項目を更新）",
    ),
    (
        "已恢复自适应相关的官方默认值（更新 {count} 项）",
        "已恢復自適應相關的官方預設值（更新 {count} 項）",
        "Restored the official defaults for adaptive settings ({count} items updated)",
        "アダプティブ関連の公式既定値を復元しました（{count} 項目を更新）",
    ),
    (
        "自适应默认值已是最新，无需改动",
        "自適應預設值已是最新，無需改動",
        "Adaptive defaults are already up to date; no changes needed",
        "アダプティブ既定値は最新です。変更は不要です",
    ),
    (
        "；{count} 项由企业策略管理，已保持策略值",
        "；{count} 項由企業策略管理，已保持策略值",
        "; {count} items are managed by enterprise policy and keep their policy values",
        "。{count} 項目は企業ポリシーで管理されているため、ポリシーの値を維持しました",
    ),
)
