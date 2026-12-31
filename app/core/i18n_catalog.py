"""i18n_catalog.py - 界面文案翻译目录（纯数据，不依赖 Qt）。

键是简体中文源文案（默认语言 zh-CN 直接返回源文案，不需要在这里重复登记）；
值是 zh-TW / en / ja 三种语言的译文。未登记的文案自动回退到中文源文案，
不会出现空白界面。
"""

from __future__ import annotations

from typing import Dict

from .i18n_catalog_ui import UI_CATALOG as _UI_CATALOG

Translations = Dict[str, str]

CATALOG: Dict[str, Translations] = {
    # ---- 侧栏 / 标题栏 / 状态条 ----
    "工作区": {"zh-TW": "工作區", "en": "Workspace", "ja": "ワークスペース"},
    "控制台": {"zh-TW": "控制台", "en": "Console", "ja": "コンソール"},
    "记录": {"zh-TW": "記錄", "en": "History", "ja": "履歴"},
    "启动项": {"zh-TW": "啟動項", "en": "Startup", "ja": "スタートアップ"},
    "磁盘清理": {"zh-TW": "磁碟清理", "en": "Disk Cleanup", "ja": "ディスククリーンアップ"},
    "设置": {"zh-TW": "設定", "en": "Settings", "ja": "設定"},
    "帮助": {"zh-TW": "說明", "en": "Help", "ja": "ヘルプ"},
    "后台监控中": {
        "zh-TW": "後台監控中",
        "en": "Monitoring in background",
        "ja": "バックグラウンドで監視中",
    },
    "自动扫描已暂停": {
        "zh-TW": "自動掃描已暫停",
        "en": "Auto scan paused",
        "ja": "自動スキャン停止中",
    },
    "监控已暂停 · 剩 {remain} 分钟": {
        "zh-TW": "監控已暫停 · 剩 {remain} 分鐘",
        "en": "Monitoring paused · {remain} min left",
        "ja": "監視停止中 · 残り {remain} 分",
    },
    "{scene} · 自动清理已避让": {
        "zh-TW": "{scene} · 自動清理已避讓",
        "en": "{scene} · Auto cleanup yielded",
        "ja": "{scene} · 自動クリーンアップを保留中",
    },
    "静默监控中 · 不弹告警": {
        "zh-TW": "靜默監控中 · 不彈告警",
        "en": "Silent monitoring · No alerts",
        "ja": "サイレント監視中 · 通知なし",
    },
    "扫描 {ms} ms · 每 {sec} 秒": {
        "zh-TW": "掃描 {ms} ms · 每 {sec} 秒",
        "en": "Scan {ms} ms · every {sec}s",
        "ja": "スキャン {ms} ms · {sec} 秒ごと",
    },
    "等待首次扫描 · 每 {sec} 秒": {
        "zh-TW": "等待首次掃描 · 每 {sec} 秒",
        "en": "Scan pending · every {sec}s",
        "ja": "初回スキャン待ち · {sec} 秒ごと",
    },
    "管理员 · L2 可用": {
        "zh-TW": "管理員 · L2 可用",
        "en": "Admin · L2 available",
        "ja": "管理者 · L2 利用可",
    },
    "普通权限 · 仅 L1": {
        "zh-TW": "一般權限 · 僅 L1",
        "en": "Standard user · L1 only",
        "ja": "一般権限 · L1 のみ",
    },
    "内存 {pct}% · 可用 {avail} GB · Agent {running}/{total} · v{version}": {
        "zh-TW": "記憶體 {pct}% · 可用 {avail} GB · Agent {running}/{total} · v{version}",
        "en": "Memory {pct}% · Free {avail} GB · Agents {running}/{total} · v{version}",
        "ja": "メモリ {pct}% · 空き {avail} GB · Agent {running}/{total} · v{version}",
    },
    "最近一轮扫描总耗时；分阶段明细见 设置 → 运行 → 扫描性能": {
        "zh-TW": "最近一輪掃描總耗時；分階段明細見 設定 → 執行 → 掃描效能",
        "en": "Total time of the latest scan; see Settings → Run → Scan performance",
        "ja": "最新スキャンの合計時間。内訳は 設定 → 実行 → スキャン性能",
    },
    "切换深色 / 浅色主题": {
        "zh-TW": "切換深色 / 淺色主題",
        "en": "Toggle dark / light theme",
        "ja": "ダーク / ライトテーマを切り替え",
    },
    "最小化": {"zh-TW": "最小化", "en": "Minimize", "ja": "最小化"},
    "最大化": {"zh-TW": "最大化", "en": "Maximize", "ja": "最大化"},
    "向下还原": {"zh-TW": "向下還原", "en": "Restore Down", "ja": "元のサイズに戻す"},
    "关闭": {"zh-TW": "關閉", "en": "Close", "ja": "閉じる"},
    "就绪": {"zh-TW": "就緒", "en": "Ready", "ja": "準備完了"},
    "重试回读": {"zh-TW": "重試回讀", "en": "Retry settle", "ja": "再測定"},
    "重新扫描并结算尚未完成的 60 秒回读": {
        "zh-TW": "重新掃描並結算尚未完成的 60 秒回讀",
        "en": "Rescan and settle pending 60-second read-backs",
        "ja": "再スキャンして未完了の 60 秒後測定を確定",
    },
    "导出诊断包…": {
        "zh-TW": "匯出診斷包…",
        "en": "Export diagnostics…",
        "ja": "診断パッケージを書き出す…",
    },
    "查看日志": {"zh-TW": "檢視日誌", "en": "View log", "ja": "ログを表示"},
    "上次退出异常": {
        "zh-TW": "上次結束異常",
        "en": "Last exit was abnormal",
        "ja": "前回が異常終了しました",
    },
    # 托盘动态摘要与状态（带 {占位符}，由 tr(..., **kwargs) 填值）
    "暂无 Agent 运行": {
        "zh-TW": "暫無 Agent 執行中",
        "en": "No agents running",
        "ja": "実行中の Agent はありません",
    },
    "{running} 个 Agent · 占用 {memory}": {
        "zh-TW": "{running} 個 Agent · 佔用 {memory}",
        "en": "{running} agents · Using {memory}",
        "ja": "{running} 個の Agent · 使用 {memory}",
    },
    " · 可回收 {memory}": {
        "zh-TW": " · 可回收 {memory}",
        "en": " · Reclaimable {memory}",
        "ja": " · 回収可能 {memory}",
    },
    "（共 {total} 个规则）": {
        "zh-TW": "（共 {total} 個規則）",
        "en": " ({total} rules total)",
        "ja": "（全 {total} ルール）",
    },
    "进程 {processes} 个": {
        "zh-TW": "處理程序 {processes} 個",
        "en": "{processes} processes",
        "ja": "プロセス {processes} 個",
    },
    "可回收 = 点「立即优化」能拿回来的工作集": {
        "zh-TW": "可回收 = 點「立即最佳化」能拿回來的工作集",
        "en": "Reclaimable = working set recovered by Optimize now",
        "ja": "回収可能 = 「今すぐ最適化」で取り戻せるワーキングセット",
    },
    "已暂停监控（剩 {mins} 分钟）· 点击恢复(&P)": {
        "zh-TW": "已暫停監控（剩 {mins} 分鐘）· 點擊恢復(&P)",
        "en": "Monitoring paused ({mins} min left) · Click to resume(&P)",
        "ja": "監視停止中（残り {mins} 分）· クリックで再開(&P)",
    },
    "恢复后按当前设置继续扫描、告警与自动回收": {
        "zh-TW": "恢復後依目前設定繼續掃描、告警與自動回收",
        "en": "Resume scanning, alerts, and auto reclaim with current settings",
        "ja": "再開後は現在の設定でスキャン・通知・自動回収を続行します",
    },
    # ---- 托盘菜单 ----
    "尚未扫描": {"zh-TW": "尚未掃描", "en": "Not scanned yet", "ja": "未スキャン"},
    "最近一次扫描的内存占用摘要": {
        "zh-TW": "最近一次掃描的記憶體佔用摘要",
        "en": "Memory usage summary of the latest scan",
        "ja": "最新スキャンのメモリ使用量の概要",
    },
    "显示主界面(&S)": {
        "zh-TW": "顯示主介面(&S)",
        "en": "Show window(&S)",
        "ja": "メイン画面を表示(&S)",
    },
    "把窗口唤到最前": {
        "zh-TW": "把視窗喚到最前",
        "en": "Bring the window to the front",
        "ja": "ウィンドウを最前面に表示",
    },
    "立即优化(&O)": {"zh-TW": "立即最佳化(&O)", "en": "Optimize now(&O)", "ja": "今すぐ最適化(&O)"},
    "回收全部可清理的 Agent 工作集": {
        "zh-TW": "回收全部可清理的 Agent 工作集",
        "en": "Reclaim all reclaimable agent working sets",
        "ja": "回収可能な Agent のワーキングセットをすべて回収",
    },
    "自动扫描(&A)": {"zh-TW": "自動掃描(&A)", "en": "Auto scan(&A)", "ja": "自動スキャン(&A)"},
    "关闭后只在手动刷新时扫描": {
        "zh-TW": "關閉後只在手動重新整理時掃描",
        "en": "When off, scan only on manual refresh",
        "ja": "オフにすると手動更新時のみスキャン",
    },
    "暂停监控 1 小时(&P)": {
        "zh-TW": "暫停監控 1 小時(&P)",
        "en": "Pause monitoring for 1 hour(&P)",
        "ja": "監視を 1 時間停止(&P)",
    },
    "暂停扫描告警与自动回收；手动优化始终可用": {
        "zh-TW": "暫停掃描告警與自動回收；手動最佳化始終可用",
        "en": "Pause scan alerts and auto reclaim; manual optimization stays available",
        "ja": "スキャン通知と自動回収を停止。手動最適化は常に利用可能",
    },
    "静默模式(&U)": {
        "zh-TW": "靜默模式(&U)",
        "en": "Silent mode(&U)",
        "ja": "サイレントモード(&U)",
    },
    "只执行自动回收与记录，不弹告警卡和系统内存提示": {
        "zh-TW": "只執行自動回收與記錄，不彈告警卡和系統記憶體提示",
        "en": "Only auto reclaim and log; no alert cards or system memory notices",
        "ja": "自動回収と記録のみ実行し、警告カードとシステムメモリ通知を表示しない",
    },
    "恢复提醒(&M)": {"zh-TW": "恢復提醒(&M)", "en": "Restore alerts(&M)", "ja": "通知を再開(&M)"},
    "清除本会话「不再提醒」的 Agent": {
        "zh-TW": "清除本工作階段「不再提醒」的 Agent",
        "en": "Clear agents muted for this session",
        "ja": "このセッションで「再通知しない」にした Agent を解除",
    },
    "今天不再按点清理(&K)": {
        "zh-TW": "今天不再按時段清理(&K)",
        "en": "Skip scheduled cleanup today(&K)",
        "ja": "今日の定時クリーンアップをスキップ(&K)",
    },
    "只停按点触发；空闲触发仍按你的设置生效，第二天自动恢复": {
        "zh-TW": "只停按時段觸發；閒置觸發仍依你的設定生效，隔天自動恢復",
        "en": "Stops scheduled triggers only; idle triggers still apply and resume tomorrow",
        "ja": "定時トリガーのみ停止します。アイドル時トリガーは有効のままで、翌日に自動復帰します",
    },
    "设置(&T)": {"zh-TW": "設定(&T)", "en": "Settings(&T)", "ja": "設定(&T)"},
    "帮助(&H)": {"zh-TW": "說明(&H)", "en": "Help(&H)", "ja": "ヘルプ(&H)"},
    "退出(&Q)": {"zh-TW": "結束(&Q)", "en": "Quit(&Q)", "ja": "終了(&Q)"},
    # ---- 设置页签与外观页 ----
    "外观": {"zh-TW": "外觀", "en": "Appearance", "ja": "外観"},
    "运行": {"zh-TW": "執行", "en": "Run", "ja": "実行"},
    "规则": {"zh-TW": "規則", "en": "Rules", "ja": "ルール"},
    "所有改动即时生效并保存到本地配置": {
        "zh-TW": "所有改動即時生效並儲存到本機設定",
        "en": "Changes apply immediately and are saved to local configuration",
        "ja": "変更は即時反映され、ローカル設定に保存されます",
    },
    "主题、配色、字体与密度，全部实时生效": {
        "zh-TW": "主題、配色、字型與密度，全部即時生效",
        "en": "Theme, colors, fonts, and density apply immediately",
        "ja": "テーマ・配色・フォント・密度はすべて即時反映されます",
    },
    "深色": {"zh-TW": "深色", "en": "Dark", "ja": "ダーク"},
    "浅色": {"zh-TW": "淺色", "en": "Light", "ja": "ライト"},
    "跟随系统": {"zh-TW": "跟隨系統", "en": "System", "ja": "システムに従う"},
    "明暗模式": {"zh-TW": "明暗模式", "en": "Theme mode", "ja": "テーマモード"},
    "跟随系统会读取 Windows 应用主题设置": {
        "zh-TW": "跟隨系統會讀取 Windows 應用程式主題設定",
        "en": "System mode reads the Windows app theme preference",
        "ja": "システムに従う場合、Windows のアプリテーマ設定を読み取ります",
    },
    "主题色": {"zh-TW": "主題色", "en": "Accent color", "ja": "アクセントカラー"},
    "主色只用在关键落点：主按钮、选中态、仪表与开关": {
        "zh-TW": "主色只用在關鍵落點：主按鈕、選取態、儀表與開關",
        "en": "Accent is used for primary buttons, selection, gauges, and switches",
        "ja": "アクセントは主要ボタン・選択状態・ゲージ・スイッチにのみ使用されます",
    },
    "应用": {"zh-TW": "套用", "en": "Apply", "ja": "適用"},
    "自动": {"zh-TW": "自動", "en": "Auto", "ja": "自動"},
    "自动（跟随系统）": {
        "zh-TW": "自動（跟隨系統）",
        "en": "Auto (follow system)",
        "ja": "自動（システムに従う）",
    },
    "把下拉框里的字体应用到界面（选中列表项会立即生效）": {
        "zh-TW": "把下拉選單裡的字型套用到介面（選取項目會立即生效）",
        "en": "Apply the font in the list to the UI (selecting an item applies it immediately)",
        "ja": "リストのフォントを UI に適用します（項目を選ぶと即時反映）",
    },
    "恢复为系统推荐的中文字体": {
        "zh-TW": "恢復為系統推薦的中文字型",
        "en": "Restore the system-recommended UI font",
        "ja": "システム推奨のフォントに戻す",
    },
    "界面字体": {"zh-TW": "介面字型", "en": "UI font", "ja": "UI フォント"},
    "列表为系统已安装字体，也可直接输入字体名后点「应用」": {
        "zh-TW": "清單為系統已安裝字型，也可直接輸入字型名稱後點「套用」",
        "en": "Lists installed fonts; you can also type a font name and click Apply",
        "ja": "インストール済みフォントの一覧です。フォント名を入力して「適用」も可能です",
    },
    "等宽字体": {"zh-TW": "等寬字型", "en": "Monospace font", "ja": "等幅フォント"},
    "用于内存数值、进程号等需要对齐的数字": {
        "zh-TW": "用於記憶體數值、處理程序編號等需要對齊的數字",
        "en": "Used for aligned numbers such as memory values and process IDs",
        "ja": "メモリ値やプロセス ID など、桁を揃える数値に使用します",
    },
    "字号缩放": {"zh-TW": "字級縮放", "en": "Font scale", "ja": "文字サイズ"},
    "按百分比整体放大/缩小界面文字": {
        "zh-TW": "按百分比整體放大/縮小介面文字",
        "en": "Scale all UI text up or down by percentage",
        "ja": "UI 文字をパーセントでまとめて拡大・縮小します",
    },
    "界面密度": {"zh-TW": "介面密度", "en": "UI density", "ja": "UI 密度"},
    "控制内边距与行高，适配不同屏幕": {
        "zh-TW": "控制內距與行高，適配不同螢幕",
        "en": "Adjust padding and row height for different screens",
        "ja": "余白と行高を調整し、さまざまな画面に対応します",
    },
    "紧凑": {"zh-TW": "緊湊", "en": "Compact", "ja": "コンパクト"},
    "标准": {"zh-TW": "標準", "en": "Standard", "ja": "標準"},
    "舒适": {"zh-TW": "舒適", "en": "Comfortable", "ja": "ゆったり"},
    "界面动效": {"zh-TW": "介面動效", "en": "UI animations", "ja": "UI アニメーション"},
    "关闭后开关、仪表与页面切换不再使用过渡动画": {
        "zh-TW": "關閉後開關、儀表與頁面切換不再使用過渡動畫",
        "en": "Disable transitions for switches, gauges, and page changes",
        "ja": "オフにするとスイッチ・ゲージ・画面切替のアニメーションを無効にします",
    },
    "恢复默认外观": {"zh-TW": "恢復預設外觀", "en": "Reset appearance", "ja": "外観を初期化"},
    "把主题、主色、字体、字号、密度与动效一次性还原为出厂值": {
        "zh-TW": "把主題、主色、字型、字級、密度與動效一次還原為出廠值",
        "en": "Reset theme, accent, fonts, scale, density, and animations to defaults",
        "ja": "テーマ・アクセント・フォント・文字サイズ・密度・アニメーションを初期値に戻します",
    },
    "恢复默认": {"zh-TW": "恢復預設", "en": "Reset to defaults", "ja": "初期化"},
    "深色 · 青色 · 系统字体 · 100% · 标准密度 · 动效开；只影响外观，不动其它设置": {
        "zh-TW": "深色 · 青色 · 系統字型 · 100% · 標準密度 · 動效開；只影響外觀，不動其它設定",
        "en": "Dark · Cyan · System font · 100% · Standard density · Animations on; appearance only",
        "ja": "ダーク・シアン・システムフォント・100%・標準密度・アニメーション ON（外観のみ）",
    },
    # ---- 语言选择 ----
    "界面语言": {"zh-TW": "介面語言", "en": "UI language", "ja": "表示言語"},
    "选择界面显示语言；切换后重启程序生效": {
        "zh-TW": "選擇介面顯示語言；切換後重新啟動程式生效",
        "en": "Choose the display language; restart the app to apply",
        "ja": "表示言語を選択します。変更後はアプリを再起動してください",
    },
    "简体中文": {"zh-TW": "簡體中文", "en": "简体中文 (Simplified Chinese)", "ja": "簡体字中国語"},
    "繁體中文": {"zh-TW": "繁體中文", "en": "繁體中文 (Traditional Chinese)", "ja": "繁体字中国語"},
    "日本語": {"zh-TW": "日本語", "en": "日本語 (Japanese)", "ja": "日本語"},
    # ---- 无障碍兜底名称 ----
    "按钮": {"zh-TW": "按鈕", "en": "Button", "ja": "ボタン"},
    "文本输入框": {"zh-TW": "文字輸入框", "en": "Text field", "ja": "テキスト入力"},
    "下拉选择": {"zh-TW": "下拉選單", "en": "Drop-down list", "ja": "ドロップダウン"},
    "数值输入": {"zh-TW": "數值輸入", "en": "Number input", "ja": "数値入力"},
    "选项列表": {"zh-TW": "選項清單", "en": "Item list", "ja": "リスト"},
    "滑块": {"zh-TW": "滑桿", "en": "Slider", "ja": "スライダー"},
    "控件": {"zh-TW": "控制項", "en": "Control", "ja": "コントロール"},
    "搜索": {"zh-TW": "搜尋", "en": "Search", "ja": "検索"},
    # ---- 主题色预置名称 ----
    "极光青": {"zh-TW": "極光青", "en": "Aurora Cyan", "ja": "オーロラシアン"},
    "墨白": {"zh-TW": "墨白", "en": "Ink", "ja": "墨白"},
    "珊瑚橙": {"zh-TW": "珊瑚橙", "en": "Coral Orange", "ja": "コーラルオレンジ"},
    "青柠绿": {"zh-TW": "青檸綠", "en": "Lime Green", "ja": "ライムグリーン"},
    "电光蓝": {"zh-TW": "電光藍", "en": "Electric Blue", "ja": "エレクトリックブルー"},
    "霓虹紫": {"zh-TW": "霓虹紫", "en": "Neon Violet", "ja": "ネオンバイオレット"},
    "薄荷绿": {"zh-TW": "薄荷綠", "en": "Mint Green", "ja": "ミントグリーン"},
    "琥珀金": {"zh-TW": "琥珀金", "en": "Amber Gold", "ja": "アンバーゴールド"},
    "蔷薇粉": {"zh-TW": "薔薇粉", "en": "Rose Pink", "ja": "ローズピンク"},
    "石墨灰": {"zh-TW": "石墨灰", "en": "Graphite", "ja": "グラファイト"},
}

# C6 第二批：业务页面静态文案（已有条目保留首批译文，不被覆盖）
for _key, _entry in _UI_CATALOG.items():
    CATALOG.setdefault(_key, _entry)
