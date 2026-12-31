"""i18n_catalog_ui_at.py - beta0.0.16 Phase L 四语审计缺口补齐。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "回到主题卡片总览",
        "回到主題卡片總覽",
        "Back to all topics",
        "トピック一覧に戻る",
    ),
    (
        "系统托盘不可用，关闭窗口将直接退出。",
        "系統匣不可用，關閉視窗將直接結束。",
        "System tray unavailable; closing the window will exit RamC.",
        "システムトレイを利用できないため、ウィンドウを閉じると RamC が終了します。",
    ),
    (
        "本会话已静音：{names}\n点击恢复全部提醒",
        "本工作階段已靜音：{names}\n點擊恢復全部提醒",
        "Muted for this session: {names}\nClick to restore all alerts",
        "このセッションでミュート中：{names}\nクリックしてすべての通知を復元",
    ),
    (
        "已选 {count} 个进程，预计释放 {size}（选中清理不受「跳过小进程」阈值限制）",
        "已選 {count} 個程序，預計釋放 {size}（選取清理不受「略過小程式」閾值限制）",
        "Selected {count} processes, estimated release {size} (selected cleanup ignores the small-process threshold)",
        "{count} 個のプロセスを選択、推定解放量 {size}（選択整理は小規模プロセスのしきい値を受けません）",
    ),
    (
        "已跳过：{names}。",
        "已略過：{names}。",
        "Skipped: {names}.",
        "スキップ：{names}。",
    ),
    (
        "已保护：{names}",
        "已保護：{names}",
        "Protected: {names}",
        "保護しました：{names}",
    ),
    (
        "已跳过：{names}（在一键优化跳过名单）",
        "已略過：{names}（在一鍵最佳化略過名單）",
        "Skipped: {names} (in the one-click cleanup skip list)",
        "スキップ：{names}（ワンクリック整理のスキップ一覧）",
    ),
    (
        "自动扫描默认开着",
        "自動掃描預設開著",
        "Auto scan is on by default",
        "自動スキャンは既定でオン",
    ),
    (
        "它只读进程信息，不改内容；嫌后台开销大可在这里或设置页关掉。",
        "它只讀處理程式資訊，不改內容；嫌後臺開銷大可在這裡或設定頁關掉。",
        "It only reads process info and changes nothing; turn it off here or in Settings if background overhead is too high.",
        "プロセス情報を読むだけで内容は変更しません。バックグラウンド負荷が気になる場合はここか設定でオフにできます。",
    ),
    (
        "想省内存就点「一键优化」",
        "想省記憶體就點「一鍵最佳化」",
        'To save memory, click "One-click optimize"',
        "メモリを節約するには「ワンクリック最適化」",
    ),
    (
        "L1 回收闲置工作集；L2 清系统缓存，需要管理员权限。",
        "L1 回收閒置工作集；L2 清系統快取，需要管理員許可權。",
        "L1 reclaims idle working sets; L2 cleans system cache and needs administrator rights.",
        "L1 はアイドル ワーキングセットを回収し、L2 はシステム キャッシュをクリーンします（管理者権限が必要）。",
    ),
    (
        "界面风格",
        "介面風格",
        "Interface style",
        "インターフェーススタイル",
    ),
    (
        "简约",
        "簡約",
        "Minimal",
        "シンプル",
    ),
    (
        "经典微光",
        "經典微光",
        "Classic Glow",
        "クラシックグロー",
    ),
    (
        "简约为扁平原生风，只保留高亮色；经典微光保留此前的浅渐变与柔光",
        "簡約為扁平原生風，只保留高亮色；經典微光保留此前的淺漸變與柔光",
        "Minimal is a flat native look with simple highlight colors; Classic Glow keeps the previous subtle gradients and soft light.",
        "シンプルは高亮色だけを残したフラットなネイティブ風、クラシックグローは従来の淡いグラデーションと柔らかな光を残します。",
    ),
    (
        "浅色 · 墨白 · 简约 · 系统字体 · 100% · 标准密度 · 完整动效；只影响外观，不动其它设置",
        "淺色 · 墨白 · 簡約 · 系統字體 · 100% · 標準密度 · 完整動效；只影響外觀，不動其它設定",
        "Light · Ink · Minimal · System font · 100% · Standard density · Full motion; affects appearance only",
        "ライト · 墨白 · シンプル · システムフォント · 100% · 標準密度 · フルモーション。外観のみに影響します",
    ),
    (
        "会把明暗模式、界面风格、主题色、界面字体、等宽字体、字号、密度与动效都还原为默认值。\n其它设置（清理、定时、规则）不受影响。是否继续？",
        "會把明暗模式、介面風格、主題色、介面字體、等寬字體、字號、密度與動效都還原為預設值。\n其它設定（清理、定時、規則）不受影響。是否繼續？",
        "Reset dark/light mode, interface style, accent, UI font, monospace font, size, density and motion to defaults.\nOther settings (cleanup, schedule, rules) are unaffected. Continue?",
        "ダーク/ライトモード、インターフェーススタイル、アクセントカラー、UI フォント、等幅フォント、サイズ、密度、モーションを初期値に戻します。\nその他の設定（クリーンアップ、スケジュール、ルール）は変更されません。続行しますか？",
    ),
    (
        "把主题、界面风格、主色、字体、字号、密度与动效一次性还原为出厂值",
        "把主題、介面風格、主色、字體、字號、密度與動效一次性還原為出廠值",
        "Reset theme, interface style, accent, fonts, size, density and motion to factory defaults at once",
        "テーマ、インターフェーススタイル、アクセントカラー、フォント、サイズ、密度、モーションを一括で初期値に戻します",
    ),
)
