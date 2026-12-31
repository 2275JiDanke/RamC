"""AP76 / v0.68.0：清理价值 2.0（价值分解、建议可解释/可撤销、误报率可测）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from app.core import eco, i18n
from app.core.advice import (
    LEVEL_HOT,
    LEVEL_WARM,
    build_advice,
    evaluate_advice,
)
from app.core.outcome import VERDICT_GOOD, build_outcome
from app.core.settle import SettleResult, measure


@pytest.fixture(autouse=True)
def _restore_i18n():
    i18n.reset()
    yield
    i18n.reset()


def _record(ts: float, settle: dict | None, *, agents=None, freed=1000.0, refaults=0, io=0.0):
    record = {"ts": ts, "scope": "一键优化", "freed": freed, "agents": agents or []}
    if settle is not None:
        record["settle"] = settle
    if refaults:
        record["refaults"] = refaults
    if io:
        record["io_read"] = io
    return record


# ---------------------------------------------------------------------------
# 1. settle / outcome：价值分解与系统可用内存变化
# ---------------------------------------------------------------------------
def test_measure_system_available_delta_and_missing_is_honest():
    result = measure(
        100.0,
        {"a": 1000.0},
        {"a": 350.0},
        {"a": "A"},
        700.0,
        system_avail_before_mb=12000.0,
        system_avail_after_mb=12345.0,
    )
    assert result.effective_mb == 650.0
    assert result.refill_mb == 50.0
    assert result.system_avail_before_mb == 12000.0
    assert result.system_avail_after_mb == 12345.0
    assert result.system_delta_mb == 345.0
    data = result.to_dict()
    assert data["effective_mb"] == 650.0 and data["refill_mb"] == 50.0
    assert data["system_delta_mb"] == 345.0
    assert "系统可用 +345 MB" in result.summary

    legacy = SettleResult(
        1.0,
        700.0,
        1000.0,
        350.0,
        650.0,
        50.0,
        [],
    )
    assert legacy.system_avail_before_mb is None
    assert legacy.to_dict()["system_delta_mb"] is None
    no_after = measure(
        100.0,
        {"a": 1000.0},
        {"a": 350.0},
        {"a": "A"},
        700.0,
        system_avail_before_mb=12000.0,
        system_avail_after_mb=float("nan"),
    )
    assert no_after.system_delta_mb is None
    assert "系统可用" not in no_after.summary


def test_outcome_breakdown_contains_value_cost_and_system_delta():
    record = _record(
        100.0,
        {
            "ref_ts": 100.0,
            "freed_mb": 1000.0,
            "before_mb": 1000.0,
            "after_mb": 150.0,
            "dropped_mb": 850.0,
            "rebound_mb": 150.0,
            "refaults": 120,
            "io_mb": 4.0,
            "system_avail_before_mb": 10000.0,
            "system_avail_after_mb": 10300.0,
            "system_delta_mb": 300.0,
            "agents": [],
        },
        freed=1000.0,
        refaults=120,
        io=4.0,
    )
    outcome = build_outcome(record)
    assert outcome.verdict == VERDICT_GOOD
    b = outcome.breakdown
    assert b["effective_mb"] == 850.0
    assert b["refill_mb"] == 150.0
    assert b["cost_refaults"] == 120.0
    assert b["cost_io_mb"] == 4.0
    assert b["system_avail_before_mb"] == 10000.0
    assert b["system_avail_after_mb"] == 10300.0
    assert b["system_delta_mb"] == 300.0


def test_outcome_legacy_record_missing_settle_and_missing_system_are_none():
    pending = build_outcome(_record(100.0, None))
    assert pending.drop_pct is None
    assert pending.system_delta_mb is None
    assert pending.breakdown["system_delta_mb"] is None
    legacy = build_outcome(
        _record(
            100.0,
            {
                "ref_ts": 100.0,
                "freed_mb": 500.0,
                "dropped_mb": 400.0,
                "before_mb": 900.0,
                "after_mb": 500.0,
                "rebound_mb": 100.0,
            },
        )
    )
    assert legacy.refill_mb == 100.0
    assert legacy.system_avail_before_mb is None
    assert legacy.system_delta_mb is None


def test_outcome_card_shows_breakdown_and_marks_missing_sampling():
    from app.ui.components.outcome import OutcomeCard, breakdown_text

    card = OutcomeCard()
    record = _record(
        100.0,
        {
            "ref_ts": 100.0,
            "freed_mb": 1000.0,
            "before_mb": 1000.0,
            "after_mb": 150.0,
            "dropped_mb": 850.0,
            "rebound_mb": 150.0,
            "refaults": 120,
            "io_mb": 4.0,
            "system_avail_before_mb": 10000.0,
            "system_avail_after_mb": 10300.0,
            "system_delta_mb": 300.0,
            "agents": [],
        },
        freed=1000.0,
        refaults=120,
        io=4.0,
    )
    outcome = build_outcome(record)
    card.set_outcome(outcome, [])
    text = card.lbl_breakdown.text()
    assert "价值分解" in text
    assert "有效回落 850 MB" in text and "回填 150 MB" in text
    assert "缺页 120 次 / 磁盘 4.0 MB" in text
    assert "10000 → 10300 MB（+300 MB）" in text
    assert breakdown_text(outcome) == text

    legacy = build_outcome(
        _record(
            100.0,
            {
                "ref_ts": 100.0,
                "freed_mb": 500.0,
                "dropped_mb": 400.0,
                "before_mb": 900.0,
                "after_mb": 500.0,
                "rebound_mb": 100.0,
            },
        )
    )
    card.set_outcome(legacy, [])
    assert "系统可用内存 未采样" in card.lbl_breakdown.text()
    assert "代价 未采样" in card.lbl_breakdown.text()


# ---------------------------------------------------------------------------
# 2. advice：可解释、推荐动作、误报率可测
# ---------------------------------------------------------------------------
def _advice_records():
    # 热 Agent：3 次里前两次 0 回落、最近一次 100% 回落 → 平均 33%（hot），最近有效（可能误报）
    hot = [
        _record(
            1.0,
            {"ref_ts": 1.0, "freed_mb": 400.0, "dropped_mb": 0.0},
            agents=[{"id": "doubao", "name": "豆包", "mb": 400.0}],
        ),
        _record(
            2.0,
            {"ref_ts": 2.0, "freed_mb": 400.0, "dropped_mb": 0.0},
            agents=[{"id": "doubao", "name": "豆包", "mb": 400.0}],
        ),
        _record(
            3.0,
            {"ref_ts": 3.0, "freed_mb": 400.0, "dropped_mb": 400.0},
            agents=[{"id": "doubao", "name": "豆包", "mb": 400.0}],
        ),
    ]
    # 温 Agent：两次都是 50% → warm，最近一次未达到 70%（不算误报）
    warm = [
        _record(
            4.0,
            {"ref_ts": 4.0, "freed_mb": 400.0, "dropped_mb": 200.0},
            agents=[{"id": "cursor", "name": "Cursor", "mb": 400.0}],
        ),
        _record(
            5.0,
            {"ref_ts": 5.0, "freed_mb": 400.0, "dropped_mb": 200.0},
            agents=[{"id": "cursor", "name": "Cursor", "mb": 400.0}],
        ),
    ]
    return hot + warm


def test_advice_explains_basis_and_recommends_action():
    items = {item.rule_id: item for item in build_advice(_advice_records())}
    hot = items["doubao"]
    warm = items["cursor"]
    assert hot.level == LEVEL_HOT
    assert hot.recommendation == "skip"
    assert hot.latest_drop_pct == 100.0 and hot.latest_effective is True
    assert "依据：" in hot.explain_text
    assert "最近一次回落 100%" in hot.explain_text
    assert "<40% 建议跳过" in hot.explain_text
    assert warm.level == LEVEL_WARM
    assert warm.recommendation == "eco"
    assert warm.latest_drop_pct == 50.0 and warm.latest_effective is False
    assert "40–70% 建议省内存模式" in warm.explain_text


def test_evaluate_advice_reports_measurable_false_positive_rate():
    ev = evaluate_advice(_advice_records())
    assert ev.advised == 2
    assert ev.recent_effective == 1
    assert ev.false_positive_pct == 50.0
    assert evaluate_advice([]).false_positive_pct == 0.0


def test_new_strings_have_four_language_translations():
    for locale, marker in (
        ("zh-TW", "價值分解"),
        ("en", "Value breakdown"),
        ("ja", "価値内訳"),
    ):
        i18n.set_language(locale, system_locale="zh-CN")
        text = i18n.tr(
            "价值分解：有效回落 {eff} MB · 回填 {refill} MB · 代价 {cost} · 系统可用内存 {system}",
            eff="850",
            refill="150",
            cost=i18n.tr("未采样"),
            system=i18n.tr("未采样"),
        )
        assert marker in text
    i18n.set_language("en", system_locale="zh-CN")
    assert i18n.tr("确认开启省内存模式？") == "Enable eco mode?"


# ---------------------------------------------------------------------------
# 3. 记录页建议卡：确认、撤销、省内存模式、误报率、历史详情
# ---------------------------------------------------------------------------
def _seed_config(config):
    for record in _advice_records():
        config.add_history(record)
        ts = record["ts"]
        settle = dict(record["settle"])
        agent = record["agents"][0]
        rid = agent["id"]
        dropped = float(settle["dropped_mb"])
        before = {rid: 1000.0}
        after = {rid: 1000.0 - dropped}
        names = {rid: agent["name"]}
        if ts == 5.0:
            # 给一条记录带系统可用内存与代价，供历史详情明细验证
            result = measure(
                5.0,
                before,
                after,
                names,
                400.0,
                system_avail_before_mb=10000.0,
                system_avail_after_mb=10200.0,
            )
            result.refaults = 30  # type: ignore[attr-defined]
            result.io_mb = 1.5  # type: ignore[attr-defined]
            config.settle_store.put(result)
        else:
            config.settle_store.put(measure(ts, before, after, names, 400.0))


def test_history_advice_has_explanation_quality_confirm_and_undo(config, monkeypatch):
    from app.ui.history import HistoryPage

    _seed_config(config)
    page = HistoryPage(config)
    QApplication.processEvents()
    assert page.advice_card.isVisibleTo(page)
    assert "误报检查：最近一次已有效 1/2（50%）" in page.lbl_advice_quality.text()
    assert "依据：" in page.advice_text
    assert "84%" in page.advice_text or "33%" in page.advice_text  # 平均回落数字可见
    items = build_advice(config.history())
    first = items[0]

    # 跳过确认：选「否」不生效
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page._confirm_cleanup_skip(first)
    assert not config.is_cleanup_skipped(first.rule_id)

    # 选「是」才生效；按钮切到可撤销状态
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page._confirm_cleanup_skip(first)
    assert config.is_cleanup_skipped(first.rule_id)
    texts = [btn.text() for btn in page.findChildren(QPushButton)]
    assert "恢复一键优化" in texts
    # 撤销不需要再确认，直接恢复
    page._toggle_cleanup_skip(first.rule_id, False)
    assert not config.is_cleanup_skipped(first.rule_id)

    # 历史详情 tooltip 带价值分解
    tips = [page.tree.topLevelItem(i).toolTip(0) for i in range(page.tree.topLevelItemCount())]
    assert any("价值分解" in tip and "系统可用内存" in tip for tip in tips)
    assert any("未采样" in tip for tip in tips)


def test_history_advice_eco_confirm_restore_and_disabled_guidance(config, monkeypatch):
    from app.ui.history import HistoryPage

    _seed_config(config)
    monkeypatch.setattr("app.ui.history.eco.is_supported", lambda: (True, ""))
    config.set("eco.enabled", True)
    page = HistoryPage(config)
    QApplication.processEvents()
    items = build_advice(config.history())
    target = items[0]
    emitted_apply: list[str] = []
    emitted_restore: list[str] = []
    page.ecoApplyRequested.connect(emitted_apply.append)
    page.ecoRestoreRequested.connect(emitted_restore.append)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    page._confirm_eco_apply(target)
    assert emitted_apply == []

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    page._confirm_eco_apply(target)
    assert emitted_apply == [target.rule_id]

    # 已作用进程：按钮变成可撤销的「恢复默认调度」
    config.eco_store.save([eco.EcoEntry(pid=4321, name="x.exe", rule_id=target.rule_id)])
    page.refresh()
    QApplication.processEvents()
    texts = [btn.text() for btn in page.findChildren(QPushButton)]
    assert "恢复默认调度" in texts
    page._restore_eco(target.rule_id)
    assert emitted_restore == [target.rule_id]

    # 全局开关关闭：给出设置路径，不发射应用请求
    config.eco_store.save([])
    config.set("eco.enabled", False)
    page.refresh()
    infos: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(a))
    page._confirm_eco_apply(target)
    assert infos and "设置 → 清理策略" in infos[0][2]
    assert emitted_apply == [target.rule_id]


def test_main_window_complete_settle_passes_system_available(main_window, monkeypatch):
    captured = {}
    monkeypatch.setattr(
        main_window.config.settle_store,
        "put",
        lambda result: captured.setdefault("result", result) is not None or True,
    )
    monkeypatch.setattr(
        "app.ui.main_window.MemorySnapshot.capture",
        lambda: SimpleNamespace(available_mb=13245.0),
    )
    monkeypatch.setattr(main_window, "_record_settle_attribution_events", lambda *a, **k: False)
    pending = {
        "ref_ts": 100.0,
        "before": {"doubao": 1000.0},
        "names": {"doubao": "豆包"},
        "freed": 400.0,
        "system_before": 12000.0,
    }
    assert main_window._complete_settle(pending) is True
    result = captured["result"]
    assert result.system_avail_before_mb == 12000.0
    assert result.system_avail_after_mb == 13245.0
    assert result.system_delta_mb == 1245.0
