"""i18n_catalog_ui_av.py - beta0.0.23 磁盘扫描动态警告模板四语补齐。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "根目录是符号链接 / 重解析点或不可访问，已跳过：{root}",
        "根目錄是符號連結 / 再解析點或無法存取，已略過：{root}",
        "Root is a symlink / reparse point or inaccessible; skipped: {root}",
        "ルートがシンボリック リンク / 再解析ポイントまたはアクセス不可のためスキップしました：{root}",
    ),
    (
        "跳过重解析点或已变化的目录：{current}",
        "略過再解析點或已變更的目錄：{current}",
        "Skipped reparse point or changed folder: {current}",
        "再解析ポイントまたは変更されたフォルダーをスキップしました：{current}",
    ),
    (
        "无法读取 {path}：{exc}",
        "無法讀取 {path}：{exc}",
        "Cannot read {path}: {exc}",
        "読み取れません {path}：{exc}",
    ),
    (
        "白名单根目录不是受信任的本地绝对路径，已跳过：{candidate}",
        "白名單根目錄不是受信任的本機絕對路徑，已略過：{candidate}",
        "Whitelist root is not a trusted local absolute path; skipped: {candidate}",
        "ホワイトリスト ルートが信頼されたローカル絶対パスではないためスキップしました：{candidate}",
    ),
    (
        "白名单根目录是符号链接 / 重解析点，已跳过：{candidate}",
        "白名單根目錄是符號連結 / 再解析點，已略過：{candidate}",
        "Whitelist root is a symlink / reparse point; skipped: {candidate}",
        "ホワイトリスト ルートがシンボリック リンク / 再解析ポイントのためスキップしました：{candidate}",
    ),
    (
        "文件数量较多，扫描结果已截断；可提高年龄阈值或减少类别后再扫",
        "檔案數量較多，掃描結果已截斷；可提高年齡閾值或減少類別後再掃",
        "Many files found; scan results were truncated. Raise the age threshold or select fewer categories and scan again",
        "ファイル数が多いためスキャン結果を切り詰めました。経過日数のしきい値を上げるかカテゴリを減らして再スキャンしてください",
    ),
    (
        "文件数量超过分析上限（{max_files}），大文件结果可能不完整",
        "檔案數量超過分析上限（{max_files}），大檔案結果可能不完整",
        "File count exceeds the analysis limit ({max_files}); large-file results may be incomplete",
        "ファイル数が分析上限（{max_files}）を超えたため、大容量ファイルの結果が不完全な場合があります",
    ),
    (
        "文件数量超过分析上限（{max_files}），重复分析结果可能不完整",
        "檔案數量超過分析上限（{max_files}），重複分析結果可能不完整",
        "File count exceeds the analysis limit ({max_files}); duplicate analysis may be incomplete",
        "ファイル数が分析上限（{max_files}）を超えたため、重複分析の結果が不完全な場合があります",
    ),
    (
        "待比对文件较多，仅哈希了前 {max_hashed} 个文件；可缩小分析范围",
        "待比對檔案較多，僅雜湊了前 {max_hashed} 個檔案；可縮小分析範圍",
        "Many files to compare; only the first {max_hashed} were hashed. Narrow the analysis scope",
        "比較対象が多いため先頭 {max_hashed} 件のみハッシュしました。分析範囲を絞ってください",
    ),
)
