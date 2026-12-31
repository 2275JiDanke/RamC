"""i18n_catalog_ui_am.py - beta0.0.8 应用档案 v1、守护选择器与一键受管文案四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    ("浏览器", "瀏覽器", "Browser", "ブラウザー"),
    ("办公文档", "辦公文件", "Office", "オフィス"),
    ("通讯会议", "通訊會議", "Communication", "コミュニケーション"),
    ("直播转码", "直播轉碼", "Live & Encoding", "配信・エンコード"),
    ("容器虚拟化", "容器虛擬化", "Containers & VMs", "コンテナー・仮想化"),
    ("网盘同步", "網盤同步", "Cloud Storage", "クラウドストレージ"),
    (
        "受保护子进程",
        "受保護子程序",
        "Protected child processes",
        "保護対象の子プロセス",
    ),
    (
        "这些子进程仍归属本条规则与监控，但始终标记为不可清理",
        "這些子程序仍歸屬本條規則與監控，但始終標記為不可清理",
        "These child processes still belong to this rule and are monitored, but are always marked as non-cleanable",
        "これらの子プロセスはこのルールに属して監視されますが、常にクリーン不可として扱われます",
    ),
    (
        "共享宿主或受保护应用默认只识别与观测，不允许自动清理",
        "共享宿主或受保護應用預設只識別與觀測，不允許自動清理",
        "Shared hosts and protected apps are only identified and observed by default; automatic cleanup is not allowed",
        "共有ホストや保護対象アプリは既定で検出・観測のみで、自動クリーンは許可されません",
    ),
    (
        "受保护子进程，不自动清理",
        "受保護子程序，不自動清理",
        "Protected child process; not auto-cleaned",
        "保護対象の子プロセス。自動クリーンしません",
    ),
    ("一键设为受管应用", "一鍵設為受管應用", "Add as managed app", "管理アプリに追加"),
    (
        "直接创建受管应用规则，自动带入进程名、安装路径、分类与子进程合并选项",
        "直接建立受管應用規則，自動帶入進程名稱、安裝路徑、分類與子程序合併選項",
        "Create a managed app rule directly with the process name, install path, category and child-process merging options prefilled",
        "プロセス名、インストール先、カテゴリ、子プロセス統合オプションを自動入力して管理アプリのルールを作成",
    ),
    (
        "搜索守护目标、厂商或进程名",
        "搜尋守護目標、廠商或進程名稱",
        "Search guard targets, publishers or process names",
        "ガード対象、発行元、プロセス名を検索",
    ),
    ("只看已守护", "只看已守護", "Guarded only", "ガード対象のみ"),
    ("守护当前前台窗口", "守護目前前景視窗", "Guard foreground window", "前面のウィンドウをガード"),
    (
        "识别当前前台窗口所属应用；未收录时自动创建自定义规则并加入守护目标",
        "識別目前前景視窗所屬應用；未收錄時自動建立自訂規則並加入守護目標",
        "Identify the app of the current foreground window; if unknown, create a custom rule and add it to guard targets",
        "前面のウィンドウのアプリを識別し、未登録ならカスタムルールを作成してガード対象に追加",
    ),
    (
        "未能识别当前前台窗口：请先把要守护的应用切到前台再试，或从运行进程添加。",
        "未能識別目前前景視窗：請先把要守護的應用切到前景再試，或從執行中進程新增。",
        "Could not identify the foreground window: switch the app to guard to the foreground and try again, or add it from running processes.",
        "前面のウィンドウを識別できませんでした。ガードするアプリを前面にして再試行するか、実行中のプロセスから追加してください。",
    ),
    (
        "没有匹配的守护目标；清空搜索或切换分类后再试。",
        "沒有符合的守護目標；清空搜尋或切換分類後再試。",
        "No matching guard targets; clear the search or switch category and try again.",
        "一致するガード対象がありません。検索をクリアするかカテゴリを切り替えてください。",
    ),
    (
        "受保护子进程，如 crashpad_handler.exe",
        "受保護子程序，如 crashpad_handler.exe",
        "e.g. crashpad_handler.exe",
        "例：crashpad_handler.exe",
    ),
    ("已守护分组", "已守護分組", "Guarded first", "ガード対象を先頭"),
    ("内存从高到低", "記憶體從高到低", "Memory high to low", "メモリの多い順"),
    ("最近使用", "最近使用", "Recently used", "最近使用"),
    ("按名称", "按名稱", "By name", "名前順"),
    (
        "共享宿主或受保护应用：只识别与观测，不自动清理",
        "共享宿主或受保護應用：只識別與觀測，不自動清理",
        "Shared host or protected app: identify and observe only, never auto-clean",
        "共有ホストまたは保護対象アプリ：検出と観測のみで自動クリーンしません",
    ),
    (
        "已加入守护目标，运行时不会被限制",
        "已加入守護目標，執行時不會被限制",
        "Added to guard targets; it will not be limited while running",
        "ガード対象に追加済み。実行中も制限されません",
    ),
)
