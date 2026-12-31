"""help_guides.py - 帮助页「关键流程 · 一步一图」四语数据。

每条流程拆成 4 个可照做的步骤，每一步对应一张由
`app.resources.help_art` 程序化绘制的分步插图（不依赖外部图片文件，
打包单文件时无需额外 datas）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class GuideStep:
    """单个步骤：插图键、标题、说明。"""

    art: str
    title: str
    detail: str


@dataclass(frozen=True)
class GuideFlow:
    """一条关键流程。"""

    key: str
    title: str
    summary: str
    steps: Tuple[GuideStep, ...]


# 16 个步骤插图键；顺序与 _FLOWS 中的步骤对应，供 help_art 与测试校验。
STEP_ART_KEYS: Tuple[str, ...] = (
    "scan",
    "select",
    "clean",
    "verify",
    "open-settings",
    "add-rule",
    "match",
    "save-rule",
    "disk-scan",
    "disk-select",
    "disk-recycle",
    "disk-last",
    "pack-open",
    "pack-preview",
    "pack-trust",
    "pack-confirm",
)

# 帮助详情卡片下标 -> 相关流程键（没有对应时不出现在详情顶部）。
SECTION_FLOW_KEYS: Dict[int, str] = {
    0: "clean",
    4: "rules",
    6: "rulepack",
}


def _flow(
    key: str,
    title: str,
    summary: str,
    steps: Tuple[Tuple[str, str, str], ...],
) -> GuideFlow:
    return GuideFlow(
        key=key,
        title=title,
        summary=summary,
        steps=tuple(
            GuideStep(art=art, title=step_title, detail=detail) for art, step_title, detail in steps
        ),
    )


_FLOWS: Dict[str, Tuple[GuideFlow, ...]] = {
    "zh-CN": (
        _flow(
            "clean",
            "快速清理",
            "从扫描到核对结果，四步完成一次安全清理。",
            (
                (
                    "scan",
                    "扫描",
                    "点顶部刷新按钮，或按 F5 / Ctrl+R 重新扫描；等状态条显示本轮结果。",
                ),
                (
                    "select",
                    "勾选",
                    "在控制台展开 Agent，勾选想回收的进程；带「保留」标记的默认不勾选。",
                ),
                (
                    "clean",
                    "清理",
                    "点「清理选中」回收所选进程；想清理全部可清理项就点「一键优化」。",
                ),
                (
                    "verify",
                    "核对",
                    "到「记录」页查看释放量与 60 秒回读，确认这次是否真正省下内存。",
                ),
            ),
        ),
        _flow(
            "rules",
            "添加 Agent 规则",
            "识别不到自己的 Agent 时，四步补一条规则。",
            (
                ("open-settings", "进入规则", "点左侧「设置」，切到「Agent 规则」分区。"),
                ("add-rule", "新建规则", "点「添加 Agent」，从模板库选一条或从空白开始。"),
                ("match", "填写匹配", "填显示名称，再填进程名或命令行关键字；两者是「或」的关系。"),
                (
                    "save-rule",
                    "试算保存",
                    "点「试算匹配」确认命中范围，再保存并回控制台按 F5 查看。",
                ),
            ),
        ),
        _flow(
            "disk",
            "磁盘清理",
            "只读扫描白名单目录，确认后优先移入回收站。",
            (
                (
                    "disk-scan",
                    "只读扫描",
                    "打开「磁盘清理」页点「扫描可清理文件」；只扫描六类白名单目录。",
                ),
                ("disk-select", "核对勾选", "按类别查看大小与修改时间，只勾选确认可以清理的项目。"),
                (
                    "disk-recycle",
                    "移入回收站",
                    "点「清理选中项」并在确认框核对；默认移入回收站，可随时还原。",
                ),
                ("disk-last", "查看记录", "列表顶部会显示上次清理释放量与失败项，重启后仍保留。"),
            ),
        ),
        _flow(
            "rulepack",
            "规则包导入",
            "跨机器分享规则时，先预览校验再确认导入。",
            (
                (
                    "pack-open",
                    "选择规则包",
                    "在「设置 → Agent 规则」点「导入规则包」，选择本地文件。",
                ),
                (
                    "pack-preview",
                    "只读预览",
                    "先看包信息、SHA-256 校验与签名状态；未确认不会写入配置。",
                ),
                (
                    "pack-trust",
                    "处理签名",
                    "未签名或公钥未受信任都会明确提示；确认来源后再决定是否信任。",
                ),
                (
                    "pack-confirm",
                    "确认导入",
                    "核对新增与跳过条目后点「确认导入」，回规则页检查结果。",
                ),
            ),
        ),
    ),
    "zh-TW": (
        _flow(
            "clean",
            "快速清理",
            "從掃描到核對結果，四步完成一次安全清理。",
            (
                (
                    "scan",
                    "掃描",
                    "點頂部重新整理按鈕，或按 F5 / Ctrl+R 重新掃描；等狀態列顯示本輪結果。",
                ),
                (
                    "select",
                    "勾選",
                    "在控制台展開 Agent，勾選想回收的處理程序；帶「保留」標記的預設不勾選。",
                ),
                (
                    "clean",
                    "清理",
                    "點「清理選取」回收所選處理程序；想清理全部可清理項就點「一鍵最佳化」。",
                ),
                (
                    "verify",
                    "核對",
                    "到「記錄」頁查看釋放量與 60 秒回讀，確認這次是否真正省下記憶體。",
                ),
            ),
        ),
        _flow(
            "rules",
            "新增 Agent 規則",
            "識別不到自己的 Agent 時，四步補一條規則。",
            (
                ("open-settings", "進入規則", "點左側「設定」，切到「Agent 規則」分區。"),
                ("add-rule", "新建規則", "點「新增 Agent」，從範本庫選一條或從空白開始。"),
                (
                    "match",
                    "填寫匹配",
                    "填顯示名稱，再填處理程序名稱或命令列關鍵字；兩者是「或」的關係。",
                ),
                (
                    "save-rule",
                    "試算儲存",
                    "點「試算匹配」確認命中範圍，再儲存並回控制台按 F5 查看。",
                ),
            ),
        ),
        _flow(
            "disk",
            "磁碟清理",
            "唯讀掃描白名單目錄，確認後優先移至資源回收筒。",
            (
                (
                    "disk-scan",
                    "唯讀掃描",
                    "開啟「磁碟清理」頁點「掃描可清理檔案」；只掃描六類白名單目錄。",
                ),
                ("disk-select", "核對勾選", "依類別查看大小與修改時間，只勾選確認可以清理的項目。"),
                (
                    "disk-recycle",
                    "移至回收筒",
                    "點「清理選取項」並在確認框核對；預設移至資源回收筒，可隨時還原。",
                ),
                ("disk-last", "查看記錄", "清單頂部會顯示上次清理釋放量與失敗項，重啟後仍保留。"),
            ),
        ),
        _flow(
            "rulepack",
            "規則包匯入",
            "跨機器分享規則時，先預覽驗證再確認匯入。",
            (
                (
                    "pack-open",
                    "選擇規則包",
                    "在「設定 → Agent 規則」點「匯入規則包」，選擇本機檔案。",
                ),
                (
                    "pack-preview",
                    "唯讀預覽",
                    "先看包資訊、SHA-256 驗證與簽章狀態；未確認不會寫入設定。",
                ),
                (
                    "pack-trust",
                    "處理簽章",
                    "未簽章或公鑰未受信任都會明確提示；確認來源後再決定是否信任。",
                ),
                (
                    "pack-confirm",
                    "確認匯入",
                    "核對新增與略過項目後點「確認匯入」，回規則頁檢查結果。",
                ),
            ),
        ),
    ),
    "en": (
        _flow(
            "clean",
            "Quick cleanup",
            "Scan, select, clean and verify in four steps.",
            (
                (
                    "scan",
                    "Scan",
                    "Click Refresh at the top, or press F5 / Ctrl+R; wait for the status strip to show the new scan.",
                ),
                (
                    "select",
                    "Select",
                    "Expand an Agent in Console and select the processes to trim; entries marked Keep stay unchecked by default.",
                ),
                (
                    "clean",
                    "Clean",
                    "Click Clean selected to trim the chosen processes, or One-click optimize to clean everything eligible.",
                ),
                (
                    "verify",
                    "Verify",
                    "Open History to compare reported freed memory with the 60-second read-back and confirm the gain is real.",
                ),
            ),
        ),
        _flow(
            "rules",
            "Add an Agent rule",
            "When your Agent is not detected, add a rule in four steps.",
            (
                (
                    "open-settings",
                    "Open rules",
                    "Click Settings on the left and switch to the Agent rules section.",
                ),
                (
                    "add-rule",
                    "Create a rule",
                    "Click Add Agent, then pick a template or start from a blank rule.",
                ),
                (
                    "match",
                    "Fill the match",
                    "Enter a display name plus a process name or command-line keyword; the two conditions are OR-ed.",
                ),
                (
                    "save-rule",
                    "Test and save",
                    "Click Test match to check the hits, then Save and press F5 in Console to confirm.",
                ),
            ),
        ),
        _flow(
            "disk",
            "Disk cleanup",
            "Scan allowlisted folders read-only; confirmed items go to the Recycle Bin first.",
            (
                (
                    "disk-scan",
                    "Read-only scan",
                    "Open Disk Cleanup and click Scan for cleanable files; only six allowlisted categories are scanned.",
                ),
                (
                    "disk-select",
                    "Review selection",
                    "Check size and modified time per category, then tick only items you are sure about.",
                ),
                (
                    "disk-recycle",
                    "Recycle Bin",
                    "Click Clean selected and review the confirmation; items go to the Recycle Bin by default and can be restored.",
                ),
                (
                    "disk-last",
                    "Check history",
                    "The top of the list shows the last cleanup freed size and failures, kept across restarts.",
                ),
            ),
        ),
        _flow(
            "rulepack",
            "Import a rule pack",
            "Review and verify before importing rules shared from another machine.",
            (
                (
                    "pack-open",
                    "Choose a pack",
                    "In Settings → Agent rules, click Import rule pack and choose a local file.",
                ),
                (
                    "pack-preview",
                    "Read-only preview",
                    "Review pack info, SHA-256 verification and signature state; nothing is written until you confirm.",
                ),
                (
                    "pack-trust",
                    "Handle signature",
                    "Unsigned packs or untrusted keys are called out; trust the key only when you know the source.",
                ),
                (
                    "pack-confirm",
                    "Confirm import",
                    "Check added and skipped rules, click Confirm import, then inspect the rules page.",
                ),
            ),
        ),
    ),
    "ja": (
        _flow(
            "clean",
            "クイック クリーン",
            "スキャンから結果確認まで 4 ステップで安全にクリーンします。",
            (
                (
                    "scan",
                    "スキャン",
                    "上部の更新ボタン、または F5 / Ctrl+R で再スキャンし、ステータス バーに結果が出るまで待ちます。",
                ),
                (
                    "select",
                    "選択",
                    "コンソールで Agent を展開して解放するプロセスを選択します。「保持」の付いた項目は既定で未選択です。",
                ),
                (
                    "clean",
                    "クリーン",
                    "「選択項目をクリーン」で選んだプロセスを解放します。対象すべてなら「ワンクリック最適化」を押します。",
                ),
                (
                    "verify",
                    "確認",
                    "「履歴」ページで解放量と 60 秒後の読み戻しを比べ、実際に節約できたか確認します。",
                ),
            ),
        ),
        _flow(
            "rules",
            "Agent ルールを追加",
            "Agent が検出されないときは 4 ステップでルールを追加します。",
            (
                (
                    "open-settings",
                    "ルールを開く",
                    "左側の「設定」をクリックし、「Agent ルール」セクションへ切り替えます。",
                ),
                (
                    "add-rule",
                    "ルールを作成",
                    "「Agent を追加」をクリックし、テンプレートを選ぶか空白から作成します。",
                ),
                (
                    "match",
                    "条件を入力",
                    "表示名とプロセス名またはコマンドライン キーワードを入力します。両条件は OR です。",
                ),
                (
                    "save-rule",
                    "試算して保存",
                    "「一致を試算」で対象を確認してから保存し、コンソールで F5 を押して確認します。",
                ),
            ),
        ),
        _flow(
            "disk",
            "ディスク クリーンアップ",
            "許可リストのフォルダーを読み取り専用でスキャンし、確認後はごみ箱へ移動します。",
            (
                (
                    "disk-scan",
                    "読み取り専用スキャン",
                    "「ディスクのクリーンアップ」を開き「クリーン可能なファイルをスキャン」をクリックします。対象は 6 カテゴリの許可リストのみです。",
                ),
                (
                    "disk-select",
                    "選択を確認",
                    "カテゴリごとにサイズと更新日時を確認し、消してよい項目だけを選択します。",
                ),
                (
                    "disk-recycle",
                    "ごみ箱へ移動",
                    "「選択項目をクリーン」を押して確認画面を確認します。既定ではごみ箱へ移動するので復元できます。",
                ),
                (
                    "disk-last",
                    "記録を確認",
                    "一覧上部に前回の解放量と失敗件数が表示され、再起動後も保持されます。",
                ),
            ),
        ),
        _flow(
            "rulepack",
            "ルール パックのインポート",
            "別の PC と共有するときは、プレビューと検証のあとに取り込みます。",
            (
                (
                    "pack-open",
                    "パックを選択",
                    "「設定 → Agent ルール」で「ルール パックをインポート」をクリックし、ローカル ファイルを選択します。",
                ),
                (
                    "pack-preview",
                    "読み取り専用プレビュー",
                    "パック情報、SHA-256 検証、署名状態を確認します。確定するまで設定には書き込まれません。",
                ),
                (
                    "pack-trust",
                    "署名を処理",
                    "未署名や未信頼の公開鍵は明示されます。提供元を確認してから信頼するか決めます。",
                ),
                (
                    "pack-confirm",
                    "インポート確定",
                    "追加・スキップされるルールを確認して「インポートを確定」を押し、ルール ページで結果を見ます。",
                ),
            ),
        ),
    ),
}

_SUPPORTED = ("zh-CN", "zh-TW", "en", "ja")

_PANEL_TEXT: Dict[str, Dict[str, str]] = {
    "zh-CN": {
        "title": "关键流程 · 一步一图",
        "hint": "选择一条流程，按 01–04 顺序操作；每一步都配一张示意图。",
        "step_label": "{number} 步示意图",
    },
    "zh-TW": {
        "title": "關鍵流程 · 一步一圖",
        "hint": "選擇一條流程，依 01–04 順序操作；每一步都附一張示意圖。",
        "step_label": "{number} 步示意圖",
    },
    "en": {
        "title": "Key workflows · one picture per step",
        "hint": "Pick a workflow and follow steps 01–04; every step includes its own illustration.",
        "step_label": "Step {number} illustration",
    },
    "ja": {
        "title": "主な流れ · 1 ステップ 1 図",
        "hint": "流れを選び、01–04 の順に操作します。各ステップに図があります。",
        "step_label": "ステップ {number} の図",
    },
}


def panel_text(locale: str) -> Dict[str, str]:
    """返回关键流程面板的标题、提示与插图无障碍模板。"""
    return _PANEL_TEXT.get(locale, _PANEL_TEXT["zh-CN"])


def guide_flows(locale: str) -> Tuple[GuideFlow, ...]:
    """返回指定语言的 4 条关键流程；未知语言回退简体中文。"""
    return _FLOWS.get(locale, _FLOWS["zh-CN"])


def guide_flow(locale: str, key: str) -> GuideFlow | None:
    """按 key 取单条流程，找不到返回 None。"""
    for flow in guide_flows(locale):
        if flow.key == key:
            return flow
    return None


def flow_for_section(locale: str, section_index: int) -> GuideFlow | None:
    """返回帮助详情卡片对应的关键流程（没有映射则为 None）。"""
    key = SECTION_FLOW_KEYS.get(section_index)
    if key is None:
        return None
    return guide_flow(locale, key)


def supported_locales() -> Tuple[str, ...]:
    return _SUPPORTED
