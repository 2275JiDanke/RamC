"""清理历史：JSONL 读写、迁移、坏行容错、压缩。

守的是「历史不会因为配置损坏而丢」和「写一条历史不该重写整份配置」。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import Config
from app.core.history_store import HistoryStore


def test_legacy_history_moves_out_of_config(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "version": 4,
                "meta": {
                    "last_cleanup_ts": 1.0,
                    "history": [
                        {"ts": 300, "scope": "新"},
                        {"ts": 200, "scope": "中"},
                        {"ts": 100, "scope": "旧"},
                    ],
                },
            }
        ),
        encoding="utf-8",
    )

    cfg = Config(str(cfg_path))

    assert [r["scope"] for r in cfg.history()] == ["新", "中", "旧"]
    assert "history" not in (cfg.data.get("meta") or {})
    assert (tmp_path / "history.jsonl").exists(), "历史应落到配置同目录的 jsonl"


def test_saving_config_drops_history_key(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"version": 5, "meta": {"history": [{"ts": 1}]}}), encoding="utf-8"
    )

    cfg = Config(str(cfg_path))
    cfg.save()

    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "history" not in saved.get("meta", {})


def test_add_history_appends_without_rewriting_config(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg = Config(str(cfg_path))
    cfg.save()
    before = cfg_path.read_bytes()

    cfg.add_history({"ts": 1, "scope": "手动"})

    assert cfg.history()[0]["scope"] == "手动"
    assert cfg_path.read_bytes() == before, "写历史不应该动配置文件"


def test_corrupt_line_is_skipped(tmp_path):
    store = HistoryStore(str(tmp_path / "h.jsonl"))
    store.append({"ts": 1})
    with open(store.path, "a", encoding="utf-8") as handle:
        handle.write("{断行\n")
    store.append({"ts": 2})

    assert [r["ts"] for r in store.records()] == [2, 1]


def test_compaction_keeps_latest(tmp_path):
    store = HistoryStore(str(tmp_path / "h.jsonl"), max_records=5)
    for index in range(20):
        store.append({"ts": index})

    records = store.records()
    assert len(records) == 5
    assert records[0]["ts"] == 19
    assert store.count() <= 10, "压缩后文件行数不应超过上限的 2 倍"


def test_clear_history(tmp_path):
    cfg = Config(str(tmp_path / "config.json"))
    cfg.add_history({"ts": 1})
    cfg.clear_history()
    assert cfg.history() == []


def test_migrate_skips_when_history_exists(tmp_path):
    store = HistoryStore(str(tmp_path / "h.jsonl"))
    store.append({"ts": 99, "scope": "已有"})

    moved = store.migrate_from([{"ts": 1, "scope": "旧"}])

    assert moved == 0
    assert [r["scope"] for r in store.records()] == ["已有"]


def test_cost_series_is_chronological_and_limited():
    """趋势图要按时间正序（左旧右新），且只取最近 N 次。"""
    from app.ui.history import cost_series

    newest_first = [
        {"refaults": 30, "io_read": 1.5, "io_write": 0.5},
        {"refaults": 20},
        {"refaults": 10, "io_read": 0.5},
    ]
    series = cost_series(newest_first)
    assert [faults for faults, _io in series] == [10, 20, 30]
    assert series[-1] == (30, 2.0), "读写应把 read/write 合成一个总量"

    limited = cost_series(newest_first, limit=2)
    assert [faults for faults, _io in limited] == [20, 30]


def test_cost_series_tolerates_old_records():
    """v0.4.1 之前的记录没有代价字段，不能因此把整页趋势搞崩。"""
    from app.ui.history import cost_series

    assert cost_series([{"ts": 1}, {"ts": 2}]) == [(0.0, 0.0), (0.0, 0.0)]


def test_history_page_shows_cost_column(config):
    """「代价」列：有数据时显示换算后的缺页量，没有时显示破折号。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history({"ts": 2, "scope": "选中清理", "freed": 100, "refaults": 12345})
    config.add_history({"ts": 1, "scope": "一键优化", "freed": 200})
    page = HistoryPage(config)
    QApplication.processEvents()

    assert page.tree.columnCount() == 7
    costs = [page.tree.topLevelItem(row).text(4) for row in range(page.tree.topLevelItemCount())]
    assert "12k" in costs, "带 refaults 的记录要显示换算后的缺页量"
    assert "—" in costs, "没有代价字段的旧记录显示破折号"
    # 没有回读结果时，「实测」列也应是破折号而不是 0
    settled = [page.tree.topLevelItem(row).text(6) for row in range(page.tree.topLevelItemCount())]
    assert settled == ["—", "—"]
    assert page.stat_trend_peak.value.text().startswith("12k")


