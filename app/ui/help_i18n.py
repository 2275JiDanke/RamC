"""help_i18n.py - 帮助页多语言内容（英文完整手册 + zh-TW / ja 摘要）。"""

from __future__ import annotations

from typing import Dict, Optional

from . import tokens as tk

_NOTICES: Dict[str, Dict[str, object]] = {
    "en": {
        "label": "QUICK GUIDE",
        "title": "RamC Quick Guide",
        "intro": "These topics summarize the main workflows in English; illustrated step-by-step guides are available alongside the Help page.",
        "items": [
            (
                "Console",
                "Managed apps are listed by rule order; click the triangle to expand processes. Select processes and click Clean selected, or run One-click optimize to reclaim idle working sets and system cache (L2 needs administrator).",
            ),
            (
                "What cleanup does",
                "Only reclaimable working sets (L1) and system cache (L2) are released. Processes are never terminated, so conversations and task state are kept. Cleanup yields during fullscreen, meetings, lock screen, and battery use where configured.",
            ),
            (
                "Alerts",
                "Set default per-app and system memory limits in Settings → Monitoring & alerts. Right-click an app in Console to override its own threshold; the alert card shows the effective limit.",
            ),
            (
                "History & reports",
                "History records each cleanup with scope, freed memory, and cost. Filter by source, export CSV, or open Weekly / monthly report from Console.",
            ),
            (
                "Startup & disk",
                "Startup lists registry Run keys, Startup folders, and logon tasks read-only; disabling keeps the original entry. Disk Cleanup scans allowlisted folders for large or duplicate files read-only and moves confirmed files to the Recycle Bin.",
            ),
            (
                "Rules & language",
                "Rules can be reordered, tested, exported as signed rule packs, or created with the wizard. Choose the UI language in Settings → Appearance and click Apply to switch immediately; no restart is required.",
            ),
            (
                "Security & permissions",
                "Cleanup never terminates processes. Disk Cleanup only touches allowlisted cache folders and moves confirmed files to the Recycle Bin. Rule packs and updates verify SHA-256 and optional RSA signatures. Data stays local; diagnostic packs are redacted. Release packages are NotSigned, so verify SHA256SUMS.txt on the official release page before running.",
            ),
            (
                "Updates & rollback",
                "Updates are manual and offline-only: verify a signed manifest with --verify-update, trust the signer with --trust-update-key, then confirm with --apply-update. The helper script waits for exit, keeps a backup, restores on failure, and --rollback-update restores the previous build.",
            ),
        ],
    },
    "ja": {
        "label": "クイックガイド",
        "title": "RamC クイックガイド",
        "intro": "下のトピックは主な操作を日本語で簡潔にまとめています。図付きの手順は「主な流れ」で確認できます。",
        "items": [
            (
                "コンソール",
                "管理対象アプリはルール順に並びます。三角をクリックするとプロセスを展開できます。プロセスを選んで「選択項目をクリーン」、または「ワンクリック最適化」でアイドル ワーキングセットとシステム キャッシュを回収します（L2 は管理者権限が必要）。",
            ),
            (
                "クリーンの仕組み",
                "解放するのは回収可能なワーキングセット（L1）とシステム キャッシュ（L2）のみです。プロセスは終了しないため、会話やタスクの状態は保持されます。全画面・会議・ロック・バッテリー駆動時は設定に従って回避します。",
            ),
            (
                "アラート",
                "既定のアプリ別・システム メモリしきい値は「設定 → 監視とアラート」で設定します。コンソールでアプリを右クリックすると個別しきい値を上書きでき、アラートカードに有効値が表示されます。",
            ),
            (
                "履歴とレポート",
                "履歴には各クリーンの範囲・解放量・コストが記録されます。発生元で絞り込み、CSV 書き出し、コンソールから週報 / 月報を開けます。",
            ),
            (
                "スタートアップとディスク",
                "スタートアップはレジストリ Run・スタートアップ フォルダー・ログオン タスクを読み取り専用で一覧表示し、無効化しても元項目を残します。ディスク クリーンはホワイトリスト フォルダーを読み取り専用でスキャンし、確認後にごみ箱へ移動します。",
            ),
            (
                "ルールと言語",
                "ルールは並び替え・試算・署名付きルールパックとして書き出し・ウィザードでの作成が可能です。表示言語は「設定 → 外観」で選択し、右側の「適用」をクリックすると再起動なしですぐ切り替わります。",
            ),
            (
                "セキュリティと権限",
                "クリーンはプロセスを終了しません。ディスク クリーンは許可されたキャッシュ フォルダーのみを対象にし、確認したファイルをごみ箱へ移動します。ルールパックと更新は SHA-256 と任意の RSA 署名を検証し、データはローカルに保存されます。配布パッケージは NotSigned のため、公式リリース ページの SHA256SUMS.txt を確認してください。",
            ),
            (
                "更新とロールバック",
                "更新は手動かつオフラインのみです。--verify-update で署名付きマニフェストを検証し、--trust-update-key で公開鍵を信頼してから --apply-update で確定します。補助スクリプトは終了を待ってバックアップを取り、失敗時は自動復元します。--rollback-update で前のビルドに戻せます。",
            ),
        ],
    },
    "zh-TW": {
        "label": "快速指南",
        "title": "RamC 快速指南",
        "intro": "下方各主題以繁體中文重點說明；主要操作也可在「關鍵流程」中逐步查看。",
        "items": [
            (
                "控制台",
                "受管應用依規則順序排列，點擊三角可展開處理程序。勾選後按「清理選取」，或直接按「一鍵最佳化」回收閒置工作集與系統快取（L2 需管理員權限）。",
            ),
            (
                "清理範圍",
                "只釋放可回收工作集（L1）與系統快取（L2），不會終止處理程序，對話與任務狀態都會保留。全螢幕、會議、鎖屏與電池供電時會依設定自動讓路。",
            ),
            (
                "告警",
                "預設的單一應用與系統記憶體限值在「設定 → 監控與告警」調整；在控制台右鍵應用可單獨覆寫限值，告警卡會顯示實際生效的閾值。",
            ),
            (
                "記錄與報告",
                "記錄頁保存每次清理的範圍、釋放量與代價，可按來源篩選、匯出 CSV，也可從控制台開啟週報 / 月報。",
            ),
            (
                "啟動項與磁碟清理",
                "啟動項以唯讀方式列出登錄檔 Run、啟動資料夾與登入工作，停用不刪原項。磁碟清理以唯讀方式掃描白名單目錄的大檔案與重複檔案，確認後優先移入資源回收筒。",
            ),
            (
                "規則與語言",
                "規則可排序、試算、匯出為簽章規則包，也可用精靈建立。介面語言在「設定 → 外觀」選擇，點右側「套用」即可立即切換，無需重新啟動程式。",
            ),
            (
                "安全與權限",
                "清理不會終止處理程序。磁碟清理只掃描白名單快取目錄，確認後優先移入資源回收筒。規則包與離線更新會驗證 SHA-256 及可選的 RSA 簽章，資料只留在本機。發布包目前為 NotSigned，Windows SmartScreen 可能提示未知發行者；執行前請先核對官方發布頁的 SHA256SUMS.txt。",
            ),
            (
                "更新與回滾",
                "更新採手動、離線方式：先用 --verify-update 驗證簽章清單，以 --trust-update-key 信任公鑰，再用 --apply-update 確認套用。輔助腳本會等待程式結束、保留備份並在失敗時自動還原；--rollback-update 可回到上一版。",
            ),
        ],
    },
}


