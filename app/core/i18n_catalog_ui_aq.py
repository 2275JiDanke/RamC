"""i18n_catalog_ui_aq.py - beta0.0.13 AP-177 发现本机大内存应用四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "发现本机大内存应用",
        "發現本機大記憶體應用",
        "Discover large-memory apps",
        "大容量メモリのアプリを検出",
    ),
    (
        "只读扫描运行中的进程与已安装程序，不联网、不提权；共享宿主类应用只做识别观测，不自动清理。",
        "唯讀掃描執行中的程序與已安裝程式，不連網、不提權；共用宿主類應用只做識別觀測，不自動清理。",
        "Read-only scan of running processes and installed programs, with no network or elevation; shared-host apps are observed only and never auto-trimmed.",
        "実行中のプロセスとインストール済みプログラムを読み取り専用でスキャンします（ネットワーク・管理者権限不要）。共有ホスト型のアプリは認識・観測のみで自動整理しません。",
    ),
    (
        "全选可添加",
        "全選可新增",
        "Select all addable",
        "追加可能な項目をすべて選択",
    ),
    (
        "全部取消",
        "全部取消",
        "Clear all",
        "すべて解除",
    ),
    (
        "重新扫描",
        "重新掃描",
        "Rescan",
        "再スキャン",
    ),
    (
        "准备扫描…",
        "準備掃描…",
        "Preparing to scan…",
        "スキャンの準備中…",
    ),
    (
        "选择",
        "選擇",
        "Select",
        "選択",
    ),
    (
        "应用名称",
        "應用名稱",
        "App name",
        "アプリ名",
    ),
    (
        "内存证据",
        "記憶體證據",
        "Memory evidence",
        "メモリ根拠",
    ),
    (
        "策略",
        "策略",
        "Policy",
        "ポリシー",
    ),
    (
        "添加所选",
        "新增所選",
        "Add selected",
        "選択項目を追加",
    ),
    (
        "正在扫描本机应用…",
        "正在掃描本機應用…",
        "Scanning local apps…",
        "ローカルアプリをスキャン中…",
    ),
    (
        "扫描超时，已取消本次扫描",
        "掃描逾時，已取消本次掃描",
        "Scan timed out and was cancelled",
        "スキャンがタイムアウトしたためキャンセルしました",
    ),
    (
        "扫描失败，请稍后重试",
        "掃描失敗，請稍後重試",
        "Scan failed. Please try again later",
        "スキャンに失敗しました。後でもう一度お試しください",
    ),
    (
        "扫描已取消，显示已发现的结果",
        "掃描已取消，顯示已發現的結果",
        "Scan cancelled; showing results found so far",
        "スキャンをキャンセルしました。検出済みの結果を表示します",
    ),
    (
        "来自缓存",
        "來自快取",
        "from cache",
        "キャッシュから",
    ),
    (
        "本次扫描",
        "本次掃描",
        "fresh scan",
        "今回のスキャン",
    ),
    (
        "找到 {count} 个候选（{source}，进程 {processes} 个，已安装程序 {installed} 个）",
        "找到 {count} 個候選（{source}，程序 {processes} 個，已安裝程式 {installed} 個）",
        "Found {count} candidates ({source}; {processes} processes, {installed} installed programs)",
        "{count} 件の候補が見つかりました（{source}、プロセス {processes} 件、インストール済みプログラム {installed} 件）",
    ),
    (
        "没有发现可管理的大内存应用",
        "沒有發現可管理的大記憶體應用",
        "No manageable large-memory apps found",
        "管理可能な大容量メモリのアプリは見つかりませんでした",
    ),
    (
        "{mb} MB",
        "{mb} MB",
        "{mb} MB",
        "{mb} MB",
    ),
    (
        "已安装未运行",
        "已安裝未執行",
        "Installed, not running",
        "インストール済み・未実行",
    ),
    (
        "已添加",
        "已新增",
        "Added",
        "追加済み",
    ),
    (
        "可一键添加",
        "可一鍵新增",
        "Ready to add",
        "ワンクリックで追加可能",
    ),
    (
        "自定义候选",
        "自訂候選",
        "Custom candidate",
        "カスタム候補",
    ),
    (
        "需确认后创建，可编辑",
        "需確認後建立，可編輯",
        "Confirm to create; editable",
        "確認後に作成、編集可能",
    ),
    (
        "可启用自动整理",
        "可啟用自動整理",
        "Auto-trim can be enabled",
        "自動整理を有効化できます",
    ),
    (
        "仅识别观测",
        "僅識別觀測",
        "Observe only",
        "認識・観測のみ",
    ),
    (
        "请先勾选要添加的应用",
        "請先勾選要新增的應用",
        "Select the apps to add first",
        "追加するアプリを先に選択してください",
    ),
    (
        "确认添加自定义规则",
        "確認新增自訂規則",
        "Confirm adding custom rules",
        "カスタムルールの追加を確認",
    ),
    (
        "所选中有 {count} 个未收录档案的自定义候选，将创建自定义规则（默认不自动清理）。是否继续？",
        "所選中有 {count} 個未收錄檔案的自訂候選，將建立自訂規則（預設不自動清理）。是否繼續？",
        "{count} selected candidates have no built-in profile and will become custom rules (auto-trim off by default). Continue?",
        "選択項目のうち {count} 件はプロファイル未登録のカスタム候補です。カスタムルールを作成します（既定では自動整理しません）。続行しますか？",
    ),
    (
        "没有新增规则：可能已被其他规则覆盖或已添加",
        "沒有新增規則：可能已被其他規則覆蓋或已新增",
        "No rules were added: they may already be covered or added",
        "ルールは追加されませんでした。既存のルールに含まれているか追加済みの可能性があります",
    ),
    (
        "没有新增规则",
        "沒有新增規則",
        "No rules added",
        "ルールは追加されませんでした",
    ),
    (
        "已添加 {added} 条规则，跳过 {skipped} 条",
        "已新增 {added} 條規則，略過 {skipped} 條",
        "Added {added} rules, skipped {skipped}",
        "{added} 件のルールを追加し、{skipped} 件をスキップしました",
    ),
    (
        "冲突项：",
        "衝突項目：",
        "Conflicts: ",
        "競合項目：",
    ),
    (
        "只读扫描本机进程与已安装程序，一键添加内置或自定义清理规则",
        "唯讀掃描本機程序與已安裝程式，一鍵新增內建或自訂清理規則",
        "Read-only scan of local processes and installed programs; add built-in or custom cleanup rules in one click",
        "ローカルのプロセスとインストール済みプログラムを読み取り専用でスキャンし、内蔵またはカスタムの整理ルールをワンクリックで追加します",
    ),
)