def test_history_page_shows_settled_drop(config):
    """有回读结果时，「实测」列给出实际回落，tooltip 交代报告值与回弹。"""
    from PySide6.QtWidgets import QApplication

    from app.core.settle import measure
    from app.ui.history import HistoryPage

    config.add_history({"ts": 2, "scope": "选中清理", "freed": 100})
    config.settle_store.put(
        measure(2.0, {"doubao": 160.0}, {"doubao": 100.0}, {"doubao": "豆包"}, 100.0)
    )
    page = HistoryPage(config)
    QApplication.processEvents()
    item = page.tree.topLevelItem(0)
    assert item.text(6) == "60 MB"
    assert "实测回落 60 MB" in item.toolTip(6)
    assert "回弹 40 MB" in item.toolTip(0)


def test_history_page_shows_cleanup_advice(config):
    """两次清理只回落 25%：记录页顶部给出「清了也白清」的结论。"""
    from PySide6.QtWidgets import QApplication, QPushButton

    from app.core.settle import measure
    from app.ui.history import HistoryPage

    for ts in (1, 2):
        config.add_history(
            {
                "ts": ts,
                "scope": "一键优化",
                "freed": 400,
                "agents": [{"id": "doubao", "name": "豆包", "mb": 400, "procs": 1}],
            }
        )
        config.settle_store.put(
            measure(float(ts), {"doubao": 900.0}, {"doubao": 800.0}, {"doubao": "豆包"}, 400.0)
        )
    page = HistoryPage(config)
    QApplication.processEvents()

    assert page.advice_card.isVisibleTo(page)
    assert "豆包" in page.advice_text
    assert "25%" in page.advice_text
    assert "清了也白清" in page.advice_text
    assert page.lbl_advice_count.text() == "1 个 Agent 回弹偏高"
    page._toggle_cleanup_skip("doubao", True)
    assert config.is_cleanup_skipped("doubao")
    buttons = [btn.text() for btn in page.findChildren(QPushButton)]
    assert "恢复一键优化" in buttons


def test_history_page_hides_advice_without_samples(config):
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 1,
            "scope": "一键优化",
            "freed": 400,
            "agents": [{"id": "doubao", "name": "豆包", "mb": 400}],
        }
    )
    page = HistoryPage(config)
    QApplication.processEvents()
    assert not page.advice_card.isVisibleTo(page)


def test_history_csv_is_chronological_with_header():
    """CSV 给 Excel 看：时间从旧到新，列名用中文，缺字段留 0/空而不是报错。"""
    from app.core.history_store import history_csv

    newest_first = [
        {
            "ts": 1_700_000_200,
            "scope": "选中清理",
            "pids": 3,
            "cleaned": 2,
            "skipped": 1,
            "freed": 123.456,
            "reclaimed": 120,
            "cache": 3,
            "refaults": 700,
            "io_read": 1.5,
            "io_write": 0.25,
            "level": "L1",
            "system": "",
        },
        {"ts": 1_700_000_100, "scope": "一键优化", "freed": 10},
    ]
    lines = history_csv(newest_first).splitlines()

    assert lines[0].startswith("时间,范围,请求进程")
    assert len(lines) == 3, "表头 + 每条记录一行"
    assert "一键优化" in lines[1], "最早的一条在前"
    assert "选中清理" in lines[2]
    assert "123.46" in lines[2], "释放量保留两位小数"
    # 老记录没有 pids/cleaned 时写 0，释放量照常保留
    assert "一键优化,0,0,0,10.0" in lines[1]


