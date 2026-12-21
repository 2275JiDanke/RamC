"""i18n_catalog_ui_ae.py - 软件更新通道 / 自动检查与发布隐私补齐（AP95，v0.68.0）。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    ("软件更新", "軟體更新", "Software updates", "ソフトウェア更新"),
    (
        "本地更新源检查、通道筛选与自动检查开关；安装始终需要你明确确认",
        "本機更新來源檢查、通道篩選與自動檢查開關；安裝始終需要你明確確認",
        "Local update feed checks, channel filter and automatic-check switch; installation always requires your explicit confirmation",
        "ローカル更新元の確認、チャネル選択、自動確認のスイッチ。インストールは常にユーザーの明示的な確認が必要です",
    ),
    (
        "稳定通道（stable）",
        "穩定通道（stable）",
        "Stable channel (stable)",
        "安定チャネル（stable）",
    ),
    (
        "测试通道（stable + beta）",
        "測試通道（stable + beta）",
        "Test channel (stable + beta)",
        "テスト チャネル（stable + beta）",
    ),
    ("更新通道", "更新通道", "Update channel", "更新チャネル"),
    (
        "稳定通道只接收稳定版；测试通道可接收稳定版与测试版",
        "穩定通道只接收穩定版；測試通道可接收穩定版與測試版",
        "The stable channel accepts stable releases only; the test channel accepts stable and beta releases",
        "安定チャネルは安定版のみ、テスト チャネルは安定版とベータ版を受け入れます",
    ),
    (
        "选择存放签名清单与安装包的本地目录",
        "選擇存放簽章清單與安裝包的本機目錄",
        "Choose a local folder containing signed manifests and installers",
        "署名済みマニフェストとインストーラーを置いたローカル フォルダーを選択",
    ),
    ("本地更新源目录", "本機更新來源目錄", "Local update feed folder", "ローカル更新元フォルダー"),
    (
        "留空即关闭更新检查；程序不联网下载，只读取此目录中的签名清单",
        "留空即關閉更新檢查；程式不連網下載，只讀取此目錄中的簽章清單",
        "Leave empty to disable update checks; the app never downloads from the network and only reads signed manifests in this folder",
        "空欄にすると更新確認を無効にします。ネットワークからはダウンロードせず、このフォルダーの署名済みマニフェストのみを読み取ります",
    ),
    (
        "自动检查更新（仅提示）",
        "自動檢查更新（僅提示）",
        "Check for updates automatically (notify only)",
        "更新を自動確認（通知のみ）",
    ),
    (
        "按周期检查本地更新源；验签通过的更新只提示，不会自动暂存、替换或安装",
        "按週期檢查本機更新來源；驗簽通過的更新只提示，不會自動暫存、替換或安裝",
        "Periodically check the local feed; verified updates only trigger a notice and are never staged, replaced or installed automatically",
        "定期的にローカル更新元を確認します。署名検証に合格した更新は通知のみで、自動的にステージング、置換、インストールされることはありません",
    ),
    ("检查更新", "檢查更新", "Check for updates", "更新を確認"),
    ("立即检查", "立即檢查", "Check now", "今すぐ確認"),
    (
        "只读取本地更新源并验证签名与资产哈希，不修改任何文件",
        "只讀取本機更新來源並驗證簽章與資產雜湊，不修改任何檔案",
        "Reads the local feed and verifies signatures and asset hashes without changing any file",
        "ローカル更新元を読み取り、署名と資産ハッシュを検証します。ファイルは一切変更しません",
    ),
    (
        "尚未配置本地更新源：留空时不会检查更新（程序不联网下载）",
        "尚未設定本機更新來源：留空時不會檢查更新（程式不連網下載）",
        "No local update feed configured: update checks stay off while empty (the app never downloads from the network)",
        "ローカル更新元が未設定です。空欄の間は更新を確認しません（ネットワークからダウンロードしません）",
    ),
    (
        "尚未检查：点击「检查更新」按当前通道验证本地更新源",
        "尚未檢查：點擊「檢查更新」按目前通道驗證本機更新來源",
        "Not checked yet: click Check for updates to verify the local feed for the current channel",
        "未確認です。「更新を確認」をクリックすると、現在のチャネルでローカル更新元を検証します",
    ),
    (
        "本地更新源目录不存在或不可读：{path}",
        "本機更新來源目錄不存在或無法讀取：{path}",
        "The local update feed folder is missing or unreadable: {path}",
        "ローカル更新元フォルダーが存在しないか読み取れません：{path}",
    ),
    (
        "本地更新源无效：{detail}",
        "本機更新來源無效：{detail}",
        "The local update feed is invalid: {detail}",
        "ローカル更新元が無効です：{detail}",
    ),
    (
        "更新通道无效：{channel}",
        "更新通道無效：{channel}",
        "Invalid update channel: {channel}",
        "更新チャネルが無効です：{channel}",
    ),
    (
        "已是最新版本（当前 {version}）",
        "已是最新版本（目前 {version}）",
        "Up to date (current version {version})",
        "最新です（現在のバージョン {version}）",
    ),
    (
        "发现已验签更新 {version}（{channel} 通道）；不会自动安装，确认后请使用命令 --stage-update {manifest} --apply-update 安装",
        "發現已驗簽更新 {version}（{channel} 通道）；不會自動安裝，確認後請使用命令 --stage-update {manifest} --apply-update 安裝",
        "Verified update {version} found ({channel} channel); it will not install automatically. To confirm, run --stage-update {manifest} --apply-update",
        "署名検証済みの更新 {version}（{channel} チャネル）が見つかりました。自動ではインストールされません。確認後、--stage-update {manifest} --apply-update を実行してください",
    ),
    (
        "发现更新 {version}，但未通过完整校验（{detail}），已拒绝安装",
        "發現更新 {version}，但未通過完整校驗（{detail}），已拒絕安裝",
        "Update {version} was found but failed full verification ({detail}); installation refused",
        "更新 {version} が見つかりましたが完全な検証に失敗しました（{detail}）。インストールは拒否されました",
    ),
    (
        "候选更新 {version} 验签失败，已拒绝安装",
        "候選更新 {version} 驗簽失敗，已拒絕安裝",
        "Candidate update {version} failed signature verification; installation refused",
        "候補更新 {version} は署名検証に失敗しました。インストールは拒否されました",
    ),
    (
        "候选更新 {version} 的签名公钥不受信任，已拒绝安装",
        "候選更新 {version} 的簽章公鑰不受信任，已拒絕安裝",
        "Candidate update {version} is signed by an untrusted key; installation refused",
        "候補更新 {version} の署名公開鍵は信頼されていません。インストールは拒否されました",
    ),
    (
        "候选更新 {version} 的安装包缺失、大小或哈希不匹配，已拒绝安装",
        "候選更新 {version} 的安裝包缺失、大小或雜湊不匹配，已拒絕安裝",
        "Candidate update {version} is missing its installer or its size or hash does not match; installation refused",
        "候補更新 {version} のインストーラーが欠落しているか、サイズまたはハッシュが一致しません。インストールは拒否されました",
    ),
    (
        "候选更新 {version} 通道与当前通道不匹配，已拒绝安装",
        "候選更新 {version} 通道與目前通道不匹配，已拒絕安裝",
        "Candidate update {version} does not match the current channel; installation refused",
        "候補更新 {version} のチャネルが現在のチャネルと一致しません。インストールは拒否されました",
    ),
    (
        "候选更新清单无效：{detail}，已拒绝安装",
        "候選更新清單無效：{detail}，已拒絕安裝",
        "Candidate update manifest is invalid: {detail}; installation refused",
        "候補更新のマニフェストが無効です：{detail}。インストールは拒否されました",
    ),
    (
        "更新检查未通过：{detail}",
        "更新檢查未通過：{detail}",
        "Update check did not pass: {detail}",
        "更新確認に合格しませんでした：{detail}",
    ),
    (
        "发现已验签更新 {version}（{channel} 通道）；不会自动安装，请到 设置 → 运行 → 维护 → 软件更新 查看",
        "發現已驗簽更新 {version}（{channel} 通道）；不會自動安裝，請到 設定 → 執行 → 維護 → 軟體更新 查看",
        "Verified update {version} found ({channel} channel); it will not install automatically. Open Settings → Runtime → Maintenance → Software updates",
        "署名検証済みの更新 {version}（{channel} チャネル）が見つかりました。自動ではインストールされません。設定 → 実行 → 保守 → ソフトウェア更新 を確認してください",
    ),
    ("发现可用更新", "發現可用更新", "Update available", "利用可能な更新"),
    ("未知版本", "未知版本", "Unknown version", "不明なバージョン"),
    (
        "更新 {version} 已通过验签，不会自动安装，请到 设置 → 运行 → 维护 → 软件更新 查看",
        "更新 {version} 已通過驗簽，不會自動安裝，請到 設定 → 執行 → 維護 → 軟體更新 查看",
        "Update {version} passed signature verification and will not install automatically. Open Settings → Runtime → Maintenance → Software updates",
        "更新 {version} は署名検証に合格しましたが、自動ではインストールされません。設定 → 実行 → 保守 → ソフトウェア更新 を確認してください",
    ),
    (
        "配置备份、自检、诊断包与软件更新",
        "配置備份、自檢、診斷包與軟體更新",
        "Configuration backup, self-check, diagnostic bundle and software updates",
        "設定バックアップ、自己診断、診断パッケージ、ソフトウェア更新",
    ),
    ("正在检查…", "正在檢查…", "Checking…", "確認中…"),
    (
        "正在检查本地更新源…",
        "正在檢查本機更新來源…",
        "Checking the local update feed…",
        "ローカル更新元を確認しています…",
    ),
    (
        "更新检查超出资源预算，已停止并拒绝安装（已校验 {bytes} B，耗时 {elapsed} ms）",
        "更新檢查超出資源預算，已停止並拒絕安裝（已校驗 {bytes} B，耗時 {elapsed} ms）",
        "Update check exceeded its resource budget and stopped; installation refused ({bytes} B verified, {elapsed} ms elapsed)",
        "更新確認がリソース予算を超えたため停止し、インストールを拒否しました（検証済み {bytes} B、経過 {elapsed} ms）",
    ),
)