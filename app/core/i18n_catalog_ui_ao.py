"""i18n_catalog_ui_ao.py - beta0.0.11 AP-170/AP-171 外观暂存与开机延迟下拉四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "外观改动先暂存，点击「应用」生效；其它设置即时保存到本地配置",
        "外觀改動先暫存，點擊「套用」生效；其他設定即時儲存至本機設定",
        "Appearance changes are staged—click Apply to take effect; other settings save locally right away",
        "外観の変更は一時保存され、「適用」で反映されます。その他の設定はすぐにローカル設定へ保存されます",
    ),
    (
        "暂存后应用",
        "暫存後套用",
        "Staged · Apply to update",
        "一時保存して適用",
    ),
    (
        "不延迟",
        "不延遲",
        "No delay",
        "遅延なし",
    ),
    (
        "30 秒",
        "30 秒",
        "30 seconds",
        "30 秒",
    ),
    (
        "1 分钟",
        "1 分鐘",
        "1 minute",
        "1 分",
    ),
    (
        "3 分钟",
        "3 分鐘",
        "3 minutes",
        "3 分",
    ),
    (
        "5 分钟",
        "5 分鐘",
        "5 minutes",
        "5 分",
    ),
    (
        "10 分钟",
        "10 分鐘",
        "10 minutes",
        "10 分",
    ),
    (
        "自定义（当前 {current_delay} 秒）",
        "自訂（目前 {current_delay} 秒）",
        "Custom (currently {current_delay} s)",
        "カスタム（現在 {current_delay} 秒）",
    ),
    (
        "开机后延迟开始监控已设为：{label}",
        "開機後延遲開始監控已設為：{label}",
        "Startup monitoring delay set to: {label}",
        "起動後の監視開始遅延を設定しました：{label}",
    ),
    (
        "重置",
        "重設",
        "Reset",
        "リセット",
    ),
    (
        "调整选项后先暂存，点击下方「应用」才会更新界面",
        "調整選項後會先暫存，點擊下方「套用」才會更新介面",
        "Adjustments are staged; click Apply below to update the interface",
        "変更は一時保存されます。下の「適用」で画面に反映されます",
    ),
    (
        "当前没有未应用的更改",
        "目前沒有未套用的變更",
        "No unapplied changes",
        "未適用の変更はありません",
    ),
    (
        "{count} 项更改尚未应用，点击「应用」生效",
        "尚有 {count} 項變更未套用，點擊「套用」生效",
        "{count} change(s) not applied yet—click Apply to apply",
        "{count} 件の変更が未適用です。「適用」をクリックしてください",
    ),
    (
        "明暗模式与主题色，选择后点击「应用」统一更新整个界面",
        "明暗模式與主題色，選擇後點擊「套用」統一更新整個介面",
        "Light/dark mode and accent color update the whole interface together after you click Apply",
        "ライト/ダークモードとアクセントカラーは「適用」でまとめて画面全体に反映されます",
    ),
    (
        "列表为系统已安装字体，也可直接输入字体名；更改后点击下方「应用」生效",
        "清單為系統已安裝字型，也可直接輸入字型名稱；變更後點擊下方「套用」生效",
        "Listed fonts are installed on this system; you can also type a font name—click Apply below to apply it",
        "一覧はシステムにインストールされたフォントです。フォント名を直接入力することもできます。変更後は下の「適用」をクリックしてください",
    ),
    (
        "用于内存数值、进程号等需要对齐的数字；更改后点击下方「应用」生效",
        "用於記憶體數值、行程編號等需要對齊的數字；變更後點擊下方「套用」生效",
        "Used for aligned numbers such as memory values and process IDs—click Apply below to apply it",
        "メモリ数値やプロセス番号など、桁を揃えたい数字に使います。変更後は下の「適用」をクリックしてください",
    ),
    (
        "还原未应用的外观改动，不写入配置",
        "還原未套用的外觀改動，不寫入設定",
        "Discard unapplied appearance changes without saving",
        "未適用の外観変更を破棄します（設定には保存されません）",
    ),
    (
        "保存所有外观改动并统一更新界面",
        "儲存所有外觀改動並統一更新介面",
        "Save all appearance changes and update the interface at once",
        "すべての外観変更を保存し、画面をまとめて更新します",
    ),
    (
        "已还原未应用的更改",
        "已還原未套用的變更",
        "Unapplied changes discarded",
        "未適用の変更を元に戻しました",
    ),
    (
        "外观更改已应用",
        "外觀變更已套用",
        "Appearance changes applied",
        "外観の変更を適用しました",
    ),
    (
        "当前外观已是默认值",
        "目前外觀已是預設值",
        "Appearance is already at defaults",
        "外観はすでに既定値です",
    ),
    (
        "已暂存字体：{family}，点击「应用」生效",
        "已暫存字型：{family}，點擊「套用」生效",
        "Staged font: {family}—click Apply to apply it",
        "フォントを一時保存しました：{family}。「適用」で反映されます",
    ),
    (
        "已暂存恢复系统推荐字体，点击「应用」生效",
        "已暫存恢復系統建議字型，點擊「套用」生效",
        "Staged restore to the recommended system font—click Apply to apply it",
        "システム推奨フォントへの復元を一時保存しました。「適用」で反映されます",
    ),
    (
        "主题、字体与动效先暂存后应用，语言切换即时生效",
        "主題、字型與動效先暫存後套用，語言切換即時生效",
        "Theme, fonts and motion are staged then applied; language switches immediately",
        "テーマ・フォント・動きは一時保存後に適用され、言語は即時に切り替わります",
    ),
    (
        "✓ 已注册：{command}",
        "✓ 已註冊：{command}",
        "✓ Registered: {command}",
        "✓ 登録済み：{command}",
    ),
)
