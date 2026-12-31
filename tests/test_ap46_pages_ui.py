"""v0.63.1 / AP46：记录页与启动项页 Aui clean UI 重建回归测试。

守的是两页重建后的结构契约：
  * 头部使用 ConsoleHeader（标题 + 状态胶囊 + 动作胶囊）；
  * 计数标签是固定 24px 的胶囊，不再被标题行拉成方块；
  * 表格行高、状态胶囊与行内操作按钮对象名保持统一；
  * 切换明暗主题时，头部图标颜色跟着重绘（QIcon 颜色不会自动翻色）。
"""

from __future__ import annotations

from app.core.startup_items import StartupItem, StartupScan
from app.ui import tokens as tk


def _mean_alpha_luminance(icon) -> float:
    image = icon.pixmap(16).toImage()
    total = 0.0
    weight = 0.0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            alpha = color.alpha()
            if alpha <= 0:
                continue
            lum = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
            total += lum * alpha
            weight += alpha
    return total / weight if weight else 0.0


class _StubManager:
    def __init__(self) -> None:
        self.items = [
            StartupItem(
                id="run:on",
                source="run_hkcu",
                source_label="注册表 Run（当前用户）",
                name="EnabledApp",
                command="enabled.exe --tray",
                location="HKCU\\Run",
                enabled=True,
                can_toggle=True,
            ),
            StartupItem(
                id="run:off",
                source="run_hkcu",
                source_label="注册表 Run（当前用户）",
                name="DisabledApp",
                command="disabled.exe",
                location="HKCU\\Run",
                enabled=False,
                can_toggle=True,
                note="已由 RamC 移至禁用区",
            ),
            StartupItem(
                id="task:ro",
                source="task",
                source_label="登录任务（任务计划程序）",
                name="ReadonlyTask",
                command="job.exe",
                location="\\",
                enabled=True,
                can_toggle=False,
                note="状态：Ready · 任务计划程序只读",
            ),
        ]

    def scan(self, include_tasks: bool = True) -> StartupScan:
        return StartupScan(items=list(self.items), warnings=[])

    def restore_all(self, items):  # noqa: ANN001 - 测试桩
        return 0, 0, ["没有可恢复项"]


def test_history_header_and_chip_polish(config, qtbot):
    from app.ui.history import HistoryPage

    config.add_history(
        {
            "ts": 1_700_000_000,
            "scope": "一键优化",
            "freed": 256,
            "pids": 2,
            "cleaned": 2,
            "refaults": 120,
            "level": "L1 + L2",
        }
    )
    page = HistoryPage(config)
    qtbot.addWidget(page)

    assert page.header.title.text() == "记录"
    assert page.header.status_pill.isVisibleTo(page)
    assert page.btn_export.objectName() == "ConsoleIcon"
    assert page.btn_clear.objectName() == "ConsoleIcon"
    # 计数胶囊固定 24px 高，避免被标题行拉高成方块
    assert page.lbl_records_count.height() == page.lbl_records_count.minimumHeight() == 24
    assert page.lbl_records_count.text() == "1 条"
    row = page.tree.topLevelItem(0)
    assert row is not None
    assert row.sizeHint(0).height() == tk.current().sp(40)


def test_history_icons_recolor_with_theme(tmp_path, qtbot):
    from app.core.config import Config
    from app.ui.history import HistoryPage

    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("ui.theme_mode", "dark")
    tk.set_current(tk.Tokens(cfg))
    page = HistoryPage(cfg)
    qtbot.addWidget(page)
    page.apply_theme()
    dark_lum = _mean_alpha_luminance(page.btn_export.icon())

    cfg.set("ui.theme_mode", "light")
    tk.set_current(tk.Tokens(cfg))
    page.apply_theme()
    light_lum = _mean_alpha_luminance(page.btn_export.icon())

    assert dark_lum > 90, f"深色主题下图标应为浅色，实测 {dark_lum:.1f}"
    assert light_lum < 110, f"浅色主题下图标应为深灰，实测 {light_lum:.1f}"
    assert light_lum < dark_lum - 30


def test_startup_header_status_chips_and_row_height(qtbot):
    from app.ui.startup_page import StartupPage

    page = StartupPage(_StubManager())
    qtbot.addWidget(page)
    page.refresh()

    assert page.header.title.text() == "启动项"
    assert page.header.status_pill.isVisibleTo(page)
    assert page.lbl_list_count.text() == "3 项"
    assert page.lbl_list_count.height() == page.lbl_list_count.minimumHeight() == 24
    assert page.tree.topLevelItemCount() == 3
    token = tk.current()
    for index in range(3):
        row = page.tree.topLevelItem(index)
        for column in range(6):
            assert row.sizeHint(column).height() == token.sp(42)

    on_row = page.tree.topLevelItem(0)
    off_row = page.tree.topLevelItem(1)
    ro_row = page.tree.topLevelItem(2)
    assert on_row.text(2) == "已启用" and off_row.text(2) == "已禁用"
    on_status = page.tree.itemWidget(on_row, 2).findChild(type(page.lbl_list_count), "StatusOn")
    off_status = page.tree.itemWidget(off_row, 2).findChild(type(page.lbl_list_count), "StatusOff")
    assert on_status is not None and off_status is not None
    assert on_status.maximumHeight() == token.sp(24)

    from PySide6.QtWidgets import QPushButton

    disable_btn = page.tree.itemWidget(on_row, 5).findChild(QPushButton)
    restore_btn = page.tree.itemWidget(off_row, 5).findChild(QPushButton)
    assert disable_btn is not None and disable_btn.objectName() == "RowPill"
    assert restore_btn is not None and restore_btn.objectName() == "RowPillAccent"
    assert disable_btn.maximumHeight() == token.sp(26)
    assert restore_btn.maximumHeight() == token.sp(26)
    ro_holder = page.tree.itemWidget(ro_row, 5)
    readonly = ro_holder.findChild(type(page.lbl_list_count), "StatusReadonly")
    assert readonly is not None and readonly.text() == "只读"
    # 再次刷新重建行内控件：每次都新建，不复用旧 itemWidget
    page.refresh()
    assert page.tree.topLevelItemCount() == 3


def test_startup_refresh_icon_recolors_with_theme(tmp_path, qtbot):
    from app.core.config import Config
    from app.ui.startup_page import StartupPage

    cfg = Config(str(tmp_path / "config.json"))
    cfg.set("ui.theme_mode", "dark")
    tk.set_current(tk.Tokens(cfg))
    page = StartupPage(_StubManager())
    qtbot.addWidget(page)
    page.apply_theme()
    dark_lum = _mean_alpha_luminance(page.btn_refresh.icon())

    cfg.set("ui.theme_mode", "light")
    tk.set_current(tk.Tokens(cfg))
    page.apply_theme()
    light_lum = _mean_alpha_luminance(page.btn_refresh.icon())

    assert dark_lum > 100, f"深色主题下刷新图标应为明亮主色，实测 {dark_lum:.1f}"
    assert light_lum < 105, f"浅色主题下刷新图标应为较深主色，实测 {light_lum:.1f}"
    assert dark_lum > light_lum + 15, "刷新图标应随深浅主题提亮"
