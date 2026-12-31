"""i18n_catalog_ui_aa.py - 企业管理视图文案（AP90，v0.68.0）。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "管理视图（只读，不上传）",
        "管理檢視（唯讀，不上傳）",
        "Management view (read-only, no upload)",
        "管理ビュー（読み取り専用・アップロードなし）",
    ),
    (
        "程序版本：{version}",
        "程式版本：{version}",
        "App version: {version}",
        "アプリのバージョン：{version}",
    ),
    (
        "企业策略：未配置（按本机 config.json 运行）",
        "企業原則：未設定（依本機 config.json 執行）",
        "Enterprise policy: not configured (running from local config.json)",
        "エンタープライズ ポリシー：未設定（ローカルの config.json で動作）",
    ),
    (
        "企业策略：{count} 项受管（来源：{source}；最后策略时间：{time}）",
        "企業原則：{count} 項受管（來源：{source}；最後原則時間：{time}）",
        "Enterprise policy: {count} managed items (source: {source}; last policy time: {time})",
        "エンタープライズ ポリシー：管理項目 {count} 件（取得元：{source}、最終ポリシー時刻：{time}）",
    ),
    (
        "企业策略：校验失败（{error}）",
        "企業原則：驗證失敗（{error}）",
        "Enterprise policy: validation failed ({error})",
        "エンタープライズ ポリシー：検証に失敗（{error}）",
    ),
    (
        "  · {key} = {value}（{origin}）",
        "  · {key} = {value}（{origin}）",
        "  · {key} = {value} ({origin})",
        "  · {key} = {value}（{origin}）",
    ),
    (
        "策略文件",
        "原則檔案",
        "Policy file",
        "ポリシー ファイル",
    ),
    (
        "计划任务：{status}",
        "排程工作：{status}",
        "Scheduled task: {status}",
        "タスク スケジューラ：{status}",
    ),
    (
        "团队规则包：强制验签（{count} 个受信公钥）",
        "團隊規則包：強制驗簽（{count} 個受信公鑰）",
        "Team rule packs: signature required ({count} trusted keys)",
        "チーム ルール パック：署名必須（信頼済み公開鍵 {count} 件）",
    ),
    (
        "团队规则包：强制验签（{count} 个受信公钥，信任表异常）",
        "團隊規則包：強制驗簽（{count} 個受信公鑰，信任表異常）",
        "Team rule packs: signature required ({count} trusted keys, trust table error)",
        "チーム ルール パック：署名必須（信頼済み公開鍵 {count} 件、信頼テーブル異常）",
    ),
    (
        "团队规则包：未强制验签",
        "團隊規則包：未強制驗簽",
        "Team rule packs: signature not enforced",
        "チーム ルール パック：署名は必須ではありません",
    ),
    (
        "自定义规则：{count} 条",
        "自訂規則：{count} 條",
        "Custom rules: {count}",
        "カスタム ルール：{count} 件",
    ),
    (
        "分发审计：{count} 条",
        "分發稽核：{count} 筆",
        "Distribution audit: {count} entries",
        "配布監査：{count} 件",
    ),
    (
        "分发审计：{count} 条，最近：{action}",
        "分發稽核：{count} 筆，最近：{action}",
        "Distribution audit: {count} entries, latest: {action}",
        "配布監査：{count} 件、最新：{action}",
    ),
    (
        "分发审计：读取失败（{count} 条）",
        "分發稽核：讀取失敗（{count} 筆）",
        "Distribution audit: read failed ({count} entries)",
        "配布監査：読み取り失敗（{count} 件）",
    ),
    (
        "  … 其余 {n} 项见 --admin-view",
        "  … 其餘 {n} 項見 --admin-view",
        "  … {n} more items: see --admin-view",
        "  … 残り {n} 件は --admin-view で確認できます",
    ),
    (
        "诊断入口（仅本机，不上传）：RamC --admin-view --json / --policy-status --json / --diag-pack",
        "診斷入口（僅本機，不上傳）：RamC --admin-view --json / --policy-status --json / --diag-pack",
        "Diagnostics entry (local only, no upload): RamC --admin-view --json / --policy-status --json / --diag-pack",
        "診断入口（ローカル限定・アップロードなし）：RamC --admin-view --json / --policy-status --json / --diag-pack",
    ),
)
