
"""
settings.py - 设置页

分三个子页：外观 / 运行（常规·监控·清理）/ Agent 规则。
单页原先接近 1000 行、滚动条要拖两屏才能找到「清理策略」，拆页后每页只
保留同类项；控件属性名与信号契约不变，主窗口与测试不需要跟着改。

外观组是本版重点：明暗模式、主色、界面字体、等宽字体、字号缩放、界面密度、
界面动效全部可视化调节，改动即时生效（不需要重启）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import autostart, i18n, scene_presets, url_protocol, watchdog
from ..core.config import Config
from ..core.memory import is_admin
from ..core.scanner import ScanTimings
from ..resources import vector
from . import tokens as tk
from .components import (
    Card,
    ConsoleBackdrop,
    ConsoleHeader,
    GlassCard,
    GlassTabMenu,
    Segmented,
    SettingRow,
    Switch,
    divider,
    install_glass_scrollbar,
    layout_of,
)
from .settings_appearance import SettingsAppearanceMixin
from .settings_backup import SettingsBackupMixin
from .settings_cleanup import SettingsCleanupMixin
from .settings_dialogs import CleanupSkipDialog
from .settings_doctor import SettingsDoctorMixin
from .settings_i18n import SettingsRetranslateMixin
from .settings_monitor import SettingsMonitorMixin
from .settings_online import SettingsOnlineMixin
from .settings_policy import admin_summary_text, policy_card_text
from .settings_rules import SettingsRulesMixin
from .settings_schedule import SettingsScheduleMixin
from .settings_update import SettingsUpdateMixin
from .settings_widgets import RuleTable

# 兼容导出：RuleTable / CleanupSkipDialog 已迁到各自模块（v0.25.4），
# 但测试与外部代码可能仍按 `from app.ui.settings import ...` 取用。
__all__ = ["RuleTable", "CleanupSkipDialog", "SettingsPage"]

from .safe_text import escape_qt_text
from .settings_meta import _SCAN_STAGE_ROWS as _SCAN_STAGE_ROWS
from .settings_meta import _SETTINGS_CARD_ICONS as _SETTINGS_CARD_ICONS
from .settings_meta import RUN_SECTION_ORDER as RUN_SECTION_ORDER
from .settings_meta import RUN_TAB_GROUPS


def _set_run_at_startup(enabled: bool) -> str:
    """兼容入口：原先的实现留名在此，真正的读写在 `app.core.autostart`。"""
    return autostart.set_autostart(enabled)


class SettingsPage(
    SettingsAppearanceMixin,
    SettingsBackupMixin,
    SettingsMonitorMixin,
    SettingsCleanupMixin,
    SettingsScheduleMixin,
    SettingsRulesMixin,
    SettingsDoctorMixin,
    SettingsOnlineMixin,
    SettingsUpdateMixin,
    SettingsRetranslateMixin,
    QWidget,
):
    themeChanged = Signal()      # 影响外观：重算令牌 + 重建 QSS
    languageApplied = Signal(str)  # 界面语言一键应用（主窗口就地重译界面树）
    behaviorChanged = Signal()   # 影响运行：定时器、托盘、清理策略
    rulesChanged = Signal()
    scanFilterChanged = Signal()  # 忽略名单等只影响扫描过滤、不影响规则表
    adaptiveRequested = Signal(str)  # 自适应默认值：recommended / factory
    scenePrepareRequested = Signal(str)  # AP82：gaming / meeting
    sceneRestoreRequested = Signal()  # AP82：恢复场景前设置
    cleanupSkipChanged = Signal()  # 一键优化跳过名单变化（主窗口刷新预估）
    statusMessage = Signal(str)
    elevateRequested = Signal()  # 请求以管理员身份重启（由主窗口执行）
    guideRequested = Signal()
    backupRestored = Signal()    # 重新显示控制台的首次上手提示
    ecoRestoreRequested = Signal()  # 省内存模式「全部恢复」（由主窗口执行）
    onlineUpdateQuitRequested = Signal()  # 在线更新安装脚本已启动，请求主窗口安全退出

    def __init__(self, config: Config, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        token = tk.current()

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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(26), token.sp(16), token.sp(26), token.sp(14))
        outer.setSpacing(token.sp(14))
        self.header = ConsoleHeader(
            "设置",
            "所有改动即时生效并保存到本地配置",
            icon_name="settings",
            status_text="即时生效",
            status_tone="paused",
        )
        outer.addWidget(self.header)

        # 顶部分区导航：v0.65.1 起改为透明行，直接承载 GlassTabMenu 胶囊与右侧
        # 章节提示，去掉原先整条满宽白底卡片，让页面视觉重心落到下方内容。
        self._section_toolbar = QFrame()
        self._section_toolbar.setObjectName("SettingsNavRow")
        toolbar_row = QHBoxLayout(self._section_toolbar)
        toolbar_row.setContentsMargins(0, token.sp(2), 0, 0)
        toolbar_row.setSpacing(token.sp(12))
        # v0.65.0：GlassTabMenu/LeiBox 磨砂胶囊标签栏；公开 API 与 Segmented 一致
        self.seg_section = GlassTabMenu(
            ["外观", "运行", "规则"], 0, icons=["sliders", "monitor", "edit"]
        )
        self.seg_section.changed.connect(self._switch_section)
        toolbar_row.addWidget(self.seg_section)
        toolbar_row.addStretch(1)
        self.lbl_section_hint = QLabel("")
        self.lbl_section_hint.setObjectName("Hint")
        self.lbl_section_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        toolbar_row.addWidget(self.lbl_section_hint)
        outer.addWidget(self._section_toolbar)

        self.pages = QStackedWidget()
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

        builders = {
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
        }
        for tab_name, section_names in RUN_TAB_GROUPS:
            self.body = self._runtime_bodies[tab_name]
            for section_name in section_names:
                builders[section_name]()
            self.body.addStretch(1)
        self.body = self._runtime_bodies["基本"]
        self._bodies[1] = self.body

        self.body = self._bodies[2]
        self._build_rules()

        self._bodies[0].addStretch(1)
        # 卡片内最后一行不再画底部分隔线，收口更干净。
        self._mark_last_setting_rows()

        # 回到上次停的分区（默认外观）。放在最后做：各分区内容都装配完了，
        # 切过去不会遇到还没建好的控件。
        last = int(self.config.get("ui.settings_section", 0) or 0)
        if 0 < last < self.pages.count():
            self.seg_section.setCurrentIndex(last, animate=False)
            self._switch_section(last)
        else:
            self._refresh_section_hint(0)
        from ..core import i18n as _i18n
        from .accessibility import apply_ui_support
        apply_ui_support(self)
        self.setProperty("_ui_support_locale", _i18n.current_locale())

    def _make_scroll_panel(self, capped: bool = True) -> tuple[QScrollArea, QVBoxLayout]:
        """创建一个独立的滚动区 + 内容布局（不自动加入 pages）。"""
        token = tk.current()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        install_glass_scrollbar(scroll, Qt.Vertical)
        content = ConsoleBackdrop()
        if capped:
            content.setMaximumWidth(token.sp(1120))
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(4), token.sp(8), token.sp(8), token.sp(14))
        body.setSpacing(token.sp(14))
        holder = QWidget()
        holder.setObjectName("PageBody")
        if capped:
            holder.setMaximumWidth(token.sp(1120))
        holder_row = QHBoxLayout(holder)
        holder_row.setContentsMargins(0, 0, 0, 0)
        holder_row.setSpacing(0)
        holder_row.addWidget(content, 1)
        host = QWidget()
        host.setObjectName("PageHost")
        host_row = QHBoxLayout(host)
        host_row.setContentsMargins(0, 0, 0, 0)
        host_row.setSpacing(0)
        host_row.addWidget(holder, 1)
        host_row.setAlignment(Qt.AlignHCenter)
        scroll.setWidget(host)
        return scroll, body

    def _make_section(self, capped: bool = True) -> QVBoxLayout:
        """一个分区 = 一套独立的滚动区，切页时各自保留滚动位置。"""
        scroll, body = self._make_scroll_panel(capped)
        self.pages.addWidget(scroll)
        return body

    def _build_runtime_section(self) -> None:
        """「运行」分区内部再按用途分页签：基本 / 告警 / 清理 / 维护。"""
        token = tk.current()
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(token.sp(10))
        self._runtime_tabs = [name for name, _ in RUN_TAB_GROUPS]
        self.seg_runtime = Segmented(self._runtime_tabs, 0)
        self.seg_runtime.changed.connect(self._switch_runtime_tab)
        # v0.65.1：去掉第二层满宽白条，改为紧凑左对齐分段 + 右侧子页摘要。
        bar = QFrame()
        bar.setObjectName("SettingsSubNavRow")
        tab_row = QHBoxLayout(bar)
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.setSpacing(token.sp(12))
        tab_row.addWidget(self.seg_runtime)
        tab_row.addStretch(1)
        self.lbl_runtime_hint = QLabel("")
        self.lbl_runtime_hint.setObjectName("Hint")
        self.lbl_runtime_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        tab_row.addWidget(self.lbl_runtime_hint)
        layout.addWidget(bar)
        self._runtime_stack = QStackedWidget()
        layout.addWidget(self._runtime_stack, 1)
        for name, _sections in RUN_TAB_GROUPS:
            scroll, body = self._make_scroll_panel(capped=True)
            self._runtime_bodies[name] = body
            self._runtime_stack.addWidget(scroll)
        self.pages.addWidget(container)
        self._refresh_runtime_hint(0)

    def _switch_runtime_tab(self, index: int) -> None:
        if not 0 <= index < len(self._runtime_tabs):
            return
        self._runtime_stack.setCurrentIndex(index)
        self.body = self._runtime_bodies[self._runtime_tabs[index]]
        self._bodies[1] = self.body
        self._refresh_runtime_hint(index)

    def _switch_section(self, index: int) -> None:
        if not 0 <= index < self.pages.count():
            return
        self.pages.setCurrentIndex(index)
        if index == 1:
            self.body = self._runtime_bodies[self._runtime_tabs[max(0, self.seg_runtime.currentIndex())]]
            self._bodies[1] = self.body
        else:
            self.body = self._bodies[index]
        self._refresh_section_hint(index)
        # 记住停在哪个分区：下次打开设置直接回到「运行」不用每次重新点
        self.config.set("ui.settings_section", index)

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
            badge.setPixmap(vector.icon_pixmap(icon, token.text_dim, token.sp(15), 1.7))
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
        self.sw_tray = self._switch_row(card, "关闭窗口时驻留到系统托盘",
                                        "general.minimize_to_tray_on_close",
                                        "取消后点击关闭按钮会直接退出程序")
        self.sw_start_min = self._switch_row(card, "开机自启时隐藏主窗口",
                                             "general.start_minimized",
                                             "仅开机自动启动生效；手动双击仍显示主窗口")
        # v0.49.0：开机后延迟开始监控（只对 --autostart 生效）
        self.spin_boot_delay = QSpinBox()
        self.spin_boot_delay.setRange(0, 600)
        self.spin_boot_delay.setSingleStep(10)
        self.spin_boot_delay.setSuffix(" 秒")
        self.spin_boot_delay.setSpecialValueText("不延迟")
        self.spin_boot_delay.setValue(
            int(self.config.get("monitor.start_delay_seconds", 0) or 0)
        )
        self.spin_boot_delay.setFixedWidth(token.sp(122))
        self._lock_for_policy(self.spin_boot_delay, "monitor.start_delay_seconds")
        self.spin_boot_delay.valueChanged.connect(
            lambda value, w=self.spin_boot_delay: self._on_value_changed(
                "monitor.start_delay_seconds", value, w
            )
        )
        card.body.addWidget(SettingRow(
            "开机后延迟开始监控",
            "只对开机自启生效：托盘图标照常出现，扫描与告警等系统忙完再开始；"
            "你主动打开窗口或手动刷新会立刻结束延迟",
            self.spin_boot_delay,
        ))
        card.body.addSpacing(token.sp(2))

        self.sw_tray_icon = self._switch_row(card, "显示系统托盘图标",
                                             "general.show_tray_icon",
                                             "托盘里看不到图标时：Windows 默认把新程序折进「^」里，程序启动后会自动把图标放回托盘")
        self.sw_startup = self._switch_row(card, "开机自动启动",
                                           "general.run_at_startup",
                                           "写入当前用户注册表 Run 项，无需管理员；每次启动会校准为当前版本路径；同时登记「唤醒守护」：睡眠/休眠恢复后若程序曾被系统关闭，会自动拉回托盘",
                                           on_change=self._on_startup_toggle)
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
        protocol_row = QWidget()
        protocol_layout = QHBoxLayout(protocol_row)
        protocol_layout.setContentsMargins(0, 0, 0, 0)
        protocol_layout.setSpacing(token.sp(10))
        self.lbl_protocol_state = QLabel("")
        self.lbl_protocol_state.setTextFormat(Qt.PlainText)
        self.lbl_protocol_state.setObjectName("Hint")
        self.lbl_protocol_state.setWordWrap(True)
        self.lbl_protocol_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        protocol_layout.addWidget(self.lbl_protocol_state, 1)
        self.btn_protocol = QPushButton("注册链接协议")
        self.btn_protocol.setObjectName("Soft")
        self.btn_protocol.setCursor(Qt.PointingHandCursor)
        self.btn_protocol.setToolTip(
            "把 ramc:// 注册到当前用户：外部链接打开 RamC 的只读规则包预览页，"
            "确认前不会写入规则；不需要管理员权限"
        )
        self.btn_protocol.clicked.connect(self._toggle_protocol)
        protocol_layout.addWidget(self.btn_protocol)
        card.body.addWidget(SettingRow(
            "ramc:// 规则包链接",
            "控制外部链接能否唤起本程序预览规则包；只支持本地文件路径，不联网下载",
            protocol_row,
        ))
        self._refresh_protocol_state()

        admin_row = QWidget()
        admin_layout = QHBoxLayout(admin_row)
        admin_layout.setContentsMargins(0, 0, 0, 0)
        admin_layout.setSpacing(token.sp(10))
        self.lbl_admin = QLabel(
            "当前已是管理员权限，L2 深度清理可用" if is_admin()
            else "当前为普通权限，L2 深度清理对其他进程会失败"
        )
        self.lbl_admin.setTextFormat(Qt.PlainText)
        self.lbl_admin.setObjectName("FieldLabel")
        admin_layout.addWidget(self.lbl_admin)
        admin_layout.addStretch(1)
        self.btn_elevate = QPushButton("以管理员身份重启")
        self.btn_elevate.setObjectName("Soft")
        self.btn_elevate.setCursor(Qt.PointingHandCursor)
        self.btn_elevate.setEnabled(not is_admin())
        self.btn_elevate.setToolTip("通过 UAC 重新启动程序，之后可对其它进程做 L2 清理")
        self.btn_elevate.clicked.connect(self.elevateRequested.emit)
        admin_layout.addWidget(self.btn_elevate)
        card.body.addWidget(SettingRow(
            "管理员权限",
            "深度清理（L2）要修改其它进程的工作集，需要管理员权限",
            admin_row,
        ))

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
        )
        self.seg_scene_preset.changed.connect(self._on_scene_preset_changed)
        scene_card.body.addWidget(SettingRow(
            "场景模式预设",
            "均衡 = 默认行为；会议 / 专注 = 静默且冷却拉长；游戏 = 静默 + 全屏/会议强避让；"
            "省电 = 扫描放慢、电池时跳过定时清理；自定义 = 不套用预设，保持当前设置",
            self.seg_scene_preset,
        ))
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
            self.lbl_scene_preset.setText(i18n.tr(
                "当前：自定义 —— 不套用任何预设，上方设置按你的手动调整生效。"
            ))
        else:
            self.lbl_scene_preset.setText(i18n.tr(
                "当前：{name} —— {summary}。",
                name=i18n.tr(preset.name),
                summary=i18n.tr(preset.summary),
            ))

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
        if not self.config.is_managed(key):
            return
        origin = self.config.policy_origin(key) or "企业策略"
        widget.setEnabled(False)
        widget.setToolTip(
            escape_qt_text(f"由企业策略管理（{origin}），当前有效值：{self.config.get(key)!r}\n"
            "如需修改请联系管理员；移除策略并重启 RamC 后可编辑")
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
        self.lbl_policy_state.setStyleSheet(
            f"font-size: {token.sp(12)}px; color: {color};"
        )
        self.lbl_policy_detail.setText(detail_text)
        self.lbl_admin_summary.setText(admin_summary_text(self.config))

    def _switch_row(self, card: Card, title: str, key: str, desc: str = "", on_change=None) -> Switch:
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

    def _spin_row(self, card: Card, title: str, key: str, minimum, maximum,
                  suffix: str, step: float = 1, is_float: bool = False) -> None:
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
            card.body.addWidget(SettingRow(title, "", dspin))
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
            card.body.addWidget(SettingRow(title, "", ispin))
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

    def _on_choice_changed(
        self, key: str, value: str, widget=None, options=None
    ) -> None:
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

    def _refresh_startup_state(self) -> None:
        """把 Run 项与唤醒守护的真实登记情况写到开关下方的提示行。"""
        text, valid = autostart.describe()
        wd_text, wd_ready = watchdog.describe()
        if not valid and text.startswith("已登记的路径已失效："):
            text = i18n.tr(
                "已登记的路径已失效：{path}（程序启动时会自动改回当前版本）",
                path=text.split("：", 1)[-1].rsplit("（", 1)[0],
            )
        else:
            text = i18n.translate_text(text)
            if text.startswith("已登记："):
                text = i18n.tr("已登记：{path}", path=text.split("：", 1)[-1])
        self.lbl_startup_state.setText(("✓ " if valid else "· ") + text)
        self.lbl_watchdog_state.setText(("✓ " if wd_ready else "· ") + wd_text)
        self.lbl_startup_state.setToolTip(
            i18n.tr(
                "开机自启写在 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 的「RamC」值；"
                "程序每次启动都会检查并改成当前版本的 exe 路径"
            )
        )

    def _refresh_protocol_state(self) -> None:
        status = url_protocol.protocol_status()
        if not status["supported"]:
            self.lbl_protocol_state.setText(
                "· " + i18n.tr("当前系统不支持 ramc:// 协议注册")
            )
            self.btn_protocol.setEnabled(False)
            return
        if status["registered"]:
            self.lbl_protocol_state.setText(
                "✓ " + i18n.tr("已注册：{command}", command=status["command"])
            )
            self.btn_protocol.setText(i18n.tr("取消注册"))
        else:
            self.lbl_protocol_state.setText(
                "· " + i18n.tr("未注册：规则包仍可在「规则 → 导入规则包」手动选择")
            )
            self.btn_protocol.setText(i18n.tr("注册链接协议"))
        self.btn_protocol.setEnabled(True)

    def _toggle_protocol(self) -> None:
        from .error_guidance import with_next_step
        action = url_protocol.unregister_protocol if url_protocol.is_registered() else url_protocol.register_protocol
        ok, message = action()
        self._refresh_protocol_state()
        self.statusMessage.emit(message)
        if not ok:
            QMessageBox.warning(self, i18n.tr("ramc:// 协议"), escape_qt_text(with_next_step(i18n.translate_text(message), "protocol_failed")))

    # ------------------------------------------------------------------
    # 外部同步 / 主题
    # ------------------------------------------------------------------
    def sync_auto_scan(self, checked: bool) -> None:
        if self.sw_auto_scan.isChecked() != checked:
            self.sw_auto_scan.setChecked(checked, animate=False)

    def apply_theme(self) -> None:
        token = tk.current()
        layout_of(self).setContentsMargins(
            token.sp(26), token.sp(16), token.sp(26), token.sp(14)
        )
        layout_of(self).setSpacing(token.sp(14))
        if hasattr(self, "header"):
            self.header.apply_theme()
        refresh_hero = getattr(self, "_refresh_rule_hero_icon", None)
        if callable(refresh_hero):
            refresh_hero()
        # 卡片 / 开关 / 分段控件的换肤由 ThemeRegistry 遍历触发
        self.swatches.set_current(str(self.config.get("ui.accent", token.accent)))
        self.swatches.update()
        self.seg_mode.update()
        self.seg_section.update()
        self.seg_density.update()
        self.seg_standby.update()
        self.sld_scale.setFixedWidth(token.sp(280))
        self._sync_font_combos()
        self._sync_rule_table_metrics()
        self._refresh_section_hint(max(0, min(self.pages.count() - 1, self.pages.currentIndex())))
        self._refresh_runtime_hint()
        refresh_preview = getattr(self, "_refresh_appearance_preview", None)
        if callable(refresh_preview):
            refresh_preview()
        for widget in self.findChildren(Switch):
            widget.update()
