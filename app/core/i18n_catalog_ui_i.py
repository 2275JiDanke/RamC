"""i18n_catalog_ui_i.py - 对话框与动态状态补充词条（v0.63.3 / AP48）。

每行四元组：(简体中文源文案, zh-TW, en, ja)。
"""

from __future__ import annotations

from typing import Tuple

Rows = Tuple[str, str, str, str]

ROWS: Tuple[Rows, ...] = (
    (
        "文件里有 {n} 条路径级条目，本机找不到对应文件。\n这类条目导入后不会生效（常见于从另一台机器分享的名单）。",
        "檔案裡有 {n} 條路徑級條目，本機找不到對應檔案。\n這類條目匯入後不會生效（常見於從另一臺機器分享的名單）。",
        "The file has {n} path entries whose files are missing on this machine.\nThese entries will not take effect after import (common for lists shared from another machine).",
        "ファイルにローカルに存在しないパス項目が {n} 件あります。\nこれらの項目はインポート後も有効になりません（別のマシンで共有されたリストでよくあります）。",
    ),
    ("跳过失效条目", "跳過失效條目", "Skip invalid entries", "無効な項目をスキップ"),
    ("全部导入", "全部匯入", "Import all", "すべてインポート"),
    ("无法添加", "無法新增", "Cannot add", "追加できません"),
    (
        "请填写要忽略的进程名、路径或关键字。",
        "請填寫要忽略的處理程式名、路徑或關鍵字。",
        "Enter the process name, path or keyword to ignore.",
        "無視するプロセス名・パス・キーワードを入力してください。",
    ),
    (" · {n} 条新通知", " · {n} 條新通知", " · {n} new notifications", " · 新着通知 {n} 件"),
    ("新", "新", "New", "新規"),
    (
        "不会命中任何 Agent。\n检查进程名是否带 .exe；命令行关键字是否被更长的单词包住（如 trae 不会命中 traefik）；通配符是否整条命令行匹配；父进程名 / 发布者是否填写；或该 Agent 已被规则里的排除关键字挡掉。",
        "不會命中任何 Agent。\n檢查處理程式名是否帶 .exe；命令列關鍵字是否被更長的單詞包住（如 trae 不會命中 traefik）；萬用字元是否整條命令列匹配；父處理程式名 / 釋出者是否填寫；或該 Agent 已被規則裡的排除關鍵字擋掉。",
        "Does not match any Agent.\nCheck whether the process name includes .exe; whether a command-line keyword is part of a longer word (trae does not match traefik); whether wildcards match the whole command line; whether parent/publisher is filled in; or whether an exclude keyword blocks the Agent.",
        "どの Agent にも一致しません。\nプロセス名に .exe が含まれるか、コマンドライン キーワードがより長い単語の一部になっていないか（trae は traefik に一致しません）、ワイルドカードがコマンドライン全体に一致するか、親プロセス名 / 発行元が入力されているか、除外キーワードでブロックされていないかを確認してください。",
    ),
    (
        "会归到「{rule}」",
        "會歸到「{rule}」",
        'Would be attributed to "{rule}"',
        "「{rule}」に分類されます",
    ),
    ("依据：{reason}", "依據：{reason}", "Reason: {reason}", "根拠：{reason}"),
    (
        "不会归到任何 Agent：只命中了已禁用规则「{rule}」\n依据：{reason}\n在规则表勾选「启用」后再试一次。",
        "不會歸到任何 Agent：只命中了已禁用規則「{rule}」\n依據：{reason}\n在規則表勾選「啟用」後再試一次。",
        'Not attributed to any Agent: only matched disabled rule "{rule}".\nReason: {reason}\nEnable it in the rule table and try again.',
        "どの Agent にも分類されません。無効なルール「{rule}」のみ一致しました。\n根拠：{reason}\nルール表で「有効」にチェックしてから再度お試しください。",
    ),
    (
        "但该进程默认标记为「保留」：{hint}，不会进入一键优化。",
        "但該處理程式預設標記為「保留」：{hint}，不會進入一鍵最佳化。",
        'But this process is marked "Keep" by default: {hint}; it will not enter one-click optimization.',
        "ただしこのプロセスは既定で「保持」とされています：{hint}。ワンクリック最適化の対象外です。",
    ),
    (
        "清理时它会被计入可回收工作集。",
        "清理時它會被計入可回收工作集。",
        "It will be counted as reclaimable working set during cleanup.",
        "クリーン時に回収可能なワーキングセットとして数えられます。",
    ),
    (
        "合计 {before} → {after}（{delta} MB）；涨 {grew} · 降 {shrunk} · 新增 {new} · 退出 {gone}",
        "合計 {before} → {after}（{delta} MB）；漲 {grew} · 降 {shrunk} · 新增 {new} · 退出 {gone}",
        "Total {before} → {after} ({delta} MB); up {grew} · down {shrunk} · new {new} · exited {gone}",
        "合計 {before} → {after}（{delta} MB）；増 {grew} · 減 {shrunk} · 新規 {new} · 終了 {gone}",
    ),
    (
        "　显示 {n} 条（阈值 ≥ {threshold} MB）",
        "　顯示 {n} 條（閾值 ≥ {threshold} MB）",
        "　{n} shown (threshold ≥ {threshold} MB)",
        "　{n} 件表示（しきい値 ≥ {threshold} MB）",
    ),
    ("新增 {value}", "新增 {value}", "New {value}", "新規 {value}"),
    ("退出 -{value}", "退出 -{value}", "Exited -{value}", "終了 -{value}"),
    (
        "没有变化达到 ≥ {threshold} MB 的条目（共 {n} 个 Agent 参与对比）。",
        "沒有變化達到 ≥ {threshold} MB 的條目（共 {n} 個 Agent 參與對比）。",
        "No entries changed by ≥ {threshold} MB ({n} Agents compared).",
        "≥ {threshold} MB の変化があった項目はありません（{n} Agent を比較）。",
    ),
    ("· 新增", "· 新增", "· New", "· 新規"),
    ("· 已退出", "· 已退出", "· Exited", "· 終了"),
    ("共 {total} 个", "共 {total} 個", "{total} total", "合計 {total} 件"),
    (
        "，按「{query}」显示 {n} 个",
        "，按「{query}」顯示 {n} 個",
        ', {n} shown for "{query}"',
        "、「{query}」で {n} 件表示",
    ),
    (
        "请先选择要移出名单的 Agent。",
        "請先選擇要移出名單的 Agent。",
        "Select the Agent(s) to remove first.",
        "先にリストから外す Agent を選択してください。",
    ),
    (
        "已移出 {removed} 个；其余 {rest} 个仍跳过一键优化。",
        "已移出 {removed} 個；其餘 {rest} 個仍跳過一鍵最佳化。",
        "Removed {removed}; the remaining {rest} still skip one-click optimization.",
        "{removed} 件を外しました。残り {rest} 件は引き続きワンクリック最適化をスキップします。",
    ),
    ("部分未移出", "部分未移出", "Some not removed", "一部を外せませんでした"),
    (
        "确定恢复全部 {n} 个 Agent 的一键优化清理？",
        "確定恢復全部 {n} 個 Agent 的一鍵最佳化清理？",
        "Restore one-click optimization for all {n} Agents?",
        "{n} 個の Agent のワンクリック最適化をすべて元に戻しますか？",
    ),
    (
        "清空跳过名单失败，请稍后重试。",
        "清空跳過名單失敗，請稍後重試。",
        "Failed to clear the skip list; please try again later.",
        "スキップ リストのクリアに失敗しました。後でもう一度お試しください。",
    ),
    (
        "「{name}」已在硬保护名单里，无需重复添加。",
        "「{name}」已在硬保護名單裡，無需重複新增。",
        '"{name}" is already hard-protected; no need to add it again.',
        "「{name}」は既にハード保護されています。重複追加は不要です。",
    ),
    (
        "「{name}」已在名单里。",
        "「{name}」已在名單裡。",
        '"{name}" is already in the list.',
        "「{name}」は既にリストにあります。",
    ),
    (
        "保护名单写盘失败，请稍后重试。",
        "保護名單寫盤失敗，請稍後重試。",
        "Failed to save the protection list; please try again later.",
        "保護リストの保存に失敗しました。後でもう一度お試しください。",
    ),
    (
        "请先选择要移出的进程名。",
        "請先選擇要移出的處理程式名。",
        "Select the process name(s) to remove first.",
        "先に外すプロセス名を選択してください。",
    ),
    (
        "以下规则移出失败（可能已被删除或写盘失败）：\n",
        "以下規則移出失敗（可能已被刪除或寫盤失敗）：\n",
        "Failed to remove the following rules (may have been deleted or failed to save):\n",
        "以下のルールを外せませんでした（削除済み、または保存に失敗した可能性があります）：\n",
    ),
    ("无", "無", "None", "なし"),
    ("即时生效", "即時生效", "Takes effect immediately", "即時反映"),
)
