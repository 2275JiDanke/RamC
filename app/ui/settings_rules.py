"""
settings_rules.py - 设置页「Agent 规则」子页

v0.25.4 从 settings.py 拆出的第三块。这里的代码只管规则表本身：
构建表格、搜索过滤、增删改、拖放与 Ctrl+↑/↓ 排序、模板导入导出。

mixin 不持有页面状态，只声明它从 SettingsPage 需要的属性与两个装配方法，
所以「设置页还剩什么」在 settings.py 里一眼能看完，规则逻辑改坏了也不会
牵动外观与清理策略。对象名与信号契约完全不变。
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.config import Config
from ..core.config.rules_store import ALERT_MB_MAX
from ..core.rule_pack import build_pack, preview_from_source, record_pack_audit, write_pack
from ..core.rule_template_io import export_rules as export_rule_template
from ..core.rule_template_io import load_rules as load_rule_template
from ..core.rule_template_io import prepare_import
from ..resources import vector
from . import tokens as tk
from .components import Card, GlassCard, ModelWheel, Segmented, make_flow_host
from .error_guidance import with_next_step
from .rule_dialog import RuleDialog
from .rule_pack_dialog import RulePackPreviewDialog
from .rule_template_dialog import RuleTemplateDialog
from .rule_tester import RuleTesterDialog
from .rule_wizard import RuleWizardDialog
from .safe_text import escape_qt_text
from .settings_widgets import RulePillDelegate, RuleTable

if TYPE_CHECKING:
    # 只在类型检查时把自己当成 QWidget 子类：QMessageBox.*(self, ...) 的
    # 第一个参数要求 QWidget，运行时仍然只是普通 mixin（基类 object）。
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


def _safe_text(value: Any) -> str:
    return "" if value is None else str(value)


def _safe_str_list(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [_safe_text(item) for item in value if item is not None]
    if isinstance(value, str):
        return [value] if value else []
    return []


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return default


class SettingsRulesMixin(_PageBase):
    """控制台「设置 → 规则」子页的全部行为。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    rules_table: RuleTable
    edt_rule_search: QLineEdit
    lbl_rule_count: QLabel
    btn_rule_undo: QPushButton
    seg_section: Segmented
    rulesChanged: Signal
    statusMessage: Signal
    body: QVBoxLayout
    _rule_order_undo_snapshot: Optional[List[str]]

    def _card(self, title: str, desc: str = "", stretch: int = 0) -> Card:
        raise NotImplementedError

    def _switch_section(self, index: int) -> None:
        raise NotImplementedError

    # ---- 规则页 ----
    def _refresh_rule_hero_icon(self) -> None:
        """主题切换后重绘 hero 图标：图标颜色跟随 on_accent。"""
        icon = getattr(self, "_rule_hero_icon", None)
        if icon is None:
            return
        token = tk.current()
        icon.setFixedSize(token.sp(44), token.sp(44))
        icon.setPixmap(vector.icon_pixmap("shield", token.on_accent, token.sp(22)))

    def _rule_stat(self, parent_layout: QHBoxLayout, caption: str) -> QLabel:
        """顶部概览里的 GlassWell 指标块，返回可写数值的 QLabel。"""
        token = tk.current()
        well = QFrame()
        well.setObjectName("GlassWell")
        well.setMinimumWidth(token.sp(82))
        box = QVBoxLayout(well)
        box.setContentsMargins(token.sp(12), token.sp(7), token.sp(12), token.sp(7))
        box.setSpacing(0)
        value = QLabel("—")
        value.setObjectName("ValueMono")
        value.setFont(token.font(17, 600, mono=True))
        box.addWidget(value)
        label = QLabel(caption)
        label.setTextFormat(Qt.PlainText)
        label.setObjectName("StatLabel")
        box.addWidget(label)
        parent_layout.addWidget(well)
        return value

    @staticmethod
    def _rule_toolbar_sep() -> QFrame:
        sep = QFrame()
        sep.setObjectName("ToolbarDivider")
        sep.setFixedWidth(1)
        sep.setMinimumHeight(20)
        return sep

    def _build_rules(self) -> None:
        token = tk.current()

        # ① 顶部概览 hero：标题 / 说明 / 三枚统计瓦片（启用、自定义、内置）
        hero = GlassCard(padding=token.sp(16), spacing=token.sp(10), tone="hero", hover=False)
        hero.setAccessibleName("应用规则概览")
        hero_row = QHBoxLayout()
        hero_row.setContentsMargins(0, 0, 0, 0)
        hero_row.setSpacing(token.sp(12))
        hero_icon = QLabel()
        hero_icon.setObjectName("RuleHeroIcon")
        hero_icon.setFixedSize(token.sp(44), token.sp(44))
        hero_icon.setAlignment(Qt.AlignCenter)
        hero_icon.setPixmap(vector.icon_pixmap("shield", token.on_accent, token.sp(22)))
        self._rule_hero_icon = hero_icon
        hero_row.addWidget(hero_icon, 0, Qt.AlignVCenter)

        hero_text = QVBoxLayout()
        hero_text.setSpacing(token.sp(3))
        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(8))
        hero_title = QLabel("应用规则")
        hero_title.setObjectName("CardTitle")
        title_row.addWidget(hero_title)
        priority_pill = QLabel("行顺序 = 匹配优先级")
        priority_pill.setObjectName("ChipDim")
        title_row.addWidget(priority_pill)
        title_row.addStretch(1)
        hero_text.addLayout(title_row)
        hero_desc = QLabel("内置规则可禁用不可删除，自定义规则可自由增删改；排在前面的规则先命中。")
        hero_desc.setObjectName("CardDesc")
        hero_desc.setWordWrap(True)
        hero_text.addWidget(hero_desc)
        hero_row.addLayout(hero_text, 1)
        hero.body.addLayout(hero_row)

        # Phase U：三个统计胶囊移到标题/说明下方，避免 160% 字号下
        # 「图标 + 文案 + 统计」并排把卡片最小宽度撑到 750+。
        stats_row = QHBoxLayout()
        stats_row.setSpacing(token.sp(8))
        self.lbl_rule_stat_enabled = self._rule_stat(stats_row, "已启用")
        self.lbl_rule_stat_custom = self._rule_stat(stats_row, "自定义")
        self.lbl_rule_stat_builtin = self._rule_stat(stats_row, "内置")
        stats_row.addStretch(1)
        hero.body.addLayout(stats_row)
        self.body.addWidget(hero)

        # ② 规则表（先建表，动作坞与表卡都引用它）
        self.rules_table = RuleTable()
        self.rules_table.setObjectName("RuleTable")
        self.rules_table.setColumnCount(8)
        self.rules_table.setHorizontalHeaderLabels(
            ["启用", "名称", "厂商", "进程名", "命令行关键字", "子进程", "限值 MB", "来源"]
        )
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.verticalHeader().setDefaultSectionSize(token.sp(42))
        self.rules_table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.rules_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.rules_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.rules_table.setShowGrid(False)
        self.rules_table.setWordWrap(False)
        self.rules_table.setTextElideMode(Qt.ElideRight)
        self.rules_table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.rules_table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.rules_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.rules_table.setMinimumHeight(token.sp(330))
        # 拖放排序：规则多时一条条点「上移」太慢；落盘仍走 reorder_rules 校验
        self.rules_table.setDragDropMode(QAbstractItemView.InternalMove)
        self.rules_table.setDragEnabled(True)
        self.rules_table.setAcceptDrops(True)
        self.rules_table.setDropIndicatorShown(True)
        self.rules_table.setDefaultDropAction(Qt.MoveAction)
        # 覆盖模式（默认开）会把拖放变成「覆盖单元格」而不是「插入整行」
        self.rules_table.setDragDropOverwriteMode(False)
        self.rules_table.rowsReordered.connect(self._on_rows_moved)
        self.rules_table.undoRequested.connect(self._undo_rule_order)
        header = self.rules_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setFixedHeight(token.sp(38))
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Interactive)
        header.setSectionResizeMode(4, QHeaderView.Interactive)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        header.setSectionResizeMode(6, QHeaderView.Interactive)
        header.setSectionResizeMode(7, QHeaderView.Interactive)
        header.setMinimumSectionSize(token.sp(48))
        self.rules_table.setColumnWidth(0, token.sp(54))
        self.rules_table.setColumnWidth(5, token.sp(68))
        for col in (0, 5, 6, 7):
            item = self.rules_table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(Qt.AlignCenter)
        # 限值 / 来源改用自绘胶囊：保留原文本数据，只提升视觉层次
        self.rules_table.setItemDelegateForColumn(6, RulePillDelegate(self.rules_table))
        self.rules_table.setItemDelegateForColumn(7, RulePillDelegate(self.rules_table))
        # 双击「限值 MB」单元格改这一条 Agent 的限值；0 表示跟随设置页的默认限值
        self.rules_table.cellDoubleClicked.connect(self._on_rule_cell_double_clicked)
        self.rules_table.setToolTip(
            "「子进程」勾选后，该 Agent 派生的子进程（渲染器、辅助服务）会并入同一个 Agent；\n"
            "Cursor / Cline 这类会把 node 扩展宿主一并算进来，觉得数字偏大就取消勾选。\n"
            "行顺序即匹配优先级：同一进程被多条规则命中时，排在前面的生效，可用「上移 / 下移」调整。\n"
            "也可以直接拖动整行排序；搜索过滤时请先清空搜索。\n"
            "双击「限值 MB」给单个 Agent 设上限：超过就弹提醒，0 表示跟随设置页默认值。"
        )
        self.lbl_rules_empty = QLabel(
            "没有匹配的规则，清空搜索框后再试。", self.rules_table.viewport()
        )
        self.lbl_rules_empty.setObjectName("Hint")
        self.lbl_rules_empty.setAlignment(Qt.AlignCenter)
        self.lbl_rules_empty.hide()

        # ③ 顶部命令坞（GlassToolbar）：搜索 + 主操作 + 排序 / 导入导出
        dock = QFrame()
        dock.setObjectName("GlassToolbar")
        self.rules_action_dock = dock
        dock_column = QVBoxLayout(dock)
        dock_column.setContentsMargins(token.sp(10), token.sp(10), token.sp(10), token.sp(10))
        dock_column.setSpacing(token.sp(8))

        self.edt_rule_search = QLineEdit()
        self.edt_rule_search.setObjectName("RuleSearch")
        self.edt_rule_search.setPlaceholderText("搜索名称、厂商、进程名或命令行关键字")
        self.edt_rule_search.setClearButtonEnabled(True)
        self.edt_rule_search.setFixedHeight(
            max(int(token.sp(34)), QFontMetrics(token.font(12, 400)).height() + int(token.sp(14)))
        )
        self.edt_rule_search.setMinimumWidth(token.sp(160))
        self.edt_rule_search.setMaximumWidth(int(token.sp(380) * max(1.0, token.font_scale)))
        self.edt_rule_search.setToolTip("按 Esc 清空搜索")
        self.edt_rule_search.addAction(
            vector.icon("search", token.text_faint, token.sp(14)),
            QLineEdit.LeadingPosition,
        )
        self.edt_rule_search.textChanged.connect(self._apply_rule_filter)
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self.edt_rule_search)
        esc.setContext(Qt.WidgetShortcut)
        esc.activated.connect(self.edt_rule_search.clear)

        row = QHBoxLayout()
        row.setSpacing(token.sp(6))
        row.addWidget(self.edt_rule_search, 1)
        self.lbl_rule_count = QLabel()
        self.lbl_rule_count.setTextFormat(Qt.PlainText)
        self.lbl_rule_count.setObjectName("ChipDim")
        row.addWidget(self.lbl_rule_count)
        row.addStretch(1)
        dock_column.addLayout(row)

        btn_template = QPushButton("模板库")
        btn_template.setObjectName("ConsoleGhost")
        btn_template.setCursor(Qt.PointingHandCursor)
        btn_template.setToolTip("从常见本地 AI 工具模板预填规则，再按本机情况修改")
        btn_template.clicked.connect(self._add_rule_from_template)
        self.btn_rule_wizard = QPushButton("建规则向导")
        self.btn_rule_wizard.setObjectName("ConsoleGhost")
        self.btn_rule_wizard.setCursor(Qt.PointingHandCursor)
        self.btn_rule_wizard.setToolTip(
            "三步建规则：选模板或空白 → 填匹配条件（父进程 / 发布者 / 通配符 / MCP）→ 试算与冲突预检"
        )
        self.btn_rule_wizard.clicked.connect(self._open_rule_wizard)
        btn_add = QPushButton("添加应用")
        btn_add.setObjectName("ConsolePrimary")
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.clicked.connect(self._add_rule)
        btn_edit = QPushButton("编辑")
        btn_edit.setObjectName("ConsoleGhost")
        btn_edit.setCursor(Qt.PointingHandCursor)
        btn_edit.clicked.connect(self._edit_rule)
        btn_test = QPushButton("试算匹配")
        btn_test.setObjectName("ConsoleGhost")
        btn_test.setCursor(Qt.PointingHandCursor)
        btn_test.setToolTip("输入一个进程名或命令行，先看会归到哪个 Agent，再决定要不要保存规则")
        btn_test.clicked.connect(self._test_rules)
        # v0.65.0：AuiModelWheel 规则操作轮盘（上一轮遗留）
        self.btn_rule_wheel = QPushButton("操作轮盘")
        self.btn_rule_wheel.setObjectName("ConsoleSecondary")
        self.btn_rule_wheel.setCursor(Qt.PointingHandCursor)
        self.btn_rule_wheel.setToolTip("打开垂直滚轮，集中选择添加、试算、导入导出等规则操作")
        self.btn_rule_wheel.clicked.connect(self._open_rule_action_wheel)
        self.btn_discover_apps = QPushButton("发现本机大内存应用")
        self.btn_discover_apps.setObjectName("ConsoleSecondary")
        self.btn_discover_apps.setCursor(Qt.PointingHandCursor)
        self.btn_discover_apps.setToolTip(
            "只读扫描本机进程与已安装程序，一键添加内置或自定义清理规则"
        )
        self.btn_discover_apps.clicked.connect(self._open_app_discovery)
        btn_del = QPushButton("删除")
        btn_del.setObjectName("Danger")
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.clicked.connect(self._remove_rule)

        # rules.json 外置规则 / 模板 / 规则包：低频文件操作收进两个下拉按钮，
        # 原按钮对象全部保留（隐藏），逻辑、快捷键、测试与提示文案不变。
        btn_reset = QPushButton("恢复内置规则")
        btn_reset.setObjectName("Ghost")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_rules)
        self.btn_export = QPushButton("导出 rules.json")
        self.btn_export.setObjectName("Ghost")
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setToolTip(
            escape_qt_text(i18n.tr("写到 {path}", path=self.config.rules_path))
        )
        self.btn_export.clicked.connect(self._export_rules)
        self.btn_reload = QPushButton("重载 rules.json")
        self.btn_reload.setObjectName("Ghost")
        self.btn_reload.setCursor(Qt.PointingHandCursor)
        self.btn_reload.setToolTip("重新读取文件覆盖层，不重启程序")
        self.btn_reload.clicked.connect(self._reload_rules)
        self.btn_import_template = QPushButton("导入模板")
        self.btn_import_template.setObjectName("Ghost")
        self.btn_import_template.setCursor(Qt.PointingHandCursor)
        self.btn_import_template.setToolTip("从别人分享的模板文件导入规则；不会覆盖内置规则")
        self.btn_import_template.clicked.connect(self._import_rule_template)
        self.btn_export_template = QPushButton("导出模板")
        self.btn_export_template.setObjectName("Ghost")
        self.btn_export_template.setCursor(Qt.PointingHandCursor)
        self.btn_export_template.setToolTip(
            "导出选中规则；未选中时导出全部自定义规则，便于团队复用"
        )
        self.btn_export_template.clicked.connect(self._export_rule_template)
        self.btn_export_pack = QPushButton("导出规则包")
        self.btn_export_pack.setObjectName("Ghost")
        self.btn_export_pack.setCursor(Qt.PointingHandCursor)
        self.btn_export_pack.setToolTip(
            "把全部自定义规则导出为规则包：带包名称 / 版本与 SHA-256 校验，可另行签名"
        )
        self.btn_export_pack.clicked.connect(self._export_rule_pack)
        self.btn_import_pack = QPushButton("导入规则包")
        self.btn_import_pack.setObjectName("Ghost")
        self.btn_import_pack.setCursor(Qt.PointingHandCursor)
        self.btn_import_pack.setToolTip(
            "校验规则包 SHA-256 与可选签名，先预览再确认导入；不会自动热更新"
        )
        self.btn_import_pack.clicked.connect(self._import_rule_pack)

        hidden_host = QWidget(dock)
        hidden_layout = QVBoxLayout(hidden_host)
        for hidden_button in (
            btn_reset,
            self.btn_export,
            self.btn_reload,
            self.btn_import_template,
            self.btn_export_template,
            self.btn_export_pack,
            self.btn_import_pack,
        ):
            hidden_layout.addWidget(hidden_button)
        hidden_host.hide()
        self._rule_add_button = btn_add
        self._rule_edit_button = btn_edit
        self._rule_delete_button = btn_del
        self._rule_test_button = btn_test
        self._rule_template_button = btn_template
        self._rule_reset_button = btn_reset
        self._hidden_rule_actions = hidden_host

        menu_style = "QMenu::item { padding: 6px 18px; }"
        btn_import = QPushButton("导入")
        btn_import.setObjectName("ConsoleSecondary")
        btn_import.setCursor(Qt.PointingHandCursor)
        btn_import.setToolTip("导入模板 / 规则包、重载 rules.json 或恢复内置规则")
        menu_import = QMenu(btn_import)
        menu_import.setStyleSheet(menu_style)
        for label, target in (
            ("导入模板", self.btn_import_template),
            ("导入规则包", self.btn_import_pack),
            ("重载 rules.json", self.btn_reload),
            ("恢复内置规则", btn_reset),
        ):
            action = menu_import.addAction(label)
            action.triggered.connect(lambda _checked=False, t=target: t.click())
        btn_import.setMenu(menu_import)
        btn_export_menu = QPushButton("导出")
        btn_export_menu.setObjectName("ConsoleSecondary")
        btn_export_menu.setCursor(Qt.PointingHandCursor)
        btn_export_menu.setToolTip("导出 rules.json、模板或带校验的规则包")
        menu_export = QMenu(btn_export_menu)
        menu_export.setStyleSheet(menu_style)
        for label, target in (
            ("导出 rules.json", self.btn_export),
            ("导出模板", self.btn_export_template),
            ("导出规则包", self.btn_export_pack),
        ):
            action = menu_export.addAction(label)
            action.triggered.connect(lambda _checked=False, t=target: t.click())
        btn_export_menu.setMenu(menu_export)
        self.btn_rule_import_menu = btn_import
        self.btn_rule_export_menu = btn_export_menu

        # Phase U：规则工具条改成自动折行流式布局。按钮顺序与对象不变，
        # 160% 字号 / 英文长文案下按宽度换行，不再把整页最小宽度撑到 1000+。
        row2 = make_flow_host(
            [
                btn_edit,
                btn_del,
                btn_test,
                btn_template,
                self.btn_rule_wizard,
                self.btn_discover_apps,
            ],
            h_spacing=token.sp(4),
            v_spacing=token.sp(4),
            parent=dock,
        )
        lbl_order = QLabel("优先级")
        lbl_order.setObjectName("Hint")
        self.btn_rule_up = QPushButton("上移")
        self.btn_rule_up.setObjectName("ConsoleGhost")
        self.btn_rule_up.setCursor(Qt.PointingHandCursor)
        self.btn_rule_up.setToolTip("提高该规则的匹配优先级：列表顺序就是先命中谁")
        self.btn_rule_up.clicked.connect(lambda: self._move_rule(-1))
        self.btn_rule_down = QPushButton("下移")
        self.btn_rule_down.setObjectName("ConsoleGhost")
        self.btn_rule_down.setCursor(Qt.PointingHandCursor)
        self.btn_rule_down.setToolTip("降低该规则的匹配优先级")
        self.btn_rule_down.clicked.connect(lambda: self._move_rule(1))
        self.btn_rule_undo = QPushButton("撤销排序")
        self.btn_rule_undo.setObjectName("ConsoleGhost")
        self.btn_rule_undo.setCursor(Qt.PointingHandCursor)
        self.btn_rule_undo.setToolTip("撤销最近一次上移、下移、拖放或 Ctrl+↑/↓ 排序；Ctrl+Z 同效")
        self.btn_rule_undo.setEnabled(False)
        self.btn_rule_undo.clicked.connect(self._undo_rule_order)
        # 优先级标签与三个排序按钮放在独立一行，避免挤进编辑/测试工具条后
        # 被折行拆散（英文/日文下会出现「Priority」孤零零夹在按钮之间）。
        priority_host = make_flow_host(
            [lbl_order, self.btn_rule_up, self.btn_rule_down, self.btn_rule_undo],
            h_spacing=token.sp(4),
            v_spacing=token.sp(4),
            parent=dock,
        )
        # 第一行操作与第二行操作合并进同一折行容器，空间充足时自然排在同一/两行
        primary_host = make_flow_host(
            [btn_add, self.btn_rule_wheel, btn_import, btn_export_menu],
            h_spacing=token.sp(6),
            v_spacing=token.sp(6),
            parent=dock,
        )
        dock_column.addWidget(primary_host)
        dock_column.addWidget(row2)
        dock_column.addWidget(priority_host)
        self.body.addWidget(dock)

        # ④ 表格卡：标题 + 圆角表壳 + 快捷键提示
        table_card = GlassCard(padding=token.sp(14), spacing=token.sp(8), hover=False)
        table_card.setAccessibleName("规则列表")
        table_head = QHBoxLayout()
        table_head.setContentsMargins(0, 0, 0, 0)
        table_head.setSpacing(token.sp(8))
        table_title = QLabel("规则列表")
        table_title.setObjectName("CardTitle")
        table_title.setProperty("variant", "setting")
        table_head.addWidget(table_title)
        table_hint = QLabel("拖拽整行或 Ctrl+↑/↓ 调整匹配优先级")
        table_hint.setObjectName("Hint")
        table_hint.setWordWrap(True)
        table_head.addWidget(table_hint, 1)
        table_card.body.addLayout(table_head)

        table_wrap = QFrame()
        table_wrap.setObjectName("RuleTableWrap")
        wrap_layout = QVBoxLayout(table_wrap)
        wrap_layout.setContentsMargins(1, 1, 1, 1)
        wrap_layout.setSpacing(0)
        wrap_layout.addWidget(self.rules_table)
        table_card.body.addWidget(table_wrap, 1)

        shortcuts = QLabel(
            "拖拽整行排序 · Ctrl+↑/↓ 移动 · Ctrl+Z 撤销 · 双击「限值 MB」改单个应用限值"
        )
        shortcuts.setObjectName("Hint")
        shortcuts.setWordWrap(True)
        table_card.body.addWidget(shortcuts)
        self.body.addWidget(table_card, 1)

        self.lbl_rule_file_error = QLabel("")
        self.lbl_rule_file_error.setTextFormat(Qt.PlainText)
        self.lbl_rule_file_error.setObjectName("Hint")
        self.lbl_rule_file_error.setWordWrap(True)
        self.lbl_rule_file_error.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_rule_file_error.hide()
        self.body.addWidget(self.lbl_rule_file_error)

        # 只连接一次。之前把连接放在 _load_rules 里并靠 disconnect 兜底，
        # 导致第二次起填充表格时旧连接仍然生效：每个 setItem 都触发一次
        # update_rule → 整份配置写盘 + 全量进程重扫（加一条规则 = 18 次写盘）。
        self.rules_table.itemChanged.connect(self._on_rule_item_changed)
        self._load_rules()

    def _make_rule_action_wheel_dialog(self) -> QDialog:
        """构建规则操作轮盘对话框（不调用 exec，便于测试与截图检查）。"""
        token = tk.current()
        dialog = QDialog(self)
        dialog.setObjectName("RuleActionWheelDialog")
        dialog.setWindowTitle(i18n.tr("规则操作轮盘"))
        dialog.setStyleSheet(f"QDialog#RuleActionWheelDialog {{ background: {token.surface}; }}")
        dialog.setMinimumWidth(token.sp(330))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(token.sp(18), token.sp(16), token.sp(18), token.sp(16))
        layout.setSpacing(token.sp(10))
        heading = QLabel(i18n.tr("选择要执行的规则操作"))
        heading.setTextFormat(Qt.PlainText)
        heading.setObjectName("CardTitle")
        heading.setAlignment(Qt.AlignCenter)
        layout.addWidget(heading)

        entries = [
            ("add", "添加应用", self._rule_add_button),
            ("edit", "编辑", self._rule_edit_button),
            ("delete", "删除", self._rule_delete_button),
            ("test", "试算匹配", self._rule_test_button),
            ("template", "模板库", self._rule_template_button),
            ("wizard", "建规则向导", self.btn_rule_wizard),
            ("up", "上移", self.btn_rule_up),
            ("down", "下移", self.btn_rule_down),
            ("undo", "撤销排序", self.btn_rule_undo),
            ("import_template", "导入模板", self.btn_import_template),
            ("import_pack", "导入规则包", self.btn_import_pack),
            ("export_pack", "导出规则包", self.btn_export_pack),
            ("reload", "重载 rules.json", self.btn_reload),
            ("reset", "恢复内置规则", self._rule_reset_button),
        ]
        button_map = {key: button for key, _label, button in entries}
        wheel = ModelWheel([(key, label) for key, label, _button in entries], dialog)
        wheel.setFixedHeight(token.sp(255))
        layout.addWidget(wheel)
        hint = QLabel(i18n.tr("滚轮或拖动选择，点击中间项执行"))
        hint.setTextFormat(Qt.PlainText)
        hint.setObjectName("Hint")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)
        close_btn = QPushButton(i18n.tr("关闭"))
        close_btn.setObjectName("ConsoleSecondary")
        close_btn.setMinimumWidth(token.sp(96))
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(dialog.reject)
        layout.addWidget(close_btn, 0, Qt.AlignHCenter)

        def run_action(key: str) -> None:
            target = button_map.get(key)
            dialog.accept()
            if target is not None and target.isEnabled():
                target.click()

        wheel.activated.connect(run_action)
        dialog.rule_wheel = wheel
        dialog.rule_button_map = button_map
        return dialog

    def _open_rule_action_wheel(self) -> None:
        dialog = self._make_rule_action_wheel_dialog()
        self._rule_wheel_dialog = dialog
        dialog.exec()

    def _load_rules(self) -> None:
        rules: List[Dict[str, Any]] = [rule for rule in self.config.rules if isinstance(rule, dict)]
        token = tk.current()
        # Phase P：整表重建时复用字体/颜色对象，并暂停重绘直到行与列宽都就绪。
        font_name = token.font(13, 600)
        font_vendor = token.font(12)
        font_mono = token.font(12, 400, mono=True)
        color_text = QColor(token.text)
        color_dim = QColor(token.text_dim)
        if self._rule_order_undo_snapshot is not None:
            current = [str(rule.get("id", "")) for rule in rules]
            if set(current) != set(self._rule_order_undo_snapshot) or len(current) != len(
                self._rule_order_undo_snapshot
            ):
                self._clear_rule_undo()
        # 填充期间屏蔽信号：setItem 会让 QTableWidget 发出 itemChanged，
        # 若让它进到 _on_rule_item_changed，就会在重建表格时触发写盘与全局刷新。
        self.rules_table.blockSignals(True)
        self.rules_table.setUpdatesEnabled(False)
        try:
            self.rules_table.setRowCount(0)
            self.rules_table.setRowCount(len(rules))
            for row, rule in enumerate(rules):
                check_item = QTableWidgetItem()
                check_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                check_item.setCheckState(Qt.Checked if rule.get("enabled", True) else Qt.Unchecked)
                check_item.setData(Qt.UserRole, rule.get("id"))
                self.rules_table.setItem(row, 0, check_item)

                name_item = QTableWidgetItem(_safe_text(rule.get("name", "")))
                name_item.setFont(font_name)
                name_item.setForeground(color_text)
                name_item.setToolTip(escape_qt_text(rule.get("name", "")))
                self.rules_table.setItem(row, 1, name_item)

                vendor_item = QTableWidgetItem(_safe_text(rule.get("vendor", "")))
                vendor_item.setFont(font_vendor)
                vendor_item.setForeground(color_dim)
                self.rules_table.setItem(row, 2, vendor_item)

                process_text = ", ".join(_safe_str_list(rule.get("process_names", [])))
                process_item = QTableWidgetItem(process_text)
                process_item.setFont(font_mono)
                process_item.setForeground(color_text)
                process_item.setToolTip(escape_qt_text(process_text))
                self.rules_table.setItem(row, 3, process_item)

                cmdline_text = ", ".join(_safe_str_list(rule.get("cmdline_keywords", [])))
                cmdline_item = QTableWidgetItem(cmdline_text)
                cmdline_item.setFont(font_mono)
                cmdline_item.setForeground(color_dim)
                cmdline_item.setToolTip(escape_qt_text(cmdline_text))
                self.rules_table.setItem(row, 4, cmdline_item)

                # 子进程合并开关：存在规则上（include_children），逐条可关
                children_item = QTableWidgetItem()
                children_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                children_item.setCheckState(
                    Qt.Checked if rule.get("include_children", True) else Qt.Unchecked
                )
                children_item.setData(Qt.UserRole, rule.get("id"))
                children_item.setToolTip("把该 Agent 派生的子进程并入同一条规则")
                self.rules_table.setItem(row, 5, children_item)

                limit_value = _safe_int(rule.get("alert_mb", 0))
                limit_item = QTableWidgetItem(self._fmt_limit(limit_value))
                limit_item.setData(Qt.UserRole, rule.get("id"))
                limit_item.setData(Qt.UserRole + 1, bool(limit_value > 0))
                limit_item.setTextAlignment(Qt.AlignCenter)
                limit_item.setToolTip(
                    "超过这个占用就弹提醒（不看 CPU 是否空闲）；0 = 跟随设置页的默认限值"
                )
                self.rules_table.setItem(row, 6, limit_item)

                source = i18n.tr("内置") if rule.get("builtin") else i18n.tr("自定义")
                source_item = QTableWidgetItem(source)
                source_item.setData(Qt.UserRole + 1, not bool(rule.get("builtin")))
                source_item.setTextAlignment(Qt.AlignCenter)
                self.rules_table.setItem(row, 7, source_item)
            self._sync_rule_table_metrics()
            self._apply_rule_filter()
        finally:
            self.rules_table.blockSignals(False)
            self.rules_table.setUpdatesEnabled(True)
        self._refresh_rule_stats()
        self._refresh_rules_file_state()

    def _sync_rule_table_metrics(self) -> None:
        """按当前字体/语言重算规则表表头、行高与列宽；列宽超出时横向滚动看全。"""
        token = tk.current()
        fm_body = QFontMetrics(token.font(12, 400))
        fm_head = QFontMetrics(token.font(11, 600))
        self.rules_table.verticalHeader().setDefaultSectionSize(
            max(int(token.sp(42)), fm_body.height() + int(token.sp(18)))
        )
        header = self.rules_table.horizontalHeader()
        header.setFixedHeight(max(int(token.sp(38)), fm_head.height() + int(token.sp(16))))
        self.rules_table.resizeColumnsToContents()
        col0 = max(
            int(token.sp(54)),
            QFontMetrics(token.font(11, 500)).horizontalAdvance(i18n.tr("启用"))
            + int(token.sp(30)),
        )
        col5 = max(
            int(token.sp(68)),
            fm_head.horizontalAdvance(i18n.tr("子进程")) + int(token.sp(26)),
        )
        self.rules_table.setColumnWidth(0, col0)
        self.rules_table.setColumnWidth(5, col5)
        headers = [
            i18n.tr(h)
            for h in ("启用", "名称", "厂商", "进程名", "命令行关键字", "子进程", "限值 MB", "来源")
        ]
        # beta0.0.23：不再让「进程名 / 命令行关键字」把右侧限值与来源挤出默认窗口；
        # 内容列按视口剩余宽度分配并设上限，完整文本仍可通过单元格 tooltip 查看。
        minimums = {
            1: 110,
            2: 90,
            3: 140,
            4: 140,
            6: 84,
            7: 82,
        }
        caps = {
            1: 170,
            2: 130,
            3: 200,
            4: 200,
            6: 108,
            7: 108,
        }
        need: Dict[int, int] = {}
        for col, lo in minimums.items():
            need[col] = max(
                int(token.sp(lo)), fm_head.horizontalAdvance(headers[col]) + int(token.sp(40))
            )
        need[6] = min(need[6], int(token.sp(caps[6])))
        need[7] = min(need[7], int(token.sp(caps[7])))
        self.rules_table.setColumnWidth(6, need[6])
        self.rules_table.setColumnWidth(7, need[7])
        viewport_w = int(self.rules_table.viewport().width())
        if viewport_w < 360:
            viewport_w = 900
        fixed_w = col0 + col5 + need[6] + need[7]
        available = max(int(token.sp(360)), viewport_w - fixed_w - int(token.sp(8)))
        weights = {1: 0.26, 2: 0.18, 3: 0.28, 4: 0.28}
        for col, weight in weights.items():
            target = int(available * weight)
            width = max(need[col], min(int(token.sp(caps[col])), target))
            # 可用宽度不足以容纳最小列宽时保留最小值，由横向滚动兜底。
            self.rules_table.setColumnWidth(col, width)

    def _refresh_rule_stats(self) -> None:
        """刷新顶部概览的三枚计数瓦片：已启用 / 自定义 / 内置。"""
        if not hasattr(self, "lbl_rule_stat_enabled"):
            return
        rules = [rule for rule in self.config.rules if isinstance(rule, dict)]
        total = len(rules)
        enabled = sum(1 for rule in rules if rule.get("enabled", True))
        builtin = sum(1 for rule in rules if rule.get("builtin"))
        custom = total - builtin
        self.lbl_rule_stat_enabled.setText(f"{enabled}/{total}")
        self.lbl_rule_stat_custom.setText(str(custom))
        self.lbl_rule_stat_builtin.setText(str(builtin))

    def _refresh_rules_file_state(self) -> None:
        """常驻显示 rules.json 的启动/重载错误，避免坏文件被静默忽略。"""
        if not hasattr(self, "lbl_rule_file_error"):
            return
        error = str(getattr(self.config, "rules_load_error", "") or "")
        if error:
            self.lbl_rule_file_error.setText(
                i18n.tr(
                    "⚠ rules.json 有错误已忽略：{error}。修正后可点「重载 rules.json」。",
                    error=error,
                )
            )
            self.lbl_rule_file_error.show()
        else:
            self.lbl_rule_file_error.clear()
            self.lbl_rule_file_error.hide()

    def _apply_rule_filter(self) -> None:
        """按搜索框隐藏不匹配的规则行；行数统计给「显示 / 总数」。"""
        table = self.rules_table
        query = (
            self.edt_rule_search.text().strip().lower() if hasattr(self, "edt_rule_search") else ""
        )
        total = table.rowCount()
        shown = 0
        for row in range(total):
            if query:
                cells = (table.item(row, column) for column in (1, 2, 3, 4))
                haystack = " ".join(cell.text() if cell else "" for cell in cells).lower()
                match = query in haystack
            else:
                match = True
            table.setRowHidden(row, not match)
            shown += int(match)
        if hasattr(self, "lbl_rule_count"):
            suffix = i18n.tr(" · 无匹配") if query and not shown else ""
            self.lbl_rule_count.setText(
                i18n.tr("{shown} / {total} 条{suffix}", shown=shown, total=total, suffix=suffix)
            )
        if hasattr(self, "lbl_rules_empty"):
            empty = shown == 0
            self.lbl_rules_empty.setVisible(empty)
            if empty:
                vp = self.rules_table.viewport()
                self.lbl_rules_empty.setGeometry(vp.rect().adjusted(12, 48, -12, -12))
                self.lbl_rules_empty.raise_()

    @staticmethod
    def _fmt_limit(value: Any) -> str:
        number = _safe_int(value, 0)
        return i18n.tr("默认") if number <= 0 else str(number)

    def _on_rule_cell_double_clicked(self, row: int, column: int) -> None:
        """第 6 列 = 单个应用限值；别的列双击不进入编辑。"""
        if column != 6:
            return
        item = self.rules_table.item(row, 6)
        rule_id = item.data(Qt.UserRole) if item is not None else None
        if not rule_id:
            return
        rule = self.config.get_rule(str(rule_id)) or {}
        current = _safe_int(rule.get("alert_mb", 0), 0)
        value, ok = QInputDialog.getInt(
            self,
            i18n.tr("单个应用限值"),
            i18n.tr("超过这个占用（MB）就弹提醒；填 0 表示跟随设置页的默认限值："),
            current,
            0,
            ALERT_MB_MAX,
            64,
        )
        if not ok:
            return
        if self.config.update_rule(str(rule_id), {"alert_mb": int(value)}):
            self._load_rules()
            self.rulesChanged.emit()
            value_text = i18n.tr("默认") if value <= 0 else f"{value} MB"
            self.statusMessage.emit(
                i18n.tr(
                    "{name} 的限值已设为 {value}",
                    name=rule.get("name", rule_id),
                    value=value_text,
                )
            )
        else:
            self._notify_rule_error(i18n.tr("「{name}」限值未保存", name=rule.get("name", rule_id)))

    def _on_rule_item_changed(self, item: QTableWidgetItem) -> None:
        # 第 0 列 = 启用，第 5 列 = 是否合并子进程；两者都直接把勾选态写回规则
        if item.column() not in (0, 5):
            return
        rule_id = item.data(Qt.UserRole)
        if not rule_id:
            return
        field = "enabled" if item.column() == 0 else "include_children"
        checked = item.checkState() == Qt.Checked
        if self.config.update_rule(rule_id, {field: checked}):
            if item.column() == 0:
                self._refresh_rule_stats()
            self.rulesChanged.emit()
        else:
            self._notify_rule_error(i18n.tr("规则修改未保存"))
            # 复选框已经变了，但配置没变：重建表格把勾选态还原成真实值
            QTimer.singleShot(0, self, self._load_rules)

    def _notify_rule_error(self, action: str) -> None:
        detail = self.config.last_rule_error or i18n.tr("未知原因")
        self.statusMessage.emit(f"{action}：{i18n.translate_text(str(detail))}")

    def _selected_rule_id(self) -> Optional[str]:
        row = self.rules_table.currentRow()
        if row < 0:
            return None
        item = self.rules_table.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def _add_rule(self) -> None:
        dialog = RuleDialog(parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save_new_rule(dialog.values())

    def _add_rule_from_template(self) -> None:
        picker = RuleTemplateDialog(self)
        if picker.exec() != QDialog.Accepted:
            return
        template = picker.selected_template()
        if template is None:
            return
        # 模板不是静默写入：预填后仍由用户确认，避免把模板里的进程名
        # 当成「本机一定存在」；保存前还能用「试算匹配」核对。
        # 限值是本机偏好而不是匹配条件，模板不携带（对话框里从「跟随默认」起步）。
        prefill = template.to_rule()
        prefill.pop("alert_mb", None)
        dialog = RuleDialog(prefill, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save_new_rule(dialog.values())

    def add_rule_for(self, process_name: str) -> None:
        """从控制台的「未识别」卡片进入：切到规则页并预填进程名。

        只预填进程名，不猜安装路径或命令行关键字：用户看到的是真实进程名，
        剩下的判断留给对话框里的说明，避免一条错误规则把无关进程卷进来。
        """
        self.seg_section.setCurrentIndex(2, animate=False)
        self._switch_section(2)
        stem = Path(process_name).stem or process_name
        suggestion = {
            "name": stem,
            "vendor": "自定义",
            "process_names": [process_name],
            "enabled": True,
            "include_children": True,
        }
        dialog = RuleDialog(suggestion, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save_new_rule(dialog.values())

    def _confirm_conflicts(self, values: Dict[str, Any], ignore_id: str = "") -> bool:
        """保存前预检：与已有规则抢归属时先问一句，避免新规则悄悄失效。"""
        from ..core.rule_conflict import find_conflicts, format_conflicts

        conflicts = find_conflicts(values, list(self.config.rules), ignore_id=ignore_id)
        if not conflicts:
            return True
        answer = QMessageBox.question(
            self,
            "规则可能重叠",
            escape_qt_text(format_conflicts(conflicts)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _open_rule_wizard(self) -> None:
        dialog = RuleWizardDialog(list(self.config.rules), parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save_new_rule(dialog.values())

    def _save_new_rule(self, values: Dict[str, Any]) -> None:
        """两条添加入口（空白新建 / 未识别预填）共用同一套落盘与提示。"""
        if not self._confirm_conflicts(values):
            return
        # 用纳秒做 id：同一毫秒里连点两次「添加」会撞 id，add_rule 会静默返回 False
        values["id"] = f"custom_{time.time_ns() // 1000}"
        if not self.config.add_rule(values):
            self._notify_rule_error(i18n.tr("添加失败"))
            return
        self._load_rules()
        self.rulesChanged.emit()
        self.statusMessage.emit(f"已添加规则「{values.get('name')}」")

    def _test_rules(self) -> None:
        RuleTesterDialog(list(self.config.rules), parent=self).exec()

    def _edit_rule(self) -> None:
        rule_id = self._selected_rule_id()
        if not rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则。")
            return
        rule = self.config.get_rule(rule_id)
        if not rule:
            QMessageBox.information(self, "提示", "请先选择一条规则。")
            return
        dialog = RuleDialog(rule=rule, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        submitted = dialog.values()
        submitted["enabled"] = dialog.chk_enabled.isChecked()

        def _norm_list(value: Any) -> List[str]:
            return [item.strip().lower() for item in _safe_str_list(value) if item.strip()]

        baseline = {
            "name": _safe_text(rule.get("name", "")).strip(),
            "vendor": _safe_text(rule.get("vendor", "")).strip() or i18n.tr("自定义"),
            "process_names": _norm_list(rule.get("process_names", [])),
            "parent_names": _norm_list(rule.get("parent_names", [])),
            "publishers": _norm_list(rule.get("publishers", [])),
            "exe_keywords": _norm_list(rule.get("exe_keywords", [])),
            "cmdline_keywords": _norm_list(rule.get("cmdline_keywords", [])),
            "cmdline_patterns": _norm_list(rule.get("cmdline_patterns", [])),
            "exclude_keywords": _norm_list(rule.get("exclude_keywords", [])),
            "mcp": bool(rule.get("mcp", False)),
            "enabled": bool(rule.get("enabled", True)),
            "include_children": bool(rule.get("include_children", True)),
            "alert_mb": _safe_int(rule.get("alert_mb", 0), 0),
            "category": str(rule.get("category", "agent") or "agent"),
            "priority": _safe_int(rule.get("priority", 0), 0),
            "auto_trim": bool(rule.get("auto_trim", False)),
            "trim_skip_foreground": bool(rule.get("trim_skip_foreground", True)),
            "trim_idle_sustain_sec": _safe_int(rule.get("trim_idle_sustain_sec", 60), 60),
        }
        # 只提交实际改动的字段：rules.json 覆盖的字段不动就不会被 update_rule 拒绝。
        changes = {key: value for key, value in submitted.items() if value != baseline.get(key)}
        if not changes:
            self.statusMessage.emit(i18n.tr("规则未修改任何字段"))
            return
        candidate = {**rule, **changes}
        if not self._confirm_conflicts(candidate, ignore_id=rule_id):
            return
        if self.config.update_rule(rule_id, changes):
            self._load_rules()
            self.rulesChanged.emit()
        else:
            self._notify_rule_error(i18n.tr("保存规则失败"))

    def _remember_rule_order(self, ordered_ids: List[str]) -> None:
        """记下排序前的完整 id 顺序，供「撤销排序」一步回退。"""
        self._rule_order_undo_snapshot = list(ordered_ids)
        self.btn_rule_undo.setEnabled(bool(self._rule_order_undo_snapshot))

    def _clear_rule_undo(self) -> None:
        self._rule_order_undo_snapshot = None
        self.btn_rule_undo.setEnabled(False)

    def _undo_rule_order(self) -> None:
        """恢复最近一次排序前的顺序；增删规则后旧快照直接失效。"""
        if not self._rule_order_undo_snapshot:
            return
        current = [str(rule.get("id", "")) for rule in self.config.rules]
        snapshot = list(self._rule_order_undo_snapshot)
        if len(current) != len(snapshot) or set(current) != set(snapshot):
            self._clear_rule_undo()
            self.statusMessage.emit("规则已增删，旧的排序快照失效；请重新调整顺序")
            return
        selected = self._selected_rule_id()
        if not self.config.reorder_rules(snapshot):
            if self.config.last_rule_error:
                self._notify_rule_error(i18n.tr("撤销失败"))
                return
            self._clear_rule_undo()
            self.statusMessage.emit("撤销失败：规则顺序已被其他改动覆盖")
            return
        self._clear_rule_undo()
        self._load_rules()
        if selected:
            self._select_rule(selected)
        self.rulesChanged.emit()
        self.statusMessage.emit("已撤销最近一次排序，规则顺序与优先级已恢复")

    def _move_rule(self, delta: int) -> None:
        """上移 / 下移选中规则；顺序写进配置，扫描立即按新顺序匹配。"""
        rule_id = self._selected_rule_id()
        if not rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则。")
            return
        rule = self.config.get_rule(rule_id)
        name = rule.get("name", rule_id) if rule else rule_id
        before = [str(item.get("id", "")) for item in self.config.rules]
        if not self.config.move_rule(rule_id, delta):
            if self.config.last_rule_error:
                self._notify_rule_error(i18n.tr("移动失败"))
                return
            edge = "已经在最前" if delta < 0 else "已经在最后"
            self.statusMessage.emit(f"「{name}」{edge}，无法继续移动")
            return
        self._remember_rule_order(before)
        self._load_rules()
        self._select_rule(rule_id)
        self.rulesChanged.emit()
        position = next(
            (
                pos
                for pos, item in enumerate(self.config.rules, start=1)
                if item.get("id") == rule_id
            ),
            0,
        )
        action = "上移" if delta < 0 else "下移"
        self.statusMessage.emit(f"「{name}」已{action}到第 {position} 位，优先级随之生效")

    def _on_rows_moved(self, *_args: object) -> None:
        """拖放结束后按表格当前行顺序重排配置；只接受完整覆盖全部规则。"""
        before = [str(rule.get("id", "")) for rule in self.config.rules]
        ids: List[str] = []
        searching = bool(self.edt_rule_search.text().strip())
        for row in range(self.rules_table.rowCount()):
            item = self.rules_table.item(row, 0)
            value = item.data(Qt.UserRole) if item else None
            if not value:
                ids = []
                break
            ids.append(str(value))
        if searching or not ids or not self.config.reorder_rules(ids):
            # 搜索过滤时表格里只有一部分行，拖动会丢掉隐藏规则：
            # 配置拒绝后把表格按真实顺序重建，不能把界面顺序留在假状态。
            if self.config.last_rule_error:
                self._notify_rule_error(i18n.tr("排序未保存"))
            else:
                self.statusMessage.emit(
                    "搜索过滤时不能拖动排序，也不能用 Ctrl+↑/↓ 调整；请先清空搜索再试"
                )
            QTimer.singleShot(0, self, self._load_rules)
            return
        if ids != before:
            self._remember_rule_order(before)
        position = self.rules_table.currentRow() + 1
        self.statusMessage.emit(f"规则顺序已保存，当前选中第 {position} 位")
        self.rulesChanged.emit()

    def _select_rule(self, rule_id: str) -> None:
        """重建表格后把选中行找回，避免用户连续点两次「上移」时选中丢失。"""
        for row in range(self.rules_table.rowCount()):
            item = self.rules_table.item(row, 0)
            if item and item.data(Qt.UserRole) == rule_id:
                self.rules_table.selectRow(row)
                return

    def _remove_rule(self) -> None:
        rule_id = self._selected_rule_id()
        if not rule_id:
            QMessageBox.information(self, "提示", "请先选择一条规则。")
            return
        rule = self.config.get_rule(rule_id)
        if not rule:
            QMessageBox.information(self, "提示", "请先选择一条规则。")
            return
        if rule.get("builtin"):
            QMessageBox.information(self, "提示", "内置规则不允许删除，可取消勾选将其禁用。")
            return
        if (
            QMessageBox.question(
                self, "确认删除", escape_qt_text(f"确定删除规则「{rule.get('name')}」？")
            )
            != QMessageBox.Yes
        ):
            return
        if self.config.remove_rule(rule_id):
            self._load_rules()
            self.rulesChanged.emit()
        else:
            self._notify_rule_error(i18n.tr("删除失败"))

    def _reset_rules(self) -> None:
        if (
            QMessageBox.question(
                self,
                "恢复内置规则",
                "将把内置规则恢复为默认配置并重新启用；自定义规则会保留。确定继续？",
            )
            != QMessageBox.Yes
        ):
            return
        if not self.config.reset_rules():
            self._notify_rule_error(i18n.tr("恢复内置规则失败"))
            return
        self._load_rules()
        self.rulesChanged.emit()

    def _export_rules(self) -> None:
        target = self.config.rules_path
        if target.exists():
            answer = QMessageBox.question(
                self,
                "覆盖 rules.json",
                escape_qt_text(
                    f"{target} 已存在。\n继续会覆盖当前文件（可能包含你手写的字段级覆盖），"
                    f"覆盖前会先备份为 {target.name}.bak。\n确定继续？"
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.statusMessage.emit("已取消导出 rules.json")
                return
            backup = target.with_name(target.name + ".bak")
            try:
                shutil.copy2(target, backup)
            except OSError as exc:
                self.statusMessage.emit(f"导出已取消：备份 {backup.name} 失败（{exc}）")
                return
        exported = self.config.export_rules(str(target))
        if exported is None:
            self.statusMessage.emit("导出规则失败，详见日志")
            return
        self.statusMessage.emit(f"已导出 {len(self.config.rules)} 条规则到 {exported}")

    def _export_rule_template(self) -> None:
        """导出模板：优先导出当前选中行，否则导出全部自定义规则。"""
        selected_id = self._selected_rule_id()
        if selected_id:
            rule = self.config.get_rule(selected_id)
            rules = [rule] if rule else []
            raw_name = str((rule or {}).get("name", "规则"))
            safe_name = (
                "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in raw_name).strip() or "规则"
            )
            default_name = f"RamC-{safe_name}-模板.json"
        else:
            rules = [r for r in self.config.rules if not r.get("builtin")]
            default_name = "RamC-自定义规则模板.json"
        if not rules:
            QMessageBox.information(
                self,
                "没有可导出的规则",
                "请先在表里选中一条规则，或先添加自定义规则。",
            )
            return
        target, _filter = QFileDialog.getSaveFileName(
            self,
            "导出规则模板",
            str(Path.home() / default_name),
            "规则模板 (*.json)",
        )
        if not target:
            return
        saved, error = export_rule_template(rules, Path(target))
        if saved is None:
            QMessageBox.warning(
                self,
                "导出失败",
                with_next_step(escape_qt_text(f"写文件失败：{error}"), "export_failed"),
            )
            return
        self.statusMessage.emit(f"已导出 {len(rules)} 条规则模板到 {saved}")

    def _import_rule_template(self) -> None:
        """导入模板：先校验去重，再让用户确认，最后批量写盘一次。"""
        source, _filter = QFileDialog.getOpenFileName(
            self, "导入规则模板", str(Path.home()), "规则模板 (*.json)"
        )
        if not source:
            return
        imported, error = load_rule_template(Path(source))
        if error:
            QMessageBox.warning(
                self, "无法导入", with_next_step(escape_qt_text(error), "import_failed")
            )
            return
        fresh, skipped = prepare_import(self.config.rules, imported)
        if not fresh:
            QMessageBox.information(
                self,
                "没有新规则",
                escape_qt_text(f"{len(imported)} 条规则都与现有条件重复，未做修改。"),
            )
            return
        preview = "\n".join(f"· {rule['name']}" for rule in fresh[:8])
        if len(fresh) > 8:
            preview += f"\n… 另有 {len(fresh) - 8} 条"
        detail = f"将导入 {len(fresh)} 条规则：\n\n{preview}"
        if skipped:
            detail += f"\n\n已跳过 {skipped} 条重复或无效规则。"
        detail += "\n\n导入会生成新的规则 id，不会覆盖内置规则。"
        if QMessageBox.question(self, "确认导入", escape_qt_text(detail)) != QMessageBox.Yes:
            return
        added = self.config.add_rules(fresh)
        if not added:
            QMessageBox.warning(
                self, "导入失败", with_next_step("写入配置失败，详见日志。", "save_failed")
            )
            return
        self._load_rules()
        self.rulesChanged.emit()
        tail = f"，跳过 {skipped} 条重复或无效规则" if skipped else ""
        self.statusMessage.emit(f"已导入 {added} 条规则{tail}")

    def _export_rule_pack(self) -> None:
        """把全部自定义规则导出为带版本与 SHA-256 的规则包（未签名）。"""
        rules = [r for r in self.config.rules if not r.get("builtin")]
        if not rules:
            QMessageBox.information(
                self, "没有可导出的规则", "请先添加至少一条自定义规则，再导出规则包。"
            )
            return
        target, _filter = QFileDialog.getSaveFileName(
            self,
            "导出规则包",
            str(Path.home() / "RamC-自定义规则包.json"),
            "规则包 (*.json)",
        )
        if not target:
            return
        try:
            pack = build_pack(
                rules,
                name="RamC 自定义规则包",
                version="1.0.0",
                description="由 RamC 导出的自定义规则包",
            )
        except ValueError as exc:
            QMessageBox.warning(
                self, "导出失败", with_next_step(escape_qt_text(str(exc)), "export_failed")
            )
            return
        saved, error = write_pack(pack, Path(target))
        if saved is None:
            QMessageBox.warning(
                self,
                "导出失败",
                with_next_step(escape_qt_text(f"写文件失败：{error}"), "export_failed"),
            )
            return
        self.statusMessage.emit(f"已导出 {len(pack['rules'])} 条规则包到 {saved}")

    def _import_rule_pack(self) -> None:
        source, _filter = QFileDialog.getOpenFileName(
            self, "导入规则包", str(Path.home()), "规则包 (*.json)"
        )
        if not source:
            return
        self.import_rule_pack_from_source(source)

    def import_rule_pack_from_source(self, source: str) -> bool:
        """规则包 / ramc:// 链接统一入口：先校验预览，确认后才写入。"""
        preview = preview_from_source(source, self.config.rules)
        if not preview.ok:
            record_pack_audit(
                preview,
                action="import",
                applied=False,
                added=0,
                error=preview.error,
                actor="ui",
                source=source,
            )
            QMessageBox.warning(
                self,
                "规则包不可用",
                with_next_step(
                    escape_qt_text(preview.error or "规则包校验失败"), "rulepack_invalid"
                ),
            )
            self.statusMessage.emit(f"规则包未导入：{preview.error}")
            return False
        if not preview.fresh:
            record_pack_audit(
                preview,
                action="import_cancelled",
                applied=False,
                added=0,
                error="没有新规则",
                actor="ui",
                source=source,
            )
            QMessageBox.information(
                self,
                "没有新规则",
                escape_qt_text(
                    f"规则包共 {len(preview.rules)} 条规则，都与现有条件重复或无效，未做修改。"
                ),
            )
            return False
        dialog = RulePackPreviewDialog(preview, self)
        if dialog.exec() != QDialog.Accepted:
            record_pack_audit(
                preview,
                action="import_cancelled",
                applied=False,
                added=0,
                error="用户取消",
                actor="ui",
                source=source,
            )
            self.statusMessage.emit("已取消导入规则包")
            return False
        added = self.config.add_rules(preview.fresh)
        if not added:
            record_pack_audit(
                preview,
                action="import",
                applied=False,
                added=0,
                error="写入配置失败，详见日志。",
                actor="ui",
                source=source,
            )
            QMessageBox.warning(
                self, "导入失败", with_next_step("写入配置失败，详见日志。", "save_failed")
            )
            return False
        record_pack_audit(
            preview,
            action="import",
            applied=True,
            added=added,
            actor="ui",
            source=source,
        )
        self._load_rules()
        self.rulesChanged.emit()
        if preview.signature_status == "valid_trusted":
            sign_note = "（签名已验证）"
        elif preview.signature_status == "valid_untrusted":
            sign_note = "（签名有效但公钥未受信任）"
        else:
            sign_note = "（未签名规则包）"
        self.statusMessage.emit(
            f"已导入 {added} 条规则{sign_note}，跳过 {preview.skipped} 条；规则包不会自动热更新"
        )
        return True

    def _reload_rules(self) -> None:
        path = Path(self.config.rules_path)
        if not path.exists():
            self.statusMessage.emit(f"没有找到 {path.name}，可以先点「导出 rules.json」再改")
            return
        error = self.config.reload_rules_file()
        self._load_rules()
        self.rulesChanged.emit()
        if error:
            # 坏文件会被整份忽略，此时说「已重载 N 条」等于骗用户
            self.statusMessage.emit(f"{path.name} 有错误已忽略：{error}")
            return
        self.statusMessage.emit(f"已重载 {path.name}：当前 {len(self.config.rules)} 条规则")
