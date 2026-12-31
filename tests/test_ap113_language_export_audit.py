"""AP113：四语导出 / 报告 / CLI 语言设置回归。"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

import pytest

from app.core import history_store, i18n, policy, report, rule_pack, scan_export

_ROOT = Path(__file__).resolve().parents[1]
_CJK = re.compile(r"[\u4e00-\u9fff]")
_KANA = re.compile(r"[\u3040-\u30ff]")


@pytest.fixture(autouse=True)
def _restore_language():
    yield
    i18n.set_language("zh-CN")


def _report():
    now = datetime(2026, 12, 18, 15, 30).timestamp()
    day = datetime(2026, 12, 15, 9, 0).timestamp()
    records = [
        {
            "ts": day,
            "scope": "一键优化",
            "pids": 2,
            "cleaned": 2,
            "skipped": 0,
            "freed": 512.0,
            "reclaimed": 460.0,
            "cache": 52.0,
            "refaults": 12,
            "io_read": 1.5,
            "io_write": 0.8,
            "level": "L1",
            "system": "",
            "agents": [{"id": "cursor", "name": "Cursor IDE", "mb": 512.0}],
            "settle": {"freed_mb": 512.0, "dropped_mb": 410.0, "rebound_mb": 102.0},
        }
    ]
    return report.build_report(records, kind=report.REPORT_WEEK, now=now)


def test_i18n_audit_covers_data_surfaces():
    from app.core import i18n_audit

    result = i18n_audit.audit_repository(_ROOT)
    assert result["ok"] is True, result["issues"][:5]
    assert result["stats"]["issues_by_surface"]["data_surfaces"] == 0
    assert i18n_audit.audit_data_surfaces() == []


def test_report_export_names_and_rendering_follow_locale():
    rep = _report()
    basenames = {}
    for locale in ("zh-CN", "zh-TW", "en", "ja"):
        i18n.set_language(locale)
        basenames[locale] = report.default_export_name(rep, "md")
        md = report.render_markdown(rep)
        html = report.render_html(rep)
        assert f'<html lang="{locale}">' in html, locale
        assert i18n.translate_text(report.report_title("week")) in md, locale
        if locale == "en":
            assert "Weekly" in basenames[locale] and not _CJK.search(basenames[locale])
            assert not _CJK.search(md), [line for line in md.splitlines() if _CJK.search(line)][:3]
            assert not _CJK.search(html)
        elif locale == "ja":
            assert "週報" in basenames[locale]
            assert _KANA.search(md)
        elif locale == "zh-TW":
            assert "週報" in basenames[locale]
    assert basenames["en"].startswith("RamC-Weekly-")
    assert basenames["zh-TW"].startswith("RamC-週報-")


def test_report_cost_text_is_localized_in_all_locales():
    rep = _report()
    for locale in ("zh-CN", "zh-TW", "en", "ja"):
        i18n.set_language(locale)
        cost = report._cost_text(rep)
        assert cost, locale
        if locale == "en":
            assert "refaults" in cost and not _CJK.search(cost)
        elif locale == "ja":
            assert "ページフォールト" in cost
        elif locale == "zh-TW":
            assert "缺頁" in cost


@pytest.mark.parametrize("locale", ["zh-CN", "zh-TW", "en", "ja"])
def test_scan_and_history_csv_headers_follow_locale(locale):
    i18n.set_language(locale)
    rows = scan_export.rows_from_statuses([])
    csv_head = scan_export.csv_text(rows).splitlines()[0]
    hist = history_store.history_csv(
        [{"ts": 1766000000, "scope": "豆包 提醒清理", "freed": 64.0}]
    ).splitlines()
    assert hist
    if locale == "en":
        assert "agent_id (Rule ID)" in csv_head and "running (Running)" in csv_head
        assert hist[0].startswith("Time,Scope,Requester,Cleaner,Skipped,Freed (MB)")
        assert "Doubao" in hist[1] or "alert cleanup" in hist[1]
        assert not _CJK.search(csv_head) and not _CJK.search(hist[0])
    elif locale == "zh-TW":
        assert "執行中" in csv_head or "運行中" in csv_head or "執行" in csv_head
        assert "時間" in hist[0]
    elif locale == "ja":
        assert "実行中" in csv_head or "実行" in csv_head
        assert hist[0].startswith("時刻,範囲,")


def test_scan_csv_yes_no_and_reason_are_localized(monkeypatch):
    from app.core.scanner import AgentStatus, ProcessMatch

    status = AgentStatus(
        rule_id="doubao",
        name="Doubao",
        running=True,
        processes=[
            ProcessMatch(
                pid=1,
                name="Doubao.exe",
                memory_mb=120.0,
                private_mb=80.0,
                cpu_percent=1.2,
                can_clean=True,
                match_reason="进程名 doubao.exe",
            ),
            ProcessMatch(
                pid=2,
                name="helper.exe",
                memory_mb=20.0,
                private_mb=10.0,
                can_clean=False,
                keep_hint="WebView 宿主，清理可能造成界面重载",
                match_reason="父进程 Doubao.exe",
            ),
        ],
        total_memory_mb=140.0,
        total_private_mb=90.0,
        cpu_percent=1.2,
    )
    i18n.set_language("en")
    rows = scan_export.rows_from_statuses([status])
    assert len(rows) == 2
    text = scan_export.csv_text(rows)
    lines = text.splitlines()
    assert ",Yes," in lines[1] and ",No," in lines[2]
    assert "Process name doubao.exe" in lines[1], lines[1]
    assert "Parent Doubao.exe" in lines[2], lines[2]
    assert not _CJK.search(lines[1]), lines[1]
    assert not _CJK.search(lines[2]), lines[2]


def test_policy_and_rule_pack_compliance_reports_localized():
    i18n.set_language("en")
    rep = policy.compliance_report(policy.Policy(path=Path("missing.json")), app_version="0.70.1")
    assert rep["conclusion"] == "no_policy"
    assert rep["conclusion_label"] == "No enterprise policy configured"
    for check in rep["checks"]:
        assert check["detail"] and not _CJK.search(check["detail"]), check

    rp = rule_pack.build_compliance_report()
    assert rp["conclusion_label"]
    assert not _CJK.search(rp["conclusion_label"])
    assert not _CJK.search(rp["audit"]["boundary"])
    for check in rp["checks"]:
        assert not _CJK.search(check["detail"]), check

    i18n.set_language("ja")
    rep_ja = policy.compliance_report(
        policy.Policy(path=Path("missing.json")), app_version="0.70.1"
    )
    assert rep_ja["conclusion_label"] != "No enterprise policy configured"
    assert _KANA.search(rep_ja["conclusion_label"])


def test_cli_lang_argument_sets_locale_and_rejects_unknown():
    from app.core import cli

    parsed = cli.parse_args(["app", "--export-scan", "out.csv", "--lang=en"])
    assert parsed["values"]["lang"] == "en"
    parsed2 = cli.parse_args(["app", "--lang", "ja", "--export-history"])
    assert parsed2["values"]["lang"] == "ja"
    with pytest.raises(ValueError):
        cli.parse_args(["app", "--lang", "fr", "--scan"])


def test_history_page_english_dynamic_text_has_no_cjk(qtbot, tmp_path):
    from PySide6.QtWidgets import QLabel, QTreeWidget

    from app.core.config import Config
    from app.ui import i18n_ui
    from app.ui.history import HistoryPage

    i18n.set_language("en")
    cfg = Config(str(tmp_path / "config.json"))
    now = time.time()
    cfg.add_history(
        {
            "ts": now - 3600,
            "scope": "Doubao 提醒清理",
            "freed": 120.0,
            "refaults": 3,
            "pids": 4,
            "cleaned": 2,
            "skipped": 1,
            "agents": [{"id": "doubao", "name": "Doubao", "mb": 120.0}],
        }
    )
    cfg.add_history(
        {
            "ts": now - 8 * 86400,
            "scope": "一键优化",
            "freed": 80.0,
            "refaults": 1,
            "pids": 1,
            "cleaned": 1,
            "agents": [{"id": "doubao", "name": "Doubao", "mb": 80.0}],
        }
    )
    page = HistoryPage(cfg)
    qtbot.addWidget(page)
    i18n_ui.translate_widget_tree(page)

    hits = [label.text() for label in page.findChildren(QLabel) if _CJK.search(label.text())]
    for tree in page.findChildren(QTreeWidget):
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            for col in range(tree.columnCount()):
                text = item.text(col)
                if _CJK.search(text):
                    hits.append(text)
                tip = item.toolTip(col)
                if tip and _CJK.search(tip):
                    hits.append(tip)
    assert not hits, hits[:5]
    assert page.week_hint.text()
    assert not _CJK.search(page.week_hint.text())