def test_agent_totals_groups_and_sorts():
    """按 Agent 汇总：同一 Agent 多进程合并，次数按「出现在几次清理里」算。"""
    from app.ui.history import agent_totals, records_with_agents

    records = [
        {
            "ts": 3,
            "agents": [
                {"id": "doubao", "name": "豆包", "mb": 500.0, "procs": 2},
                {"id": "cursor", "name": "Cursor", "mb": 300.0, "procs": 1},
                {"id": "doubao", "name": "豆包", "mb": 100.0, "procs": 1},
            ],
        },
        {"ts": 2, "agents": [{"id": "doubao", "name": "豆包", "mb": 400.0, "procs": 1}]},
        {"ts": 1, "freed": 900.0},  # 旧记录：没有 agents 字段
    ]

    totals = agent_totals(records)
    assert [row["id"] for row in totals] == ["doubao", "cursor"], "按累计释放降序"
    assert totals[0]["mb"] == 1000.0, "同一 Agent 的多行要合并"
    assert totals[0]["count"] == 2, "一条记录里出现两次也只算一次"
    assert totals[0]["procs"] == 4
    assert records_with_agents(records) == 2


def test_history_page_agent_view_shows_share_and_hint(config):
    """记录页「按 Agent」：占比、平均与「旧记录未计入」提示。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 2,
            "scope": "一键优化",
            "freed": 800,
            "agents": [
                {"id": "doubao", "name": "豆包", "mb": 600.0, "procs": 2},
                {"id": "cursor", "name": "Cursor", "mb": 200.0, "procs": 1},
            ],
        }
    )
    config.add_history({"ts": 1, "scope": "选中清理", "freed": 100})  # 无明细
    page = HistoryPage(config)
    QApplication.processEvents()

    assert page.agent_tree.topLevelItemCount() == 2
    top = page.agent_tree.topLevelItem(0)
    assert top.text(0) == "豆包"
    assert top.text(2).endswith("MB")
    assert top.text(4) == "75%", "600 / 800"
    assert "旧记录" in page.agent_hint.text()
    assert page.agent_hint.isVisible() or not page.isVisible()  # 离屏下父页未显示


def test_history_csv_includes_agent_breakdown():
    """CSV 末尾要带逐 Agent 明细，Excel 里能直接看「谁最费」。"""
    from app.core.history_store import history_csv

    text = history_csv(
        [
            {
                "ts": 1_700_000_000,
                "freed": 800,
                "agents": [
                    {"id": "doubao", "name": "豆包", "mb": 600.0},
                    {"id": "cursor", "name": "Cursor", "mb": 200.0},
                ],
            },
        ]
    )
    lines = text.splitlines()
    assert lines[0].endswith("各 Agent 释放")
    assert "豆包 600MB / Cursor 200MB" in lines[1]


def test_agent_drilldown_filters_time_view(config):
    """从「按 Agent」双击某行：时间序只剩这个 Agent 参与的清理，能一键还原。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 2,
            "scope": "一键优化",
            "freed": 800,
            "agents": [
                {"id": "doubao", "name": "豆包", "mb": 600.0, "procs": 2},
                {"id": "cursor", "name": "Cursor", "mb": 200.0, "procs": 1},
            ],
        }
    )
    config.add_history(
        {
            "ts": 1,
            "scope": "选中清理",
            "freed": 300,
            "agents": [{"id": "cursor", "name": "Cursor", "mb": 300.0, "procs": 1}],
        }
    )
    page = HistoryPage(config)
    QApplication.processEvents()
    assert page.tree.topLevelItemCount() == 2

    page.filter_agent("cursor", "Cursor")
    assert page.tree.topLevelItemCount() == 2, "两条记录都有 Cursor"
    page.filter_agent("doubao", "豆包")
    assert page.tree.topLevelItemCount() == 1
    assert not page.filter_bar.isHidden()
    assert "豆包" in page.filter_label.text()

    page.clear_agent_filter()
    assert page.tree.topLevelItemCount() == 2
    assert page.filter_bar.isHidden()


