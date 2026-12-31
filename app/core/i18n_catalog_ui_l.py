"""i18n_catalog_ui_l.py - v0.64.0 UI 重构新增词条（规则动作坞 / 潮汐仪表 / 语言一键应用）。

每行四元组：(简体中文源文案, zh-TW, en, ja)。
"""

from __future__ import annotations

from typing import Tuple

Rows = Tuple[str, str, str, str]

ROWS: Tuple[Rows, ...] = (
    (
        "选择界面显示语言，点右侧「应用」立即切换，无需重启程序",
        "選擇介面顯示語言，點右側「套用」立即切換，無需重新啟動程式",
        "Choose the interface language; click Apply on the right to switch immediately without restarting.",
        "表示言語を選択し、右側の「適用」をクリックすると再起動せずにすぐ切り替わります。",
    ),
    ("应用界面语言", "套用介面語言", "Apply interface language", "表示言語を適用"),
    (
        "立即应用所选界面语言，无需重启程序",
        "立即套用所選介面語言，無需重新啟動程式",
        "Apply the selected interface language immediately without restarting.",
        "選択した表示言語をすぐに適用します（再起動不要）。",
    ),
    (
        "已选择语言：{label}，点击「应用」立即切换",
        "已選擇語言：{label}，點擊「套用」立即切換",
        "Selected language: {label}. Click Apply to switch immediately.",
        "言語を選択しました：{label}。「適用」をクリックするとすぐ切り替わります。",
    ),
    (
        "界面语言已应用：{label}",
        "介面語言已套用：{label}",
        "Interface language applied: {label}",
        "表示言語を適用しました：{label}",
    ),
    ("内存仪表", "記憶體儀表", "Memory gauge", "メモリ ゲージ"),
    (
        "控制台内存占比的展现方式：环形指针，或潮汐液面起伏的潮汐进度",
        "控制台記憶體佔比的展現方式：環形指針，或潮汐液面起伏的潮汐進度",
        "How memory usage appears on the console: a ring pointer, or a tide level that rises and falls with the percentage.",
        "コンソールのメモリ使用率の表示方法：リング針、または使用率に合わせて波打つ潮位のタイド進捗。",
    ),
    ("环形", "環形", "Ring", "リング"),
    ("潮汐", "潮汐", "Tide", "タイド"),
    ("环形指针", "環形指針", "Ring pointer", "リング針"),
    ("潮汐液面", "潮汐液面", "Tide level", "潮位面"),
    ("优先级", "優先級", "Priority", "優先度"),
    ("导入", "匯入", "Import", "インポート"),
    ("导出", "匯出", "Export", "エクスポート"),
    (
        "导入模板 / 规则包、重载 rules.json 或恢复内置规则",
        "匯入範本 / 規則包、重新載入 rules.json 或恢復內建規則",
        "Import templates / rule packs, reload rules.json or restore built-in rules.",
        "テンプレート / ルールパックのインポート、rules.json の再読み込み、または組み込みルールの復元。",
    ),
    (
        "导出 rules.json、模板或带校验的规则包",
        "匯出 rules.json、範本或附校驗的規則包",
        "Export rules.json, templates or a verified rule pack.",
        "rules.json、テンプレート、または検証付きルールパックをエクスポート。",
    ),
    (
        "· 已登记的路径已失效：{path}（程序启动时会自动改回当前版本）",
        "· 已登記的路徑已失效：{path}（程式啟動時會自動改回當前版本）",
        "· Registered: {path} (stale, reset to the current build on next launch)",
        "· 登録パスが無効です：{path}（次回起動時に現在のバージョンへ自動修正）",
    ),
)