def notice_items(locale: str) -> list[tuple[str, str]]:
    """返回 zh-TW / ja / en 的 8 条摘要（标题, 正文）；zh-CN 返回空列表。"""
    data = _NOTICES.get(locale)
    if not data:
        return []
    items = data.get("items")
    if not isinstance(items, list):
        return []
    return [(str(title), str(body)) for title, body in items]


def guide_notice(locale: str, tokens: tk.Tokens) -> str:
    data: Optional[Dict[str, object]] = _NOTICES.get(locale)
    if not data:
        return ""
    items = data["items"]
    assert isinstance(items, list)
    rows = "".join(
        f'<li style="margin:4px 0;"><b>{title}</b> — {body}</li>' for title, body in items
    )
    text = tokens.text
    dim = tokens.text_dim
    accent = tokens.accent
    border = tokens.border
    surface_alt = tokens.surface_alt
    return (
        f'<div style="border:1px solid {border}; background:{surface_alt}; border-radius:8px; '
        f'padding:14px 18px; margin:0 0 18px 0; color:{text}; font-size:13px; line-height:1.8;">'
        f'<div style="color:{accent}; font-size:11px; font-weight:600;">{data["label"]}</div>'
        f'<div style="font-size:18px; font-weight:600; margin:2px 0 4px 0;">{data["title"]}</div>'
        f'<p style="color:{dim}; margin:0 0 6px 0;">{data["intro"]}</p>'
        f'<ul style="margin:0; padding-left:20px;">{rows}</ul>'
        f"</div>"
    )


