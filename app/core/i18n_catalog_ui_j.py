"""i18n_catalog_ui_j.py - 定时与计划任务状态补充词条（v0.63.3 / AP48）。

每行四元组：(简体中文源文案, zh-TW, en, ja)。
"""

from __future__ import annotations

from typing import Tuple

Rows = Tuple[str, str, str, str]

ROWS: Tuple[Rows, ...] = (
    (
        "下次触发时间无法推算（请检查时间与工作日设置）",
        "下次觸發時間無法推算（請檢查時間與工作日設定）",
        "Cannot estimate the next trigger time (check the time and weekday settings).",
        "次回のトリガー時刻を計算できません（時刻と平日の設定を確認してください）。",
    ),
    (
        "当前为电池供电，接通电源后才会按点触发",
        "當前為電池供電，接通電源後才會按點觸發",
        "Running on battery; scheduled triggers will resume once power is connected.",
        "バッテリー駆動中のため、電源に接続すると時刻どおりにトリガーされます。",
    ),
    (
        "没有设置有效的触发时刻（应为 HH:MM）",
        "沒有設定有效的觸發時刻（應為 HH:MM）",
        "No valid trigger time is set (expected HH:MM).",
        "有効なトリガー時刻が設定されていません（HH:MM 形式で指定してください）。",
    ),
    (
        "；空闲触发冷却中，约 {remaining} 分钟后可再触发",
        "；空閒觸發冷卻中，約 {remaining} 分鐘後可再觸發",
        "; idle trigger is cooling down; can trigger again in about {remaining} min",
        "；アイドル トリガーはクールダウン中で、約 {remaining} 分後に再トリガーできます",
    ),
    (
        "；空闲满 {idle_min} 分钟会提前触发",
        "；空閒滿 {idle_min} 分鐘會提前觸發",
        "; triggers early once idle for {idle_min} min",
        "；{idle_min} 分間アイドルになると早めにトリガーされます",
    ),
    (
        "今天已手动跳过按点清理；",
        "今天已手動跳過按點清理；",
        "Scheduled cleanup was skipped manually today; ",
        "今日の定時クリーンは手動でスキップされました；",
    ),
    ("（周{weekday}）", "（周{weekday}）", " (weekday: {weekday})", "（{weekday}曜）"),
    (
        "{prefix}下次预计 {when} {time}{tail}{extra}{idle_note}{cool_note}",
        "{prefix}下次預計 {when} {time}{tail}{extra}{idle_note}{cool_note}",
        "{prefix}Next expected: {when} {time}{tail}{extra}{idle_note}{cool_note}",
        "{prefix}次回予定：{when} {time}{tail}{extra}{idle_note}{cool_note}",
    ),
    (
        "下次预计 {time}（宽限窗口内，约 30 秒内触发{idle_note}）",
        "下次預計 {time}（寬限視窗內，約 30 秒內觸發{idle_note}）",
        "Next expected: {time} (within grace window; triggers in about 30 s{idle_note})",
        "次回予定：{time}（猶予ウィンドウ内、約 30 秒以内にトリガー{idle_note}）",
    ),
    (
        "下次预计 今天 {time}（约 {minutes} 分钟后{tail}）{idle_note}{cool_note}",
        "下次預計 今天 {time}（約 {minutes} 分鐘後{tail}）{idle_note}{cool_note}",
        "Next expected: today {time} (in about {minutes} min{tail}){idle_note}{cool_note}",
        "次回予定：今日 {time}（約 {minutes} 分後{tail}）{idle_note}{cool_note}",
    ),
    ("明天", "明天", "tomorrow", "明日"),
    ("{offset} 天后", "{offset} 天后", "in {offset} days", "{offset} 日後"),
    (
        "，当天共 {n} 个时段",
        "，當天共 {n} 個時段",
        ", {n} slots that day",
        "、その日は合計 {n} 時段",
    ),
    ("；之后 {times}", "；之後 {times}", "; then {times}", "；その後 {times}"),
    (
        "计划任务兜底：已就绪（{n} 个时段）",
        "排程工作兜底：已就緒（{n} 個時段）",
        "Scheduled task fallback: ready ({n} slots)",
        "タスク スケジューラ予備：準備完了（{n} 時段）",
    ),
    (
        "计划任务兜底：仅 Windows 可用",
        "排程工作兜底：僅 Windows 可用",
        "Scheduled task fallback: Windows only",
        "タスク スケジューラ予備：Windows のみ利用可能",
    ),
    (
        "计划任务兜底：定时清理未开启",
        "排程工作兜底：定時清理未開啟",
        "Scheduled task fallback: scheduled cleanup is off",
        "タスク スケジューラ予備：定時クリーンが無効です",
    ),
    (
        "计划任务兜底：未开启",
        "排程工作兜底：未開啟",
        "Scheduled task fallback: off",
        "タスク スケジューラ予備：無効",
    ),
    (
        "计划任务兜底：没有有效时段",
        "排程工作兜底：沒有有效時段",
        "Scheduled task fallback: no valid slots",
        "タスク スケジューラ予備：有効な時段がありません",
    ),
    (
        "计划任务兜底：未登记（保存设置后自动登记）",
        "排程工作兜底：未登記（儲存設定後自動登記）",
        "Scheduled task fallback: not registered (registers automatically after saving settings)",
        "タスク スケジューラ予備：未登録（設定を保存すると自動登録されます）",
    ),
    (
        "计划任务兜底：指向旧版本，会自动更新",
        "排程工作兜底：指向舊版本，會自動更新",
        "Scheduled task fallback: points to an old version; will update automatically",
        "タスク スケジューラ予備：旧バージョンを指しています。自動更新されます",
    ),
    (
        "计划任务兜底：时段待同步（应为 {times}）",
        "排程工作兜底：時段待同步（應為 {times}）",
        "Scheduled task fallback: slots pending sync (should be {times})",
        "タスク スケジューラ予備：時段の同期待ち（{times} であるべき）",
    ),
)
