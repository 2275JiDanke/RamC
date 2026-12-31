"""AP115：仪表盘渲染签名、行级 diff、delegate 操作列与过滤回归。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.core.scanner import AgentStatus, ProcessMatch
from app.ui import tokens as tk


def _status(
    rule_id: str,
    name: str,
    *,
    running: bool = True,
    memory_mb: float = 120.0,
    private_mb: float = 80.0,
    cpu_percent: float = 1.2,
    processes: list[ProcessMatch] | None = None,
) -> AgentStatus:
    procs = processes
    if procs is None and running:
        procs = [
            ProcessMatch(
                pid=1000 + len(rule_id),
                name=f"{rule_id}.exe",
                memory_mb=memory_mb,
                private_mb=private_mb,
                cpu_percent=cpu_percent,
                can_clean=True,
                match_reason=f"进程名 {rule_id}.exe",
            )
        ]
    return AgentStatus(
        rule_id=rule_id,
        name=name,
        vendor="Vendor",
        running=running,
        processes=procs or [],
        total_memory_mb=memory_mb if running else 0.0,
        total_private_mb=private_mb if running else 0.0,
        cpu_percent=cpu_percent if running else 0.0,
    )


def test_set_statuses_skips_rebuild_when_rendered_signature_unchanged(main_window, monkeypatch):
    page = main_window.dashboard
    page.set_statuses([_status("a", "Agent A")])

    rebuilt: list[object] = []
    summarized: list[object] = []
    monkeypatch.setattr(page, "_rebuild", lambda *_args, **_kwargs: rebuilt.append(1))
    monkeypatch.setattr(page, "_update_summary", lambda: summarized.append(1))

    latest = [_status("a", "Agent A")]
    page.set_statuses(latest)
    assert rebuilt == [] and summarized == [], "显示值完全没变时不应重建表格或重算摘要"
    assert page.statuses[0] is latest[0], "statuses 仍要指向最新对象，供清理与右键菜单读取"

    # 小于显示精度的抖动不触发重建；真正改变可见数值才触发
    same_visible = [_status("a", "Agent A")]
    same_visible[0].total_memory_mb += 0.01
    page.set_statuses(same_visible)
    assert rebuilt == []

    page.set_statuses([_status("a", "Agent A", memory_mb=121.0)])
    assert len(rebuilt) == 1 and len(summarized) == 1
    page.set_statuses([_status("a", "Agent A", memory_mb=121.0)])
    assert len(rebuilt) == 1


def test_row_signature_only_resyncs_changed_agent(main_window, monkeypatch):
    page = main_window.dashboard
    page.set_statuses([_status("a", "Agent A"), _status("b", "Agent B", memory_mb=200.0)])

    synced: list[str] = []
    children_synced: list[str] = []
    monkeypatch.setattr(
        page, "_sync_agent", lambda _item, status, _token: synced.append(status.rule_id)
    )
    monkeypatch.setattr(
        page,
        "_sync_children",
        lambda _item, status, _token: children_synced.append(status.rule_id),
    )

    page.set_statuses([_status("a", "Agent A"), _status("b", "Agent B", memory_mb=205.0)])
    assert synced == ["b"], "只有显示值变化的 Agent 才应重新同步文本/提示"
    assert children_synced == ["b"], "未变化 Agent 不应重走子进程 diff"


def _send_mouse_move(widget, pos: QPoint) -> None:
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(pos),
        QPointF(widget.mapToGlobal(pos)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def test_row_action_delegate_click_hover_keyboard_and_accessibility(main_window, qtbot):
    page = main_window.dashboard
    page.set_statuses(
        [
            _status(
                "a",
                "Agent A",
                processes=[
                    ProcessMatch(
                        pid=111,
                        name="a.exe",
                        memory_mb=120.0,
                        private_mb=80.0,
                        can_clean=True,
                        match_reason="进程名 a.exe",
                    )
                ],
            ),
            _status("b", "Agent B", running=False, memory_mb=0.0, private_mb=0.0),
        ]
    )
    main_window.show()
    qtbot.wait(20)
    page.tree.resize(900, 320)
    qtbot.wait(10)

    tree = page.tree
    active = tree.topLevelItem(0)
    inactive = tree.topLevelItem(1)
    assert active is not None and inactive is not None
    assert tree.itemWidget(active, 7) is None, "行内清理按钮应由 delegate 自绘，不再创建持久控件"
    assert tree.itemWidget(inactive, 7) is None

    action_name = str(active.data(7, Qt.AccessibleTextRole) or "")
    action_desc = str(active.data(7, Qt.AccessibleDescriptionRole) or "")
    assert "Agent A" in action_name and "清理" in action_name
    assert "Agent A" in action_desc and active.toolTip(7)
    assert page._action_delegate.action_rule_id(tree.indexFromItem(active, 7)) == "a"
    assert page._action_delegate.action_rule_id(tree.indexFromItem(active, 1)) == ""
    assert page._action_delegate.action_rule_id(tree.indexFromItem(inactive, 7)) == ""
    assert not tree.viewport().grab().isNull(), "delegate 绘制不应抛异常"

    tree.scrollToItem(active)
    cell = tree.visualRect(tree.indexFromItem(active, 7))
    button = page._action_delegate._button_rect(cell, tk.current())
    assert button.width() > 0 and button.height() > 0

    _send_mouse_move(tree.viewport(), button.center())
    assert tree.viewport().cursor().shape() == Qt.PointingHandCursor
    _send_mouse_move(tree.viewport(), QPoint(cell.left() + 2, cell.center().y()))
    assert tree.viewport().cursor().shape() == Qt.ArrowCursor

    emitted: list[list[int]] = []
    page.cleanupPids.connect(emitted.append)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=button.center())
    assert emitted == [[111]]
    emitted.clear()
    QTest.mouseClick(
        tree.viewport(),
        Qt.MouseButton.LeftButton,
        pos=QPoint(cell.left() + 2, cell.center().y()),
    )
    assert emitted == [], "点在按钮矩形外不应触发清理"

    tree.setCurrentItem(active)
    QTest.keyClick(tree, Qt.Key.Key_Return)
    assert emitted == [[111]], "选中运行中的 Agent 行按 Enter 应触发清理"
    emitted.clear()
    tree.setCurrentItem(inactive)
    QTest.keyClick(tree, Qt.Key.Key_Return)
    assert emitted == [], "未运行/无可清理进程的 Agent 不应触发清理"


def test_search_filter_toggles_rows_without_rebuilding(main_window, monkeypatch):
    page = main_window.dashboard
    page.set_statuses(
        [
            _status(
                "a",
                "Alpha Agent",
                processes=[
                    ProcessMatch(
                        pid=111,
                        name="alpha.exe",
                        memory_mb=120.0,
                        private_mb=80.0,
                        can_clean=True,
                        cmdline="alpha --serve",
                    )
                ],
            ),
            _status(
                "b",
                "Beta Agent",
                processes=[
                    ProcessMatch(
                        pid=222,
                        name="beta.exe",
                        memory_mb=80.0,
                        private_mb=40.0,
                        can_clean=True,
                        cmdline="beta --tool-mode",
                    )
                ],
            ),
        ]
    )
    rebuilt: list[object] = []
    monkeypatch.setattr(page, "_rebuild", lambda *_args, **_kwargs: rebuilt.append(1))

    alpha = page.tree.topLevelItem(0)
    beta = page.tree.topLevelItem(1)
    assert alpha is not None and beta is not None

    page.search.setText("tool-mode")
    assert rebuilt == [], "搜索只应重跑过滤，不应触发整表重建"
    assert alpha.isHidden() and not beta.isHidden()
    assert beta.isExpanded(), "仅子进程命中时应自动展开对应 Agent"

    page.search.setText("Alpha")
    assert not alpha.isHidden() and beta.isHidden()
    assert all(not alpha.child(i).isHidden() for i in range(alpha.childCount()))

    page.search.setText("")
    assert not alpha.isHidden() and not beta.isHidden()
    assert all(not alpha.child(i).isHidden() for i in range(alpha.childCount()))
