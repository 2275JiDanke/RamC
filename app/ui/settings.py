"""settings.py - 设置页（外观 / 运行 / 规则；子模块在 settings_*.py）。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import autostart, i18n, scene_presets, watchdog
from ..core.config import Config
from ..core.memory import is_admin
from ..core.scanner import ScanTimings
from ..resources import vector
from . import hover_guard, wheel_guard
from . import tokens as tk
from .components import (
    Card,
    Combo,
    ConsoleHeader,
    GlassCard,
    GlassTabMenu,
    Segmented,
    SettingRow,
    Switch,
    divider,
    layout_of,
)
from .settings_appearance import SettingsAppearanceMixin
from .settings_backup import SettingsBackupMixin
from .settings_boot import SettingsBootMixin
from .settings_cleanup import SettingsCleanupMixin
from .settings_dialogs import CleanupSkipDialog
from .settings_discovery import SettingsDiscoveryMixin
from .settings_doctor import SettingsDoctorMixin
from .settings_i18n import SettingsRetranslateMixin
from .settings_layout import SettingsLayoutMixin
from .settings_monitor import SettingsMonitorMixin
from .settings_online import SettingsOnlineMixin
from .settings_policy import admin_summary_text, policy_card_text
from .settings_protocol import SettingsProtocolMixin
from .settings_rules import SettingsRulesMixin
from .settings_scene_confirm import SettingsSceneConfirmMixin
from .settings_schedule import SettingsScheduleMixin
from .settings_search import SettingsSearchMixin
from .settings_update import SettingsUpdateMixin
from .settings_widgets import RuleTable

# 兼容导出：RuleTable / CleanupSkipDialog 已迁到各自模块（v0.25.4），
# 但测试与外部代码可能仍按 `from app.ui.settings import ...` 取用。
__all__ = ["RuleTable", "CleanupSkipDialog", "SettingsPage"]

from .safe_text import escape_qt_text
from .settings_deferred import SettingsDeferredMixin
from .settings_guard import SettingsGuardMixin
from .settings_meta import _SCAN_STAGE_ROWS as _SCAN_STAGE_ROWS
from .settings_meta import _SETTINGS_CARD_ICONS as _SETTINGS_CARD_ICONS
from .settings_meta import RUN_SECTION_ORDER as RUN_SECTION_ORDER
from .settings_meta import RUN_TAB_GROUPS
from .settings_trust import SettingsTrustMixin


def _set_run_at_startup(enabled: bool) -> str:
    """兼容入口：原先的实现留名在此，真正的读写在 `app.core.autostart`。"""
    return autostart.set_autostart(enabled)


class SettingsPage(
    SettingsLayoutMixin,
    SettingsSearchMixin,
    SettingsSceneConfirmMixin,
    SettingsAppearanceMixin,
    SettingsBackupMixin,
    SettingsBootMixin,
    SettingsMonitorMixin,
    SettingsCleanupMixin,
    SettingsScheduleMixin,
    SettingsRulesMixin,
    SettingsDiscoveryMixin,
    SettingsDoctorMixin,
    SettingsProtocolMixin,
    SettingsOnlineMixin,
    SettingsUpdateMixin,
    SettingsRetranslateMixin,
    SettingsDeferredMixin,
    SettingsGuardMixin,
    SettingsTrustMixin,
    QWidget,
):
    themeChanged = Signal()  # 影响外观：重算令牌 + 重建 QSS
    languageApplied = Signal(str)  # 界面语言一键应用（主窗口就地重译界面树）
    behaviorChanged = Signal()  # 影响运行：定时器、托盘、清理策略
    rulesChanged = Signal()
    scanFilterChanged = Signal()  # 忽略名单等只影响扫描过滤、不影响规则表
    adaptiveRequested = Signal(str)  # 自适应默认值：recommended / factory
    scenePrepareRequested = Signal(str)  # AP82：gaming / meeting
    sceneRestoreRequested = Signal()  # AP82：恢复场景前设置
    cleanupSkipChanged = Signal()  # 一键优化跳过名单变化（主窗口刷新预估）
    statusMessage = Signal(str)
    elevateRequested = Signal()  # 请求以管理员身份重启（由主窗口执行）
    guideRequested = Signal()
    backupRestored = Signal()  # 重新显示控制台的首次上手提示
    ecoRestoreRequested = Signal()  # 省内存模式「全部恢复」（由主窗口执行）
    onlineUpdateQuitRequested = Signal()  # 在线更新安装脚本已启动，请求主窗口安全退出
    buildFinished = Signal()  # 分片构建（defer_sections=True）全部完成

    def __init__(
        self,
        config: Config,
        parent: Optional[QWidget] = None,
        *,
        defer_sections: bool = False,
    ) -> None:
        super().__init__(parent)
        self.config = config
        token = tk.current()
        # AP-171 / AP-173：即使单独实例化设置页（测试/工具），滚轮保护与 hover 治理也生效
        _app = QApplication.instance()
        if _app is not None:
            wheel_guard.ensure_installed(_app)
            hover_guard.ensure_installed(_app)
        self._deferred_steps: List[Callable[[], None]] = []
        self._deferred_sections_pending = False
        self._deferred_timer = QTimer(self)
        self._deferred_timer.setSingleShot(True)
        self._deferred_timer.setInterval(0)
        self._deferred_timer.timeout.connect(self._run_deferred_step)

        # 数值框按住箭头连点会连续 valueChanged，逐次写盘等于不断重写整份 JSON。
        # 合并 400 ms 写一次，退出前由 MainWindow._quit() 兜底 save()。
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._flush_save)
        self._last_timings: Optional[ScanTimings] = None
        self._timing_rows: Dict[str, tuple[QLabel, QProgressBar, QLabel]] = {}
        # 规则排序的一步撤销：只保留最近一次顺序，增删规则后旧快照会被校验拒绝。
        self._rule_order_undo_snapshot: Optional[List[str]] = None
        # 场景预设会批量改写多个设置项：登记常用控件，套用后把界面同步回真实值
        self._bound_widgets: Dict[str, Any] = {}
        # beta0.0.7：按标题登记设置卡，简单模式只隐藏高级卡片，不删除控件
        self._cards_by_title: Dict[str, List[Any]] = {}
        self._simple_tab_notices: Dict[str, QLabel] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(26), token.sp(16), token.sp(26), token.sp(14))
        outer.setSpacing(token.sp(14))
        self.header = ConsoleHeader(
            "设置",
            "外观改动先暂存，点击「应用」生效；其它设置即时保存到本地配置",
            icon_name="settings",
            status_text="暂存后应用",
            status_tone="paused",
        )
        outer.addWidget(self.header)

        # 顶部分区导航：v0.65.1 起改为透明行，直接承载 GlassTabMenu 胶囊与右侧
        # 章节提示，去掉原先整条满宽白底卡片，让页面视觉重心落到下方内容。
        # Phase U：分区提示独立成下一行（可换行），胶囊与搜索框在同一行按宽度
        # 自动上下切换；780×640 或 160% 字号下不再把搜索/提示挤成竖条。
        self._section_toolbar = QFrame()
        self._section_toolbar.setObjectName("SettingsNavRow")
        toolbar_outer = QVBoxLayout(self._section_toolbar)
        toolbar_outer.setContentsMargins(0, token.sp(2), 0, 0)
        toolbar_outer.setSpacing(token.sp(6))
        self._toolbar_outer = toolbar_outer
        self._toolbar_row = QHBoxLayout()
        self._toolbar_row.setContentsMargins(0, 0, 0, 0)
        self._toolbar_row.setSpacing(token.sp(12))
        # v0.65.0：GlassTabMenu/LeiBox 磨砂胶囊标签栏；公开 API 与 Segmented 一致
        self.seg_section = GlassTabMenu(
            ["外观", "运行", "规则"], 0, icons=["sliders", "monitor", "edit"]
        )
        self.seg_section.changed.connect(self._switch_section)
        self._toolbar_row.addWidget(self.seg_section)
        self._toolbar_row.addStretch(1)
        toolbar_outer.addLayout(self._toolbar_row)
        self.lbl_section_hint = QLabel("")
        self.lbl_section_hint.setObjectName("Hint")
        self.lbl_section_hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_section_hint.setWordWrap(True)
        toolbar_outer.addWidget(self.lbl_section_hint)
        outer.addWidget(self._section_toolbar)
        self._init_settings_search()
        self._reflow_settings_toolbar(force=True)

        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        outer.addWidget(self.pages, 1)
        self._bodies: List[QVBoxLayout] = []
        self._runtime_bodies: Dict[str, QVBoxLayout] = {}
        self._runtime_tabs: List[str] = []
        self._bodies.append(self._make_section())
        self._build_runtime_section()
        self._bodies.append(self._runtime_bodies["基本"])
        self._bodies.append(self._make_section(capped=False))

        self.body = self._bodies[0]
        self._build_appearance()

        builders: Dict[str, Callable[[], None]] = {
            "常规": self._build_general,
            "监控与告警": self._build_monitor,
            "扫描性能": self._build_scan_performance,
            "清理策略": self._build_cleanup,
            "场景避让": self._build_scene_avoid,
            "定时清理": self._build_schedule,
            "备份": self._build_backup,
            "诊断包": self._build_diagnostics,
            "自检": self._build_doctor,
            "软件更新": self._build_update,
            "关于与信任": self._build_trust_center,
        }
        if defer_sections:
            # 首次可见切页时先亮出「外观」分区，其余分区/规则表按事件循环分片补齐；
            # 每片都在 GUI 线程执行，片间让出事件循环。Phase P：按卡片分片而不是
            # 按页签整组构建，单片耗时压到 ~20-30ms，避免一次切页卡住 100ms+。
            for tab_name, section_names in RUN_TAB_GROUPS:
                names = list(section_names)
                for position, section_name in enumerate(names):

                    def step(
                        tab: str = tab_name,
                        name: str = section_name,
                        last_in_tab: bool = position == len(names) - 1,
                    ) -> None:
                        self._build_runtime_section_step(builders, tab, name, last_in_tab)

                    self._deferred_steps.append(step)
            self._deferred_steps.append(self._build_rules_stage)
            self._deferred_sections_pending = True
            self._translate_subtree(self, set_locale=True)
            self._refresh_section_hint(0)
            self._deferred_timer.start()
            return
        for tab_name, section_names in RUN_TAB_GROUPS:
            self._build_runtime_group(builders, tab_name, list(section_names))
        self._build_rules_stage()
        self._finalize_built_sections(translate_root=True)

    def _build_runtime_section(self) -> None:
        """「运行」分区内部再按用途分页签：基本 / 告警 / 清理 / 维护。"""
        token = tk.current()
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(token.sp(10))
        self._runtime_tabs = [name for name, _ in RUN_TAB_GROUPS]
        wrap_cols = 2 if token.font_scale >= 1.3 else 0
        self.seg_runtime = Segmented(self._runtime_tabs, 0, wrap_columns=wrap_cols)
        self.seg_runtime.changed.connect(self._switch_runtime_tab)
        # v0.65.1：去掉第二层满宽白条，改为紧凑左对齐分段 + 右侧子页摘要。
        bar = QFrame()
        bar.setObjectName("SettingsSubNavRow")
        tab_row = QVBoxLayout(bar) if wrap_cols else QHBoxLayout(bar)
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.setSpacing(token.sp(12) if not wrap_cols else token.sp(6))
        tab_row.addWidget(self.seg_runtime)
        if not wrap_cols:
            tab_row.addStretch(1)
        self.lbl_runtime_hint = QLabel("")
        self.lbl_runtime_hint.setObjectName("Hint")
        self.lbl_runtime_hint.setWordWrap(True)
        self.lbl_runtime_hint.setAlignment(
            (Qt.AlignLeft if wrap_cols else Qt.AlignRight) | Qt.AlignVCenter
        )
        tab_row.addWidget(self.lbl_runtime_hint)
        layout.addWidget(bar)
        self._runtime_stack = QStackedWidget()
        layout.addWidget(self._runtime_stack, 1)
        for name, _sections in RUN_TAB_GROUPS:
            scroll, body = self._make_scroll_panel(capped=True)
            self._runtime_bodies[name] = body
            self._maybe_add_simple_tab_notice(body, name)
            self._runtime_stack.addWidget(scroll)
        self.pages.addWidget(container)
        self._refresh_runtime_hint(0)

    def _switch_runtime_tab(self, index: int) -> None:
        if not 0 <= index < len(self._runtime_tabs):
            return
        self._runtime_stack.setCurrentIndex(index)
        QTimer.singleShot(0, self, self._sync_scroll_hosts)
        self.body = self._runtime_bodies[self._runtime_tabs[index]]
        self._bodies[1] = self.body
        self._refresh_runtime_hint(index)
        if self._runtime_tabs[index] == "维护":
            self._refresh_trust_center()

    def _switch_section(self, index: int) -> None:
        if not 0 <= index < self.pages.count():
            return
        self.pages.setCurrentIndex(index)
        QTimer.singleShot(0, self, self._sync_scroll_hosts)
        if index == 1:
            self.body = self._runtime_bodies[
                self._runtime_tabs[max(0, self.seg_runtime.currentIndex())]
            ]
            self._bodies[1] = self.body
        else:
            self.body = self._bodies[index]
        self._refresh_section_hint(index)
        if index == 1 and self._runtime_tabs[max(0, self.seg_runtime.currentIndex())] == "维护":
            self._refresh_trust_center()
        # 记住停在哪个分区：下次打开设置直接回到「运行」不用每次重新点。
        # 复用 400ms 合并写盘，避免每次切分区都同步 JSON dump+fsync 卡 20ms+；
        # 退出前 closeEvent / MainWindow._quit 会兜底 save()。
        if not self.config.is_managed("ui.settings_section") and self.config.set(
            "ui.settings_section", index, autosave=False
        ):
            self._save_timer.start()

    # ------------------------------------------------------------------
    # 分组容器
    # ------------------------------------------------------------------
    def _card(
        self,
        title: str,
        desc: str = "",
        stretch: int = 0,
        target: Optional[QVBoxLayout] = None,
        icon: Optional[str] = None,
    ) -> Card:
        token = tk.current()
        if icon is None:
            icon = _SETTINGS_CARD_ICONS.get(title)
        card = GlassCard(padding=token.sp(18), spacing=token.sp(8), tone="plain", hover=False)
        # 卡片作为一个语义分组：读屏器进入时先报「企业策略 / 外观…」标题
        card.setAccessibleName(title)
        if desc:
            card.setAccessibleDescription(desc)
        head = QVBoxLayout()
        head.setSpacing(token.sp(3))
        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(8))
        if icon:
            badge = QLabel()
            badge.setObjectName("CardIcon")
            badge.setFixedSize(token.sp(26), token.sp(26))
            badge.setAlignment(Qt.AlignCenter)
            icon_color = token.spot_text if token.flat else token.text_dim
            badge.setPixmap(vector.icon_pixmap(icon, icon_color, token.sp(15), 1.7))
            title_row.addWidget(badge, 0, Qt.AlignVCenter)
        label = QLabel(title)
        label.setTextFormat(Qt.PlainText)
        label.setObjectName("CardTitle")
        label.setProperty("variant", "setting")
        title_row.addWidget(label, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        head.addLayout(title_row)
        if desc:
            sub = QLabel(desc)
            sub.setTextFormat(Qt.PlainText)
            sub.setObjectName("CardDesc")
            sub.setWordWrap(True)
            head.addWidget(sub)
        card.body.addLayout(head)
        card.body.addSpacing(token.sp(4))
        card.body.addWidget(divider())
        card.body.addSpacing(token.sp(4))
        container = self.body if target is None else target
        container.addWidget(card, stretch)
        self._cards_by_title.setdefault(title, []).append(card)
        return card

    # ------------------------------------------------------------------
    # 常规
    # ------------------------------------------------------------------
    def _build_general(self) -> None:
        token = tk.current()
        policy_card = self._card(
            "企业策略",
            "由组织通过 ProgramData 策略文件或组策略只读下发；策略项优先于本机配置，不可在界面修改，也不会写回 config.json",
        )
        self.lbl_policy_state = QLabel("")
        self.lbl_policy_state.setTextFormat(Qt.PlainText)
        self.lbl_policy_state.setObjectName("Hint")
        self.lbl_policy_state.setWordWrap(True)
        self.lbl_policy_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        policy_card.body.addWidget(self.lbl_policy_state)
        self.lbl_policy_detail = QLabel("")
        self.lbl_policy_detail.setTextFormat(Qt.PlainText)
        self.lbl_policy_detail.setObjectName("Hint")
        self.lbl_policy_detail.setWordWrap(True)
        self.lbl_policy_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        policy_card.body.addWidget(self.lbl_policy_detail)
        self.lbl_admin_summary = QLabel("")
        self.lbl_admin_summary.setTextFormat(Qt.PlainText)
        self.lbl_admin_summary.setObjectName("Hint")
        self.lbl_admin_summary.setWordWrap(True)
        self.lbl_admin_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        policy_card.body.addWidget(self.lbl_admin_summary)
        self._refresh_policy_state()

        card = self._card("常规", "窗口行为、开机启动与权限")
        self.sw_tray = self._switch_row(
            card,
            "关闭窗口时驻留到系统托盘",
            "general.minimize_to_tray_on_close",
            "取消后点击关闭按钮会直接退出程序",
        )
        self.sw_start_min = self._switch_row(
            card,
            "开机自启时隐藏主窗口",
            "general.start_minimized",
            "仅开机自动启动生效；手动双击仍显示主窗口",
        )
        self.cmb_boot_delay = Combo()
        self.cmb_boot_delay.setFixedWidth(token.sp(160))
        delay_presets = (
            (0, "不延迟"),
            (30, "30 秒"),
            (60, "1 分钟"),
            (180, "3 分钟"),
            (300, "5 分钟"),
            (600, "10 分钟"),
        )
        for seconds, label in delay_presets:
            self.cmb_boot_delay.addItem(label, seconds)
        current_delay = int(self.config.get("monitor.start_delay_seconds", 0) or 0)
        self._boot_delay_committed = current_delay
        if self.cmb_boot_delay.findData(current_delay) < 0:
            self.cmb_boot_delay.addItem(f"自定义（当前 {current_delay} 秒）", current_delay)
        self.cmb_boot_delay.setCurrentIndex(self.cmb_boot_delay.findData(current_delay))
        self.cmb_boot_delay.setAccessibleName("开机后延迟开始监控")
        self._lock_for_policy(self.cmb_boot_delay, "monitor.start_delay_seconds")
        self.cmb_boot_delay.activated.connect(self._on_boot_delay_changed)
        self.refresh_boot_delay_labels()
        self.spin_boot_delay = self.cmb_boot_delay
        card.body.addWidget(
            SettingRow(
                "开机后延迟开始监控",
                "只对开机自启生效：托盘图标照常出现，扫描与告警等系统忙完再开始；"
                "你主动打开窗口或手动刷新会立刻结束延迟",
                self.cmb_boot_delay,
            )
        )
        card.body.addSpacing(token.sp(2))

        self.sw_tray_icon = self._switch_row(
            card,
            "显示系统托盘图标",
            "general.show_tray_icon",
            "托盘里看不到图标时：Windows 默认把新程序折进「^」里，程序启动后会自动把图标放回托盘",
        )
        self.sw_startup = self._switch_row(
            card,
            "开机自动启动",
            "general.run_at_startup",
            "写入当前用户注册表 Run 项，无需管理员；每次启动会校准为当前版本路径；同时登记「唤醒守护」：睡眠/休眠恢复后若程序曾被系统关闭，会自动拉回托盘",
            on_change=self._on_startup_toggle,
        )
        # Run 项实际登记的命令：升级后旧版本目录被删，这里能直接看出路径失效
        self.lbl_startup_state = QLabel("")
        self.lbl_startup_state.setTextFormat(Qt.PlainText)
        self.lbl_startup_state.setObjectName("Hint")
        self.lbl_startup_state.setWordWrap(True)
        self.lbl_startup_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.body.addWidget(self.lbl_startup_state)
        # 唤醒守护（任务计划）：睡眠/休眠恢复后若程序被系统结束，自动拉回托盘
        self.lbl_watchdog_state = QLabel("")
        self.lbl_watchdog_state.setTextFormat(Qt.PlainText)
        self.lbl_watchdog_state.setObjectName("Hint")
        self.lbl_watchdog_state.setWordWrap(True)
        self.lbl_watchdog_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_watchdog_state.setToolTip(
            "唤醒守护是 Windows 任务计划里的一项（RamC WakeGuard）：\n"
            "订阅系统日志 Kernel-Power 507（退出现代待机）/ 107（从睡眠或休眠恢复），\n"
            "恢复后延迟 6 秒执行「当前 exe --recover」。程序还在时只复核托盘图标并补扫一轮；\n"
            "程序已被系统关闭时静默启动回托盘，不弹窗口。\n"
            "从托盘「退出」属于用户主动退出，守护不会擅自复活；关闭「开机自动启动」会一并移除守护。"
        )
        card.body.addWidget(self.lbl_watchdog_state)
        self._refresh_startup_state()

        # ramc:// 规则包导入链接（v0.58.0）：只写当前用户注册表，显式开关
        # 协议链接行：大字号/长译文下纵向排布，说明文字可换行
        protocol_row = QWidget()
        protocol_layout = QVBoxLayout(protocol_row)
        protocol_layout.setContentsMargins(0, 0, 0, 0)
        protocol_layout.setSpacing(token.sp(6))
        self.lbl_protocol_state = QLabel("")
        self.lbl_protocol_state.setTextFormat(Qt.PlainText)
        self.lbl_protocol_state.setObjectName("Hint")
        self.lbl_protocol_state.setWordWrap(True)
        self.lbl_protocol_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        protocol_layout.addWidget(self.lbl_protocol_state)
        self.btn_protocol = QPushButton("注册链接协议")
        self.btn_protocol.setObjectName("Soft")
        self.btn_protocol.setCursor(Qt.PointingHandCursor)
        self.btn_protocol.setToolTip(
            "把 ramc:// 注册到当前用户：外部链接打开 RamC 的只读规则包预览页，"
            "确认前不会写入规则；不需要管理员权限"
        )
        self.btn_protocol.clicked.connect(self._toggle_protocol)
        protocol_layout.addWidget(self.btn_protocol, 0, Qt.AlignLeft)
        card.body.addWidget(
            SettingRow(
                "ramc:// 规则包链接",
                "控制外部链接能否唤起本程序预览规则包；只支持本地文件路径，不联网下载",
                protocol_row,
            )
        )
        self._refresh_protocol_state()

        admin_row = QWidget()
        admin_layout = QVBoxLayout(admin_row)
        admin_layout.setContentsMargins(0, 0, 0, 0)
        admin_layout.setSpacing(token.sp(6))
        self.lbl_admin = QLabel(
            "当前已是管理员权限，L2 深度清理可用"
            if is_admin()
            else "当前为普通权限，L2 深度清理对其他进程会失败"
        )
        self.lbl_admin.setTextFormat(Qt.PlainText)
        self.lbl_admin.setObjectName("FieldLabel")
        self.lbl_admin.setWordWrap(True)
        admin_layout.addWidget(self.lbl_admin)
        self.btn_elevate = QPushButton("以管理员身份重启")
        self.btn_elevate.setObjectName("Soft")
        self.btn_elevate.setCursor(Qt.PointingHandCursor)
        self.btn_elevate.setEnabled(not is_admin())
        self.btn_elevate.setToolTip("通过 UAC 重新启动程序，之后可对其它进程做 L2 清理")
        self.btn_elevate.clicked.connect(self.elevateRequested.emit)
        admin_layout.addWidget(self.btn_elevate, 0, Qt.AlignLeft)
        card.body.addWidget(
            SettingRow(
                "管理员权限",
                "深度清理（L2）要修改其它进程的工作集，需要管理员权限",
                admin_row,
            )
        )

        # 场景模式预设与通知中心（v0.55.0）
        scene_card = self._card(
            "场景模式与通知中心",
            "一键套用常用行为组合；预设只覆盖告警冷却、静默、扫描间隔与自动清理避让，不改规则、定时时段与保护名单",
        )
        preset_keys = list(scene_presets.PRESET_ORDER)
        preset_labels = ["均衡", "会议 / 专注", "游戏", "省电", "自定义"]
        current_preset = scene_presets.preset_for_config(self.config)
        self.seg_scene_preset = Segmented(
            preset_labels,
            preset_keys.index(current_preset) if current_preset in preset_keys else 4,
            wrap_columns=3,
        )
        self.seg_scene_preset.changed.connect(self._on_scene_preset_requested)
        scene_card.body.addWidget(
            SettingRow(
                "场景模式预设",
                "均衡 = 默认行为；会议 / 专注 = 静默且冷却拉长；游戏 = 静默 + 全屏/会议强避让；"
                "省电 = 扫描放慢、电池时跳过定时清理；自定义 = 不套用预设，保持当前设置",
                self.seg_scene_preset,
            )
        )
        self.lbl_scene_preset = QLabel("")
        self.lbl_scene_preset.setTextFormat(Qt.PlainText)
        self.lbl_scene_preset.setObjectName("Hint")
        self.lbl_scene_preset.setWordWrap(True)
        scene_card.body.addWidget(self.lbl_scene_preset)
        self.sw_notifications = self._switch_row(
            scene_card,
            "启用应用内通知中心",
            "scene.notifications_enabled",
            "告警、场景避让、自动回收与定时清理会记录在控制台标题栏的事件入口；关闭后不再新增记录",
        )
        self._spin_row(
            scene_card, "通知最多保留条数", "scene.max_notifications", 20, 300, " 条", 10
        )
        self._refresh_scene_preset_label()

    # ------------------------------------------------------------------
    # 场景模式预设（v0.55.0）
    # ------------------------------------------------------------------
    def _refresh_scene_preset_label(self) -> None:
        key = scene_presets.preset_for_config(self.config)
        preset = scene_presets.get_preset(key)
        if preset is None:
            self.lbl_scene_preset.setText(
                i18n.tr("当前：自定义 —— 不套用任何预设，上方设置按你的手动调整生效。")
            )
        else:
            self.lbl_scene_preset.setText(
                i18n.tr(
                    "当前：{name} —— {summary}。",
                    name=i18n.tr(preset.name),
                    summary=i18n.tr(preset.summary),
                )
            )

    def _sync_bound_widgets(self) -> None:
        """场景预设批量改写配置后，把已登记的开关 / 数值框同步回界面。"""
        for key, widget in self._bound_widgets.items():
            value = self.config.get(key)
            if hasattr(widget, "setChecked"):
                widget.blockSignals(True)
                try:
                    widget.setChecked(bool(value), animate=False)
                finally:
                    widget.blockSignals(False)
            elif hasattr(widget, "setValue") and isinstance(value, (int, float)):
                widget.blockSignals(True)
                try:
                    widget.setValue(type(widget.value())(value))
                finally:
                    widget.blockSignals(False)

    def _on_scene_preset_changed(self, index: int) -> None:
        keys = list(scene_presets.PRESET_ORDER)
        key = keys[index] if 0 <= index < len(keys) else "custom"
        ok, message = scene_presets.apply_preset(self.config, key)
        if not ok:
            current = scene_presets.preset_for_config(self.config)
            self._rollback_choice("scene.preset", self.seg_scene_preset, keys)
            self.seg_scene_preset.blockSignals(True)
            try:
                self.seg_scene_preset.setCurrentIndex(
                    keys.index(current) if current in keys else 4, animate=False
                )
            except TypeError:
                self.seg_scene_preset.setCurrentIndex(keys.index(current) if current in keys else 4)
            finally:
                self.seg_scene_preset.blockSignals(False)
            self._warn_save_failed("场景预设")
            return
        self._sync_bound_widgets()
        self._refresh_scene_preset_label()
        self.statusMessage.emit(message)
        self.behaviorChanged.emit()

    # ------------------------------------------------------------------
    # Agent 规则
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 控件工厂
    # ------------------------------------------------------------------
    def _lock_for_policy(self, widget, key: str) -> None:
        """受企业策略管理的配置项：禁用控件并说明来源与当前有效值。"""
        widget.setProperty("settingsKey", key)
        if not self.config.is_managed(key):
            return
        origin = self.config.policy_origin(key) or "企业策略"
        widget.setEnabled(False)
        widget.setToolTip(
            escape_qt_text(
                f"由企业策略管理（{origin}），当前有效值：{self.config.get(key)!r}\n"
                "如需修改请联系管理员；移除策略并重启 RamC 后可编辑"
            )
        )

    def _warn_policy_blocked(self, key: str) -> None:
        origin = self.config.policy_origin(key) or "企业策略"
        self.statusMessage.emit(
            f"「{key}」由企业策略管理（{origin}），本地修改已忽略，仍使用策略值 {self.config.get(key)!r}"
        )

    def _refresh_policy_state(self) -> None:
        """刷新「企业策略」卡：未配置 / 已生效 / 文件无效 / 注册表警告 / 待重启。"""
        token = tk.current()
        state_text, color, detail_text = policy_card_text(self.config, token)
        self.lbl_policy_state.setText(state_text)
        self.lbl_policy_state.setStyleSheet(f"font-size: {token.sp(12)}px; color: {color};")
        self.lbl_policy_detail.setText(detail_text)
        self.lbl_admin_summary.setText(admin_summary_text(self.config))

    def _switch_row(
        self, card: Card, title: str, key: str, desc: str = "", on_change=None
    ) -> Switch:
        token = tk.current()
        switch = Switch(bool(self.config.get(key, False)))
        switch.toggled.connect(
            lambda value, k=key, fn=on_change, w=switch: self._on_bool_changed(k, value, fn, w)
        )
        card.body.addWidget(SettingRow(title, desc, switch))
        card.body.addSpacing(token.sp(2))
        self._bound_widgets[key] = switch
        self._lock_for_policy(switch, key)
        return switch

    def _spin_row(
        self,
        card: Card,
        title: str,
        key: str,
        minimum,
        maximum,
        suffix: str,
        step: float = 1,
        is_float: bool = False,
        description: str = "",
    ) -> None:
        token = tk.current()
        value = self.config.get(key, minimum)
        # 两个分支各自配置并连信号：合成一个 union 变量再按 is_float 分支，
        # 类型检查看不到「哪个分支拿到哪个类」，只能靠 assert 硬压。
        if is_float:
            dspin = QDoubleSpinBox()
            dspin.setDecimals(1)
            dspin.setSingleStep(float(step))
            dspin.setRange(float(minimum), float(maximum))
            dspin.setValue(float(value))
            dspin.valueChanged.connect(
                lambda val, k=key, w=dspin: self._on_value_changed(k, val, w)
            )
            dspin.setSuffix(suffix)
            dspin.setFixedWidth(token.sp(122))
            card.body.addWidget(SettingRow(title, description, dspin))
            self._bound_widgets[key] = dspin
            self._lock_for_policy(dspin, key)
        else:
            ispin = QSpinBox()
            ispin.setSingleStep(int(step))
            ispin.setRange(int(minimum), int(maximum))
            ispin.setValue(int(value))
            ispin.valueChanged.connect(
                lambda val, k=key, w=ispin: self._on_value_changed(k, val, w)
            )
            ispin.setSuffix(suffix)
            ispin.setFixedWidth(token.sp(122))
            card.body.addWidget(SettingRow(title, description, ispin))
            self._bound_widgets[key] = ispin
            self._lock_for_policy(ispin, key)
        card.body.addSpacing(token.sp(2))

    # ------------------------------------------------------------------
    # 事件
    # ------------------------------------------------------------------
    def _warn_save_failed(self, what: str = "设置") -> None:
        self.statusMessage.emit(
            f"保存{what}失败：配置未写入磁盘（检查磁盘空间或文件权限），重启后会回退"
        )

    def _set_bool(self, key: str, value: bool, theme: bool = False) -> None:
        if not self.config.set(key, bool(value)):
            self._warn_save_failed()
            return
        if theme:
            self.themeChanged.emit()
        else:
            self.behaviorChanged.emit()

    def _rollback_bool(self, key: str, widget) -> None:
        if widget is None or not hasattr(widget, "setChecked"):
            return
        widget.blockSignals(True)
        try:
            widget.setChecked(bool(self.config.get(key, False)), animate=False)
        finally:
            widget.blockSignals(False)

    def _rollback_choice(self, key: str, widget, options) -> None:
        if widget is None or not options or not hasattr(widget, "setCurrentIndex"):
            return
        try:
            index = list(options).index(str(self.config.get(key, "")))
        except ValueError:
            index = 0
        widget.blockSignals(True)
        try:
            widget.setCurrentIndex(index, animate=False)
        finally:
            widget.blockSignals(False)

    def _on_bool_changed(self, key: str, value: bool, custom, widget=None) -> None:
        if not self.config.set(key, bool(value)):
            self._rollback_bool(key, widget)
            if self.config.is_managed(key):
                self._warn_policy_blocked(key)
            else:
                self._warn_save_failed()
            return
        if custom:
            custom(bool(value))
        if key.startswith("ui."):
            self.themeChanged.emit()
        else:
            self.behaviorChanged.emit()

    def _rollback_number(self, key: str, widget) -> None:
        if widget is None or not hasattr(widget, "setValue"):
            return
        try:
            target = type(widget.value())(self.config.get(key, widget.value()))
        except (TypeError, ValueError, OverflowError):
            return
        widget.blockSignals(True)
        try:
            widget.setValue(target)
        finally:
            widget.blockSignals(False)

    def _on_value_changed(self, key: str, value, widget=None) -> bool:
        # 先只改内存，稍后合并写盘；行为类联动仍然立即生效（不碰磁盘）
        if self.config.is_managed(key) or not self.config.set(key, value, autosave=False):
            self._rollback_number(key, widget)
            if self.config.is_managed(key):
                self._warn_policy_blocked(key)
            else:
                self._warn_save_failed()
            return False
        self._save_timer.start()
        self.behaviorChanged.emit()
        return True

    def _flush_save(self) -> None:
        if not self.config.save():
            self._warn_save_failed()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        self._cancel_update_check()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._flush_save()
        super().closeEvent(event)

    def _on_choice_changed(self, key: str, value: str, widget=None, options=None) -> None:
        """分段控件（枚举档位）写配置；失败时把控件回滚到内存值。"""
        if not self.config.set(key, value):
            self._rollback_choice(key, widget, options)
            if self.config.is_managed(key):
                self._warn_policy_blocked(key)
            else:
                self._warn_save_failed()
            return
        # ui.* 外观项触发换肤（明暗模式、密度），其余走行为联动（0.46.0 审查 R1）。
        if key.startswith("ui."):
            self.themeChanged.emit()
        else:
            self.behaviorChanged.emit()

    def _on_startup_toggle(self, enabled: bool) -> None:
        note = _set_run_at_startup(enabled)
        # 唤醒守护与开机自启绑定：开启时登记任务计划，关闭时移除
        changed = watchdog.sync(enabled)
        if changed:
            note = f"{note}；{changed}"
        self.statusMessage.emit(note)
        self._refresh_startup_state()

    # ------------------------------------------------------------------
    # 外部同步 / 主题
    # ------------------------------------------------------------------
    def apply_theme(self) -> None:
        token = tk.current()
        layout_of(self).setContentsMargins(token.sp(26), token.sp(16), token.sp(26), token.sp(14))
        layout_of(self).setSpacing(token.sp(14))
        self._reflow_settings_toolbar(force=True)
        if hasattr(self, "header"):
            self.header.apply_theme()
        refresh_hero = getattr(self, "_refresh_rule_hero_icon", None)
        if callable(refresh_hero):
            refresh_hero()
        # 卡片 / 开关 / 分段控件的换肤由 ThemeRegistry 遍历触发
        draft = getattr(self, "_appearance_draft", None)
        if draft is None or not draft.has_changes:
            sync_controls = getattr(self, "_sync_appearance_controls_from_config", None)
            if callable(sync_controls):
                sync_controls()
            else:
                self.swatches.set_current(str(self.config.get("ui.accent", token.accent)))
        else:
            self.swatches.set_current(str(self._app_value("ui.accent", token.accent)))
        self.swatches.update()
        self.seg_mode.update()
        self.seg_theme_style.update()
        self.seg_section.update()
        self.seg_density.update()
        self.seg_standby.update()
        self.sld_scale.setFixedWidth(token.sp(280))
        self._sync_font_combos()
        self._sync_rule_table_metrics()
        self._refresh_section_hint(max(0, min(self.pages.count() - 1, self.pages.currentIndex())))
        self._refresh_runtime_hint()
        for name in ("_refresh_appearance_preview", "_update_appearance_apply_bar"):
            callback = getattr(self, name, None)
            if callable(callback):
                callback()
        for widget in self.findChildren(Switch):
            widget.update()
