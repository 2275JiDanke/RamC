"""i18n_catalog_ui_ag.py - 更新配置反馈与上次检查摘要文案（AP99）。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "尚未检查过更新",
        "尚未檢查過更新",
        "No update check has been run yet",
        "更新確認はまだ実行されていません",
    ),
    (
        "上次检查：{time} · {summary}",
        "上次檢查：{time} · {summary}",
        "Last check: {time} · {summary}",
        "前回の確認：{time} · {summary}",
    ),
    (
        "发现已验签更新 {version}（{channel} 通道）",
        "發現已驗簽更新 {version}（{channel} 通道）",
        "Verified update {version} found ({channel} channel)",
        "署名検証済みの更新 {version}（{channel} チャネル）が見つかりました",
    ),
)