def build_help_html_en(tokens: tk.Tokens) -> str:
    """Build the complete English user guide using the active theme tokens."""
    text = tokens.text
    dim = tokens.text_dim
    faint = tokens.text_faint
    accent = tokens.accent
    border = tokens.border
    surface_alt = tokens.surface_alt
    warning = tokens.warning
    mono = tokens.font_mono
    ui = tokens.font_ui

    def h2(number: str, title: str) -> str:
        return (
            f'<h2 style="font-family:{ui}; font-size:19px; font-weight:600; color:{text};'
            f' border-bottom:1px solid {border}; padding-bottom:8px; margin:32px 0 14px 0;">'
            f'<span style="color:{accent};">{number}</span>&nbsp;&nbsp;{title}</h2>'
        )

    def cell(content: str, color: str = "", width: str = "") -> str:
        style = (
            f"padding:11px 14px; border-bottom:1px solid {border}; color:{color or text};"
            " font-size:13px; line-height:175%;"
        )
        if width:
            style += f" width:{width};"
        return f'<td style="{style}">{content}</td>'

    def head_cell(content: str) -> str:
        return (
            f'<td style="padding:10px 14px; border-bottom:1px solid {border}; color:{faint};'
            f' font-size:12px; font-weight:600;">{content}</td>'
        )

    def code(value: str) -> str:
        return (
            f'<span style="font-family:{mono}; font-size:11px; background:{surface_alt};'
            f' color:{text}; padding:1px 5px;">{value}</span>'
        )

    def callout(content: str) -> str:
        return (
            f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:16px 0;">'
            f'<tr><td style="background:{surface_alt}; border-left:3px solid {warning};'
            f' padding:14px 18px; color:{text}; font-size:13px; border-radius:8px;">'
            f'<p style="margin:0; line-height:190%;">{content}</p></td></tr></table>'
        )

    toc = " &nbsp;·&nbsp; ".join(
        f'<a href="#{anchor}" style="color:{dim}; text-decoration:none; font-size:11px;">{label}</a>'
        for anchor, label in (
            ("start", "Quick start"),
            ("levels", "Memory levels"),
            ("clean", "Cleanup tiers"),
            ("look", "Appearance"),
            ("detect", "Rules &amp; unmatched"),
            ("tray", "Tray &amp; alerts"),
            ("security", "Security"),
            ("faq", "FAQ"),
        )
    )

    html = f"""
<div style="font-family:{ui}; color:{text}; font-size:14px; line-height:1.9;">
  <div style="color:{faint}; font-size:12px; letter-spacing:0.6px;">USER GUIDE</div>
  <h1 style="font-size:30px; font-weight:600; color:{text}; margin:4px 0 6px 0;">RamC User Guide</h1>
  <p style="color:{dim}; margin:0 0 4px 0; font-size:14px;">Memory optimizer for managed applications</p>
  <p style="margin:10px 0 0 0;">{toc}</p>
  <p style="color:{dim}; margin-top:16px;">
    Long-running AI tools (Claude Code, Cursor, local LLM servers and similar tools), IDEs and engineering or
    design software accumulate inactive working sets over time. RamC identifies those managed applications
    and returns idle physical pages to Windows <b style="color:{text};">without terminating processes or losing conversation state</b>.
  </p>

  {h2("01", "Quick start")}
  <a name="start"></a>
  <ol style="margin:6px 0 0 0; padding-left:20px;">
    <li>Open <b>Console</b>. Managed applications are listed in rule order by default; use the sort selector next to the search box to sort by memory metrics (running apps always stay on top). <span style="color:{accent};">&#9679;</span> means running, <span style="color:{faint};">&#9675;</span> means idle.</li>
    <li>Expand a managed application to see each process and its memory levels.</li>
    <li>Select targets and click <b>Clean selected</b>, or click <b>One-click optimize</b> to reclaim all eligible processes and system cache.</li>
    <li>Open <b>History</b> to review cleanups. Filter by source (one-click, scheduled, alert-triggered, selected) together with the time range; the By app / By Week views follow the same filters, and CSV export is available from the header.</li>
    <li>The <b>Auto scan</b> switch in the header controls background polling. Turn it off for the lowest idle footprint and scan manually when needed.</li>
    <li>Closing the window keeps RamC in the system tray. Click or double-click the tray icon to restore it; the right-click menu also supports keyboard mnemonics.</li>
    <li>Keyboard: <code>F5</code> or <code>Ctrl+R</code> rescans, <code>Ctrl+1</code>&ndash;<code>Ctrl+6</code> switches pages and focuses the page's search box, list or primary action, <code>F1</code> opens Help, <code>Ctrl+Tab</code> / <code>Ctrl+Shift+Tab</code> cycles pages in sidebar order, <code>Ctrl+F</code> focuses Console search, <code>Ctrl+,</code> opens Settings, and <code>Ctrl+Shift+M</code> opens the tray menu. Sidebar buttons support Up/Down/Home/End, Help detail returns with <code>Esc</code>, and alert cards use <code>Esc</code> to dismiss and <code>Enter</code> to reclaim.</li>
  </ol>

  {h2("02", "Understanding memory levels")}
  <a name="levels"></a>
  <p style="color:{dim}; margin-top:4px;">Expanding a managed application shows two memory columns. Knowing the difference avoids surprises:</p>
  <table width="100%" cellspacing="0" cellpadding="0">
    <tr>{head_cell("Column")}{head_cell("Meaning")}{head_cell("Changed by cleanup")}</tr>
    <tr>{cell(f'<span style="color:{accent};">Private</span>', accent, "22%")}
        {cell("Committed memory owned exclusively by the process (Private Bytes); this is what it really needs")}
        {cell("No")}</tr>
    <tr>{cell(f'<span style="color:{accent};">Reclaimable</span>', accent, "22%")}
        {cell("The process working set, i.e. physical pages currently resident in RAM")}
        {cell("Yes &mdash; this is what cleanup releases")}</tr>
  </table>
  <p style="color:{dim};">Processes marked <b>Reserved</b> (WebView hosts, cmd / PowerShell interpreters and similar) should not be cleaned; they are unchecked by default so an app's active task is not interrupted.</p>

  {h2("03", "Cleanup tiers")}
  <a name="clean"></a>
  <table width="100%" cellspacing="0" cellpadding="0">
    <tr>{head_cell("Tier")}{head_cell("Mechanism")}{head_cell("Privilege &amp; impact")}</tr>
    <tr>{cell("L1 Process", accent, "18%")}{cell("EmptyWorkingSet &mdash; trims the selected process working set")}
        {cell("No administrator required; affects only selected processes and is safe to repeat")}</tr>
    <tr>{cell("L2 System", accent, "18%")}{cell("NtSetSystemInformation &mdash; clears Standby / Modified / file cache")}
        {cell("Requires administrator; affects machine-wide cache and usually frees 10&ndash;50% of cached memory")}</tr>
  </table>
  {callout(f'<b style="color:{warning};">Note</b> &nbsp; Without administrator rights, L2 is skipped automatically and the status bar explains why; L1 is unaffected. Right-click the app and choose <b>Run as administrator</b> to unlock L2.')}
  <p style="color:{dim};"><b>Measured result:</b> after each cleanup RamC records the reported amount, then re-reads process working sets 60 seconds later. The measured value is the real fallback; rebounded pages are applications faulting memory back in, not a failed cleanup. L2 cache release is excluded from the 60-second process reading.</p>

  {h2("04", "Appearance, language and fonts")}
  <a name="look"></a>
  <p style="color:{dim};">Open <b>Settings &rarr; Appearance</b> to switch light / dark mode, interface density, accent color, UI font, monospace font, font size, animation level (Full / Reduced / Off), memory gauge style and interface language. Theme, density, font and language changes apply immediately; pick a language and click Apply on the right — no restart is required.</p>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li>Default theme is High-key white (light, monochrome ink accent); dark mode flips the accent automatically.</li>
    <li>Screen readers are supported: every interactive control receives an accessible name and description; focus is shown with a 2 px accent ring.</li>
    <li>Animation level <b>Off</b> disables page transitions, hover lifts and toggle animations; animations also pause automatically while the window is hidden in the tray, minimized or in the background.</li>
  </ul>

  {h2("05", "Rules, unmatched processes and rule packs")}
  <a name="detect"></a>
  <p style="color:{dim};">Each app is defined by one or more rules containing process names, path fragments, command-line keywords, parent process names, publisher names, command-line wildcards or MCP server markers. Open <b>Settings &rarr; Rules</b> to add, edit, reorder, test or disable rules. Per-app warning thresholds can be set directly in the rule table (0 means follow the global default) or from the Console context menu.</p>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li><b>Unmatched processes:</b> a large process that no rule matches is listed in Settings &rarr; Monitoring so it does not silently disappear. You can add a rule from there or add the process to the ignore list.</li>
    <li><b>Rule wizard:</b> pick a template or a blank rule, fill in conditions, test against a hypothetical process with conflict pre-checks, then save.</li>
    <li><b>Rule packs:</b> export a signed rule pack with package metadata and SHA-256 checksum, preview an imported pack before applying, and optionally trust its signing key. Unsigned packs are never applied as automatic updates. Local <code>ramc://import?path=...</code> links open the same read-only preview.</li>
  </ul>

  {h2("06", "Tray, alerts, automation and privacy")}
  <a name="tray"></a>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li><b>Alerts:</b> set the system memory threshold, per-app limit and alert cooldown in Settings &rarr; Monitoring &amp; alerts. Right-click an app in Console to override its threshold; alerts can be dismissed, postponed for 10 minutes, or trigger automatic reclaim when enabled.</li>
    <li><b>Plain-language wording:</b> When to alert about idle app memory (legacy field monitor.alert_threshold_mb) · Maximum memory per app (legacy field monitor.agent_limit_mb) · Idle time before auto cleanup (legacy field cleanup.schedule_idle_min) · How often to check (legacy field monitor.scan_interval_sec). Config files keep the old field names; behavior is unchanged.</li>
    <li><b>Do Not Disturb and scenes:</b> fullscreen games / video, presentations, camera or microphone use, lock screen and battery mode can defer scheduled cleanup and alert reclaim. Manual cleanup always works.</li>
    <li><b>Scheduled cleanup:</b> configure multiple daily time slots with weekday filters. A Windows Task Scheduler fallback can run a hidden cleanup when RamC is not open, guarded by the same skip conditions.</li>
    <li><b>Startup page:</b> read-only view of registry Run keys, Startup folders and logon tasks. Disabling writes the system StartupApproved state or moves the shortcut into the app data folder; nothing is deleted and every item can be restored.</li>
    <li><b>Disk Cleanup page:</b> cleanup scans six allowlisted cache categories only (never Documents, Desktop or Downloads); the age threshold defaults to All (0 days). Files must be manually checked and confirmed, then go to the Recycle Bin first. Large-file and duplicate read-only analysis does inspect Downloads / Documents / Desktop / Pictures / Videos / Music, but only displays statistics and never deletes. Optional reminders send in-app notifications only and never delete files.</li>
    <li><b>Local LLM card:</b> reads status from local <code>127.0.0.1</code> endpoints for Ollama, LM Studio and ComfyUI only, with short timeouts and no proxy or redirects. It never sends data off the machine.</li>
    <li><b>Reports, backup and diagnostics:</b> generate weekly / monthly reports as HTML, Markdown or PNG locally; export and restore configuration backups; export a diagnostics package with commands, logs and history redacted.</li>
  </ul>

  {h2("07", "Security and permissions")}
  <a name="security"></a>
  <p style="color:{dim}; margin-top:4px;">RamC works locally: it does not upload telemetry, download updates in the background or require a cloud account. The following boundaries apply to cleanup, updates and maintenance.</p>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li><b>Least privilege:</b> scanning and L1 cleanup run without administrator rights. Only L2 system cache, installation under Program Files and machine-wide policy deployment request elevation; no background Windows service is installed.</li>
    <li><b>No process termination:</b> cleanup only returns idle working-set pages. It never ends processes, edits app configuration or reads conversation content. Protected entries, critical system processes and RamC itself are always skipped.</li>
    <li><b>Cleanup boundaries:</b> only enabled cleanup tiers run. Disk Cleanup scans six allowlisted cache folders, rejects junction / reparse-point escapes, moves confirmed files to the Recycle Bin by default and never permanently deletes without explicit confirmation.</li>
    <li><b>Rule packs, updates and links:</b> rule packs and offline updates read local files, verify SHA-256 and support optional RSA-SHA256 signatures. Unsigned packs or untrusted keys are clearly flagged and never applied automatically. <code>ramc://</code> links only open a local read-only preview and reject network shares and path traversal.</li>
    <li><b>Enterprise policy:</b> policy files are read-only, validated for owner, ACL and absence of reparse points, and runtime environment overrides are ignored. Policy never locks appearance, rules or cleanup history.</li>
    <li><b>Local data and diagnostics:</b> configuration, history, trends, logs and notifications stay in the local data directory (or the path passed with <code>--data-dir</code>). Diagnostic packages redact user names, home paths and computer names and contain no private keys; review them before sharing.</li>
    <li><b>Release signing status:</b> current official packages are not Authenticode-signed (NotSigned). Windows may show an Unknown publisher or SmartScreen warning; verify <code>SHA256SUMS.txt</code> from the official release page and do not bypass warnings for files from unknown sources.</li>
  </ul>
  {callout('<b style="color:' + warning + ';">Reminder</b> &nbsp; Hardening does not replace source judgment: obtain packages only from official channels, keep Windows updated, and run RamC with the least privilege needed.')}

  {h2("08", "FAQ")}
  <a name="faq"></a>
  <p><b style="color:{text};">Q: Why did the process count go down but Task Manager memory barely change?</b><br>
     <span style="color:{dim};">A: Cleanup releases working-set pages, not private commit. Applications fault pages back in when they become active again; that is normal. Use History to compare reported release with the 60-second measured fallback and the refault cost.</span></p>
  <p><b style="color:{text};">Q: Does Disk Cleanup delete my documents? Can cleaned files be recovered?</b><br>
     <span style="color:{dim};">A: Cleanup scans never touch Documents, Desktop or Downloads and only scan allowlisted cache folders (age threshold defaults to All, 0 days). Files must be manually selected and confirmed, and are moved to the Recycle Bin by default so they can be restored. If the Recycle Bin is unavailable the file is skipped and the failure reason is reported; permanent deletion is only attempted when explicitly enabled in the confirmation dialog. Large-file and duplicate read-only analysis does inspect user folders, but only shows statistics and never deletes anything. Optional reminders only send in-app notifications and never delete files.</span></p>
  <p><b style="color:{text};">Q: Does the Startup page delete my startup entries?</b><br>
     <span style="color:{dim};">A: No. Registry Run entries use the same StartupApproved mechanism as Task Manager; Startup folder items are moved to the app data folder and tracked in a manifest. Logon tasks are read-only. RamC's own autostart entry is managed in Settings &rarr; General.</span></p>
  <p><b style="color:{text};">Q: Where is my data stored and does the app connect to the internet?</b><br>
     <span style="color:{dim};">A: Configuration, history, trend data and logs stay in the local app data directory (or the directory passed with <code>--data-dir</code>). The app does not upload data; local LLM queries only target <code>127.0.0.1</code>, and rule-pack URLs are local files.</span></p>
  <p><b style="color:{text};">Q: How do I change the interface language?</b><br>
     <span style="color:{dim};">A: Settings &rarr; Appearance &rarr; Interface language offers Follow system / Simplified Chinese / Traditional Chinese / English / Japanese. Pick a language and click Apply on the right to switch immediately — no restart is required. On Windows, Follow system uses the Windows display language and falls back to English for unsupported languages.</span></p>
  <p><b style="color:{text};">Q: How do I report a problem?</b><br>
     <span style="color:{dim};">A: Open Settings &rarr; Maintenance and use Self-check or Export diagnostics package. The package contains redacted configuration, scan summary, history and logs to make troubleshooting easier.</span></p>
</div>
"""
    html = html.replace('<p style="', '<p style="line-height:175%; ')
    html = html.replace("<p>", '<p style="line-height:175%;">')
    html = html.replace("<li>", '<li style="margin:5px 0;">')
    return html
