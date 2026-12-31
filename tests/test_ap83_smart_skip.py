"""AP83：智能跳过名单、限时自动恢复、采纳率/清理有效率与 CLI/界面一致性。"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from app.core import cli, i18n
from app.core.config import Config
from app.core.report import AdviceRow, Period, Report, ScheduleSummary, suggestion_lines
from app.core.skip_advisor import build_skip_metrics, recommend_skips


@pytest.fixture(autouse=True)
def _restore_i18n():
    i18n.reset()
    yield
    i18n.reset()


def _run(argv, config: Config, capsys) -> tuple[int, str]:
    code = cli.handle(["app", *argv], config=config)
    return int(code or 0), capsys.readouterr().out


def _record(ts: float, agent_id: str, *, mb: float, freed: float, drop: float) -> dict:
    """一条带 60 秒回读的清理记录；drop 为实测回落 / 报告释放的比例。"""
    return {
        "ts": ts,
        "scope": "一键优化",
        "freed": freed,
        "agents": [{"id": agent_id, "name": agent_id, "mb": mb}],
        "settle": {
            "ref_ts": ts + 60.0,
            "freed_mb": freed,
            "before_mb": freed,
            "after_mb": freed - drop,
            "dropped_mb": freed * drop,
            "rebound_mb": freed * (1.0 - drop),
        },
    }


def _seed_hot_records(config: Config) -> None:
    """豆包 2 次共清 1000 MB、平均只回落 10% → hot；Cursor 平均回落 50% → warm。"""
    for index in range(2):
        config.add_history(
            _record(100.0 + index * 100, "doubao", mb=500.0, freed=1000.0, drop=0.10)
        )
        config.add_history(
            _record(300.0 + index * 100, "cursor", mb=500.0, freed=1000.0, drop=0.50)
        )


def test_recommend_skips_only_hot_and_metrics_quantified() -> None:
    records = []
    for index in range(2):
        records.append(_record(100.0 + index, "doubao", mb=500.0, freed=1000.0, drop=0.10))
        records.append(_record(200.0 + index, "cursor", mb=500.0, freed=1000.0, drop=0.50))
        records.append(_record(300.0 + index, "wechat", mb=500.0, freed=1000.0, drop=0.90))

    items = recommend_skips(records)
    assert [item.rule_id for item in items] == ["doubao"]
    assert items[0].level == "hot"
    assert items[0].drop_pct == 10.0

    not_adopted = build_skip_metrics(records, [])
    assert not_adopted.recommended == 1
    assert not_adopted.adopted == 0
    assert not_adopted.adoption_pct == 0.0
    assert not_adopted.adoption_text == "0%"
    assert not_adopted.cleanup_count == 6
    # 实测回落 / 报告释放 = (3*100 + 3*500 + 3*900) / (6*1000) = 4500/6000 = 75%
    assert not_adopted.effective_pct == 50.0
    assert not_adopted.effective_text == "50%"

    adopted = build_skip_metrics(records, ["doubao", "ghost"])
    assert adopted.adopted == 1
    assert adopted.adoption_pct == 100.0
    assert adopted.skipped_agents == 2
    assert adopted.summary_text.startswith("跳过建议采纳 1/1")
    payload = adopted.to_dict()
    assert payload == {
        "recommended": 1,
        "adopted": 1,
        "adoption_pct": 100.0,
        "effective_pct": 50.0,
        "cleanup_count": 6,
        "skipped_agents": 2,
    }


def test_skip_metrics_empty_inputs_are_none() -> None:
    metrics = build_skip_metrics([], [])
    assert metrics.recommended == 0
    assert metrics.adoption_pct is None
    assert metrics.adoption_text == "—"
    assert metrics.effective_pct is None
    assert metrics.effective_text == "—"
    assert metrics.cleanup_count == 0


def test_timed_skip_join_filter_expire_and_persist(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    config = Config(str(path))
    assert config.set_cleanup_skip("doubao", True, days=7, now=1000.0)
    until = config.cleanup_skip_until("doubao", now=1000.0)
    assert until == 1000.0 + 7 * 86400.0
    assert config.cleanup_skip_remaining("doubao", now=1000.0) == 7 * 86400.0
    assert config.is_cleanup_skipped("doubao", now=1000.0 + 86400.0)

    # 过期后读取按时间过滤，但只读不写盘
    assert not config.is_cleanup_skipped("doubao", now=until + 1.0)
    assert config.get("cleanup.skip_rule_ids") == ["doubao"]

    assert config.expire_cleanup_skips(now=until + 1.0) == ["doubao"]
    assert config.cleanup_skip_ids() == []
    assert config.cleanup_skip_until("doubao") is None
    assert "doubao" not in config.get("cleanup.skip_until")

    reloaded = Config(str(path))
    assert reloaded.cleanup_skip_ids() == []
    assert reloaded.get("cleanup.skip_until") == {}


def test_permanent_skip_survives_expire_and_clear_removes_timed(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.set_cleanup_skip("doubao", True, days=1, now=1000.0)
    assert config.set_cleanup_skip("cursor", True, now=1000.0)
    assert config.expire_cleanup_skips(now=1000.0 + 86400.0 + 1.0) == ["doubao"]
    assert config.cleanup_skip_ids() == ["cursor"]
    assert config.cleanup_skip_until("cursor") is None

    assert config.set_cleanup_skip("doubao", True, days=2, now=2000.0)
    assert config.clear_cleanup_skips() is True
    assert config.cleanup_skip_ids() == []
    assert config.get("cleanup.skip_until") == {}
    assert config.clear_cleanup_skips() is False


def test_set_cleanup_skip_rejects_invalid_and_is_idempotent(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert not config.set_cleanup_skip("no-such-rule", True, days=3)
    assert not config.set_cleanup_skip("doubao", True, days=0)
    assert not config.set_cleanup_skip("doubao", True, days=-1)
    assert not config.set_cleanup_skip("doubao", True, days=float("inf"))
    assert not config.set_cleanup_skip("doubao", True, days=float("nan"))
    assert not config.set_cleanup_skip("doubao", True, days="abc")
    assert not config.set_cleanup_skip("doubao", True, until=100.0, now=200.0)

    assert config.set_cleanup_skip("doubao", True, days=3, now=1000.0)
    assert not config.set_cleanup_skip("doubao", True, days=3, now=1000.0)
    assert not config.set_cleanup_skip("cursor", False)
    assert config.is_cleanup_skipped("doubao", now=1000.0)


def test_set_cleanup_skip_rolls_back_on_save_failure(tmp_path: Path, monkeypatch) -> None:
    config = Config(str(tmp_path / "config.json"))
    before_list = config.get("cleanup.skip_rule_ids")
    before_until = config.get("cleanup.skip_until")
    monkeypatch.setattr(config, "save", lambda: False)
    assert not config.set_cleanup_skip("doubao", True, days=3, now=1000.0)
    assert config.get("cleanup.skip_rule_ids") == before_list
    assert config.get("cleanup.skip_until") == before_until
    assert config.cleanup_skip_ids(now=1000.0) == []


def test_expire_rolls_back_on_save_failure_and_respects_policy(tmp_path: Path, monkeypatch) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.set_cleanup_skip("doubao", True, days=1, now=1000.0)
    saved_list = list(config.get("cleanup.skip_rule_ids"))
    saved_until = dict(config.get("cleanup.skip_until"))
    monkeypatch.setattr(config, "save", lambda: False)
    assert config.expire_cleanup_skips(now=1000.0 + 86400.0 + 1.0) == []
    assert config.get("cleanup.skip_rule_ids") == saved_list
    assert config.get("cleanup.skip_until") == saved_until
    monkeypatch.undo()

    monkeypatch.setattr(config, "is_managed", lambda key: key == "cleanup.skip_rule_ids")
    assert config.expire_cleanup_skips(now=1000.0 + 86400.0 + 1.0) == []
    assert config.get("cleanup.skip_rule_ids") == ["doubao"]
    # 策略托管时按时间读取也不隐藏，保持策略优先
    assert config.is_cleanup_skipped("doubao", now=1000.0 + 86400.0 + 1.0)


def test_config_coerces_skip_until_bad_entries(tmp_path: Path) -> None:
    config = Config(str(tmp_path / "config.json"))
    assert config.set(
        "cleanup.skip_until",
        {
            "doubao": 123.5,
            "bad": "oops",
            "nan": float("nan"),
            "neg": -1,
            "inf": float("inf"),
            "": 10,
        },
    )
    assert config.get("cleanup.skip_until") == {"doubao": 123.5}


def test_cli_timed_skip_advice_expire_and_invalid_days(config, capsys) -> None:
    _seed_hot_records(config)
    code, out = _run(["--cleanup-advice", "--json"], config, capsys)
    assert code == 0
    payload = __import__("json").loads(out)
    assert payload["command"] == "cleanup_advice"
    assert [row["id"] for row in payload["recommendations"]] == ["doubao"]
    assert payload["recommendations"][0]["adopted"] is False
    assert payload["metrics"]["recommended"] == 1
    assert payload["metrics"]["adopted"] == 0

    code, out = _run(["--skip-agent", "doubao", "--skip-days", "7", "--json"], config, capsys)
    assert code == 0
    payload = __import__("json").loads(out)
    assert payload["changed"] is True
    assert payload["until"] is not None
    assert config.is_cleanup_skipped("doubao")
    assert config.cleanup_skip_until("doubao") is not None

    code, out = _run(["--cleanup-advice", "--json"], config, capsys)
    assert code == 0
    payload = __import__("json").loads(out)
    assert payload["recommendations"][0]["adopted"] is True
    assert payload["metrics"]["adoption_pct"] == 100.0

    # 把到期时间改到过去，列表命令自动恢复并落盘
    config.set("cleanup.skip_until", {"doubao": 1.0}, autosave=False)
    code, out = _run(["--cleanup-skips", "--json"], config, capsys)
    assert code == 0
    payload = __import__("json").loads(out)
    assert payload["expired"] == ["doubao"]
    assert payload["skips"] == []
    assert config.cleanup_skip_ids() == []

    code, out = _run(["--skip-agent", "doubao", "--skip-days", "0"], config, capsys)
    assert code == 2
    assert "参数错误" in out
    code, out = _run(["--skip-agent", "doubao", "--skip-days", "abc"], config, capsys)
    assert code == 2
    code, out = _run(["--unskip-agent", "doubao", "--skip-days", "3"], config, capsys)
    assert code == 2


def test_cli_expire_command_reports_count(config, capsys) -> None:
    assert config.set_cleanup_skip("doubao", True, days=1, now=1000.0)
    config.set("cleanup.skip_until", {"doubao": 1.0}, autosave=False)
    code, out = _run(["--expire-cleanup-skips", "--json"], config, capsys)
    assert code == 0
    payload = __import__("json").loads(out)
    assert payload["command"] == "expire_cleanup_skips"
    assert payload["expired"] == ["doubao"]
    assert payload["count"] == 1
    assert payload["remaining"] == 0
    assert config.cleanup_skip_ids() == []


def test_report_adoption_rate_and_suggestion_line() -> None:
    period = Period("week", 100.0, 200.0, "2026-12-14", "2026-12-20", "本周", ("2026-12-20",))
    advice = [
        AdviceRow("doubao", "豆包", "hot", 10.0, 1000.0, 100.0, True),
        AdviceRow("cursor", "Cursor", "warm", 50.0, 500.0, 250.0, False),
    ]
    report = Report(
        kind="week",
        title="本周周报",
        period=period,
        generated_ts=200.0,
        cleanups=2,
        by_scope={"一键优化": 2},
        freed_mb=1500.0,
        dropped_mb=350.0,
        settled=2,
        unsettled=0,
        effective_pct=23.3,
        refaults=0,
        io_mb=0.0,
        verdict="回弹偏高",
        daily=[],
        top_agents=[],
        advice=advice,
        skip_total=1,
        saved_mb_min=None,
        schedule=ScheduleSummary(),
        memory=None,
    )
    assert report.advice_adoption_pct == 50.0
    lines = suggestion_lines(report)
    assert (
        "本期回弹偏高（60 秒有效回落率 < 70%）的 Agent 有 2 个，其中 1 个已加入跳过名单（采纳率 50%）。"
        in lines
    )


def test_history_page_temporary_skip_and_metrics(config, monkeypatch) -> None:
    from app.ui.history import HistoryPage

    _seed_hot_records(config)
    page = HistoryPage(config)
    QApplication.processEvents()
    label = page.lbl_advice_quality.text()
    assert "跳过建议采纳 0/1（0%）" in label
    assert "清理有效率 30%" in label
    texts = [btn.text() for btn in page.findChildren(QPushButton)]
    assert "限时跳过 7 天" in texts

    target = recommend_skips(config.history())[0]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page._confirm_temporary_skip(target, 7)
    assert config.is_cleanup_skipped(target.rule_id)
    assert config.cleanup_skip_until(target.rule_id) is not None
    QApplication.processEvents()
    tips = [btn.toolTip() for btn in page.findChildren(QPushButton)]
    assert any("已限时跳过至" in tip for tip in tips)

    page._toggle_cleanup_skip(target.rule_id, False)
    assert not config.is_cleanup_skipped(target.rule_id)
    assert config.cleanup_skip_until(target.rule_id) is None


def test_cleanup_skip_dialog_shows_expiry_and_auto_restores(config) -> None:
    from app.ui.settings import CleanupSkipDialog

    assert config.set_cleanup_skip("doubao", True, days=7)
    dialog = CleanupSkipDialog(config)
    try:
        assert dialog.list_items.count() == 1
        first_text = dialog.list_items.item(0).text()
        assert "限时" in first_text and "自动恢复" in first_text
        assert dialog.btn_expire.isEnabled()
        assert "永久" not in first_text

        # 到期后重新打开：自动移出并在状态栏说明
        config.set("cleanup.skip_until", {"doubao": 1.0}, autosave=False)
        dialog._reload()
        assert dialog.list_items.count() == 0
        assert dialog._last_expired == ["doubao"]
        assert "已按时间自动恢复 1 个" in dialog.lbl_status.text()
        assert config.cleanup_skip_ids() == []
        assert not dialog.btn_expire.isEnabled()
    finally:
        dialog.deleteLater()


def test_settings_summary_and_main_window_expire(main_window) -> None:
    window = main_window
    if not window.config.rules:
        pytest.skip("没有内置规则")
    rid = str(window.config.rules[0]["id"])
    assert window.config.set_cleanup_skip(rid, True, days=1)
    window.settings_page.refresh_cleanup_skip()
    assert "限时跳过" in window.settings_page.lbl_cleanup_skip.text()

    window.config.set("cleanup.skip_until", {rid: 1.0}, autosave=False)
    assert window._expire_timed_skips() is True
    assert not window.config.is_cleanup_skipped(rid)
    assert window.settings_page.lbl_cleanup_skip.text() == "当前没有跳过任何应用"
    assert window._expire_timed_skips() is False
