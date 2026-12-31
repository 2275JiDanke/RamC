"""i18n_catalog_ui_y.py - AP84 启动项影响评估四语文案。"""

ROW_COUNT = 25

ROWS = (
    (
        "影响评估：尚未扫描",
        "影響評估：尚未掃描",
        "Impact assessment: not scanned yet",
        "影響評価：未スキャン",
    ),
    (
        "影响评估：扫描中…",
        "影響評估：掃描中…",
        "Impact assessment: scanning…",
        "影響評価：スキャン中…",
    ),
    (
        "影响评估：扫描失败，未评估",
        "影響評估：掃描失敗，未評估",
        "Impact assessment: scan failed, not evaluated",
        "影響評価：スキャン失敗のため未評価",
    ),
    (
        "影响评估：本次未采集到评估数据",
        "影響評估：本次未收集到評估資料",
        "Impact assessment: no assessment data collected",
        "影響評価：今回の評価データを取得できませんでした",
    ),
    (
        "影响评估：建议禁用 {disable} 项、建议保留 {keep} 项；已采样 {sampled} 项内存数据，合计内存占位 {memory} MB",
        "影響評估：建議停用 {disable} 項、建議保留 {keep} 項；已取樣 {sampled} 項記憶體資料，合計記憶體佔用 {memory} MB",
        "Impact assessment: {disable} recommended for disabling, {keep} recommended to keep; {sampled} memory samples, {memory} MB total memory",
        "影響評価：無効化を推奨 {disable} 件、保持を推奨 {keep} 件；メモリデータを {sampled} 件サンプリングし、合計メモリ使用量 {memory} MB",
    ),
    (
        "仅只读统计当前运行进程的内存占位与开机后启动时刻；启动耗时仅在系统提供可靠数据时显示。建议仅供参考，不会自动修改任何启动项。",
        "僅唯讀統計目前執行中程序記憶體佔用與開機後啟動時刻；啟動耗時僅在系統提供可靠資料時顯示。建議僅供參考，不會自動修改任何啟動項。",
        "Read-only statistics of memory footprint for currently running processes and start time after boot; startup duration appears only when reliable system data is available. Recommendations are for reference only and never modify startup items automatically.",
        "現在実行中のプロセスのメモリ使用量と起動後の開始時刻を読み取り専用で集計します。起動時間は信頼できるシステムデータがある場合のみ表示します。提案は参考情報であり、スタートアップ項目を自動で変更しません。",
    ),
    ("建议禁用", "建議停用", "Recommend disabling", "無効化を推奨"),
    ("建议保留", "建議保留", "Recommend keeping", "保持を推奨"),
    (
        "内存占位 {memory} MB",
        "記憶體佔用 {memory} MB",
        "Memory footprint {memory} MB",
        "メモリ使用量 {memory} MB",
    ),
    ("启动耗时 {ms} ms", "啟動耗時 {ms} ms", "Startup duration {ms} ms", "起動時間 {ms} ms"),
    (
        "开机后 {seconds} 秒启动（按进程创建时间估算）",
        "開機後 {seconds} 秒啟動（依程序建立時間估算）",
        "Started {seconds} s after boot (estimated from process creation time)",
        "起動後 {seconds} 秒で開始（プロセス作成時刻からの推定）",
    ),
    (
        "当前内存占位偏高（≥100 MB），可考虑禁用",
        "目前記憶體佔用偏高（≥100 MB），可考慮停用",
        "Current memory footprint is high (≥100 MB); consider disabling",
        "現在のメモリ使用量が高め（≥100 MB）のため無効化を検討できます",
    ),
    (
        "启动耗时偏长（≥3000 ms），可考虑禁用",
        "啟動耗時偏長（≥3000 ms），可考慮停用",
        "Startup duration is long (≥3000 ms); consider disabling",
        "起動時間が長め（≥3000 ms）のため無効化を検討できます",
    ),
    (
        "已采样占用较低，建议保留",
        "已取樣佔用較低，建議保留",
        "Sampled footprint is low; recommend keeping",
        "サンプリング結果の使用量は低く、保持を推奨します",
    ),
    (
        "已禁用，无需处理",
        "已停用，無需處理",
        "Already disabled; no action needed",
        "すでに無効化済みのため対応不要です",
    ),
    (
        "系统级 / 所有用户启动项，建议保留",
        "系統層級 / 所有使用者啟動項，建議保留",
        "Machine-wide / all-users startup item; recommend keeping",
        "システム全体 / 全ユーザー向けのスタートアップ項目のため保持を推奨します",
    ),
    (
        "系统 / 安全组件，建议保留",
        "系統 / 安全元件，建議保留",
        "System / security component; recommend keeping",
        "システム / セキュリティコンポーネントのため保持を推奨します",
    ),
    (
        "本程序自启项，请在「设置 → 运行」中管理",
        "本程式自啟項，請在「設定 → 執行」中管理",
        "This application startup entry; manage it in Settings → Startup",
        "本アプリの自動起動項目です。「設定 → 起動」で管理してください",
    ),
    (
        "登录任务为只读展示，请在任务计划程序中确认",
        "登入工作為唯讀顯示，請在工作排程器中確認",
        "Logon tasks are read-only; check them in Task Scheduler",
        "ログオン タスクは読み取り専用のため、タスク スケジューラで確認してください",
    ),
    (
        "未检测到运行中进程，内存与启动耗时未采样；默认保留",
        "未偵測到執行中程序，記憶體與啟動耗時未取樣；預設保留",
        "No running process detected; memory and startup duration not sampled; kept by default",
        "実行中のプロセスが検出されず、メモリと起動時間は未サンプリングです。既定では保持します",
    ),
    (
        "快捷方式 / 脚本未解析目标，无法采样；默认保留",
        "捷徑 / 指令碼未解析目標，無法取樣；預設保留",
        "Shortcut / script target not resolved, so it cannot be sampled; kept by default",
        "ショートカット / スクリプトの対象を解決できないためサンプリング不可です。既定では保持します",
    ),
    (
        "进程采样不可用，未获取到影响数据；默认保留",
        "程序取樣不可用，未取得影響資料；預設保留",
        "Process sampling unavailable; no impact data; kept by default",
        "プロセスのサンプリングを利用できず影響データを取得できません。既定では保持します",
    ),
    (
        "相关进程 PID：{pids}",
        "相關程序 PID：{pids}",
        "Related process PIDs: {pids}",
        "関連プロセス PID：{pids}",
    ),
    ("原备注：{note}", "原備註：{note}", "Original note: {note}", "元のメモ：{note}"),
    (
        "评估只读：不会自动修改启动项；禁用 / 恢复仍沿用现有安全校验。",
        "評估唯讀：不會自動修改啟動項；停用 / 恢復仍沿用現有安全檢查。",
        "Assessment is read-only and never modifies startup items; disabling / restoring still uses the existing safety checks.",
        "評価は読み取り専用でスタートアップ項目を自動変更しません。無効化 / 復元は既存の安全チェックをそのまま使用します。",
    ),
)