def test_agent_row_double_click_opens_filter(config):
    """双击汇总行也能进过滤，不要求用户知道有 filter_agent 这个方法。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 1,
            "freed": 500,
            "agents": [{"id": "doubao", "name": "豆包", "mb": 500.0, "procs": 1}],
        }
    )
    config.add_history({"ts": 0, "freed": 100})
    page = HistoryPage(config)
    QApplication.processEvents()

    page._on_agent_activated(page.agent_tree.topLevelItem(0))

    assert page.tree.topLevelItemCount() == 1
    assert page.seg_view.currentIndex() == 0, "应自动切回时间序"


def test_export_history_csv_writes_bom(config, tmp_path):
    """写文件带 UTF-8 BOM：Excel 双击打开中文不乱码。"""
    config.add_history({"ts": 1_700_000_000, "scope": "选中清理", "freed": 5})

    target = config.export_history_csv(str(tmp_path / "out" / "history.csv"))

    raw = Path(target).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "应有 BOM，否则 Excel 打开是乱码"
    assert "选中清理" in raw.decode("utf-8-sig")


def test_history_csv_can_export_a_subset(config, tmp_path):
    """记录页导出跟随视图：传子集时 CSV 只应包含这些行。"""
    config.add_history({"ts": 3, "freed": 300})
    config.add_history({"ts": 2, "freed": 200})
    config.add_history({"ts": 1, "freed": 100})

    target = tmp_path / "subset.csv"
    subset = [row for row in config.history() if row.get("freed", 0) >= 200]
    saved = config.export_history_csv(str(target), subset)
    text = Path(saved).read_text(encoding="utf-8-sig")
    assert "300" in text and "200" in text
    assert "100" not in text


def test_weekly_totals_groups_iso_weeks_across_year():
    """按周汇总用 ISO 周：跨年那一周不能被劈成两半，标签要能区分本周/上周。"""
    from datetime import datetime

    from app.ui.history import weekly_totals

    def stamp(*args):
        return datetime(*args).timestamp()

    records = [
        {
            "ts": stamp(2026, 12, 10, 9),
            "freed": 200,
            "refaults": 30,
            "io_read": 2,
            "io_write": 1,
            "agents": [{"name": "豆包", "mb": 200, "procs": 1}],
        },
        {
            "ts": stamp(2026, 12, 9, 9),
            "freed": 300,
            "refaults": 10,
            "io_read": 1,
            "agents": [
                {"name": "豆包", "mb": 100, "procs": 1},
                {"name": "Cursor", "mb": 200, "procs": 1},
            ],
        },
        {"ts": stamp(2026, 12, 2, 9), "freed": 100},
        {"ts": stamp(2025, 12, 31, 9), "freed": 50},
        {"ts": 0, "freed": 999},  # 无效时间：不参与
        {"freed": 888},  # 没有时间：不参与
    ]

    weeks = weekly_totals(records, now=stamp(2026, 12, 13, 12))

    assert [week["key"] for week in weeks] == [(2026, 50), (2026, 49), (2026, 1)]
    current = weeks[0]
    assert current["label"].startswith("本周")
    assert current["count"] == 2 and current["mb"] == 500
    assert current["avg_mb"] == 250
    assert current["faults_avg"] == 20, "(30 + 10) / 2"
    assert current["io_avg"] == 2, "(3 + 1) / 2"
    assert [row["name"] for row in current["agents"]] == ["豆包", "Cursor"]
    assert current["agents"][0]["mb"] == 300, "同一周内同一 Agent 要合并"
    assert weeks[1]["label"].startswith("上周")
    assert weeks[2]["label"].startswith("2025-12-29"), "跨年周要带年份，避免和今年混淆"


def test_weekly_totals_ignores_empty_input():
    from app.ui.history import weekly_totals

    assert weekly_totals([]) == []
    assert weekly_totals([{"ts": "bad", "freed": 1}]) == []


def test_history_page_has_weekly_view(config):
    """记录页第三个视图：按周汇总，当前周高亮，空状态不再只属于时间序。"""
    import time

    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    now = time.time()
    config.add_history({"ts": now, "freed": 300, "refaults": 12})
    config.add_history({"ts": now - 8 * 86400, "freed": 100})
    page = HistoryPage(config)
    QApplication.processEvents()

    assert page.seg_view.count() == 3
    assert page.view_stack.count() == 3
    assert page.week_tree.topLevelItemCount() == 2
    assert page.week_tree.topLevelItem(0).text(0).startswith("本周")
    assert "本周 1 次" in page.week_hint.text()
    assert page.week_tree.topLevelItem(0).text(2).endswith("MB")


def test_history_empty_state_is_outside_view_stack(config):
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    page = HistoryPage(config)
    QApplication.processEvents()

    assert page.view_stack.isHidden()
    assert not page.empty.isHidden()


def test_classify_scope_covers_every_caller():
    """scope 是自由文本：告警带 Agent 名，老记录缺字段，都不能认错来源。"""
    from app.core.history_store import classify_scope

    assert classify_scope("选中清理") == "manual"
    assert classify_scope("清理") == "manual"
    assert classify_scope("一键优化") == "optimize"
    assert classify_scope("定时清理") == "schedule"
    assert classify_scope("豆包 提醒清理") == "alert"
    assert classify_scope("Cursor 提醒清理") == "alert"
    assert classify_scope("") == "other"
    assert classify_scope(None) == "other"
    assert classify_scope("自定义范围") == "other"
    # 「清理」出现在自定义名字里不该被当成手动：判定是等值而非子串
    assert classify_scope("清理大师 定时清理") == "other"


def test_history_page_source_filter_narrows_tree(config):
    """选「定时清理」后明细只剩这一来源；切回全部恢复，且提示写明筛选条件。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history({"ts": 3, "scope": "定时清理", "freed": 300})
    config.add_history({"ts": 2, "scope": "一键优化", "freed": 200})
    config.add_history({"ts": 1, "scope": "选中清理", "freed": 100})
    page = HistoryPage(config)
    QApplication.processEvents()
    assert page.tree.topLevelItemCount() == 3

    page.set_source_filter("schedule")
    QApplication.processEvents()
    assert page.tree.topLevelItemCount() == 1
    assert page.tree.topLevelItem(0).text(1) == "定时清理"
    assert "定时清理" in page.range_hint.text()
    assert len(page._visible_records) == 1

    page.set_source_filter("all")
    QApplication.processEvents()
    assert page.tree.topLevelItemCount() == 3
    assert "明细只看" not in page.range_hint.text()


