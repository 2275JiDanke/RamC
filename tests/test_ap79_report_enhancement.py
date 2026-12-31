"""AP79（v0.68.0）：周报增强 —— 固定「结论 + 证据 + 建议」、脱敏与品牌头像水印、四语导出。"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.core import i18n
from app.core.report import (
    REPORT_WEEK,
    build_report,
    redact_export_text,
    redact_report,
    render_html,
    render_markdown,
    write_html,
    write_markdown,
)

NOW = datetime(2026, 12, 18, 15, 30).timestamp()
DAY0 = datetime(2026, 12, 18, 9, 0).timestamp()


def _record(
    ts: float,
    freed: float = 800.0,
    dropped: float | None = 200.0,
    agents: list | None = None,
) -> dict:
    record = {
        "ts": ts,
        "scope": "一键优化",
        "freed": freed,
        "reclaimed": freed,
        "refaults": 0,
        "io_read": 0.0,
        "io_write": 0.0,
        "agents": agents or [],
    }
    if dropped is not None:
        record["settle"] = {"freed_mb": freed, "dropped_mb": dropped}
    return record


def _advice_report(agents: list | None = None):
    agents = agents or [{"id": "cursor", "name": "Cursor IDE", "mb": 800.0}]
    records = [
        _record(DAY0, 800.0, 200.0, agents),
        _record(DAY0 + 3600, 800.0, 200.0, agents),
    ]
    return build_report(records, kind=REPORT_WEEK, now=NOW, skip_ids=["cursor"])


def test_markdown_has_fixed_conclusion_evidence_advice_order_and_watermark():
    report = _advice_report()
    markdown = render_markdown(report)
    i_conclusion = markdown.index("## 结论")
    i_evidence = markdown.index("## 证据")
    i_advice = markdown.index("## 建议")
    assert i_conclusion < i_evidence < i_advice
    assert "### 关键数字" in markdown and "### 每日明细" in markdown
    assert "### Top Agent" in markdown
    assert "◈ RamC" in markdown
    assert "RamC · 本地离线生成 · 路径与用户名已脱敏" in markdown
    assert "未联网、未上传任何数据" in markdown
    # 结论先于证据，证据数字可复算
    assert "有效回落率：25.0%" in markdown.split("## 建议")[0]
    assert "2 次带回读" in markdown


def test_html_has_fixed_sections_csp_avatar_and_no_active_content():
    html = render_html(_advice_report())
    assert '<html lang="zh-CN">' in html
    assert 'data-section="conclusion"' in html
    assert 'data-section="evidence"' in html
    assert 'data-section="advice"' in html
    assert (
        html.index('data-section="conclusion"')
        < html.index('data-section="evidence"')
        < html.index('data-section="advice"')
    )
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    assert "<script" not in html.lower()
    assert '<svg class="avatar"' in html and "RC</text>" in html
    assert "◈ RamC" in html
    assert "http://" not in html and "https://" not in html


def test_exports_redact_paths_emails_and_url_credentials():
    tricky = r"C:\Users\alice\AppData\Agent.exe /home/alice/.cache a@b.com https://user:pass@example.com/a"
    report = build_report(
        [_record(DAY0, 800.0, 200.0, [{"id": "x", "name": tricky, "mb": 800.0}])],
        kind=REPORT_WEEK,
        now=NOW,
    )
    safe = redact_report(report)
    assert "<PATH>" in safe.top_agents[0].name
    assert "<EMAIL>" in safe.top_agents[0].name
    assert "<CREDENTIALS>@" in safe.top_agents[0].name
    assert "alice" not in safe.top_agents[0].name and "a@b.com" not in safe.top_agents[0].name

    markdown = render_markdown(report)
    html = render_html(report)
    for text in (markdown, html):
        assert "alice" not in text
        assert "a@b.com" not in text
        assert "user:pass" not in text
        assert "&lt;PATH&gt;" in text or "<PATH>" in text
    assert redact_export_text("plain Agent Name") == "plain Agent Name"


def test_l9_regression_tricky_markdown_and_html_still_safe(tmp_path):
    evil = "A | B []() ** _ <script>alert(1)</script>"
    report = build_report(
        [_record(DAY0, 800.0, 200.0, [{"id": "x", "name": evil, "mb": 800.0}])],
        kind=REPORT_WEEK,
        now=NOW,
    )
    markdown = render_markdown(report)
    html = render_html(report)
    assert "A \\| B" in markdown
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    md_path = write_markdown(report, tmp_path / "r.md")
    html_path = write_html(report, tmp_path / "r.html")
    assert md_path.read_text(encoding="utf-8").startswith("# RamC")
    assert html_path.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


@pytest.mark.parametrize(
    "locale,conclusion,evidence,advice,lang",
    [
        ("zh-TW", "## 結論", "## 證據", "## 建議", "zh-TW"),
        ("en", "## Conclusion", "## Evidence", "## Recommendations", "en"),
        ("ja", "## 結論", "## 証拠", "## 提案", "ja"),
    ],
)
def test_four_language_exports_have_no_fallback(locale, conclusion, evidence, advice, lang):
    previous = i18n.current_preference()
    try:
        i18n.set_language(locale)
        report = _advice_report()
        markdown = render_markdown(report)
        html = render_html(report)
        assert conclusion in markdown and evidence in markdown and advice in markdown
        assert f'<html lang="{lang}">' in html
        assert "Conclusion" in html or "結論" in html or "証拠" in html
        # 关键的新分节标题不再回退成简体中文
        if locale != "zh-TW":
            assert "## 结论" not in markdown
            assert "## 证据" not in markdown
            assert "## 建议" not in markdown
        assert "RamC" in markdown
    finally:
        i18n.set_language(previous)


def test_dialog_displays_three_sections_brand_and_redacts_png_export(
    main_window, qtbot, tmp_path, monkeypatch
):
    from PySide6.QtGui import QColor, QPixmap

    from app.core import report as report_mod
    from app.ui.report_dialog import ReportDialog

    original_period_for = report_mod.period_for
    monkeypatch.setattr(
        report_mod,
        "period_for",
        lambda kind, now=None: original_period_for(kind, NOW if now is None else now),
    )
    window = main_window
    tricky = r"C:\Users\alice\Cursor.exe a@b.com"
    window.config.add_history(
        _record(
            NOW,
            800.0,
            200.0,
            [{"id": "cursor", "name": tricky, "mb": 800.0}],
        )
    )
    dialog = ReportDialog(window.config, window.trend_store)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.wait(80)
    texts = [label.text() for label in dialog.findChildren(type(dialog.lbl_title))]
    joined = "\n".join(texts)
    assert "结论" in joined
    assert "证据 · 每日明细" in joined
    assert "建议 · 跳过名单与建议采纳" in joined
    assert "路径与用户名已脱敏" in joined
    assert dialog.lbl_brand.text().startswith("◈ RamC")

    # PNG 导出时用脱敏副本渲染，导出后恢复原始界面显示
    html_path = dialog.export_html(tmp_path / "safe.html")
    assert "alice" not in html_path.read_text(encoding="utf-8")
    png_path = dialog.export_png(tmp_path / "safe.png")
    assert png_path.read_bytes()[:4] == b"\x89PNG"
    assert dialog.tree.topLevelItem(0).text(0) == tricky

    # 头像水印确实改写了画布像素
    pixmap = QPixmap(240, 160)
    pixmap.fill(QColor("#ffffff"))
    before = pixmap.toImage().pixelColor(210, 130)
    dialog._stamp_avatar(pixmap)
    after = pixmap.toImage().pixelColor(210, 130)
    assert before != after
