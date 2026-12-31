"""i18n_catalog_ui_ar.py - beta0.0.14 AP-178 首启向导 2.0 四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "外观个性化",
        "外觀個人化",
        "Appearance",
        "外観のカスタマイズ",
    ),
    (
        "常驻与启动",
        "常駐與啟動",
        "Tray and startup",
        "常駐とスタートアップ",
    ),
    (
        "使用场景与安全预设",
        "使用情境與安全預設",
        "Usage scenario and safety preset",
        "用途シーンと安全プリセット",
    ),
    (
        "首个动作",
        "第一個動作",
        "First action",
        "最初のアクション",
    ),
    (
        "花几分钟完成个性化设置：每一步都可以跳过，也可以让 RamC 自动选择；完成后一次性应用。",
        "花幾分鐘完成個人化設定：每一步都可以略過，也可以讓 RamC 自動選擇；完成後一次性套用。",
        "Take a few minutes to personalize RamC: skip any step or let RamC choose automatically; everything is applied together at the end.",
        "数分で個人設定を完了できます。各ステップはスキップまたは自動選択でき、最後にまとめて適用されます。",
    ),
    (
        "跳过这一步",
        "略過這一步",
        "Skip this step",
        "このステップをスキップ",
    ),
    (
        "自动选择",
        "自動選擇",
        "Auto select",
        "自動選択",
    ),
    (
        "选择界面语言",
        "選擇介面語言",
        "Choose interface language",
        "表示言語を選択",
    ),
    (
        "选择后会立即预览当前向导的语言，完成时才会保存；以后可在设置里修改。",
        "選擇後會立即預覽目前精靈的語言，完成時才會儲存；之後可在設定裡修改。",
        "The wizard previews the language immediately; it is saved when you finish and can be changed later in Settings.",
        "選択するとウィザードの表示言語がすぐに切り替わります。保存は完了時で、後から設定でも変更できます。",
    ),
    (
        "当前预览语言：{language}",
        "目前預覽語言：{language}",
        "Current preview language: {language}",
        "現在のプレビュー言語：{language}",
    ),
    (
        "这里的选择只会在完成向导时一次性应用；也可以跳过，稍后在设置里修改。",
        "這裡的選擇只會在完成精靈時一次性套用；也可以略過，稍後在設定裡修改。",
        "These choices are applied together when you finish; you can skip this step and change them later in Settings.",
        "ここでの選択は完了時にまとめて適用されます。スキップして後から設定で変更することもできます。",
    ),
    (
        "自动选择会套用推荐常驻配置，并在下方列出将写入的值；跳过则保持现有设置。",
        "自動選擇會套用推薦常駐設定，並在下方列出將寫入的值；略過則保持現有設定。",
        "Auto select applies the recommended resident setup and lists the values below; Skip keeps your current settings.",
        "自動選択は推奨の常駐設定を適用し、下に書き込まれる値を表示します。スキップすると現在の設定を維持します。",
    ),
    (
        "只对开机自启生效：托盘图标照常出现，扫描与告警等系统忙完再开始。",
        "只對開機自啟生效：托盤圖示照常出現，掃描與告警等系統忙完再開始。",
        "Applies to startup launches only: the tray icon still appears, while scanning and alerts wait until the system settles.",
        "自動起動時のみ有効です。トレイアイコンは通常どおり表示され、スキャンと通知はシステムが落ち着いてから始まります。",
    ),
    (
        "将写入：开机自启 {autostart}、开机隐藏窗口 {minimized}、显示托盘 {tray}、关闭驻留 {close_tray}、开机延迟 {delay}",
        "將寫入：開機自啟 {autostart}、開機隱藏視窗 {minimized}、顯示托盤 {tray}、關閉駐留 {close_tray}、開機延遲 {delay}",
        "Will write: autostart {autostart}, hide window at startup {minimized}, show tray {tray}, keep in tray on close {close_tray}, startup delay {delay}",
        "書き込み値：自動起動 {autostart}、起動時に非表示 {minimized}、トレイ表示 {tray}、閉じるとき常駐 {close_tray}、起動遅延 {delay}",
    ),
    (
        "选择后会套用对应安全预设；也可以暂不选择，稍后在设置里修改。",
        "選擇後會套用對應安全預設；也可以暫不選擇，稍後在設定裡修改。",
        "Choosing a scenario applies its safety preset; you can also skip and change it later in Settings.",
        "選択すると対応する安全プリセットが適用されます。選択せず後から設定で変更することもできます。",
    ),
    (
        "暂不选择",
        "暫不選擇",
        "Not now",
        "今は選択しない",
    ),
    (
        "未找到合适的推荐场景，请手动选择。",
        "找不到合適的推薦情境，請手動選擇。",
        "No matching scenario was found; please choose one manually.",
        "適したシーンが見つかりませんでした。手動で選択してください。",
    ),
    (
        "尚未选择场景；点击上方选项，或点击「自动选择」根据本机应用推荐。",
        "尚未選擇情境；點擊上方選項，或點擊「自動選擇」依本機應用推薦。",
        "No scenario selected yet; pick one above, or use Auto select to recommend one from local apps.",
        "シーンはまだ選択されていません。上の項目を選ぶか、「自動選択」でこの PC のアプリからおすすめを選びます。",
    ),
    (
        "自动选择：{name}（{summary}）",
        "自動選擇：{name}（{summary}）",
        "Auto selected: {name} ({summary})",
        "自動選択：{name}（{summary}）",
    ),
    (
        "已选择：{name}（{summary}）",
        "已選擇：{name}（{summary}）",
        "Selected: {name} ({summary})",
        "選択済み：{name}（{summary}）",
    ),
    (
        "自动选择：先保护当前前台应用并开启自动守护；如果没有可保护的应用，会改为先安全整理一次。",
        "自動選擇：先保護目前前景應用並開啟自動守護；如果沒有可保護的應用，會改為先安全整理一次。",
        "Auto select: protect the current foreground app and turn on Guard; if none is available, it will run a safe cleanup instead.",
        "自動選択：現在の前面アプリを保護して自動ガードを有効にします。保護できるアプリがない場合は安全整理を実行します。",
    ),
    (
        "点击一个动作立即完成向导；也可以点「跳过这一步」只完成设置。",
        "點擊一個動作立即完成精靈；也可以點「略過這一步」只完成設定。",
        "Click an action to finish the wizard now; or choose Skip this step to finish setup without an action.",
        "アクションをクリックするとすぐに完了します。「このステップをスキップ」で設定だけ完了することもできます。",
    ),
    (
        "完成",
        "完成",
        "Finish",
        "完了",
    ),
    (
        "第 {index} 步 / 共 {total} 步 · {title}",
        "第 {index} 步 / 共 {total} 步 · {title}",
        "Step {index} of {total} · {title}",
        "{index} / {total} ステップ · {title}",
    ),
    (
        "保存配置失败，设置未生效，请稍后重试。",
        "儲存設定失敗，設定未生效，請稍後重試。",
        "Failed to save settings; nothing was changed. Please try again later.",
        "設定の保存に失敗したため、変更は適用されませんでした。しばらくしてから再試行してください。",
    ),
    (
        "部分设置由企业策略管理，无法在向导中修改；设置未生效。",
        "部分設定由企業原則管理，無法在精靈中修改；設定未生效。",
        "Some settings are managed by organization policy and cannot be changed in the wizard; nothing was changed.",
        "一部の設定は組織ポリシーで管理されているため、ウィザードでは変更できません。変更は適用されませんでした。",
    ),
    (
        "开机自启设置失败，已回滚向导更改。",
        "開機自啟設定失敗，已還原精靈變更。",
        "Failed to configure startup; wizard changes were rolled back.",
        "自動起動の設定に失敗したため、ウィザードの変更を元に戻しました。",
    ),
    (
        "回滚失败，请到设置页核对当前配置。",
        "還原失敗，請到設定頁核對目前設定。",
        "Rollback failed; please check your current settings on the Settings page.",
        "元に戻せませんでした。設定ページで現在の設定を確認してください。",
    ),
)