def test_history_source_filter_applies_to_agent_view(config):
    """按 Agent 汇总跟着来源走：定时清理下只看定时那次的 Agent。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 2,
            "scope": "定时清理",
            "freed": 300,
            "agents": [{"id": "doubao", "name": "豆包", "mb": 300}],
        }
    )
    config.add_history(
        {
            "ts": 1,
            "scope": "一键优化",
            "freed": 200,
            "agents": [{"id": "cursor", "name": "Cursor", "mb": 200}],
        }
    )
    page = HistoryPage(config)
    QApplication.processEvents()
    assert page.agent_tree.topLevelItemCount() == 2

    page.set_source_filter("schedule")
    QApplication.processEvents()
    assert page.agent_tree.topLevelItemCount() == 1
    assert page.agent_tree.topLevelItem(0).text(0) == "豆包"


def test_history_source_filter_empty_state(config):
    """来源下没有记录时给出可操作的提示，而不是空白页。"""
    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    config.add_history({"ts": 1, "scope": "选中清理", "freed": 100})
    page = HistoryPage(config)
    QApplication.processEvents()
    page.set_source_filter("schedule")
    QApplication.processEvents()
    assert page.empty.head.text() == "没有「定时清理」的记录"


def test_weekly_export_rows_are_chronological():
    """周报 CSV 从旧到新，列名可读，主要 Agent 压在一格。"""
    from datetime import datetime

    from app.ui.history import weekly_export_rows, weekly_totals

    def stamp(*args):
        return datetime(*args).timestamp()

    weeks = weekly_totals(
        [
            {"ts": stamp(2026, 12, 9, 9), "freed": 300, "agents": [{"name": "233", "mb": 300}]},
            {"ts": stamp(2026, 12, 2, 9), "freed": 100},
        ],
        now=stamp(2026, 12, 13, 12),
    )
    header, rows = weekly_export_rows(weeks)

    assert header[0] == "周开始" and header[-1] == "主要 Agent"
    assert len(rows) == 2
    assert rows[0][0] < rows[1][0], "旧的一周在前"
    assert rows[1][3] == 300.0, "释放量按 MB 输出"
    assert "300MB" in str(rows[1][7])


def test_weekly_view_exports_summary_csv(config, tmp_path, monkeypatch):
    """按周视图导出的是周汇总，不是逐条明细；文件仍带 BOM。"""
    import time

    from PySide6.QtWidgets import QApplication

    from app.ui import history as history_mod

    target = tmp_path / "weekly.csv"

    class _Dialog:
        @staticmethod
        def getSaveFileName(*_args, **_kwargs):
            return str(target), "CSV 文件 (*.csv)"

    class _Box:
        @staticmethod
        def information(*_args, **_kwargs):
            return None

        @staticmethod
        def warning(*_args, **_kwargs):
            return None

    monkeypatch.setattr(history_mod, "QFileDialog", _Dialog)
    monkeypatch.setattr(history_mod, "QMessageBox", _Box)

    now = time.time()
    config.add_history({"ts": now, "freed": 500, "refaults": 10})
    config.add_history({"ts": now - 7 * 86400, "freed": 200, "refaults": 20})
    page = history_mod.HistoryPage(config)
    page.seg_view.setCurrentIndex(2, animate=False)
    page._on_view_changed(2)
    QApplication.processEvents()

    page._on_export()

    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Excel 打开中文不乱码"
    text = raw.decode("utf-8-sig")
    assert text.startswith("周开始,周结束,次数,释放(MB)")
    lines = text.splitlines()
    assert len(lines) == 3, "表头 + 两个自然周"
    assert "500.0" in lines[2], "新的一周在后，释放量按 MB 输出"


def test_week_double_click_filters_time_view(config):
    """双击某一周：切回时间序只看这一周，再点「显示全部」恢复。"""
    import time

    from PySide6.QtWidgets import QApplication

    from app.ui.history import HistoryPage

    now = time.time()
    config.add_history({"ts": now, "freed": 300})
    config.add_history({"ts": now - 7 * 86400, "freed": 100})
    page = HistoryPage(config)
    page.seg_view.setCurrentIndex(2, animate=False)
    page._on_view_changed(2)
    QApplication.processEvents()
    assert page.week_tree.topLevelItemCount() == 2
    assert "较上周" in page.week_hint.text()

    page._on_week_activated(page.week_tree.topLevelItem(0))

    assert page.seg_view.currentIndex() == 0
    assert page.tree.topLevelItemCount() == 1
    assert "本周" in page.filter_label.text()
    assert not page.filter_bar.isHidden()

    page.clear_agent_filter()
    assert page.tree.topLevelItemCount() == 2
    assert page.filter_bar.isHidden()
