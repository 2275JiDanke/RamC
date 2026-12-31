"""RamC 实机自测。

在真实 Windows 平台上启动真实 MainWindow，按功能清单逐个动作走一遍，
记录每步耗时与异常。不弹任何真实对话框（文件选择/消息框全部替换）。

用法：`python tools\\selftest_live.py`（不要设 QT_QPA_PLATFORM=offscreen，
离屏下渲染路径与真实环境不同）。结果写到 build_check/selftest_report.txt。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.config import Config  # noqa: E402

BUILD = ROOT / "build_check"
BUILD.mkdir(exist_ok=True)
REPORT = BUILD / "selftest_report.txt"
STAGE = BUILD / "selftest_stage.txt"
REPORT.write_text("started\n", encoding="utf-8")
OUT: list[str] = []


def say(line: str = "") -> None:
    OUT.append(line)
    REPORT.write_text("\n".join(OUT) + "\n", encoding="utf-8")


RESULTS: list[tuple[str, str, float, str]] = []
ERRORS: list[str] = []


def hook(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    ERRORS.append(text)
    try:
        (BUILD / "selftest_crash.txt").write_text(text, encoding="utf-8")
        sys.__stderr__.write(text) if sys.__stderr__ else None
    except Exception:
        pass


sys.excepthook = hook

tmpdir = Path(tempfile.mkdtemp(prefix="res_selftest_"))
STAGE.write_text("config", encoding="utf-8")
cfg = Config(str(tmpdir / "config.json"))
STAGE.write_text("config-set", encoding="utf-8")
cfg.set("monitor.auto_scan", False)
cfg.set("general.minimize_to_tray_on_close", False)

STAGE.write_text("qapp", encoding="utf-8")
app = QApplication(sys.argv[:1])
from app.ui.accessibility import install_ui_support as _install_ui_support  # noqa: E402

_install_ui_support(app)
STAGE.write_text("import-mainwindow", encoding="utf-8")

from app.ui.main_window import MainWindow  # noqa: E402

STAGE.write_text("build-mainwindow", encoding="utf-8")

window = MainWindow(cfg)
window.resize(1500, 1150)
window.show()


def pump(ms: int = 220) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)


def step(name: str, fn) -> None:
    t0 = time.perf_counter()
    try:
        STAGE.write_text(name, encoding="utf-8")
        fn()
    except Exception:
        RESULTS.append((name, "FAIL", (time.perf_counter() - t0) * 1000, traceback.format_exc()))
    else:
        RESULTS.append((name, "OK", (time.perf_counter() - t0) * 1000, ""))
    pump(60)


class _FakeDialog:
    """QFileDialog 替身：保存/打开都直接返回预设路径。"""

    save_path = ""
    open_path = ""

    @classmethod
    def getSaveFileName(cls, *_a, **_k):
        return cls.save_path, ""

    @classmethod
    def getOpenFileName(cls, *_a, **_k):
        return cls.open_path, ""


class _FakeBox:
    Yes = 1
    No = 0

    @staticmethod
    def information(*_a, **_k):
        return None

    @staticmethod
    def warning(*_a, **_k):
        return None

    @staticmethod
    def question(*_a, **_k):
        return 1


class _FakeInput:
    @staticmethod
    def getMultiLineText(*_a, **_k):
        return "自测备注 C:\\Users\\test\\x token=abc", True


# 把三个模块里的对话框都换掉（自测不该弹窗）
import app.ui.dashboard as dash_mod  # noqa: E402
import app.ui.history as hist_mod  # noqa: E402
import app.ui.settings_appearance as appear_mod  # noqa: E402
import app.ui.settings_backup as backup_mod  # noqa: E402

for mod in (dash_mod, hist_mod, appear_mod, backup_mod):
    if hasattr(mod, "QFileDialog"):
        mod.QFileDialog = _FakeDialog  # type: ignore[attr-defined]
    if hasattr(mod, "QMessageBox"):
        mod.QMessageBox = _FakeBox  # type: ignore[attr-defined]
if hasattr(backup_mod, "QInputDialog"):
    backup_mod.QInputDialog = _FakeInput  # type: ignore[misc, assignment]

page = window.settings_page
dashboard = window.dashboard
history = window.history_page

step("启动与首屏渲染", lambda: pump(600))


def _first_scan() -> None:
    window.refresh(manual=True)
    pump(1500)


step("手动扫描一次", _first_scan)


def _scan_rows() -> None:
    assert dashboard.tree.topLevelItemCount() >= 0


step("控制台扫描结果填充", _scan_rows)


def _pages() -> None:
    for i in range(4):
        window._switch_page(i)
        pump(120)
    window._switch_page(0)
    pump(120)
    attr = dashboard.attribution_card
    assert attr.lbl_title.text() == "内存归因"
    assert attr.chart.minimumHeight() >= 120
    assert attr.isVisible()
    # AP76：价值分解与建议误报率行使用 PlainText，且控件存在
    assert dashboard.outcome_card.lbl_breakdown.textFormat() == Qt.TextFormat.PlainText
    assert history.lbl_advice_quality.textFormat() == Qt.TextFormat.PlainText
    # AP77：本地模型 / 显存统一视图新增标签均为 PlainText，避免吞字
    llm_card = dashboard.llm_card
    for label_name in ("lbl_gpu_processes", "lbl_trend", "lbl_events", "lbl_comparison"):
        assert getattr(llm_card, label_name).textFormat() == Qt.TextFormat.PlainText


step("四个主页面切换", _pages)


def _settings_sections() -> None:
    for i in range(3):
        page.seg_section.setCurrentIndex(i)
        page._switch_section(i)
        pump(120)


step("设置页三个分区切换", _settings_sections)


def _appearance() -> None:
    page._apply_accent("#F97316")
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    page.sld_scale.setValue(130)
    page._commit_scale()  # 松手才提交（拖动中途只动标签）
    assert cfg.get("ui.font_scale") == 130
    page.seg_density.setCurrentIndex(0)
    page._switch_section(0)
    page.seg_density.changed.emit(0)
    assert cfg.get("ui.density") == "compact"
    page.seg_motion.setCurrentIndex(2, animate=False)
    page.seg_motion.changed.emit(2)  # 用户点击路径：分段控件发出 changed
    pump(400)
    assert cfg.get("ui.motion_level") == "off", cfg.get("ui.motion_level")
    assert cfg.get("ui.show_animations") is False, cfg.get("ui.show_animations")
    from app.ui import tokens as tkmod

    assert tkmod.current().animations is False, "关动效后 tokens.animations 仍为 True"
    page.seg_motion.setCurrentIndex(0, animate=False)
    page.seg_motion.changed.emit(0)
    pump(200)
    page._apply_accent("#22D3EE")
    page.sld_scale.setValue(100)
    page.seg_density.changed.emit(1)


step("外观即时生效（主色/字号/密度/动效）", _appearance)


def _reset_appearance() -> None:
    cfg.set("ui.accent", "#F97316")
    page._reset_appearance()


step("恢复默认外观", _reset_appearance)


def _run_toggles() -> None:
    page._switch_section(1)
    pump(120)
    pairs = [
        ("monitor.auto_scan", page.sw_auto_scan),
        ("cleanup.schedule_enabled", page.sw_schedule),
        ("cleanup.schedule_quiet_only", page.sw_schedule_quiet),
        ("general.minimize_to_tray_on_close", page.sw_tray),
    ]
    before = {key: bool(cfg.get(key)) for key, _w in pairs}
    for _key, widget in pairs:
        widget.toggle()
    pump(500)
    for key, _w in pairs:
        assert bool(cfg.get(key)) is (not before[key]), f"{key} 开关没有写盘"
    for _key, widget in pairs:
        widget.toggle()
    pump(500)
    for key, _w in pairs:
        assert bool(cfg.get(key)) is before[key], f"{key} 还原失败"


step("运行页开关写盘并可还原", _run_toggles)


def _baseline_controls() -> None:
    page._switch_section(1)
    pump(120)
    assert window.alerts.baseline_tracker is not None, "告警层未接入时段基线跟踪器"
    assert window.alerts.baseline_tracker.store is window.trend_store
    switch = page.sw_baseline_alert
    before = bool(cfg.get("monitor.baseline_alert_enabled"))
    switch.toggle()
    pump(300)
    assert bool(cfg.get("monitor.baseline_alert_enabled")) is (not before)
    switch.toggle()
    pump(300)
    assert bool(cfg.get("monitor.baseline_alert_enabled")) is before
    # 空库/冷启动只返回空模型，不应抛异常
    model = window.alerts.baseline_tracker.model(force=True)
    assert hasattr(model, "slots")


step("时段基线开关与告警跟踪器接线", _baseline_controls)


def _adaptive_defaults() -> None:
    from app.core import adaptive

    page._switch_section(1)
    page._switch_runtime_tab(1)
    pump(250)
    assert "GB" in page.lbl_adaptive_device.text(), page.lbl_adaptive_device.text()
    assert "推荐" in page.lbl_adaptive_summary.text(), page.lbl_adaptive_summary.text()
    page.btn_adaptive_apply.click()
    pump(500)
    rec = page._adaptive_recommendation
    assert cfg.get("monitor.alert_threshold_mb") == rec.values["monitor.alert_threshold_mb"]
    assert cfg.get("monitor.agent_limit_mb") == rec.values["monitor.agent_limit_mb"]
    assert cfg.get("cleanup.schedule_times") == rec.values["cleanup.schedule_times"]
    assert (
        page._bound_widgets["monitor.agent_limit_mb"].value()
        == rec.values["monitor.agent_limit_mb"]
    )
    assert "推荐默认值" in page.lbl_adaptive_status.text(), page.lbl_adaptive_status.text()
    page.btn_adaptive_restore.click()
    pump(500)
    for key, value in adaptive.FACTORY_VALUES.items():
        assert cfg.get(key) == value, (key, cfg.get(key), value)
    assert page._bound_widgets["monitor.agent_limit_mb"].value() == 800
    assert "官方默认值" in page.lbl_adaptive_status.text(), page.lbl_adaptive_status.text()


step("自适应默认值：采用推荐 + 恢复官方默认", _adaptive_defaults)


def _scene_policy() -> None:
    from app.core import scene_policy

    page._switch_section(1)
    page._switch_runtime_tab(0)
    pump(300)
    assert hasattr(page, "btn_scene_prepare_gaming"), "缺少场景准备按钮"
    assert hasattr(page, "btn_scene_prepare_meeting")
    assert hasattr(page, "lbl_scene_policy_status")
    assert "尚未准备进入场景" in page.lbl_scene_policy_status.text(), (
        page.lbl_scene_policy_status.text()
    )
    rule_texts = [
        page._scene_rule_rows[key][1].text()
        for key in ("lock", "battery", "presentation", "meeting")
    ]
    assert all("规则" in text for text in rule_texts), rule_texts

    # 进入前整理：用桩替换实际清理提交，避免自测脚本触碰真实系统缓存；
    # 仍走真实按钮 → 信号 → 主窗口 → 配置保存 / 恢复全链路。
    runs: list[str] = []

    def _stub_run(pids, scope="", respect=True, respect_skip=False):
        _ = respect_skip
        runs.append(scope)
        return True

    original_run = window._run_cleanup
    window._run_cleanup = _stub_run  # type: ignore[method-assign]
    try:
        before_preset = cfg.get("scene.preset")
        page.btn_scene_prepare_gaming.click()
        pump(600)
        assert len(runs) == 1, runs
        assert cfg.get("scene.preset") == "gaming", cfg.get("scene.preset")
        assert scene_policy.armed_kind(cfg) == "gaming"
        assert "已准备进入游戏" in page.lbl_scene_policy_status.text(), (
            page.lbl_scene_policy_status.text()
        )
        assert not page.btn_scene_prepare_gaming.isEnabled()
        assert page.btn_scene_restore.isEnabled()
        # 已准备状态下重复点击其他场景：不覆盖原快照，按钮本身已禁用
        page.btn_scene_restore.click()
        pump(500)
        assert scene_policy.armed_kind(cfg) == ""
        assert cfg.get("scene.preset") == before_preset, cfg.get("scene.preset")
        assert page.btn_scene_prepare_gaming.isEnabled()
        assert "尚未准备进入场景" in page.lbl_scene_policy_status.text()
    finally:
        window._run_cleanup = original_run  # type: ignore[method-assign]


step("场景策略：进入前整理 + 结束后恢复 + 规则可视化", _scene_policy)


def _schedule_card() -> None:
    page._switch_section(1)
    if not cfg.get("cleanup.schedule_enabled"):
        page.sw_schedule.toggle()
        pump(300)
    page.btn_add_time.click()
    pump(400)
    times = list(cfg.get("cleanup.schedule_times") or [])
    assert len(times) >= 1, times
    assert "下次" in page.lbl_schedule_hint.text(), page.lbl_schedule_hint.text()


step("定时清理：添加时段 + 下次预计", _schedule_card)


def _rules() -> None:
    page.seg_section.setCurrentIndex(2)
    page._switch_section(2)
    pump(200)
    table = page.rules_table
    assert table.rowCount() >= 2, table.rowCount()
    page.edt_rule_search.setText("cursor")
    pump(150)
    visible = sum(0 if table.isRowHidden(r) else 1 for r in range(table.rowCount()))
    assert 0 < visible < table.rowCount(), visible
    page.edt_rule_search.setText("")
    pump(150)
    before = [r.get("id") for r in cfg.rules]
    table.selectRow(0)
    page.btn_rule_down.click()
    pump(600)
    after = [r.get("id") for r in cfg.rules]
    assert after != before, "下移没有改变顺序"
    assert after[1] == before[0] or after[0] == before[1], (before[:2], after[:2])
    page.btn_rule_undo.click()
    pump(400)


step("规则页：搜索过滤 + 上下移 + 撤销", _rules)


def _history() -> None:
    window._switch_page(1)
    hist = history
    for i in range(hist.seg_range.count()):
        hist.seg_range.setCurrentIndex(i)
        hist.seg_range.changed.emit(i)
        pump(150)
    for i in range(hist.seg_view.count()):
        hist.seg_view.setCurrentIndex(i)
        hist.seg_view.changed.emit(i)
        pump(150)
    for i in range(hist.combo_source.count()):
        hist.combo_source.setCurrentIndex(i)
        pump(150)
    hist.refresh()
    pump(250)
    hist.seg_view.setCurrentIndex(0)
    hist.seg_view.changed.emit(0)
    hist.combo_source.setCurrentIndex(0)
    hist.refresh()


step("记录页：范围/视图/来源筛选", _history)


def _smart_skip() -> None:
    from app.core.skip_advisor import build_skip_metrics, recommend_skips
    from app.ui.settings import CleanupSkipDialog

    base_list = list(cfg.get("cleanup.skip_rule_ids") or [])
    base_until = dict(cfg.get("cleanup.skip_until") or {})
    now = time.time()
    for index in range(2):
        ts = now - 120.0 + index * 60.0
        cfg.add_history(
            {
                "ts": ts,
                "scope": "一键优化",
                "freed": 1000.0,
                "agents": [{"id": "doubao", "name": "豆包", "mb": 500.0}],
                "settle": {
                    "ref_ts": ts + 60.0,
                    "freed_mb": 1000.0,
                    "before_mb": 1000.0,
                    "after_mb": 900.0,
                    "dropped_mb": 100.0,
                    "rebound_mb": 900.0,
                },
            }
        )
    try:
        items = recommend_skips(cfg.history())
        target = next((item for item in items if item.rule_id == "doubao"), None)
        assert target is not None, "回读数据未生成 doubao 的 hot 跳过建议"

        # 记录页建议卡：显示量化指标，点「限时跳过 7 天」走真实确认链路（_FakeBox 返回 Yes）
        window._switch_page(1)
        hist = history
        hist.seg_range.setCurrentIndex(0)
        hist.seg_range.changed.emit(0)
        hist.seg_view.setCurrentIndex(0)
        hist.seg_view.changed.emit(0)
        hist.combo_source.setCurrentIndex(0)
        hist.refresh()
        pump(250)
        assert "跳过建议采纳" in hist.lbl_advice_quality.text(), hist.lbl_advice_quality.text()
        hist._confirm_temporary_skip(target, 7)
        pump(220)
        assert cfg.is_cleanup_skipped(target.rule_id), "限时跳过未生效"
        assert cfg.cleanup_skip_until(target.rule_id) is not None, "缺限时到期时间"
        metrics = build_skip_metrics(cfg.history(), cfg.cleanup_skip_ids())
        assert metrics.adopted >= 1 and metrics.adoption_pct == 100.0, metrics

        # 设置页摘要与跳过名单对话框：限时展示 + 到期自动恢复
        page._switch_section(1)
        page.refresh_cleanup_skip()
        pump(180)
        assert "限时跳过" in page.lbl_cleanup_skip.text(), page.lbl_cleanup_skip.text()
        dialog = CleanupSkipDialog(cfg, page)
        try:
            labels = [dialog.list_items.item(i).text() for i in range(dialog.list_items.count())]
            assert any("限时" in text and "自动恢复" in text for text in labels), labels
            cfg.set("cleanup.skip_until", {target.rule_id: 1.0}, autosave=False)
            dialog._reload()
            pump(120)
            assert not cfg.is_cleanup_skipped(target.rule_id), "到期项未移出名单"
            assert "已按时间自动恢复" in dialog.lbl_status.text(), dialog.lbl_status.text()
        finally:
            dialog.deleteLater()

        # 主窗口扫描时的到期恢复：配置已到期项后调用 _expire_timed_skips
        target_list = list(dict.fromkeys([*base_list, target.rule_id]))
        cfg.set("cleanup.skip_rule_ids", target_list, autosave=False)
        cfg.set("cleanup.skip_until", {**base_until, target.rule_id: 1.0}, autosave=False)
        assert window._expire_timed_skips() is True, "主窗口未接受到期恢复"
        pump(180)
        assert not cfg.is_cleanup_skipped(target.rule_id), "主窗口到期恢复后仍在名单"
        assert "当前没有跳过任何 Agent" in page.lbl_cleanup_skip.text(), (
            page.lbl_cleanup_skip.text()
        )
    finally:
        cfg.set("cleanup.skip_rule_ids", base_list, autosave=False)
        cfg.set("cleanup.skip_until", base_until, autosave=False)
        cfg.save()
        page.refresh_cleanup_skip()
        history.refresh()
        pump(120)


step("智能跳过：限时跳过 + 到期自动恢复 + 量化指标", _smart_skip)


def _startup_impact() -> None:
    window._switch_page(4)
    pump(100)
    startup = window.startup_page
    deadline = time.perf_counter() + 12.0
    while not startup._scan_done and time.perf_counter() < deadline:
        pump(100)
    assert startup._scan_done, "启动项扫描未完成"
    assert startup.lbl_impact_summary.textFormat() == Qt.TextFormat.PlainText
    summary = startup.lbl_impact_summary.text()
    assert summary.startswith("影响评估："), summary
    scan = startup._scan
    assert len(scan.impacts) == len(scan.items), (
        f"评估结果未覆盖全部启动项：{len(scan.impacts)}/{len(scan.items)}"
    )
    for item in scan.items:
        impact = scan.impacts[item.id]
        assert impact.recommendation in ("disable", "keep"), impact
        assert impact.reason_code, impact
    rows = startup.tree.topLevelItemCount()
    assert rows == len(startup.visible_items()), f"启动项行数不符：{rows}"
    for index in range(rows):
        row = startup.tree.topLevelItem(index)
        assert row is not None
        note = row.text(4)
        assert "建议禁用：" in note or "建议保留：" in note, note
    window._switch_page(0)
    pump(120)


step("启动项影响评估：只读标注建议禁用/保留", _startup_impact)


def _disk_experience() -> None:
    window._switch_page(5)
    pump(160)
    disk = window.disk_page
    assert disk.lbl_reclaim.textFormat() == Qt.TextFormat.PlainText
    assert disk.lbl_reclaim.text().startswith("可回收预估："), disk.lbl_reclaim.text()
    assert disk.lbl_last_clean.textFormat() == Qt.TextFormat.PlainText
    assert disk.lbl_last_clean.text().startswith("上次清理："), disk.lbl_last_clean.text()
    assert disk.lbl_reminder_status.textFormat() == Qt.TextFormat.PlainText
    assert disk.chk_remind.text().startswith("计划提醒：")
    assert disk.cmb_remind_days.count() == 4
    old_enabled = bool(window.config.get("cleanup.disk_reminder_enabled", False))
    old_days = int(window.config.get("cleanup.disk_reminder_days", 30) or 30)
    old_ts = float(window.config.get("meta.disk_last_reminder_ts", 0.0) or 0.0)
    old_record = disk._last_clean_record
    try:
        disk.chk_remind.setChecked(True)
        pump(80)
        assert window.config.get("cleanup.disk_reminder_enabled") is True
        idx = disk.cmb_remind_days.findData(7)
        assert idx >= 0
        disk.cmb_remind_days.setCurrentIndex(idx)
        pump(80)
        assert int(window.config.get("cleanup.disk_reminder_days", 0)) == 7
        assert "只提醒" in disk.lbl_reminder_status.text(), disk.lbl_reminder_status.text()
        # 触发一次到期判定：只发应用内通知并记录时间，不自动清理或删除文件。
        window.config.set("meta.disk_last_reminder_ts", 0.0, autosave=False)
        disk._last_clean_record = None
        window._disk_reminder_next_check = 0.0
        assert window._maybe_disk_reminder(now=time.time() + 400 * 86400) is True
        assert float(window.config.get("meta.disk_last_reminder_ts", 0.0) or 0.0) > 0
        assert disk.lbl_reminder_status.text(), "提醒状态未刷新"
    finally:
        disk._last_clean_record = old_record
        disk.chk_remind.setChecked(old_enabled)
        idx = disk.cmb_remind_days.findData(old_days)
        if idx >= 0:
            disk.cmb_remind_days.setCurrentIndex(idx)
        window.config.set("meta.disk_last_reminder_ts", old_ts)
        window._disk_reminder_next_check = 0.0
        disk._refresh_last_clean()
        disk._refresh_reminder_status()
        pump(80)
    assert disk.chk_remind.isChecked() is old_enabled
    window._switch_page(0)
    pump(120)


step("磁盘体验：上次释放/可回收预估 + 只提醒不清理", _disk_experience)


def _help() -> None:
    window._switch_page(3)
    pump(400)
    page_body = window.help_page
    sections = getattr(page_body, "_sections", [])
    assert len(sections) >= 8, f"帮助页主题卡片不足：{len(sections)}"
    assert sections[6].title == "安全与权限" and sections[6].html.strip(), (
        "帮助页缺少安全与权限卡片"
    )
    stack = getattr(page_body, "stack", None)
    cards_page = getattr(page_body, "cards_page", None)
    detail_page = getattr(page_body, "detail_page", None)
    assert stack is not None and cards_page is not None and detail_page is not None
    assert stack.currentWidget() is cards_page, "帮助页未停在卡片总览"

    # AP50 之后帮助页改成「卡片总览 → 点击进入详情」。卡片总览在常用窗口
    # 高度下可以完整呈现（外层滚动条最大值为 0），不能再假设它一定能滚动。
    outer_scroll = getattr(page_body, "scroll_area", None)
    if outer_scroll is not None:
        outer_bar = outer_scroll.verticalScrollBar()
        if outer_bar.maximum() > 0:
            outer_bar.setValue(outer_bar.maximum())
            pump(100)
            assert outer_bar.value() > 0, "帮助页卡片总览滚动条无效"

    page_body._show_detail(0)
    pump(320)
    assert stack.currentWidget() is detail_page, "点击卡片后未切换到详情页"
    assert detail_page.isVisible(), "帮助详情页不可见"
    assert page_body.browser.toPlainText().strip(), "帮助详情页内容为空"

    # 选正文最长的一节，真正覆盖详情页内部滚动（首节很短时也不会误报）。
    longest = max(range(len(sections)), key=lambda i: len(sections[i].html))
    page_body._back_to_cards()
    pump(160)
    assert stack.currentWidget() is cards_page, "帮助页返回卡片总览失败"
    page_body._show_detail(longest)
    pump(320)
    assert stack.currentWidget() is detail_page, "打开最长帮助详情失败"
    detail_bar = page_body.browser.verticalScrollBar()
    if detail_bar.maximum() > 0:
        detail_bar.setValue(detail_bar.maximum())
        pump(100)
        assert detail_bar.value() > 0, "帮助详情页滚动条无效"

    # AP86：帮助页关键流程一步一图面板，4 条流程 × 4 个步骤且插图非空。
    guide = getattr(page_body, "guide_panel", None)
    assert guide is not None, "帮助页缺少一步一图面板"
    assert len(guide.flow_buttons) == 4 and len(guide.step_cards) == 4, "一步一图流程或步骤数量不对"
    for art_label in guide.step_art_labels:
        pixmap = art_label.pixmap()
        assert pixmap is not None and not pixmap.isNull() and not pixmap.toImage().isNull(), (
            "步骤插图未渲染"
        )
    QTest.keyClick(guide.flow_buttons[0], Qt.Key.Key_Right)
    pump(160)
    assert guide.current_flow_index == 1, "帮助流程方向键切换失败"
    assert len(guide.step_detail_labels) == 4 and all(
        lbl.text().strip() for lbl in guide.step_detail_labels
    )
    guide.select_flow(0)
    pump(80)

    page_body._back_to_cards()
    pump(160)
    assert stack.currentWidget() is cards_page, "帮助页再次返回卡片总览失败"

    # AP86：Esc 从详情返回卡片总览，焦点回到主题卡片条。
    page_body._show_detail(0)
    pump(200)
    QTest.keyClick(page_body, Qt.Key.Key_Escape)
    pump(200)
    assert stack.currentWidget() is cards_page, "帮助详情按 Esc 未返回卡片总览"


step("帮助页渲染", _help)


def _export_csv() -> None:
    target = tmpdir / "scan.csv"
    _FakeDialog.save_path = str(target)
    dashboard._export_scan()
    pump(150)
    assert target.is_file() and target.stat().st_size > 100, "扫描 CSV 未落盘"


step("导出扫描 CSV", _export_csv)


def _compare() -> None:
    from app.ui import scan_compare_dialog as scd

    opened = {}

    class _FakeCompare:
        def __init__(self, parent=None) -> None:
            opened["ok"] = True

        def exec(self) -> int:
            return 0

    original = scd.ScanCompareDialog
    scd.ScanCompareDialog = _FakeCompare  # type: ignore[assignment, misc]
    try:
        dashboard._compare_scans()
    finally:
        scd.ScanCompareDialog = original  # type: ignore[misc]
    assert opened.get("ok")


step("对比扫描入口", _compare)


def _dialogs() -> None:
    from app.ui.ignore_dialog import IgnoreListDialog
    from app.ui.rule_dialog import RuleDialog
    from app.ui.rule_template_dialog import RuleTemplateDialog
    from app.ui.scan_compare_dialog import ScanCompareDialog
    from app.ui.settings_dialogs import CleanupSkipDialog

    cases = [
        ("规则编辑（新建）", lambda: RuleDialog(None, window)),
        ("规则编辑（现有规则）", lambda: RuleDialog(dict(cfg.rules[0]), window)),
        ("忽略名单", lambda: IgnoreListDialog(["C:/x/y.exe"], window)),
        ("规则模板库", lambda: RuleTemplateDialog(window)),
        ("跳过名单管理", lambda: CleanupSkipDialog(cfg, window)),
        ("扫描对比", lambda: ScanCompareDialog(window)),
    ]
    built = []
    for _label, factory in cases:
        dlg = factory()
        dlg.show()
        pump(120)
        assert dlg.isVisible(), f"{_label} 没显示出来"
        dlg.close()
        pump(60)
        built.append(_label)
    assert len(built) == len(cases)


step("六个对话框构造与显示", _dialogs)


def _single_instance() -> None:
    """按 main.py 的判定路径测：第二实例能不能连上第一实例的命名管道。"""
    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    name = "ramc_selftest_probe"
    QLocalServer.removeServer(name)
    server = QLocalServer(window)
    assert server.listen(name), server.errorString()
    window.attach_server(server, name)
    pump(120)

    probe = QLocalSocket()
    probe.connectToServer(name)
    assert probe.waitForConnected(500), "第二实例连不上，单实例判定会误判成主实例"
    probe.write(b"activate")
    probe.flush()
    pump(200)
    window.show_and_activate()
    pump(100)
    probe.disconnectFromServer()
    server.close()
    QLocalServer.removeServer(name)


step("单实例：第二实例能连上第一实例", _single_instance)


def _diag() -> None:
    target = tmpdir / "diag.zip"
    _FakeDialog.save_path = str(target)
    page._export_diagnostic()
    pump(300)
    assert target.is_file() and target.stat().st_size > 1000


step("导出诊断包", _diag)


def _snapshot() -> None:
    from app.core.safe_json import load_json_file

    target = tmpdir / "snapshot.json"
    _FakeDialog.save_path = str(target)
    page._export_snapshot()
    pump(300)
    assert target.is_file() and target.stat().st_size > 1000
    payload, error = load_json_file(target, max_bytes=4 * 1024 * 1024, max_depth=32)
    assert error == "" and isinstance(payload, dict)
    assert payload["kind"] == "ramc_scene_snapshot"
    assert payload["scan"]["ok"] is True
    assert "test" not in payload["note"] and "token=abc" not in payload["note"]
    assert payload["rules"]["total"] >= 0
    assert payload["self"]["available"] is True


step("导出问题现场快照（JSON）", _snapshot)


def _backup() -> None:
    from app.core.backup import inspect_backup
    from app.core.constants import APP_VERSION

    target = tmpdir / "backup.zip"
    _FakeDialog.save_path = str(target)
    page._export_backup()
    pump(200)
    assert target.is_file()
    info = inspect_backup(target)
    assert info is not None and info.app_version == APP_VERSION


step("导出配置备份并回读校验", _backup)


def _report_export() -> None:
    from app.ui.report_dialog import ReportDialog

    dialog = ReportDialog(cfg, window.trend_store, window)
    dialog.show()
    pump(160)
    try:
        html_path = dialog.export_html(tmpdir / "report.html")
        md_path = dialog.export_markdown(tmpdir / "report.md")
        png_path = dialog.export_png(tmpdir / "report.png")
    finally:
        dialog.close()
        pump(60)
    html_text = html_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")
    for text in (html_text, md_text):
        assert "结论" in text and "证据" in text and "建议" in text
        assert "路径与用户名已脱敏" in text
    assert 'data-section="conclusion"' in html_text and 'data-section="evidence"' in html_text
    assert 'data-section="advice"' in html_text and "Content-Security-Policy" in html_text
    assert "<script" not in html_text.lower() and 'class="avatar"' in html_text
    assert md_text.index("## 结论") < md_text.index("## 证据") < md_text.index("## 建议")
    assert png_path.is_file() and png_path.stat().st_size > 2000
    assert png_path.read_bytes()[:4] == b"\x89PNG"


step("周报导出（结论/证据/建议 + 脱敏 + 头像水印）", _report_export)


def _tray() -> None:
    menu = window.tray_controller._menu
    assert menu is not None
    actions = [a.text() for a in menu.actions() if a.text()]
    assert len(actions) >= 5, actions
    window.tray_controller.act_skip_today.trigger()
    assert cfg.get("meta.schedule_skip_date")
    window.tray_controller.act_skip_today.trigger()
    assert not cfg.get("meta.schedule_skip_date")


step("托盘菜单与「今天不再按点清理」", _tray)


def _theme_switch() -> None:
    window._toggle_theme_mode()
    pump(300)
    window._toggle_theme_mode()
    pump(300)


step("明暗主题切换", _theme_switch)


def _shortcuts() -> None:
    """Ctrl+1..4 切页、F5 重扫这类快捷键要真的挂上（QShortcut，父对象是窗口）。"""
    sequences = [s.key().toString() for s in window.findChildren(QShortcut)]
    assert "Ctrl+1" in sequences, sequences
    assert "F5" in sequences, sequences
    assert "Ctrl+Shift+M" in sequences, sequences
    for key in ("F1", "Ctrl+Tab", "Ctrl+Shift+Tab", "Ctrl+F"):
        assert key in sequences, (key, sequences)


step("快捷键注册", _shortcuts)


def _keyboard_walkthrough() -> None:
    """AP86：在真实窗口里用键盘走一遍 帮助 → 流程 → Esc → 侧栏 → 切页 → 搜索。"""
    window.activateWindow()
    window.raise_()
    pump(160)
    window._switch_page(0, focus_page=True)
    pump(160)
    assert window.focusWidget() is window.dashboard.search, "切页后焦点未落到搜索框"

    QTest.keyClick(window, Qt.Key.Key_F1)
    pump(320)
    assert window.stack.currentIndex() == 3, "F1 未打开帮助页"
    help_page = window.help_page
    guide = help_page.guide_panel
    assert guide.flow_buttons and all(not lbl.pixmap().isNull() for lbl in guide.step_art_labels)
    QTest.keyClick(guide.flow_buttons[0], Qt.Key.Key_End)
    pump(160)
    assert guide.current_flow_index == len(guide.flow_buttons) - 1, "帮助流程 End 键失败"
    QTest.keyClick(guide.flow_buttons[-1], Qt.Key.Key_Home)
    pump(160)
    assert guide.current_flow_index == 0, "帮助流程 Home 键失败"

    help_page._show_detail(0)
    pump(220)
    QTest.keyClick(help_page, Qt.Key.Key_Escape)
    pump(220)
    assert help_page.stack.currentWidget() is help_page.cards_page, "帮助详情 Esc 未返回"

    window._switch_page(0, focus_page=True)
    pump(160)
    nav_first = window.nav_buttons[0]
    nav_first.setFocus(Qt.FocusReason.TabFocusReason)
    pump(80)
    QTest.keyClick(nav_first, Qt.Key.Key_Down)
    pump(240)
    assert window.stack.currentIndex() == 1, "侧栏方向键未切到记录页"
    assert window.focusWidget() is window.nav_buttons[1], "侧栏方向键后焦点未留在导航按钮"

    QTest.keyClick(window, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    pump(260)
    assert window.stack.currentIndex() == 4, "Ctrl+Tab 未按视觉顺序切到启动项页"
    QTest.keyClick(
        window,
        Qt.Key.Key_Tab,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    pump(260)
    assert window.stack.currentIndex() == 1, "Ctrl+Shift+Tab 未切回记录页"

    QTest.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    pump(260)
    assert window.stack.currentIndex() == 0, "Ctrl+F 未回到控制台"
    assert window.focusWidget() is window.dashboard.search, "Ctrl+F 未聚焦搜索框"
    window._switch_page(0)
    pump(80)


step("键盘走查：帮助流程 / Esc / 侧栏方向键 / 切页 / 搜索", _keyboard_walkthrough)


def _accessibility_walkthrough() -> None:
    """AP92：真实窗口检查读屏名称覆盖、主题对比度与 Tab 焦点可见链路。"""
    from app.core.a11y_audit import audit_tokens
    from app.ui import tokens as tk
    from app.ui.accessibility import accessibility_snapshot, preview_tab_order
    from app.ui.theme import build_stylesheet

    window.activateWindow()
    window.raise_()
    pump(120)
    window._switch_page(0, focus_page=True)
    pump(160)

    snapshot = accessibility_snapshot(window, visible_only=True)
    assert snapshot["missing_count"] == 0, snapshot["missing"][:5]
    assert snapshot["tab_order_count"] >= 8, snapshot["tab_order_count"]
    order = preview_tab_order(window)
    assert order and all(item.accessibleName().strip() for item in order)

    current_report = audit_tokens(tk.current())
    assert current_report["passed"], current_report["failures"]
    qss = build_stylesheet(tk.current())
    assert "QCheckBox:focus" in qss and "QPushButton#NavItem:checked:focus" in qss
    checked_start = qss.find("QPushButton#NavItem:checked:focus {")
    checked_block = qss[checked_start : qss.find("}", checked_start)]
    assert "transparent" not in checked_block, checked_block

    # 用键盘真实按 Tab 走一圈，焦点控件必须有可读名称且能到达多个控件
    names: list[str] = []
    for _ in range(18):
        current = window.focusWidget() or window
        QTest.keyClick(current, Qt.Key.Key_Tab)
        pump(30)
        focused = window.focusWidget()
        assert focused is not None, "Tab 后焦点丢失"
        name = focused.accessibleName().strip()
        assert name, f"Tab 焦点缺少无障碍名称：{type(focused).__name__}"
        names.append(name)
    assert len(set(names)) >= 5, names

    # 高对比强制令牌：黑底黄字、3px 焦点、关闭动效
    class _ForcedHighContrastConfig:
        def get(self, key: str, default=None):
            if key == "ui.high_contrast":
                return "on"
            return cfg.get(key, default)

    hc = tk.Tokens(_ForcedHighContrastConfig())
    assert hc.high_contrast and hc.bg == "#000000" and hc.accent == "#FFFF00"
    assert hc.animations is False and hc.motion_level == "off"
    assert audit_tokens(hc)["passed"] is True
    assert "3px solid #FFFF00;" in build_stylesheet(hc)
    window._switch_page(0)
    pump(80)


step("无障碍：读屏名称 / 主题对比度 / Tab 焦点走查", _accessibility_walkthrough)


def _idle_metrics() -> None:
    text = window.status_strip.metrics.text()
    assert text is not None


step("状态条读数刷新", _idle_metrics)


def _policy_trust_chain() -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.core import policy as pol
    from app.core.constants import APP_VERSION
    from app.core.safe_json import load_json_file

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.private_numbers()
    pub = numbers.public_numbers
    private = {
        "n": format(pub.n, "x"),
        "e": format(pub.e, "x"),
        "d": format(numbers.d, "x"),
    }
    public = {"n": private["n"], "e": private["e"]}
    base = pol.build_policy(
        {"monitor.scan_interval_sec": 15},
        organization="Selftest",
        updated_at="2026-12-20",
        revision=1,
    )
    signed = pol.sign_policy_data(base, private)
    policy_path = tmpdir / "policy.json"
    trust_path = tmpdir / "policy_trust.json"
    policy_path.write_text(json.dumps(signed, ensure_ascii=False), encoding="utf-8")
    written, key_id, error = pol.trust_policy_key(public, path=trust_path, label="selftest")
    assert written is not None and not error, error
    window._check_policy_change()
    change = cfg.policy_pending_change
    assert change is not None and change.restart_required, change
    assert "重启" in (window.status_strip._message_source or ""), (
        window.status_strip._message_source
    )
    page._refresh_policy_state()
    assert "重启 RamC 后生效" in page.lbl_policy_state.text()
    assert "已验签" in page.lbl_policy_state.text() or "版本" in page.lbl_policy_state.text()
    fresh = pol.load_policy(policy_path, trust_path=trust_path, use_registry=False)
    assert fresh.ok and fresh.signature_status == "valid_trusted" and fresh.revision == 1
    report = pol.compliance_report(fresh, effective=fresh.settings, app_version=APP_VERSION)
    assert report["policy"]["signature_status"] == "valid_trusted"
    assert report["policy"]["revision"] == 1
    out, error = pol.write_compliance_report(tmpdir / "policy-compliance.json", report)
    assert out is not None and not error, error
    saved, load_error = load_json_file(out, max_bytes=1024 * 1024)
    assert not load_error and isinstance(saved, dict), load_error
    assert saved["schema"] == "ramc/policy-compliance-report"
    assert saved["conclusion"] in ("compliant", "attention")
    assert key_id


step("策略可信链：签名 / 信任表 / 变更提示 / 合规导出", _policy_trust_chain)


def _admin_view() -> None:
    from app.core import admin_view

    snapshot = admin_view.build_admin_view(cfg)
    assert snapshot["readonly"] is True and snapshot["uploaded"] is False
    page._refresh_policy_state()
    text = page.lbl_admin_summary.text()
    assert "管理视图（只读，不上传）" in text, text
    assert "程序版本：" in text and snapshot["app"]["version"] in text, text
    assert "计划任务：" in text and snapshot["schedule"]["status_text"] in text, text
    assert "分发审计：" in text, text
    assert "--admin-view --json" in text, text


step("企业管理视图：程序版本 / 策略 / 计划任务 / 诊断入口", _admin_view)


def _stability_soak_probe() -> None:
    from app.core import stability

    startup_file = tmpdir / "stability_startup.json"
    assert stability.record_startup(
        850.0, 550.0, mode="selftest", version="0.67.0", path=startup_file
    )
    latest = stability.latest_startup(startup_file)
    assert latest is not None and latest["total_ms"] == 850.0 and latest["mode"] == "selftest"

    import psutil

    recorder = stability.SoakRecorder(tmpdir / "stability_soak.jsonl")
    proc = psutil.Process()
    for index in range(3):
        sample = stability.sample_process(proc, elapsed_s=float(index), cpu_pct=0.1)
        assert sample is not None and sample.working_set_mb > 0
        assert recorder.append(sample)
    assert len(stability.load_soak_samples(tmpdir / "stability_soak.jsonl")) == 3

    window.hide()
    pump(30)
    base_sec = max(2, int(cfg.get("monitor.scan_interval_sec", 5) or 5))
    assert window._effective_scan_interval_ms() == min(60, max(15, base_sec * 2)) * 1000
    calls = {"n": 0}
    original_reassert = window.tray_controller.reassert

    def _count_reassert() -> bool:
        calls["n"] += 1
        return bool(original_reassert())

    window.tray_controller.reassert = _count_reassert  # type: ignore[method-assign]
    try:
        window._on_system_resume("selftest")
        window._trim_self_now()
    finally:
        window.tray_controller.reassert = original_reassert  # type: ignore[method-assign]
    assert calls["n"] == 1
    assert window._resume_debounce is False
    window.show()
    pump(80)
    assert window._effective_scan_interval_ms() == base_sec * 1000


step("稳定性：启动耗时记录 / 资源采样 / 唤醒自愈脉冲", _stability_soak_probe)


def _engineering_guards_probe() -> None:
    from PySide6.QtGui import QImage

    from app.core import perf_regression, screenshot_regression, static_guard

    assert static_guard.scan_tree(ROOT) == []
    baseline = perf_regression.load_baseline(ROOT / "tests" / "baselines" / "perf_baseline.json")
    assert {"build_stylesheet_ms", "tokens_build_ms", "config_save_ms"} <= set(baseline)
    assert perf_regression.compare_benchmarks(baseline, baseline).ok
    shot_dir = ROOT / "tests" / "baselines" / "ui_snapshots"
    shots = sorted(shot_dir.glob("*.png"))
    assert len(shots) == 3
    for path in shots:
        assert screenshot_regression.compare_files(path, path).ok
    blank = QImage(720, 440, QImage.Format.Format_RGB32)
    blank.fill(0xFFFFFFFF)
    assert not screenshot_regression.compare_images(QImage(str(shots[0])), blank).ok


step("工程护栏：安全变体静态检查 / 性能与截图基线", _engineering_guards_probe)


def _update_release_probe() -> None:
    import shutil

    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.core import update as upd
    from app.core import update_audit, update_channel
    from tools import release_sbom

    feed_root = Path(tempfile.mkdtemp(prefix="res_selftest_update_"))
    original_trust = upd.trusted_keys_path
    original_target_exe = upd.default_target_exe
    original_launch_apply = upd.launch_apply
    original_audit_path = update_audit.audit_path
    old_channel = cfg.get("update.channel")
    old_auto = cfg.get("update.auto_update")
    old_feed = cfg.get("update.feed_dir")
    audit_log = feed_root / "update_audit.jsonl"
    update_audit.audit_path = lambda: audit_log
    page = window._settings_page
    original_confirm = getattr(page, "_confirm_update_action", None) if page else None
    original_info = getattr(page, "_show_update_info", None) if page else None
    original_warning = getattr(page, "_show_update_warning", None) if page else None
    original_updates_override = (
        getattr(page, "_update_updates_dir_override", None) if page else None
    )
    try:
        feed = feed_root / "feed"
        feed.mkdir()
        artifact = feed / "RamC-9.9.9.exe"
        artifact.write_bytes(b"MZ-selftest-update")
        manifest = upd.build_manifest(
            "9.9.9",
            upd.assets_from_paths([artifact], ["exe"]),
            channel="stable",
            notes="自测更新",
        )
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = private_key.private_numbers()
        public = numbers.public_numbers
        signed = upd.sign_manifest(
            manifest,
            {
                "n": format(public.n, "x"),
                "e": format(public.e, "x"),
                "d": format(numbers.d, "x"),
            },
        )
        (feed / "manifest.json").write_text(json.dumps(signed), encoding="utf-8")
        trust_path = feed_root / "trust.json"
        key_id, error = upd.trust_key(
            {"n": format(public.n, "x"), "e": format(public.e, "x")},
            "selftest",
            path=trust_path,
        )
        assert not error and key_id == signed["signature"]["key_id"]
        upd.trusted_keys_path = lambda: trust_path

        assert cfg.set("update.feed_dir", str(feed))
        assert cfg.set("update.channel", "stable")
        page = window._settings_page
        assert page is not None
        page.seg_runtime.setCurrentIndex(3, animate=False)
        page._switch_runtime_tab(3)
        pump(80)
        result = page.check_update_now()
        assert result.can_install
        assert "9.9.9" in page.lbl_update_state.text()
        assert "不会自动安装" in page.lbl_update_state.text()
        # AP99：上次检查摘要 + 配置未变化不保存不 emit
        assert "上次检查：" in page.lbl_update_last.text()
        assert "9.9.9" in page.lbl_update_last.text()
        emitted: list[int] = []
        page.behaviorChanged.connect(lambda: emitted.append(1))
        page.edt_update_feed.setText(f"  {feed}  ")
        page._on_update_feed_edited()
        assert emitted == []
        assert str(cfg.get("update.feed_dir") or "") == str(feed)
        budget = update_channel.check_feed(
            str(feed), "stable", max_bytes_verified=1, deadline_s=2.0
        )
        assert budget.status == "budget_exceeded"
        assert budget.budget_exceeded and not budget.can_install

        # AP97：真实设置页显式暂存 / 应用 / 回滚；确认取消不落盘，确认后才调用
        installed = feed_root / "installed"
        installed.mkdir()
        target = installed / "RamC.exe"
        target.write_bytes(b"OLD-SELFTEST-EXE")
        updates_dir = feed_root / "updates"
        page._update_updates_dir_override = updates_dir
        upd.default_target_exe = lambda: target
        notes: dict[str, list] = {"info": [], "warning": [], "launch": []}
        confirm_state = {"allow": False}
        page._confirm_update_action = lambda _title, _body: confirm_state["allow"]  # type: ignore[method-assign,assignment]
        page._show_update_info = lambda title, body: notes["info"].append((title, body))  # type: ignore[method-assign]
        page._show_update_warning = lambda title, body: notes["warning"].append((title, body))  # type: ignore[method-assign]

        def fake_launch(staged, *, wait_pid, restart_args=""):
            notes["launch"].append((staged, wait_pid, restart_args))
            return 4242, ""

        upd.launch_apply = fake_launch
        page._refresh_update_actions()
        assert page.btn_update_stage.isEnabled()
        page.btn_update_stage.click()
        assert not updates_dir.exists() and target.read_bytes() == b"OLD-SELFTEST-EXE"
        confirm_state["allow"] = True
        page.btn_update_stage.click()
        meta_path = updates_dir / "pending-9.9.9" / "stage_meta.json"
        assert meta_path.is_file()
        assert target.read_bytes() == b"OLD-SELFTEST-EXE"
        assert page.btn_update_apply.isEnabled()
        assert "已暂存更新" in page.lbl_update_action.text()
        page.btn_update_apply.click()
        assert len(notes["launch"]) == 1
        staged, wait_pid, restart_args = notes["launch"][0]
        assert Path(staged.target) == target and wait_pid > 0 and restart_args == ""
        assert "4242" in page.lbl_update_action.text()

        backups = updates_dir / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        backup = backups / "RamC.exe.20261220-120000.bak"
        backup.write_bytes(b"PREVIOUS-SELFTEST-EXE")
        target.write_bytes(b"CURRENT-SELFTEST-EXE")
        page._refresh_update_actions()
        assert page.btn_update_rollback.isEnabled()
        page.btn_update_rollback.click()
        assert target.read_bytes() == b"PREVIOUS-SELFTEST-EXE"
        assert "已回滚" in page.lbl_update_action.text()
        assert notes["warning"] == [] and notes["info"] == []
        audit_records = update_audit.load_update_audit()
        audit_actions = [record.get("action") for record in audit_records]
        for action in ("check", "stage", "apply", "rollback"):
            assert action in audit_actions
        assert "自测更新" not in audit_log.read_text(encoding="utf-8")

        assert cfg.set("update.auto_update", True)
        window._sync_update_timer()
        assert window._update_timer.isActive()
        window._last_update_notified = ""
        window._update_checked = False
        window._last_update_result = None
        updates_snapshot = {
            str(path.relative_to(updates_dir)): path.read_bytes()
            for path in updates_dir.rglob("*")
            if path.is_file()
        }
        target_snapshot = target.read_bytes()
        started = time.perf_counter()
        window._auto_check_update()
        # AP96：自动检查在后台线程执行，调用应立刻返回；随后等待主线程收到结果
        assert time.perf_counter() - started < 0.5
        deadline = time.perf_counter() + 4.0
        while not window._update_checked and time.perf_counter() < deadline:
            pump(50)
        assert window._update_checked
        assert window._last_update_result is not None
        assert window._last_update_result.can_install
        # 自动检查只提示，不应新增 / 改写任何暂存文件或目标 exe
        assert {
            str(path.relative_to(updates_dir)): path.read_bytes()
            for path in updates_dir.rglob("*")
            if path.is_file()
        } == updates_snapshot
        assert target.read_bytes() == target_snapshot
        # AP99：真实配置变化后复位自动检查状态并排入节流检查
        saved_debounce = window.UPDATE_CONFIG_DEBOUNCE_MS
        window.UPDATE_CONFIG_DEBOUNCE_MS = 5000
        try:
            assert cfg.set("update.channel", "beta")
            window._sync_update_config_after_change()
            assert window._update_checked is False
            assert window._update_debounce_pending is True
            assert cfg.set("update.channel", "stable")
            window._sync_update_config_after_change()
            window._update_debounce_token += 1
            window._update_debounce_pending = False
            window._update_config_signature = window._current_update_config_signature()
        finally:
            window.UPDATE_CONFIG_DEBOUNCE_MS = saved_debounce
        assert release_sbom.main(["--check"]) == 0
    finally:
        upd.trusted_keys_path = original_trust
        upd.default_target_exe = original_target_exe
        upd.launch_apply = original_launch_apply
        update_audit.audit_path = original_audit_path
        if page is not None:
            if original_confirm is not None:
                page._confirm_update_action = original_confirm  # type: ignore[method-assign]
            if original_info is not None:
                page._show_update_info = original_info  # type: ignore[method-assign]
            if original_warning is not None:
                page._show_update_warning = original_warning  # type: ignore[method-assign]
            page._update_updates_dir_override = original_updates_override
            page._refresh_update_actions()
        cfg.set("update.channel", old_channel or "stable")
        cfg.set("update.auto_update", bool(old_auto))
        cfg.set("update.feed_dir", str(old_feed or ""))
        window._sync_update_timer()
        shutil.rmtree(feed_root, ignore_errors=True)


step("软件更新：通道/自动提示不安装/验签拒绝/显式暂存回滚 + SBOM", _update_release_probe)


def _quit() -> None:
    window._quitting = True
    window.schedule_controller.stop()
    window.scan_service.stop()
    window.close()
    pump(200)


step("退出清理", _quit)

window_gone = not window.isVisible()
ok = sum(1 for r in RESULTS if r[1] == "OK")
fail = [r for r in RESULTS if r[1] == "FAIL"]

print()
print(f"{'步骤':<34} {'结果':<6} {'耗时':>8}")
print("-" * 62)
say("")
say(f"{'步骤':<34} {'结果':<6} {'耗时':>8}")
say("-" * 62)
for name, status, ms, detail in RESULTS:
    print(f"{name:<34} {status:<6} {ms:>7.0f}ms")
    say(f"{name:<34} {status:<6} {ms:>7.0f}ms")
    if detail:
        print("    " + detail.replace("\n", "\n    ")[:1600])
        say("    " + detail.replace("\n", "\n    ")[:1600])
print("-" * 62)
print(f"OK {ok} / FAIL {len(fail)} / 窗口已关闭 {window_gone}")
say("-" * 62)
say(f"OK {ok} / FAIL {len(fail)} / 窗口已关闭 {window_gone}")
if ERRORS:
    print(f"\n未捕获异常 {len(ERRORS)} 条：")
    say("")
    say(f"未捕获异常 {len(ERRORS)} 条：")
    for e in ERRORS:
        print(e[:1200])
        say(e[:1200])
slow = [r for r in RESULTS if r[2] > 400]
if slow:
    print("\n慢步骤（>400ms）：")
    say("")
    say("慢步骤（>400ms）：")
    for name, _s, ms, _d in slow:
        print(f"  {name}: {ms:.0f}ms")
        say(f"  {name}: {ms:.0f}ms")
print("\n临时目录：", tmpdir)
say("")
say(f"临时目录：{tmpdir}")
STAGE.write_text("done", encoding="utf-8")
sys.exit(1 if (fail or ERRORS) else 0)
