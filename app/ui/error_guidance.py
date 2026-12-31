"""error_guidance.py - 错误提示的「可操作下一步」四语模板。

设计原则：
  - 只追加一句明确可执行的动作，不重复原始错误细节；
  - 保留调用方原有的 `QMessageBox` 调用方式，测试替身与懒加载都不受影响；
  - 没有匹配的上下文时回退到通用排查建议，保证错误提示永远不空泛。
"""

from __future__ import annotations

from typing import Dict

from ..core import i18n

_PREFIX: Dict[str, str] = {
    "zh-CN": "下一步：{step}",
    "zh-TW": "下一步：{step}",
    "en": "Next step: {step}",
    "ja": "次のステップ：{step}",
}

_STEPS: Dict[str, Dict[str, str]] = {
    "generic": {
        "zh-CN": "检查目标路径是否可写、文件是否被占用，稍后重试；仍失败可在「设置 → 运行」导出诊断包。",
        "zh-TW": "檢查目標路徑是否可寫、檔案是否被占用，稍後重試；仍失敗可在「設定 → 運行」匯出診斷包。",
        "en": "Check that the target path is writable and not in use, then retry; if it still fails, export a diagnostic pack from Settings → Run.",
        "ja": "保存先の書き込み権限とファイルの使用状況を確認して再試行してください。改善しない場合は「設定 → 実行」から診断パックを書き出してください。",
    },
    "scan_empty": {
        "zh-CN": "先按 F5 或 Ctrl+R 完成一次扫描，再导出当前结果。",
        "zh-TW": "先按 F5 或 Ctrl+R 完成一次掃描，再匯出目前結果。",
        "en": "Press F5 or Ctrl+R to finish a scan first, then export the result.",
        "ja": "まず F5 または Ctrl+R でスキャンを完了してから、結果を書き出してください。",
    },
    "export_failed": {
        "zh-CN": "检查目标文件夹是否可写、磁盘空间是否足够，或换一个保存位置后重试。",
        "zh-TW": "檢查目標資料夾是否可寫、磁碟空間是否足夠，或換一個儲存位置後重試。",
        "en": "Check that the target folder is writable and has free space, or choose another location and retry.",
        "ja": "保存先フォルダーの書き込み権限と空き容量を確認するか、別の場所を選んで再試行してください。",
    },
    "import_failed": {
        "zh-CN": "确认文件是 RamC 导出的 JSON 且未被修改，再重新选择文件。",
        "zh-TW": "確認檔案是 RamC 匯出的 JSON 且未被修改，再重新選擇檔案。",
        "en": "Confirm the file is an unmodified JSON exported by RamC, then select it again.",
        "ja": "RamC が書き出した未変更の JSON であることを確認し、ファイルを選び直してください。",
    },
    "backup_failed": {
        "zh-CN": "确认目标文件夹可写且磁盘空间足够，然后重新导出备份。",
        "zh-TW": "確認目標資料夾可寫且磁碟空間足夠，然後重新匯出備份。",
        "en": "Confirm the target folder is writable and has enough free space, then export the backup again.",
        "ja": "保存先フォルダーの書き込み権限と空き容量を確認してから、バックアップを再書き出ししてください。",
    },
    "restore_failed": {
        "zh-CN": "确认备份文件完整且来自本机 RamC，再重新选择文件；当前配置未被覆盖。",
        "zh-TW": "確認備份檔案完整且來自本機 RamC，再重新選擇檔案；目前設定未被覆寫。",
        "en": "Confirm the backup is intact and came from RamC on this machine, then choose it again; current settings were not overwritten.",
        "ja": "バックアップが完全で、この PC の RamC で作成されたものであることを確認して選び直してください。現在の設定は上書きされていません。",
    },
    "history_export_failed": {
        "zh-CN": "检查目标路径是否可写；可先换一个文件夹再导出，记录仍保留在记录页。",
        "zh-TW": "檢查目標路徑是否可寫；可先換一個資料夾再匯出，記錄仍保留在記錄頁。",
        "en": "Check that the target path is writable; try another folder and export again. Records remain on the History page.",
        "ja": "保存先に書き込めるか確認し、別のフォルダーで再書き出ししてください。履歴は記録ページに残っています。",
    },
    "history_clear_failed": {
        "zh-CN": "确认历史文件未被其他程序占用且磁盘可写，然后再点一次清空。",
        "zh-TW": "確認歷史檔案未被其他程式占用且磁碟可寫，然後再點一次清空。",
        "en": "Make sure the history file is not open in another program and the disk is writable, then click Clear again.",
        "ja": "履歴ファイルが他のプログラムに開かれておらず、ディスクに書き込めることを確認してから、もう一度クリアしてください。",
    },
    "rule_invalid": {
        "zh-CN": "补全提示中标出的必填字段（显示名称，以及至少一项匹配条件），再点保存。",
        "zh-TW": "補全提示中標出的必填欄位（顯示名稱，以及至少一項匹配條件），再點儲存。",
        "en": "Fill in the required fields named in the prompt (display name plus at least one match condition), then click Save.",
        "ja": "案内された必須項目（表示名と少なくとも 1 つの一致条件）を入力してから保存してください。",
    },
    "disk_scan_failed": {
        "zh-CN": "确认磁盘可访问且权限足够，点「扫描可清理文件」重试；仍失败可到「设置 → 运行」导出诊断包。",
        "zh-TW": "確認磁碟可存取且權限足夠，點「掃描可清理檔案」重試；仍失敗可到「設定 → 運行」匯出診斷包。",
        "en": "Confirm the disk is accessible and you have permission, then click Scan again; if it still fails, export a diagnostic pack from Settings → Run.",
        "ja": "ディスクにアクセスでき、権限があることを確認して「スキャン」を再実行してください。改善しない場合は「設定 → 実行」から診断パックを書き出してください。",
    },
    "disk_clean_failed": {
        "zh-CN": "按失败原因关闭占用程序或检查回收站，再重试；被跳过的文件不会永久删除。",
        "zh-TW": "依失敗原因關閉占用程式或檢查資源回收筒，再重試；被略過的檔案不會永久刪除。",
        "en": "Close the program using the file or check the Recycle Bin according to the failure reason, then retry; skipped files are never permanently deleted.",
        "ja": "失敗理由に応じて使用中のプログラムを閉じるかごみ箱を確認して再試行してください。スキップされたファイルは完全削除されません。",
    },
    "startup_scan_failed": {
        "zh-CN": "点右上角刷新重试；若仍失败，检查任务计划程序访问权限，或稍后以管理员身份重启。",
        "zh-TW": "點右上角重新整理重試；若仍失敗，檢查工作排程器存取權限，或稍後以管理員身分重新啟動。",
        "en": "Click Refresh at the top right to retry; if it still fails, check Task Scheduler access or restart as administrator later.",
        "ja": "右上の更新を押して再試行してください。改善しない場合はタスク スケジューラへのアクセス権を確認するか、後で管理者として再起動してください。",
    },
    "elevate_failed": {
        "zh-CN": "继续用当前权限使用（L1 清理不受影响）；如需重试，关闭占用主窗口的弹窗后再点「以管理员身份重启」。",
        "zh-TW": "繼續以目前權限使用（L1 清理不受影響）；如需重試，關閉占用主視窗的彈窗後再點「以管理員身分重新啟動」。",
        "en": "Keep using the current permission level (L1 cleanup still works); to retry, close pop-ups holding the main window and click Restart as administrator again.",
        "ja": "現在の権限のまま使用を続けてください（L1 クリーンは利用可能）。再試行する場合はメイン ウィンドウを塞ぐダイアログを閉じてから、もう一度管理者として再起動してください。",
    },
    "restart_failed": {
        "zh-CN": "手动关闭并重新打开 RamC；在重启前本次会话不会写入配置，以免覆盖刚恢复的文件。",
        "zh-TW": "手動關閉並重新開啟 RamC；在重新啟動前本次工作階段不會寫入設定，以免覆寫剛還原的檔案。",
        "en": "Close and reopen RamC manually; this session will not save settings before restart, so the restored files are not overwritten.",
        "ja": "手動で RamC を閉じて開き直してください。再起動まではこのセッションの設定を保存しないため、復元したファイルは上書きされません。",
    },
    "rulepack_invalid": {
        "zh-CN": "确认规则包未损坏且来自可信来源，再重新选择文件预览；当前规则不会被修改。",
        "zh-TW": "確認規則包未損壞且來自可信來源，再重新選擇檔案預覽；目前規則不會被修改。",
        "en": "Confirm the rule pack is intact and from a trusted source, then select it again for preview; current rules are unchanged.",
        "ja": "ルール パックが破損しておらず信頼できる提供元のものであることを確認し、もう一度選んでプレビューしてください。現在のルールは変更されません。",
    },
    "tray_unavailable": {
        "zh-CN": "确认系统托盘未被禁用；关闭窗口将直接退出，可先改为最小化以保持后台监控。",
        "zh-TW": "確認系統匣未被停用；關閉視窗將直接結束，可先改為最小化以保持背景監控。",
        "en": "Confirm the system tray is enabled; closing the window will exit, so minimize it instead to keep background monitoring.",
        "ja": "システム トレイが無効になっていないか確認してください。ウィンドウを閉じると終了するため、バックグラウンド監視を続けるには最小化を使用してください。",
    },
    "update_failed": {
        "zh-CN": "确认更新包与签名清单完整且公钥已信任，再重新执行离线更新；失败会自动回滚。",
        "zh-TW": "確認更新包與簽章清單完整且公鑰已信任，再重新執行離線更新；失敗會自動回滾。",
        "en": "Confirm the update package and signature manifest are intact and the key is trusted, then rerun the offline update; failure rolls back automatically.",
        "ja": "更新パッケージと署名マニフェストが完全で、公開鍵が信頼済みであることを確認してオフライン更新を再実行してください。失敗時は自動でロールバックされます。",
    },
    "empty_export": {
        "zh-CN": "先添加至少一条可导出的内容，或导入现成文件后再试。",
        "zh-TW": "先新增至少一筆可匯出的內容，或匯入現成檔案後再試。",
        "en": "Add at least one exportable item first, or import an existing file and try again.",
        "ja": "書き出せる項目を 1 件以上追加するか、既存のファイルを読み込んでから再試行してください。",
    },
    "protocol_failed": {
        "zh-CN": "确认当前用户有注册表写入权限，然后重新点「注册链接协议」；不注册也可在规则页手动导入规则包。",
        "zh-TW": "確認目前使用者有登錄檔寫入權限，然後重新點「註冊連結協定」；不註冊也可在規則頁手動匯入規則包。",
        "en": "Confirm the current user can write to the registry, then click Register URL protocol again; rule packs can still be imported manually from the Rules page.",
        "ja": "現在のユーザーにレジストリ書き込み権限があることを確認し、もう一度「URL プロトコルを登録」を押してください。登録しなくてもルール ページから手動でルール パックを読み込めます。",
    },
    "save_failed": {
        "zh-CN": "检查目标文件夹是否可写、文件是否被占用，然后重试；当前内容未被覆盖。",
        "zh-TW": "檢查目標資料夾是否可寫、檔案是否被占用，然後重試；目前內容未被覆寫。",
        "en": "Check that the target folder is writable and the file is not in use, then retry; current content was not overwritten.",
        "ja": "保存先フォルダーの書き込み権限とファイルの使用状況を確認して再試行してください。現在の内容は上書きされていません。",
    },
}

CONTEXTS = tuple(_STEPS)


def _locale(locale: str = "") -> str:
    return locale or i18n.current_locale()


def next_step(context: str = "generic", locale: str = "") -> str:
    """返回某类错误的下一步动作文本。"""
    loc = _locale(locale)
    table = _STEPS.get(context) or _STEPS["generic"]
    return table.get(loc) or table["zh-CN"]


def next_step_prefix(locale: str = "") -> str:
    loc = _locale(locale)
    return _PREFIX.get(loc, _PREFIX["zh-CN"])


def guide_line(context: str = "generic", locale: str = "") -> str:
    """返回完整的一行「下一步：…」。"""
    loc = _locale(locale)
    return next_step_prefix(loc).format(step=next_step(context, loc))


def with_next_step(detail: str, context: str = "generic", locale: str = "") -> str:
    """在原始错误详情后追加可执行的下一步；已有下一步前缀时不重复追加。"""
    text = str(detail or "").strip()
    loc = _locale(locale)
    existing = next_step_prefix(loc).split("{step}")[0]
    if existing and existing in text:
        return text
    line = guide_line(context, loc)
    return f"{text}\n\n{line}" if text else line
