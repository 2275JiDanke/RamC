"""main_window.py - 主窗口：只做「装配」与「窗口本身」。

依赖方向（后续改动请守住）：
    core/*        不碰 Qt：配置、扫描、清理、格式化
    services/*    只用 QtCore：扫描调度、清理任务、线程生命周期
    ui/*          控件与页面：不知道也不该知道服务怎么实现

MainWindow 的职责只剩三件：
  1. 搭骨架：标题栏 / 侧边导航 / 页面栈 / 状态条 / 无边框拖拽；
  2. 接线：把服务信号接到页面，把页面信号接到服务（不含业务判断）；
  3. 生命周期：关闭驻留、托盘唤回、退出时按顺序停服务。

历史（v0.2.x 及以前）：扫描、清理、告警、托盘调度全挤在这个文件里，
700 多行里只有一半是窗口代码，改任意一处都要翻整篇。v0.3.0 拆出服务层后，
窗口从 737 行降到约 430 行，而且新增页面/服务不再需要动这里。
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple, cast

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import adaptive, datadir, eco, llm_view, scene_policy, time_policy, update_audit
from ..core import i18n as _i18n
from ..core import llm as llm_core
from ..core import peaks as peaks_store
from ..core.app_profiles import suggest_rule_from_process
from ..core.attribution import (
    EVENT_CLEANUP,
    EVENT_LLM_LOAD,
    EVENT_LLM_UNLOAD,
    EVENT_PROCESS_NEW,
    EVENT_RULE_CHANGE,
    EVENT_SCENE_SWITCH,
    EVENT_SETTLE,
)
from ..core.config import APP_NAME, APP_VERSION, Config
from ..core.disk_clean import load_last_clean, reminder_status
from ..core.elevate import relaunch_as_admin, relaunch_plain
from ..core.format import fmt_count, fmt_time
from ..core.ignore_rules import KIND_NAME, KIND_PATH, make_entry, normalize_entries
from ..core.memory import (
    MemorySnapshot,
    is_admin,
    own_memory_counters,
    protected_names,
    reclaimable_summary,
    trim_own_working_set,
)
from ..core.memory_guard import GuardAction, GuardDecision
from ..core.notifications import (
    KIND_ALERT,
    KIND_CLEAN,
    KIND_SCENE,
    KIND_SCHEDULE,
    KIND_SYSTEM,
    LEVEL_INFO,
    LEVEL_OK,
    LEVEL_WARN,
    NotificationStore,
)
from ..core.outcome import active_skip_names
from ..core.presence import (
    Presence,
    PresenceMonitor,
    foreground_agent_ids,
)
from ..core.presence import avoid_reason as scene_avoid_reason
from ..core.report import append_schedule_event
from ..core.scanner import (
    AgentScanner,
    AgentStatus,
    ProcessMatch,
    ProcessSample,
    ScanTimings,
)
from ..core.schedule import SCHEDULE_MIN_IDLE_SEC as CORE_SCHEDULE_MIN_IDLE_SEC
from ..core.schedule import is_on_battery, pick_cleanable_pids
from ..core.self_usage import SelfBudgetState, SelfUsageMeter
from ..core.settle import measure
from ..core.trend_store import TrendStore, clamp_retention
from ..core.workload import WorkloadMonitor, WorkloadSample
from ..log import get_logger
from ..resources import vector
from ..resources.icons import app_icon
from ..services.cleanup_service import CleanupService
from ..services.guard_service import GuardService
from ..services.scan_service import ScanService
from ..services.trend_writer import TrendWriter
from . import hover_guard, motion, wheel_guard
from . import tokens as tk
from .alert_manager import AlertManager
from .async_bridge import emit_signal_if_alive
from .components import GooeyNavDock, NavButton, SidebarResizeHandle, Toast, layout_of
from .dashboard import DashboardPage
from .error_guidance import with_next_step
from .keyboard import cycle_order, first_focusable, focus_widget, set_tab_chain
from .safe_text import escape_qt_text
from .schedule_controller import ScheduleController
from .startup_tasks import StartupTaskQueue
from .theme import build_stylesheet
from .theme_registry import ThemeRegistry
from .titlebar import TitleBar
from .tray_controller import TrayController
from .update_check_async import (
    OnlineUpdateBridge,
    UpdateCheckBridge,
    start_online_check,
    start_update_check,
)

if TYPE_CHECKING:
    # AP117：非首屏页面按需导入，缩短冷启动模块加载时间
    from .disk_page import DiskPage
    from .help import HelpPage
    from .history import HistoryPage
    from .settings import SettingsPage
    from .startup_page import StartupPage

# 清理后多久回读一次：太短会被系统还没来得及拉回，太长用户已经离开页面。
# 60 秒大约是「Agent 下一次心跳/刷新」的常见间隔。
SETTLE_DELAY_MS = 60_000
# 回读入队后会主动补扫一次；扫描迟迟不返回时不能一直显示「等待扫描」。
# 30 秒足够覆盖几百个进程的首轮枚举，超时后把待结算项转成可重试的失败态。
SETTLE_WATCHDOG_MS = 30_000

# 单实例命名管道消息上限：只接受短命令或一条合法的 ramc:// 链接。
MAX_INSTANCE_MESSAGE_BYTES = 8192
MAX_INSTANCE_MESSAGE_CHARS = 4096

# AP117：启动/露头阶段单次任务统一错峰时间线（毫秒，相对窗口显示时刻）
STARTUP_POLICY_DELAY_MS = 250
STARTUP_TREND_DELAY_MS = 350
STARTUP_LLM_DELAY_MS = 500
STARTUP_NOTICE_DELAY_MS = 750
STARTUP_WELCOME_DELAY_MS = 1100
STARTUP_PERIODIC_TIMERS_DELAY_MS = 1600
STARTUP_UPDATE_DELAY_MS = 2400
SHOW_TREND_DELAY_MS = 120
TRIM_RETRY_MS = 1500

# ---- Win32 消息常量：电源广播与外壳重建（nativeEvent 里用） ----
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
# TaskbarCreated 是 RegisterWindowMessage 返回的动态消息号，进程内缓存一次
_TASKBAR_CREATED = 0


def scene_policy_text_preset(kind: str) -> str:
    """场景准备对应的预设名（供状态提示使用；未找到时回退为空串）。"""
    from ..core import scene_presets

    preset = scene_presets.get_preset(scene_policy.PRESET_FOR_KIND.get(kind, ""))
    return preset.name if preset is not None else ""


def _taskbar_created_message() -> int:
    """Explorer（外壳）重建后广播的 `TaskbarCreated` 消息号；取不到返回 0。"""
    global _TASKBAR_CREATED
    if _TASKBAR_CREATED:
        return _TASKBAR_CREATED
    if sys.platform != "win32":
        return 0
    try:
        value = int(ctypes.windll.user32.RegisterWindowMessageW("TaskbarCreated"))
    except Exception:  # noqa: BLE001 - 取不到消息号只是少了这项自愈
        return 0
    if value > 0:
        _TASKBAR_CREATED = value
    return value if value > 0 else 0


logger = get_logger("main")


class StatusStrip(QWidget):
    """底部读数条：左侧消息，右侧实时指标。"""

    settleRetryRequested = Signal()
    crashPackRequested = Signal()
    crashLogRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusBar")
        token = tk.current()
        self.setFixedHeight(
            max(
                int(token.sp(34)),
                QFontMetrics(token.font(12, 400)).height() + int(token.sp(18)),
            )
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(token.sp(28), 0, token.sp(28), 0)
        row.setSpacing(token.sp(12))

        self.message = QLabel("就绪")
        self.message.setTextFormat(Qt.PlainText)
        self.message.setObjectName("StatusLabel")
        row.addWidget(self.message)
        row.addStretch(1)

        self.metrics = QLabel("")
        self.metrics.setTextFormat(Qt.PlainText)
        self.metrics.setObjectName("StatusLabel")
        row.addWidget(self.metrics)

        # 回读要等 60 秒才有结果；不显示等待状态，用户会以为没生效
        self.pending = QLabel("")
        self.pending.setTextFormat(Qt.PlainText)
        self.pending.setObjectName("StatusLabel")
        self.pending.setVisible(False)
        row.addWidget(self.pending)

        # 扫描失败 / 超时后，等待中的回读不能永远挂在「等待扫描」；
        # 状态条给一个明确的重试入口，用户不必重启程序。
        self.settle_retry = QPushButton("重试回读")
        self.settle_retry.setObjectName("Ghost")
        self.settle_retry.setFixedHeight(token.sp(22))
        self.settle_retry.setVisible(False)
        self.settle_retry.setToolTip("重新扫描并结算尚未完成的 60 秒回读")
        self.settle_retry.clicked.connect(self.settleRetryRequested.emit)
        row.addWidget(self.settle_retry)

        # 上次异常退出：只在发现残留会话标记时出现，不弹模态框打断启动
        self.crash_label = QLabel("上次退出异常")
        self.crash_label.setObjectName("StatusLabel")
        self.crash_label.setVisible(False)
        row.addWidget(self.crash_label)
        self.crash_pack = QPushButton("导出诊断包…")
        self.crash_pack.setObjectName("Ghost")
        self.crash_pack.setFixedHeight(token.sp(22))
        self.crash_pack.setVisible(False)
        self.crash_pack.clicked.connect(self.crashPackRequested.emit)
        row.addWidget(self.crash_pack)
        self.crash_log = QPushButton("查看日志")
        self.crash_log.setObjectName("Ghost")
        self.crash_log.setFixedHeight(token.sp(22))
        self.crash_log.setVisible(False)
        self.crash_log.clicked.connect(self.crashLogRequested.emit)
        row.addWidget(self.crash_log)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._reset_message)
        self._message_source: Optional[str] = "就绪"
        self._metrics_source: str = ""
        self._pending_state: Optional[Tuple[int, bool, bool, str]] = None

    def show_crash(self, detail: str) -> None:
        self.crash_label.setToolTip(escape_qt_text(detail))
        for widget in (self.crash_label, self.crash_pack, self.crash_log):
            widget.setVisible(True)

    def hide_crash(self) -> None:
        for widget in (self.crash_label, self.crash_pack, self.crash_log):
            widget.setVisible(False)

    def show_message(self, text: str, timeout: int = 4000) -> None:
        self._timer.stop()
        self._message_source = text
        self.message.setText(_i18n.translate_text(text))
        if timeout > 0:
            self._timer.start(timeout)

    def set_metrics(self, text: str) -> None:
        self._metrics_source = text
        self.metrics.setText(_i18n.translate_text(text))

    def retranslate_dynamic(self) -> None:
        """语言切换后重算状态条当前消息、实时读数与回读提示。"""
        if self._message_source:
            self.message.setText(_i18n.translate_text(self._message_source))
        if self._metrics_source:
            self.metrics.setText(_i18n.translate_text(self._metrics_source))
        self._render_pending()

    def set_pending(
        self,
        waiting: int,
        scanning: bool = False,
        failed: bool = False,
        reason: str = "",
    ) -> None:
        self._pending_state = None if waiting <= 0 else (waiting, scanning, failed, reason)
        self._render_pending()

    def _render_pending(self) -> None:
        state = self._pending_state
        if state is None:
            self.pending.setVisible(False)
            self.pending.setText("")
            self.pending.setToolTip("")
            self.pending.setStyleSheet("")
            self.settle_retry.setVisible(False)
            return
        waiting, scanning, failed, reason = state
        token = tk.current()
        if failed:
            self.pending.setText(_i18n.translate_text(f"回读 {waiting} 次 · 扫描失败"))
            self.pending.setStyleSheet(f"color: {token.danger};")
            self.pending.setToolTip(
                escape_qt_text(_i18n.translate_text(reason or "复扫失败，点「重试回读」再试一次"))
            )
        else:
            suffix = " · 等待扫描" if scanning else " · 等 60 秒"
            self.pending.setText(_i18n.translate_text(f"回读 {waiting} 次{suffix}"))
            self.pending.setStyleSheet("")
            self.pending.setToolTip(
                _i18n.translate_text("清理完成后会在 60 秒后复扫，实测回落会写进记录页「实测」列")
            )
        self.pending.setVisible(True)
        self.settle_retry.setVisible(failed)

    def _reset_message(self) -> None:
        self._timer.stop()
        self._message_source = "就绪"
        self.message.setText(_i18n.tr("就绪"))


class MainWindow(QMainWindow):
    # AP99：更新源 / 通道 / 自动检查配置实际变化后，2 秒防抖再触发一次后台检查
    UPDATE_CONFIG_DEBOUNCE_MS = 2000

    # 后台线程 → 主线程（Qt 自动排队）：本地模型扫描结果 / 卸载结果
    llmScanDone = Signal(object)
    llmUnloadDone = Signal(object)

    def __init__(
        self,
        config: Optional[Config] = None,
        crash_info: Optional[Dict[str, object]] = None,
        startup_notice: str = "",
        boot_delay_s: int = 0,
    ) -> None:
        super().__init__()
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(False)

        self.config = config or Config()
        self._crash_info = crash_info
        self._startup_notice = startup_notice
        # 通知中心（v0.55.0）：本地持久化，最多保留 scene.max_notifications 条
        self.notification_store = NotificationStore(
            Path(self.config.notifications_path),
            max_items=int(self.config.get("scene.max_notifications", 100) or 100),
        )
        # 开机自启延迟（v0.49.0）：只对 --autostart 由 main.py 传入，手动启动恒为 0
        self._boot_delay_s = max(0, int(boot_delay_s or 0))
        self._boot_done = self._boot_delay_s <= 0
        self._boot_timer = QTimer(self)
        self._boot_timer.setSingleShot(True)
        self._boot_timer.timeout.connect(self._finish_boot_delay)
        self.scanner = AgentScanner(self.config)
        self.statuses: List[AgentStatus] = []
        self.unmatched: List[ProcessMatch] = []
        # 特权级别在进程生命周期内不变，缓存下来，避免每次刷新都查一次
        self._is_admin = is_admin()
        self.tokens: tk.Tokens = tk.Tokens(self.config)
        tk.set_current(self.tokens)
        # 主题重放：控件自己实现 apply_theme()，非控件订阅者用 retheme() 显式登记
        self.theme_registry = ThemeRegistry()

        self._quitting = False
        self._llm_abort = threading.Event()
        self._skip_config_save = False
        self._schedule_defer_notice_at = 0.0
        # 最近一次定时清理的触发方式与时段（v0.52.0）：清理完成后写进 meta.schedule_log
        self._schedule_last_trigger = "time"
        self._schedule_last_slot = ""
        self._scene_notice_at = 0.0
        # 场景感知（v0.48.0）：每轮扫描探一次，告警与定时清理共用同一份快照
        self.presence = PresenceMonitor()
        self.workload = WorkloadMonitor()
        self._workload_now = WorkloadSample()
        self._presence_now = Presence()
        # beta0.0.10：自身占用真实采样与「连续超预算 -> 非核心刷新软降级」状态
        self._self_usage_meter = SelfUsageMeter()
        self._self_budget = SelfBudgetState()
        self._cleanup_skip_ids_snapshot: Set[str] = set()
        self._cleanup_running_names: Dict[str, str] = {}
        # v0.68.0（AP82）：前台生成中 Agent 标记 / 电池供电快照（设置页可视化共用）
        self._generating_ids: Set[str] = set()
        self._on_battery = False
        self._syncing = False
        self._manual_pending = False
        self._rule_dialog_open = False
        self._page_anim: Optional[QPropertyAnimation] = None
        # 电源事件（睡眠 / 待机恢复）与外壳重启自愈：状态见 _on_power_broadcast
        self._suspend_at: Optional[float] = None
        self._resume_debounce = False
        self._status_ui_dirty = False
        self._last_memory_snapshot: Optional[MemorySnapshot] = None
        self._taskbar_recreate_pending = False
        # 主题重建：上一份 QSS（去重）+ 合并连发的定时器
        self._last_qss = ""
        # 真正重设过几次 QSS：诊断与测试用，能证明「同串跳过」确实生效
        self._theme_applied = 0
        self._theme_pending = False
        self._theme_timer = QTimer(self)
        self._theme_timer.setSingleShot(True)
        self._theme_timer.setInterval(60)
        self._theme_timer.timeout.connect(self._flush_theme)
        # 动效门控（v0.62.1）：应用切到后台或有新窗口创建时重新评估前台状态
        motion.hub.set_foreground(True)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_app_state_changed)
            # AP-171 / AP-173：全局滚轮保护与 hover 残留治理（幂等）
            wheel_guard.ensure_installed(app)
            hover_guard.ensure_installed(app)
        # 窗口不可见时周期性归还工作集；周期收紧到 30 秒，减少扫描触碰页面后
        # 工作集回升带来的常驻占用（只归还物理页，不改变私有提交）。
        self._trim_timer = QTimer(self)
        self._trim_timer.setInterval(30 * 1000)
        self._trim_timer.timeout.connect(self._trim_self_now)
        # 隐藏到托盘后把非当前页（设置/历史/帮助/启动项/磁盘）卸载掉，
        # 只保留当前页；下次切页会重新走懒加载，后台少驻留几十 MB 控件与缓存。
        self._page_hibernate_timer = QTimer(self)
        self._page_hibernate_timer.setSingleShot(True)
        self._page_hibernate_timer.setInterval(1200)
        self._page_hibernate_timer.timeout.connect(self._hibernate_inactive_pages_when_hidden)
        # 扫描进行中先不修剪工作集，避免和扫描线程抢页/抢 CPU，稍后重试
        self._trim_retry_timer = QTimer(self)
        self._trim_retry_timer.setSingleShot(True)
        self._trim_retry_timer.setInterval(TRIM_RETRY_MS)
        self._trim_retry_timer.timeout.connect(self._trim_self_now)
        # AP117：启动后 0–3 秒的单次任务统一进入错峰队列，后台周期定时器延后启动
        self._startup_tasks = StartupTaskQueue(self)
        self._startup_tasks_queued = False
        # 企业策略变更检测（AP87）：不热更新，定期比较启动快照并提示「重启后生效」
        self._last_policy_change_notified = ""
        self._policy_timer = QTimer(self)
        self._policy_timer.setInterval(60_000)
        self._policy_timer.timeout.connect(self._check_policy_change)
        # 软件更新自动检查（AP95）：仅按周期检查本地更新源并提示，绝不自动安装
        # AP96：检查在后台线程执行，结果回主线程后才更新去重标记与提示
        self._last_update_notified = ""
        self._update_checked = False
        self._update_check_scheduled = False
        self._update_check_running = False
        self._update_check_generation = 0
        self._last_update_result: Any = None
        self._update_config_signature = self._current_update_config_signature()
        self._update_debounce_token = 0
        self._update_debounce_pending = False
        self._update_check_bridge = UpdateCheckBridge(self)
        self._update_check_bridge.done.connect(self._on_auto_update_done)
        self._update_check_bridge.failed.connect(self._on_auto_update_failed)
        self._online_check_bridge = OnlineUpdateBridge(self)
        self._online_check_bridge.check_done.connect(self._on_auto_online_done)
        self._online_check_bridge.check_failed.connect(self._on_auto_online_failed)
        self._last_online_result: Any = None
        self._last_online_notified = ""
        self._welcome_dialog: Any = None
        self._welcome_dialog_scheduled = False
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(6 * 60 * 60 * 1000)
        self._update_timer.timeout.connect(self._auto_check_update)
        self._server = None  # 单实例 QLocalServer，由 main.py 注入
        self._server_name = ""
        # 提交清理任务时的 PID → (rule_id, Agent 名)，用于把释放量记到具体 Agent 头上
        self._pid_owner: Dict[int, Tuple[str, str]] = {}
        # 清理后回读：清理前的 Agent 合计 + 待执行的回读任务（按记录时间戳索引）
        self._settle_before: Dict[str, float] = {}
        self._settle_names: Dict[str, str] = {}
        self._settle_system_before: Optional[float] = None
        self._settle_pending: Dict[float, Dict[str, object]] = {}
        # 用完一次就清空的单槽会吞掉「两次清理间隔 < 60 秒」里的前一次，
        # 所以排队：谁的定时器先到谁先进队，下一轮扫描结果逐个结算。
        self._settle_queue: List[Dict[str, object]] = []
        # 复扫失败 / 超时 / 写盘失败时从队列转入这里：状态条显示失败与重试入口，
        # 下一次成功扫描会先把它们放回队列再结算（写盘按 ref_ts 覆盖，可安全重试）。
        self._settle_failed: List[Dict[str, object]] = []
        self._settle_failed_reason = ""
        self._settle_watchdog = QTimer(self)
        self._settle_watchdog.setSingleShot(True)
        self._settle_watchdog.timeout.connect(self._on_settle_timeout)

        # 本地模型管理（v0.54.0）：后台扫描 + 卸载；默认 45 秒仅在窗口可见时补扫，
        # 隐藏到托盘后不发任何本机请求（避免无意义的后台唤醒）
        self._llm_scanning = False
        self._llm_unloading = False
        self._llm_last_scan = 0.0
        self._llm_generation = 0
        self._llm_last_unload_msg = ""
        self._llm_last_unload_warn = False
        self._llm_last_snapshot: Optional[llm_core.LlmSnapshot] = None
        self._llm_unload_context: Optional[
            Tuple[str, List[str], Optional[llm_core.LlmSnapshot], Optional[llm_core.UnloadResult]]
        ] = None
        self._llm_rescan_after_scan = False
        self.llmScanDone.connect(self._on_llm_scan_done)
        self.llmUnloadDone.connect(self._on_llm_unload_done)
        self._llm_timer = QTimer(self)
        self._llm_timer.setInterval(45_000)
        self._llm_timer.timeout.connect(self._on_llm_timer)
        self._llm_debounce = QTimer(self)
        self._llm_debounce.setSingleShot(True)
        self._llm_debounce.setInterval(800)
        self._llm_debounce.timeout.connect(lambda: self._request_llm_refresh(force=True))

        # 先设窗口标志再设标题：setWindowFlags 会重建原生窗口，放在后面会把标题冲掉
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setWindowTitle(f"{APP_NAME} · v{APP_VERSION}")
        self.setMinimumSize(self.tokens.sp(980), self.tokens.sp(640))
        self.resize(self.tokens.sp(1180), self.tokens.sp(780))

        self._build_ui()
        self.config.add_save_failed_listener(self._on_config_save_failed)
        self._build_services()
        self._setup_shortcuts()
        self._prime_memory()
        self._apply_theme()
        self._setup_tray()
        self._show_crash_banner()
        self._enable_rounded_corners()
        if self._boot_done:
            self._restart_scan()
        else:
            logger.info("开机延迟启动：%d 秒后再开始扫描与监控", self._boot_delay_s)
            self._boot_timer.start(self._boot_delay_s * 1000)
            self.status_strip.show_message(
                _i18n.tr(
                    "开机延迟启动：{seconds} 秒后开始监控（设置 → 运行可改）",
                    seconds=self._boot_delay_s,
                ),
                8000,
            )
        self._update_mute_chip()
        text, tip = self._last_cleanup_text()
        self.dashboard.set_last_cleanup(text, tip)
        peaks_error = getattr(self, "_peaks_error", None)
        if isinstance(peaks_error, str) and peaks_error:
            self.status_strip.show_message(peaks_error, 8000)
        rules_error = getattr(self.config, "rules_load_error", "")
        if rules_error:
            self.status_strip.show_message(
                f"rules.json 有错误已忽略：{rules_error}（设置 → 规则可查看）", 12000
            )
        if self._startup_notice:
            self.status_strip.show_message(self._startup_notice, 10000)
        self.config.save()
        from .accessibility import apply_ui_support

        apply_ui_support(self)
        self.setProperty("_ui_support_locale", _i18n.current_locale())
        self._startup_tasks.schedule(
            "periodic_timers",
            STARTUP_PERIODIC_TIMERS_DELAY_MS,
            self._start_periodic_timers,
        )

    # ------------------------------------------------------------------
    # 骨架
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("AppRoot")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.title_bar = TitleBar()
        self.title_bar.minimizeRequested.connect(self.showMinimized)
        self.title_bar.maximizeRequested.connect(self._toggle_maximize)
        self.title_bar.closeRequested.connect(self.close)
        self.title_bar.themeToggleRequested.connect(self._toggle_theme_mode)
        outer.addWidget(self.title_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        self._sidebar_custom = False
        self._sidebar_drag_start = 0
        body.addWidget(self._build_sidebar())

        # AuiResizable 式发丝分隔手柄：拖拽/方向键改宽，双击复位到默认宽度
        self.sidebar_handle = SidebarResizeHandle()
        self.sidebar_handle.dragStarted.connect(self._on_sidebar_drag_started)
        self.sidebar_handle.dragged.connect(self._on_sidebar_dragged)
        self.sidebar_handle.stepRequested.connect(self._on_sidebar_step)
        self.sidebar_handle.resetRequested.connect(self._on_sidebar_reset)
        body.addSpacing(0)
        body.addWidget(self.sidebar_handle)

        content = QWidget()
        content.setObjectName("ContentArea")
        self.content_area = content
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        body.addWidget(content, 1)

        self.stack = QStackedWidget()
        self.dashboard = DashboardPage(self.config, self.scanner)
        self.dashboard.set_notifications_unread(self.notification_store.unread_count())
        # 上次会话的峰值只作参考：本次观测到更高值会直接盖过去
        try:
            stored, peaks_error = peaks_store.load_with_error(self.config.peaks_path)
            self.dashboard.seed_peaks(stored)
        except Exception as exc:  # noqa: BLE001 - 峰值只是旁路信息，不能拦住启动
            logger.warning("读取会话峰值失败：%s", exc)
            peaks_error = f"峰值记录读取失败：{exc}"
        # 静默降级会让人以为「峰值功能坏了」；留到 __init__ 末尾给一次可见说明
        self._peaks_error = peaks_error
        # 启动只显示控制台：记录页 105 个控件、设置页 352 个、帮助页 11 个，全部
        # 先放空容器占住 stack 的索引，第一次切过去再建（见 _ensure_page）。
        # 实测每控件参与 QSS polish 约 56 KB，设置页建好要约 20 MB 私有内存。
        self._history_page: Optional[HistoryPage] = None
        self._startup_page: Optional[StartupPage] = None
        self._disk_page: Optional[DiskPage] = None
        self._settings_page: Optional[SettingsPage] = None
        self._help_page: Optional[HelpPage] = None
        self._page_hosts: Dict[int, QWidget] = {}
        # AP116：首次可见切页先亮出轻量占位，真实页面在下一轮事件循环构建；
        # 分片构建（设置页）与刷新任务都延后到首帧之后，切换手感更跟手。
        self._page_placeholders: Dict[int, QWidget] = {}
        self._page_build_timers: Dict[int, QTimer] = {}
        self._pending_settings_page: Optional[SettingsPage] = None
        self._pending_page_focus: Optional[int] = None
        self._dirty_locale_pages: Set[int] = set()
        self._page_refresh_timers: Dict[int, QTimer] = {}
        self._page_refresh_at: Dict[int, float] = {}
        self._pending_scan_timings: Optional[ScanTimings] = None
        for host_index in (1, 2, 3, 4, 5):
            host = QWidget()
            host.setObjectName("PageHost")
            host_layout = QVBoxLayout(host)
            host_layout.setContentsMargins(0, 0, 0, 0)
            host_layout.setSpacing(0)
            self._page_hosts[host_index] = host
        for page in (
            self.dashboard,
            self._page_hosts[1],
            self._page_hosts[2],
            self._page_hosts[3],
            self._page_hosts[4],
            self._page_hosts[5],
        ):
            self.stack.addWidget(page)
        content_layout.addWidget(self.stack, 1)

        self.status_strip = StatusStrip()
        self.status_strip.settleRetryRequested.connect(self._retry_settle)
        content_layout.addWidget(self.status_strip)

        self.toast = Toast(content)
        self._connect_pages()

    # ------------------------------------------------------------------
    # 懒加载的页面
    # ------------------------------------------------------------------
    @property
    def history_page(self) -> "HistoryPage":
        if self._history_page is None:
            self._build_history_page()
        assert self._history_page is not None
        return self._history_page

    def _build_history_page(self) -> None:
        if self._history_page is not None:
            return
        from .history import HistoryPage

        self._cancel_page_build(1)
        page = HistoryPage(self.config)
        page.cleanupSkipChanged.connect(self._on_cleanup_skip_changed)
        page.ecoApplyRequested.connect(self._on_eco_apply)
        page.ecoRestoreRequested.connect(self._on_eco_restore_rule)
        page.statusMessage.connect(lambda msg: self.status_strip.show_message(msg, 5000))
        page.cleared.connect(
            lambda: self.status_strip.show_message(_i18n.tr("清理记录已清空"), 3000)
        )
        page.exported.connect(
            lambda path: self.status_strip.show_message(
                _i18n.tr("已导出清理历史：{path}", path=path), 5000
            )
        )
        self._drop_page_placeholder(1)
        self._page_hosts[1].layout().addWidget(page)  # type: ignore[union-attr]
        self._history_page = page
        self._support_page(page)

    @property
    def startup_page(self) -> "StartupPage":
        if self._startup_page is None:
            self._build_startup_page()
        assert self._startup_page is not None
        return self._startup_page

    def _build_startup_page(self) -> None:
        if self._startup_page is not None:
            return
        from .startup_page import StartupPage

        self._cancel_page_build(4)
        page = StartupPage()
        page.statusMessage.connect(lambda msg: self.status_strip.show_message(msg, 5000))
        self._drop_page_placeholder(4)
        self._page_hosts[4].layout().addWidget(page)  # type: ignore[union-attr]
        self._startup_page = page
        self._support_page(page)

    @property
    def disk_page(self) -> "DiskPage":
        if self._disk_page is None:
            self._build_disk_page()
        assert self._disk_page is not None
        return self._disk_page

    def _build_disk_page(self) -> None:
        if self._disk_page is not None:
            return
        from .disk_page import DiskPage

        self._cancel_page_build(5)
        page = DiskPage(
            config=self.config,
            state_path=datadir.disk_state_path(),
        )
        page.statusMessage.connect(lambda msg: self.status_strip.show_message(msg, 6000))
        self._drop_page_placeholder(5)
        self._page_hosts[5].layout().addWidget(page)  # type: ignore[union-attr]
        self._disk_page = page
        self._support_page(page)

    @property
    def settings_page(self) -> "SettingsPage":
        """设置页：第一次访问时才构造。

        对测试与外部代码保持 `window.settings_page` 的老 API（访问即补建）；
        内部「每次扫描都会走到」的热路径请用 `self._settings_page` 判空，
        否则扫描会顺手把设置页建出来，懒加载就白做了。
        """
        if self._settings_page is None:
            self._build_settings_page()
        assert self._settings_page is not None
        return self._settings_page

    @property
    def help_page(self) -> "HelpPage":
        if self._help_page is None:
            self._build_help_page()
        assert self._help_page is not None
        return self._help_page

    def _build_settings_page(self, *, defer_sections: bool = False) -> None:
        if self._settings_page is not None:
            return
        if self._pending_settings_page is not None:
            if not defer_sections:
                self._pending_settings_page.finish_deferred_now()
            return
        self._cancel_page_build(2)
        if defer_sections:
            self._build_settings_page_deferred()
            return
        from .settings import SettingsPage

        page = SettingsPage(self.config)
        self._install_settings_page(page)

    def _build_settings_page_deferred(self) -> None:
        """首帧已显示占位后，分片构建设置页；完成后才挂到窗口并补状态。"""
        from .settings import SettingsPage

        self._deferred_settings_theme_epoch = self._theme_applied
        page = SettingsPage(self.config, defer_sections=True)
        self._pending_settings_page = page
        page.buildFinished.connect(lambda p=page: self._install_settings_page(p))

    def _cancel_pending_settings_build(self) -> None:
        """停止并丢弃尚未安装的延迟设置页，避免窗口销毁后分片回调再触发。"""
        page = self._pending_settings_page
        self._pending_settings_page = None
        if page is None:
            return
        try:
            timer = getattr(page, "_deferred_timer", None)
            if timer is not None:
                timer.stop()
            page.buildFinished.disconnect()
        except (RuntimeError, TypeError):
            pass
        with contextlib.suppress(RuntimeError):
            page.deleteLater()

    def _install_settings_page(self, page: SettingsPage) -> None:
        if getattr(self, "_quitting", False):
            if self._pending_settings_page is page:
                self._pending_settings_page = None
            try:
                timer = getattr(page, "_deferred_timer", None)
                if timer is not None:
                    timer.stop()
                page.deleteLater()
            except RuntimeError:
                pass
            return
        if self._settings_page is not None:
            page.deleteLater()
            return
        if self._pending_settings_page is page:
            self._pending_settings_page = None
        app = QApplication.instance()
        hover_filter = hover_guard.suspend_installed(app)
        wheel_filter = wheel_guard.suspend_installed(app)
        try:
            self._connect_settings_page(page)
            self._drop_page_placeholder(2)
            # 首次挂载 1100+ 控件会触发大量 polish/Show 事件，暂停两个应用级
            # 鼠标过滤器，避免无谓的 Python 回调拖慢首帧（主题应用同策略）。
            self._page_hosts[2].layout().addWidget(page)  # type: ignore[union-attr]
        finally:
            hover_guard.resume_installed(hover_filter, app)
            wheel_guard.resume_installed(wheel_filter, app)
        self._settings_page = page
        locale_changed = str(page.property("_ui_support_locale") or "") != _i18n.current_locale()
        self._support_page(page)
        if locale_changed:
            if hasattr(page, "refresh_language_labels"):
                page.refresh_language_labels()
            self._retranslate_widget_tree_dynamic(page)
        if (
            getattr(self, "_deferred_settings_theme_epoch", self._theme_applied)
            != self._theme_applied
        ):
            self.theme_registry.replay(page)
        # 懒加载期间攒下的状态补一次，界面不会看起来像「没刷新」
        if self._pending_scan_timings is not None:
            page.update_scan_timings(self._pending_scan_timings)
            self._pending_scan_timings = None
        page.refresh_cleanup_skip()
        page.sync_auto_scan(bool(self.config.get("monitor.auto_scan", True)))
        page.refresh_unmatched_ignore()
        page.update_guard_statuses(self.statuses)
        page.refresh_llm_status()
        page.sync_scene_policy_snapshot(self._presence_now, self._on_battery)
        self._sync_settings_theme_mode()
        if self._pending_page_focus == 2 and self.stack.currentIndex() == 2 and self.isVisible():
            self._pending_page_focus = None
            self._focus_page(2)

    def _connect_settings_page(self, page: SettingsPage) -> None:
        page.themeChanged.connect(self._on_theme_changed)
        page.languageApplied.connect(self._on_language_applied)
        page.behaviorChanged.connect(self._on_behavior_changed)
        page.adaptiveRequested.connect(self._on_adaptive_requested)
        page.scenePrepareRequested.connect(self._on_scene_prepare_requested)
        page.sceneRestoreRequested.connect(self._on_scene_restore_requested)
        page.rulesChanged.connect(self._on_rules_changed)
        page.scanFilterChanged.connect(self._on_scan_filter_changed)
        page.statusMessage.connect(lambda msg: self.status_strip.show_message(msg, 5000))
        page.elevateRequested.connect(self._on_elevate_requested)
        page.guideRequested.connect(self._on_show_guide)
        page.backupRestored.connect(self._on_backup_restored)
        page.cleanupSkipChanged.connect(self._on_cleanup_skip_changed_from_settings)
        page.ecoRestoreRequested.connect(self._on_eco_restore_all)
        page.onlineUpdateQuitRequested.connect(lambda msg: self._quit("update"))

    def _build_help_page(self) -> None:
        if self._help_page is not None:
            return
        from .help import HelpPage

        self._cancel_page_build(3)
        page = HelpPage(self.tokens)
        self._drop_page_placeholder(3)
        self._page_hosts[3].layout().addWidget(page)  # type: ignore[union-attr]
        self._help_page = page
        self._support_page(page)

    def _support_page(self, page: QWidget) -> None:
        """给懒加载页面补翻译与无障碍名称，并把语言标记写上，避免 Show 时重复处理。"""
        locale = _i18n.current_locale()
        if str(page.property("_ui_support_locale") or "") == locale:
            return
        from .accessibility import apply_ui_support

        apply_ui_support(page)
        page.setProperty("_ui_support_locale", locale)

    def _sync_settings_theme_mode(self) -> None:
        """把「深色 / 浅色 / 跟随系统」分段控件对齐到当前配置（设置页可能还没建）。"""
        page = self._settings_page
        if page is None:
            return
        mode = self.config.get("ui.theme_mode")
        page.seg_mode.setCurrentIndex(
            ["dark", "light", "system"].index(mode) if mode in ("dark", "light", "system") else 0,
            animate=False,
        )

    def _page_widget(self, index: int) -> Optional[QWidget]:
        if index == 0:
            return self.dashboard
        attr = {
            1: "_history_page",
            2: "_settings_page",
            3: "_help_page",
            4: "_startup_page",
            5: "_disk_page",
        }.get(index)
        if attr is None:
            return None
        return cast(Optional[QWidget], getattr(self, attr, None))

    def _is_page_built(self, index: int) -> bool:
        return index == 0 or self._page_widget(index) is not None

    def _cancel_page_build(self, index: int) -> None:
        timer = self._page_build_timers.pop(index, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _drop_page_placeholder(self, index: int) -> None:
        placeholder = self._page_placeholders.pop(index, None)
        if placeholder is None:
            return
        parent = placeholder.parentWidget()
        layout = parent.layout() if parent is not None else None
        if layout is not None:
            layout.removeWidget(placeholder)
        placeholder.hide()
        placeholder.deleteLater()

    def _ensure_page_placeholder(self, index: int) -> None:
        host = self._page_hosts.get(index)
        if host is None or index in self._page_placeholders:
            return
        placeholder = QWidget(host)
        placeholder.setObjectName("PagePlaceholder")
        layout = QVBoxLayout(placeholder)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(_i18n.tr("正在打开…"), placeholder)
        label.setObjectName("PlaceholderHint")
        label.setTextFormat(Qt.PlainText)
        label.setAlignment(Qt.AlignCenter)
        layout.addWidget(label)
        host_layout = host.layout()
        if host_layout is not None:
            host_layout.addWidget(placeholder)
        self._page_placeholders[index] = placeholder

    def _schedule_page_build(self, index: int) -> None:
        if self._is_page_built(index):
            return
        if index == 2 and self._pending_settings_page is not None:
            return
        timer = self._page_build_timers.get(index)
        if timer is not None and timer.isActive():
            return
        self._cancel_page_build(index)
        timer = QTimer(self)
        timer.setSingleShot(True)
        # 让出一帧，先把占位页画出来，再开始构建真正的页面
        timer.setInterval(16)
        timer.timeout.connect(lambda idx=index: self._complete_deferred_page(idx))
        self._page_build_timers[index] = timer
        timer.start()

    def _complete_deferred_page(self, index: int) -> None:
        self._cancel_page_build(index)
        if self._is_page_built(index):
            return
        if self.stack.currentIndex() != index:
            return
        self._ensure_page(index, defer_sections=(index == 2))
        if index == 2 and self._pending_settings_page is not None:
            return
        self._schedule_page_refresh(index)
        if self._pending_page_focus == index:
            self._pending_page_focus = None
            self._focus_page(index)

    def _schedule_page_refresh(self, index: int) -> None:
        if index not in (1, 4, 5):
            return
        if self.stack.currentIndex() != index:
            return
        if self._page_widget(index) is None:
            return
        old = self._page_refresh_timers.pop(index, None)
        if old is not None:
            old.stop()
            old.deleteLater()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(0)
        timer.timeout.connect(lambda idx=index: self._run_page_refresh(idx))
        self._page_refresh_timers[index] = timer
        timer.start()

    def _run_page_refresh(self, index: int) -> None:
        timer = self._page_refresh_timers.pop(index, None)
        if timer is not None:
            timer.deleteLater()
        if self.stack.currentIndex() != index:
            return
        now = time.monotonic()
        min_interval = {1: 0.8, 4: 1.2, 5: 1.5}.get(index, 1.0)
        if now - self._page_refresh_at.get(index, 0.0) < min_interval:
            return
        self._page_refresh_at[index] = now
        if index == 1 and self._history_page is not None:
            self._history_page.refresh()
        elif index == 4 and self._startup_page is not None:
            self._startup_page.refresh_async()
        elif index == 5 and self._disk_page is not None:
            self._disk_page.refresh_async()

    def ensure_page_ready(self, index: int) -> Optional[QWidget]:
        """同步完成懒加载（供测试 / 基准 / 外部直接访问页面数据前调用）。"""
        if index == 0:
            return self.dashboard
        self._cancel_page_build(index)
        if index == 2 and self._pending_settings_page is not None:
            self._pending_settings_page.finish_deferred_now()
        elif not self._is_page_built(index):
            self._ensure_page(index)
        if index == 2 and self._pending_settings_page is not None:
            self._pending_settings_page.finish_deferred_now()
        self._drop_page_placeholder(index)
        return self._page_widget(index)

    def _ensure_page(self, index: int, *, defer_sections: bool = False) -> None:
        if index == 1:
            self._build_history_page()
        elif index == 2:
            self._build_settings_page(defer_sections=defer_sections)
        elif index == 3:
            self._build_help_page()
        elif index == 4:
            self._build_startup_page()
        elif index == 5:
            self._build_disk_page()

    # ------------------------------------------------------------------
    # 自身占用：不可见时把闲置工作集还给系统
    # ------------------------------------------------------------------
    def hideEvent(self, event) -> None:  # noqa: N802 - Qt 回调
        super().hideEvent(event)
        self._sync_motion_state()
        self._sync_scan_interval()
        self._schedule_self_trim()
        if not self._quitting:
            self._page_hibernate_timer.start()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 回调
        super().showEvent(event)
        self._sync_motion_state()
        self._page_hibernate_timer.stop()
        self._trim_timer.stop()
        self._trim_retry_timer.stop()
        self._sync_scan_interval()
        # 隐藏期间跳过了设置页状态回调；露头时先把最新扫描结果补回去
        if self.stack.currentIndex() == 2 and self._settings_page is not None:
            self._settings_page.update_guard_statuses(self.statuses)
        # 窗口可能很久没露面（托盘里待了一天）：露头时把趋势卡与隐藏期间积攒的
        # 扫描结果按当前状态补画一次（AP93：隐藏时跳过整表重绘以压低空闲 CPU）
        if self._status_ui_dirty:
            self._refresh_status_ui()
        self._sync_update_timer()
        self._schedule_startup_tasks()

    def _start_periodic_timers(self) -> None:
        """AP117：首屏稳定后再启动 45s / 60s 周期定时器，避开启动尖峰。"""
        if self._quitting:
            return
        if not self._policy_timer.isActive():
            self._policy_timer.start()
        if not self._llm_timer.isActive():
            self._llm_timer.start()

    def _schedule_startup_tasks(self) -> None:
        """AP117：把露头后的单次任务排进统一错峰队列。

        策略检查 / 本地模型探测每次露头都要做（每次最多一个在等待）；
        欢迎弹窗、迁移提示、更新检查有各自去重标记，不会重复触发。
        """
        if self._quitting:
            return
        self._startup_tasks_queued = True
        if getattr(self, "trend_store", None) is not None:
            trend_delay = (
                SHOW_TREND_DELAY_MS if self._trend_initial_refresh_done else STARTUP_TREND_DELAY_MS
            )
            self._startup_tasks.schedule(
                "trend_refresh", trend_delay, self._refresh_dashboard_trends_if_visible
            )
        self._startup_tasks.schedule(
            "policy_check", STARTUP_POLICY_DELAY_MS, self._check_policy_change
        )
        self._startup_tasks.schedule(
            "llm_refresh",
            STARTUP_LLM_DELAY_MS,
            lambda: self._request_llm_refresh(force=False),
        )
        if self.config.get("monitor.ignore_scope_notice", False) and not self.config.get(
            "monitor.ignore_scope_toast_shown", False
        ):
            self._startup_tasks.schedule(
                "ignore_notice",
                STARTUP_NOTICE_DELAY_MS,
                self._show_ignore_scope_notice_if_visible,
            )
        self._schedule_welcome_dialog()
        from ..core import project_links

        has_update_source = (
            bool(str(self.config.get("update.feed_dir", "") or "").strip())
            or project_links.repo_configured()
        )
        should_check_update = (
            not self._update_checked
            and not getattr(self, "_update_check_scheduled", False)
            and not getattr(self, "_update_check_running", False)
            and not getattr(self, "_update_debounce_pending", False)
            and bool(self.config.get("update.auto_update", False))
            and has_update_source
        )
        if should_check_update and self._startup_tasks.schedule(
            "update_check", STARTUP_UPDATE_DELAY_MS, self._run_scheduled_update_check
        ):
            self._update_check_scheduled = True

    def _refresh_dashboard_trends_if_visible(self) -> None:
        if self._quitting or not self.isVisible():
            return
        store = getattr(self, "trend_store", None)
        if store is None:
            return
        self.dashboard.refresh_trends_now()
        self._trend_initial_refresh_done = True

    def _show_ignore_scope_notice_if_visible(self) -> None:
        if self._quitting or not self.isVisible():
            return
        self._show_ignore_scope_notice()

    def _run_scheduled_update_check(self) -> None:
        """执行首次露头延迟检查；避免窗口短时间内反复显示时排队多次检查。"""
        self._update_check_scheduled = False
        if getattr(self, "_quitting", False):
            return
        if getattr(self, "_update_debounce_pending", False):
            return
        self._auto_check_update()

    # ------------------------------------------------------------------
    # 首次启动欢迎弹窗
    # ------------------------------------------------------------------
    def _schedule_welcome_dialog(self) -> None:
        if getattr(self, "_welcome_dialog_scheduled", False):
            return
        if self._quitting or not self._welcome_dialog_allowed():
            return
        if not self._startup_tasks.schedule(
            "welcome_dialog", STARTUP_WELCOME_DELAY_MS, self._maybe_show_welcome_dialog
        ):
            return
        self._welcome_dialog_scheduled = True

    def _welcome_dialog_allowed(self) -> bool:
        from .welcome_dialog import should_show_welcome

        return bool(should_show_welcome(self.config))

    def _maybe_show_welcome_dialog(self) -> None:
        if getattr(self, "_quitting", False):
            return
        if not self._welcome_dialog_allowed():
            return
        if getattr(self, "_welcome_dialog", None) is not None:
            return
        if not self.isVisible():
            # 首次 showEvent 后窗口若很快隐藏（如启动即最小化），允许下次显示时重新调度。
            self._welcome_dialog_scheduled = False
            return
        from .welcome_dialog import WelcomeDialog

        dialog = WelcomeDialog(self.config, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        self._welcome_dialog = dialog

        def _cleanup(*_args: Any, d: Any = dialog) -> None:
            if getattr(self, "_welcome_dialog", None) is d:
                self._welcome_dialog = None

        dialog.finished.connect(_cleanup)
        dialog.actionRequested.connect(self._on_welcome_action)
        dialog.open()

    def _on_welcome_action(self, action: str) -> None:
        """首启向导完成后的统一收尾：刷新配置驱动的界面、语言/主题并执行首个动作。"""
        if getattr(self, "_quitting", False):
            return
        dialog = self.sender()
        language_changed = bool(getattr(dialog, "language_changed", False))
        appearance_changed = bool(getattr(dialog, "appearance_changed", False))
        self._on_behavior_changed()
        if language_changed:
            self._on_language_applied("")
        if appearance_changed:
            self._apply_theme()
            self._sync_settings_theme_mode()
        self._sync_settings_after_wizard()
        if action == "cleanup":
            self._clean_all()

    def _sync_settings_after_wizard(self) -> None:
        """向导可能修改了开关/启动延迟；设置页若已构建立即对齐控件，不必重启。"""
        page = self._settings_page
        if page is None:
            return
        for attr, key in (
            ("sw_startup", "general.run_at_startup"),
            ("sw_start_min", "general.start_minimized"),
            ("sw_tray_icon", "general.show_tray_icon"),
            ("sw_tray", "general.minimize_to_tray_on_close"),
        ):
            widget = getattr(page, attr, None)
            if widget is not None and hasattr(widget, "setChecked"):
                widget.blockSignals(True)
                widget.setChecked(bool(self.config.get(key, False)))
                widget.blockSignals(False)
        combo = getattr(page, "cmb_boot_delay", None)
        if combo is not None and hasattr(combo, "findData"):
            delay = int(self.config.get("monitor.start_delay_seconds", 0) or 0)
            index = combo.findData(delay)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        refresh = getattr(page, "refresh_language_labels", None)
        if callable(refresh):
            refresh()

    def _on_dashboard_guard_changed(self, enabled: bool) -> None:
        """简单模式面板切换自动守护：配置已由面板写入，这里同步服务与界面。"""
        if getattr(self, "_quitting", False):
            return
        self._sync_guard_after_config_change()
        if self._settings_page is not None and hasattr(
            self._settings_page, "apply_experience_mode"
        ):
            self._settings_page.apply_experience_mode()
        self.status_strip.show_message("自动守护已开启" if enabled else "自动守护已关闭", 3000)

    def _current_update_config_signature(self) -> Tuple[str, str, bool]:
        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable").strip().lower()
        auto = bool(self.config.get("update.auto_update", False))
        return (channel, feed, auto)

    def _sync_update_config_after_change(self) -> None:
        """AP99：仅当 update.* 配置实际变化时复位检查状态并按需节流重查。"""
        self._sync_update_timer()
        signature = self._current_update_config_signature()
        if signature == getattr(self, "_update_config_signature", None):
            return
        self._update_config_signature = signature
        self._update_checked = False
        self._last_update_result = None
        self._last_update_notified = ""
        if getattr(self, "_update_check_running", False):
            self._update_check_generation = getattr(self, "_update_check_generation", 0) + 1
            self._update_check_running = False
        self._update_debounce_token = getattr(self, "_update_debounce_token", 0) + 1
        self._update_debounce_pending = False
        page = getattr(self, "_settings_page", None)
        if page is not None and hasattr(page, "_reset_update_check_state_from_config"):
            page._reset_update_check_state_from_config()
        if getattr(self, "_quitting", False):
            return
        if not signature[2]:
            return
        from ..core import project_links

        if not signature[1] and not project_links.repo_configured():
            return
        token = self._update_debounce_token
        self._update_debounce_pending = True
        delay = max(0, int(getattr(self, "UPDATE_CONFIG_DEBOUNCE_MS", 2000)))
        QTimer.singleShot(
            delay,
            self,
            lambda tok=token: self._run_debounced_update_check(tok),
        )

    def _run_debounced_update_check(self, token: int) -> None:
        if token != getattr(self, "_update_debounce_token", 0):
            return
        self._update_debounce_pending = False
        if getattr(self, "_quitting", False):
            return
        from ..core import update_channel

        if not update_channel.auto_check_enabled(self.config):
            return
        self._auto_check_update()

    def _sync_update_timer(self) -> None:
        if not hasattr(self, "_update_timer"):
            return
        from ..core import update_channel

        enabled = update_channel.auto_check_enabled(self.config)
        if enabled and not self._update_timer.isActive():
            self._update_timer.start()
        elif not enabled and self._update_timer.isActive():
            self._update_timer.stop()

    def _auto_check_update(self) -> None:
        """AP95 / AP96：后台检查本地更新源；只提示已验签候选，绝不暂存或安装。"""
        if getattr(self, "_quitting", False):
            return
        from ..core import update_channel

        if not update_channel.auto_check_enabled(self.config):
            self._sync_update_timer()
            return
        if getattr(self, "_update_check_running", False):
            return
        from ..core import github_update, project_links

        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable")
        if not feed and project_links.repo_configured():
            # 未配置本地更新源时走 GitHub Releases 在线检查（仅提示，不自动下载安装）。
            bridge = getattr(self, "_online_check_bridge", None)
            if bridge is None:
                try:
                    info = github_update.check_latest(channel)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("在线自动检查更新失败：%s", exc)
                    return
                MainWindow._apply_auto_online_result(self, info)
                return
            self._update_check_generation += 1
            self._update_check_running = True
            self._arm_update_check_watchdog(self._update_check_generation)
            start_online_check(bridge, self._update_check_generation, channel)
            return
        bridge = getattr(self, "_update_check_bridge", None)
        if bridge is None:
            # 无 Qt 事件循环的轻量测试桩：共享同一结果处理，不另起分支逻辑。
            try:
                result = update_channel.check_feed(feed, channel)
            except Exception as exc:  # noqa: BLE001 - 更新旁路检查不影响主流程
                logger.debug("自动检查更新失败：%s", exc)
                return
            MainWindow._apply_auto_update_result(self, result)
            return
        self._update_check_generation += 1
        self._update_check_running = True
        self._arm_update_check_watchdog(self._update_check_generation)
        start_update_check(bridge, self._update_check_generation, feed, channel)

    def _arm_update_check_watchdog(self, generation: int) -> None:
        """AP138（L-7）：后台线程若因桥接对象销毁等原因没能回报，超时后释放忙标志。"""
        from ..core import github_update

        timeout_ms = int((github_update.CHECK_TOTAL_DEADLINE_S + 5.0) * 1000)
        QTimer.singleShot(
            timeout_ms,
            self,
            lambda gen=generation: self._clear_stale_update_check_running(gen),
        )

    def _clear_stale_update_check_running(self, generation: int) -> None:
        if generation == getattr(self, "_update_check_generation", 0):
            self._update_check_running = False

    def _on_auto_online_done(self, generation: int, info: Any) -> None:
        if getattr(self, "_quitting", False):
            return
        if generation != getattr(self, "_update_check_generation", 0):
            return
        try:
            self._apply_auto_online_result(info)
        finally:
            self._update_check_running = False

    def _on_auto_online_failed(self, generation: int, message: str) -> None:
        if getattr(self, "_quitting", False):
            return
        if generation != getattr(self, "_update_check_generation", 0):
            return
        logger.debug("在线自动检查更新失败：%s", message)
        from ..core import github_update

        try:
            self._apply_auto_online_result(
                github_update.OnlineUpdateInfo(
                    ok=False,
                    status="network_error",
                    channel=str(self.config.get("update.channel", "stable") or "stable"),
                    error=message or "在线检查失败",
                )
            )
        finally:
            self._update_check_running = False

    def _apply_auto_online_result(self, info: Any) -> None:
        """在线自动检查只做提示；下载与安装仍需用户在设置页显式确认。"""
        self._update_checked = True
        self._last_online_result = info
        page = getattr(self, "_settings_page", None)
        if page is not None and hasattr(page, "_apply_external_online_result"):
            page._apply_external_online_result(info)
        if not getattr(info, "update_available", False):
            return
        marker = f"online|{getattr(info, 'version', '')}"
        if marker == self._last_online_notified:
            return
        self._last_online_notified = marker
        version = str(getattr(info, "version", "") or "")
        self.status_strip.show_message(
            _i18n.tr(
                "发现新版本 {version}；请到 设置 → 运行 → 维护 → 软件更新 查看"
                "（安装版可软件内更新，便携版/单文件版请到项目页下载）",
                version=version,
            ),
            12000,
        )
        self._notify(
            KIND_SYSTEM,
            _i18n.tr("发现可用更新"),
            _i18n.tr(
                "新版本 {version} 已发布，请到 设置 → 运行 → 维护 → 软件更新 查看", version=version
            ),
            LEVEL_INFO,
        )

    def _on_auto_update_done(self, generation: int, result: Any) -> None:
        if getattr(self, "_quitting", False):
            return
        if generation != getattr(self, "_update_check_generation", 0):
            return
        try:
            self._apply_auto_update_result(result)
        finally:
            self._update_check_running = False

    def _on_auto_update_failed(self, generation: int, message: str) -> None:
        if getattr(self, "_quitting", False):
            return
        if generation != getattr(self, "_update_check_generation", 0):
            return
        logger.debug("自动检查更新失败：%s", message)
        from ..core import update_channel

        feed = str(self.config.get("update.feed_dir", "") or "").strip()
        channel = str(self.config.get("update.channel", "stable") or "stable")
        result = update_channel.UpdateFeedResult(
            ok=False,
            status="error",
            channel=channel,
            feed_dir=feed,
            error=message or "更新检查失败",
        )
        try:
            self._apply_auto_update_result(result)
        finally:
            self._update_check_running = False

    def _apply_auto_update_result(self, result: Any) -> None:
        """只在 GUI 主线程更新结果、去重标记与提示，绝不暂存 / 安装。"""
        self._update_checked = True
        self._last_update_result = result
        record = update_audit.record_check_result(result, trigger="auto")
        page = getattr(self, "_settings_page", None)
        if page is not None and hasattr(page, "_apply_external_update_result"):
            if hasattr(page, "_last_check_record"):
                page._last_check_record = record
            page._apply_external_update_result(result)
        preview = result.preview
        if not result.can_install or preview is None:
            return
        marker = f"{result.manifest_path}|{preview.version}"
        if marker == self._last_update_notified:
            return
        self._last_update_notified = marker
        self.status_strip.show_message(
            _i18n.tr(
                "发现已验签更新 {version}（{channel} 通道）；不会自动安装，"
                "请到 设置 → 运行 → 维护 → 软件更新 查看",
                version=preview.version,
                channel=result.channel,
            ),
            12000,
        )
        self._notify(
            KIND_SYSTEM,
            _i18n.tr("发现可用更新"),
            _i18n.tr(
                "更新 {version} 已通过验签，不会自动安装，请到 设置 → 运行 → 维护 → 软件更新 查看",
                version=preview.version,
            ),
            LEVEL_INFO,
        )

    def _check_policy_change(self) -> None:
        """磁盘企业策略与启动快照不同：状态条 + 通知中心提示重启后生效。"""
        if self._quitting:
            return
        try:
            change = self.config.check_policy_change()
        except Exception as exc:  # noqa: BLE001 - 策略旁路检查不影响主流程
            logger.debug("检查企业策略变更失败：%s", exc)
            return
        if not change.changed:
            self._last_policy_change_notified = ""
            return
        marker = change.new_fingerprint or change.message
        if marker == self._last_policy_change_notified:
            return
        self._last_policy_change_notified = marker
        self.status_strip.show_message(change.message, 12000)
        title = "企业策略已变更" if change.ok else "企业策略校验失败"
        self._notify(
            KIND_SYSTEM,
            title,
            change.message,
            LEVEL_WARN,
        )
        if change.ok:
            self.tray_controller.notify(APP_NAME, change.message, warning=True)
        if self._settings_page is not None:
            self._settings_page._refresh_policy_state()

    def _sync_motion_state(self) -> None:
        """窗口可见且应用在前台才允许动效；隐藏 / 最小化 / 切到别的应用立刻暂停。"""
        app = QApplication.instance()
        visible = self.isVisible() and not self.isMinimized()
        active = (
            True if app is None else app.applicationState() == Qt.ApplicationState.ApplicationActive
        )
        motion.hub.set_foreground(bool(visible and active))

    def _on_app_state_changed(self, _state) -> None:
        self._sync_motion_state()

    def prepare_hidden_residency(self) -> None:
        """启动即隐藏到托盘时调用：此时窗口从未 show，hideEvent 不会触发。

        AP93：`--recover` / 开机自启隐藏分支需要显式安排一次闲置工作集修剪，
        否则要等到第一次显示再隐藏或唤醒脉冲才把常驻工作集降下来；同时把
        扫描间隔切到托盘后台档位（可见时由 showEvent 恢复）。
        """
        self._sync_scan_interval()
        self._schedule_self_trim()
        if not self._quitting:
            self._page_hibernate_timer.start()

    def _hibernate_inactive_pages_when_hidden(self) -> None:
        """隐藏驻留时卸载未显示的懒加载页面；当前页保留以免丢失未提交草稿。"""
        if self._quitting or self.isVisible():
            return
        released = self._hibernate_inactive_pages()
        if released:
            logger.info("窗口已隐藏，释放 %d 个非当前页面以降低后台驻留", released)
            self._trim_retry_timer.start(250)

    def _hibernate_inactive_pages(self) -> int:
        """卸载所有非当前页；返回释放数量。只处理 1..5 号懒加载页。"""
        current = self.stack.currentIndex()
        released = 0
        for index in (1, 2, 3, 4, 5):
            if index == current:
                continue
            if self._hibernate_page(index):
                released += 1
        return released

    def _hibernate_page(self, index: int) -> bool:
        if index not in (1, 2, 3, 4, 5) or index == self.stack.currentIndex():
            return False
        self._cancel_page_build(index)
        self._drop_page_placeholder(index)
        refresh = self._page_refresh_timers.pop(index, None)
        if refresh is not None:
            refresh.stop()
            refresh.deleteLater()
        if index == 2:
            pending = self._pending_settings_page
            if pending is not None:
                draft = getattr(pending, "_appearance_draft", None)
                if draft is not None and bool(getattr(draft, "has_changes", False)):
                    return False
                self._cancel_pending_settings_build()
        page = self._page_widget(index)
        if page is None:
            return False
        if index == 2:
            draft = getattr(page, "_appearance_draft", None)
            if draft is not None and bool(getattr(draft, "has_changes", False)):
                # 有未应用的设置草稿：保留页面，避免隐藏到托盘时悄悄丢失
                return False
            cancel_check = getattr(page, "_cancel_update_check", None)
            if callable(cancel_check):
                cancel_check()
            cancel_online = getattr(page, "_cancel_online_update", None)
            if callable(cancel_online):
                cancel_online()
        attr = {
            1: "_history_page",
            2: "_settings_page",
            3: "_help_page",
            4: "_startup_page",
            5: "_disk_page",
        }[index]
        parent = page.parentWidget()
        layout = parent.layout() if parent is not None else None
        if layout is not None:
            layout.removeWidget(page)
        page.hide()
        page.deleteLater()
        setattr(self, attr, None)
        self._dirty_locale_pages.discard(index)
        self._page_refresh_at.pop(index, None)
        return True

    def _schedule_self_trim(self) -> None:
        """窗口不可见时给自己做一次 EmptyWorkingSet，之后每 60 秒补一次（AP93：原 5 分钟
        间距会让隐藏扫描期间的工作集爬到 30 MB 以上，收紧到 1 分钟以稳定守住
        托盘工作集 < 30 MB 预算；修剪只归还工作集页，不改变私有提交）。

        晚 800ms 执行：让「关窗 → 托盘气泡」这类收尾绘制先跑完，否则刚清掉的页
        马上又被缺页读回来。可见状态下调用只会让下一次重绘变慢，所以这里只排
        一次并靠 `_trim_self_now` 复查可见性。
        """
        if self._quitting or not bool(self.config.get("ui.trim_on_hide", True)):
            return
        self._trim_retry_timer.start(800)
        self._trim_timer.start()

    def _trim_self_now(self) -> None:
        if self._quitting or self.isVisible():
            self._trim_timer.stop()
            self._trim_retry_timer.stop()
            return
        scan_service = getattr(self, "scan_service", None)
        if scan_service is not None and getattr(scan_service, "busy", False):
            # 扫描进行中不抢主线程与工作集页，等这一轮结束再重试
            if not self._trim_retry_timer.isActive():
                self._trim_retry_timer.start(TRIM_RETRY_MS)
            return
        before = own_memory_counters()
        ok, message = trim_own_working_set()
        if not ok:
            logger.debug("自身工作集修剪跳过：%s", message)
            return
        after = own_memory_counters()
        if before and after:
            logger.info(
                "窗口已隐藏，自身工作集 %.1f → %.1f MB（私有工作集 %.1f → %.1f MB）",
                before[1] / 2**20,
                after[1] / 2**20,
                before[2] / 2**20,
                after[2] / 2**20,
            )

    def _connect_pages(self) -> None:
        """页面 → 窗口：页面只表达意图，具体动作由窗口/服务完成。"""
        self.dashboard.cleanupPids.connect(self._on_cleanup_pids)
        self.dashboard.cleanupAll.connect(self._clean_all)
        self.dashboard.guardChanged.connect(self._on_dashboard_guard_changed)
        self.dashboard.autoScanChanged.connect(self._on_dashboard_auto)
        self.dashboard.refreshRequested.connect(self._manual_refresh)
        self.dashboard.addAgentRequested.connect(lambda: self._switch_page(2))
        self.dashboard.unmatchedRuleRequested.connect(self._on_unmatched_rule)
        self.dashboard.unmatchedQuickAddRequested.connect(self._on_unmatched_quick_add)
        self.dashboard.unmatchedIgnoreRequested.connect(self._on_unmatched_ignore)
        self.dashboard.agentLimitChanged.connect(self._on_agent_limit_changed)
        self.dashboard.outcomeSkipRequested.connect(self._on_outcome_skip_requested)
        self.dashboard.ecoApplyRequested.connect(self._on_eco_apply)
        self.dashboard.ecoRestoreRequested.connect(self._on_eco_restore_rule)
        self.dashboard.llmRefreshRequested.connect(self._on_llm_refresh_clicked)
        self.dashboard.llmUnloadRequested.connect(self._on_llm_unload)
        self.dashboard.llmUnloadAllRequested.connect(self._on_llm_unload_all)
        self.dashboard.notificationsRequested.connect(self._open_notification_center)
        self.dashboard.adaptiveRequested.connect(
            lambda mode: self._on_adaptive_requested(mode, from_onboarding=True)
        )
        self.dashboard.statusMessage.connect(lambda msg: self.status_strip.show_message(msg, 5000))

        # 设置页的信号在它被真正建出来时才连（见 _build_settings_page）：
        # 早连就得早建，懒加载等于没做。
        # 记录页的信号也在它被建出来时才连（见 _build_history_page）。

    def _on_cleanup_skip_changed(self) -> None:
        """建议卡改了跳过名单：刷新预估与设置页的名单摘要。"""
        self.dashboard.refresh_cleanup_estimate()
        if self._settings_page is not None:
            self._settings_page.refresh_cleanup_skip()

    def _maybe_disk_reminder(self, now: Optional[float] = None) -> bool:
        """AP85：可选的磁盘清理计划提醒——只发通知，不自动删文件或清盘。

        每 60 秒最多检查一次；默认关闭。锚点取上次提醒与上次成功清理的较新者，
        到期后写回 meta.disk_last_reminder_ts，下一轮间隔内不会重复打扰。
        """
        current = time.time() if now is None else float(now)
        next_check = float(getattr(self, "_disk_reminder_next_check", 0.0) or 0.0)
        if current < next_check:
            return False
        self._disk_reminder_next_check = current + 60.0
        try:
            if not bool(self.config.get("cleanup.disk_reminder_enabled", False)):
                return False
            days = self.config.get("cleanup.disk_reminder_days", 30)
            last_reminder = float(self.config.get("meta.disk_last_reminder_ts", 0.0) or 0.0)
            record = load_last_clean(datadir.disk_state_path())
            last_clean = record.timestamp if record is not None and record.ok_count > 0 else 0.0
            status = reminder_status(
                True,
                days,
                current,
                last_reminder_ts=last_reminder,
                last_clean_ts=last_clean,
            )
            if not status.due:
                return False
            self.config.set("meta.disk_last_reminder_ts", current)
        except Exception as exc:  # noqa: BLE001 - 提醒判定失败不影响扫描主流程
            logger.debug("磁盘清理提醒检查失败：%s", exc)
            return False
        title = _i18n.tr("该检查磁盘清理了")
        body = _i18n.tr(
            "已到磁盘清理提醒间隔；打开「磁盘清理」页扫描并按需手动勾选清理。"
            "只提醒，不会自动删除任何文件。"
        )
        self._notify(KIND_SYSTEM, title, body, LEVEL_INFO)
        self.status_strip.show_message(title, 6000)
        if not self.isVisible():
            self.tray_controller.notify(APP_NAME, title)
        if self._disk_page is not None:
            self._disk_page._refresh_reminder_status()
        return True

    def _expire_timed_skips(self) -> bool:
        """AP83：限时跳过到期自动恢复，并同步控制台预估 / 设置页 / 记录页。

        每轮扫描调用；没有到期项时 `Config.expire_cleanup_skips()` 不写盘，
        所以正常路径几乎没有额外开销。手动按 Agent 恢复走原有按钮 / 命令。
        """
        expired = self.config.expire_cleanup_skips()
        if not expired:
            return False
        names = [
            str((self.config.get_rule(rule_id) or {}).get("name") or rule_id) for rule_id in expired
        ]
        self.dashboard.refresh_cleanup_estimate()
        if self._settings_page is not None:
            self._settings_page.refresh_cleanup_skip()
        if self._history_page is not None:
            self._history_page.refresh()
        if not self._quitting:
            self.status_strip.show_message(
                _i18n.tr(
                    "限时跳过已到期，已自动恢复：{names}",
                    names=_i18n.join_list(names),
                ),
                6000,
            )
        return True

    def _on_cleanup_skip_changed_from_settings(self) -> None:
        """设置页「全部恢复」：建议卡按钮状态也要立刻回到可再跳过。"""
        self.dashboard.refresh_cleanup_estimate()
        if self._history_page is not None:
            self._history_page.refresh()

    def _on_sidebar_drag_started(self) -> None:
        self._sidebar_drag_start = self.sidebar.width()

    def _set_sidebar_width(self, width: int, custom: bool = True) -> None:
        token = self.tokens
        width = max(token.sp(184), min(token.sp(320), int(width)))
        anim = getattr(self, "_sidebar_snap_anim", None)
        if anim is not None and anim.state() == QVariantAnimation.State.Running:
            anim.stop()
        self.sidebar.setFixedWidth(width)
        self._sidebar_custom = custom
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast._reposition()

    def _on_sidebar_dragged(self, dx: int) -> None:
        self._set_sidebar_width(self._sidebar_drag_start + dx)

    def _on_sidebar_step(self, delta: int) -> None:
        self._set_sidebar_width(self.sidebar.width() + delta)

    def _on_sidebar_reset(self) -> None:
        """AuiResizable 式吸合复位：220ms 平滑回默认宽度，低动效/后台直接落位。"""
        target = self.tokens.sp(236)
        start = self.sidebar.width()
        self._sidebar_custom = False
        dur = 0 if bool(self.config.get("monitor.low_spec_mode", False)) else motion.duration(220)
        if start == target or dur <= 0:
            self._set_sidebar_width(target, custom=False)
        else:
            anim = getattr(self, "_sidebar_snap_anim", None)
            if anim is None:
                anim = QVariantAnimation(self)
                anim.setEasingCurve(QEasingCurve.OutCubic)
                anim.valueChanged.connect(lambda value: self._apply_sidebar_snap(int(value)))
                self._sidebar_snap_anim = anim
            anim.stop()
            anim.setDuration(dur)
            anim.setStartValue(float(start))
            anim.setEndValue(float(target))
            anim.start()
        self.status_strip.show_message("侧边栏宽度已复位", 2000)

    def _apply_sidebar_snap(self, width: int) -> None:
        self.sidebar.setFixedWidth(max(self.tokens.sp(184), min(self.tokens.sp(320), width)))
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast._reposition()

    def _build_sidebar(self) -> QWidget:
        token = self.tokens
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(token.sp(236))

        column = QVBoxLayout(sidebar)
        column.setContentsMargins(token.sp(14), token.sp(16), token.sp(14), token.sp(14))
        column.setSpacing(token.sp(6))

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        section = QLabel("工作区")
        section.setObjectName("SidebarSection")
        column.addWidget(section)
        # 侧栏视觉顺序与页面栈下标解耦：启动项（下标 4）与磁盘清理（下标 5）
        # 是后加的页面，放在记录与设置之间，同时保留控制台/记录/设置/帮助原有下标不变。
        entries = [
            (0, "gauge", "控制台"),
            (1, "history", "记录"),
            (4, "power", "启动项"),
            (5, "trash", "磁盘清理"),
            (2, "sliders", "设置"),
            (3, "help", "帮助"),
        ]
        self.nav_buttons: List[NavButton] = []
        # 侧栏视觉顺序 -> 页面栈下标：键盘方向键、Ctrl+Tab 都按这个顺序走。
        self._nav_page_order: List[int] = [index for index, _icon, _text in entries]
        # 导航按钮收进圆角轨道：选中态由 GooeyNavDock 自绘粘滞胶囊指示器，
        # 按钮自身保持透明，切换页面时胶囊先拉伸再回弹落位。
        self.nav_dock = GooeyNavDock()
        column.addWidget(self.nav_dock)
        nav_total = len(entries)
        for visual_index, (index, icon_name, text) in enumerate(entries):
            button = NavButton(icon_name, text)
            button.setChecked(index == 0)
            button.set_nav_position(visual_index, nav_total)
            button.clicked.connect(lambda _checked=False, i=index: self._switch_page(i))
            button.navigateRequested.connect(self._on_nav_navigate)
            self.nav_group.addButton(button, index)
            self.nav_buttons.append(button)
            self.nav_dock.add_button(button)
        self.nav_dock.select(0, animate=False)
        # 显式把侧栏按钮按视觉顺序串进 Tab 链，保证 Tab / Shift+Tab 顺序稳定。
        set_tab_chain(self.nav_buttons)

        column.addStretch(1)

        footer = QFrame()
        footer.setObjectName("SidebarCard")
        footer_column = QVBoxLayout(footer)
        footer_column.setContentsMargins(token.sp(12), token.sp(10), token.sp(12), token.sp(10))
        footer_column.setSpacing(token.sp(6))

        status_row = QHBoxLayout()
        status_row.setSpacing(token.sp(6))
        self._footer_dot = QLabel()
        status_row.addWidget(self._footer_dot)
        self._footer_state = QLabel("后台监控中")
        self._footer_state.setTextFormat(Qt.PlainText)
        self._footer_state.setObjectName("FieldDesc")
        self._footer_state.setWordWrap(True)
        status_row.addWidget(self._footer_state, 1)
        footer_column.addLayout(status_row)

        self.lbl_scan = QLabel("—")
        self.lbl_scan.setTextFormat(Qt.PlainText)
        self.lbl_scan.setObjectName("Mono")
        self.lbl_scan.setWordWrap(True)
        self.lbl_scan.setStyleSheet(f"font-size: {token.fs(10)}px; color: {token.text_faint};")
        self.lbl_scan.setToolTip("最近一轮扫描总耗时；分阶段明细见 设置 → 运行 → 扫描性能")
        footer_column.addWidget(self.lbl_scan)

        self.lbl_privilege = QLabel("")
        self.lbl_privilege.setTextFormat(Qt.PlainText)
        self.lbl_privilege.setObjectName("ChipDim")
        self.lbl_privilege.setAlignment(Qt.AlignCenter)
        self.lbl_privilege.setWordWrap(True)
        self.lbl_privilege.setStyleSheet(f"font-size: {token.fs(10)}px;")
        footer_column.addWidget(self.lbl_privilege)

        # 静音是「看不见的状态」：不给入口，用户会忘了自己静音过谁
        self.btn_muted = QPushButton("")
        self.btn_muted.setObjectName("ChipDim")
        self.btn_muted.setCursor(Qt.PointingHandCursor)
        self.btn_muted.setVisible(False)
        self.btn_muted.clicked.connect(self._on_reset_alert_mutes)
        footer_column.addWidget(self.btn_muted)

        column.addWidget(footer)
        return sidebar

    # ------------------------------------------------------------------
    # 服务
    # ------------------------------------------------------------------
    def _build_services(self) -> None:
        self._process_samples: List[ProcessSample] = []
        self._guard_cleanup_actions: List[GuardAction] = []
        self._last_guard_state = "off"

        self.guard_service = GuardService(self.config, self)
        self.guard_service.stateChanged.connect(self._on_guard_state_changed)

        self.scan_service = ScanService(
            self.scanner,
            self.config.enabled_rules,
            lambda: self.config.section("monitor"),
            self,
            context_provider=self._capture_scan_context,
            guard_provider=self._guard_is_enabled,
        )
        self.scan_service.statusesReady.connect(self._on_statuses)
        self.scan_service.timingsReady.connect(self._on_scan_timings)
        self.scan_service.unmatchedReady.connect(self._on_unmatched)
        self.scan_service.processSamplesReady.connect(self._on_process_samples)
        self.scan_service.failed.connect(self._on_scan_failed)

        self.cleanup_service = CleanupService(self)
        self.cleanup_service.started.connect(self._on_cleanup_started)
        self.cleanup_service.finished.connect(self._on_cleanup_finished)

        # 定时清理：控制器只负责「该不该清了」，真正执行与记账仍在 MainWindow
        self.schedule_controller = ScheduleController(self.config, self)
        self.schedule_controller.due.connect(self._on_schedule_due)
        self.schedule_controller.sync()

        self.alerts = AlertManager(self.config, self)
        self.alerts.cleanRequested.connect(self._on_alert_clean)
        self.alerts.clean_handler = self._on_alert_clean
        self.alerts.openRequested.connect(self._on_alert_open)
        self.alerts.systemWarning.connect(self._on_system_warning)
        self.alerts.muteChanged.connect(self._on_alert_mutes_changed)
        self.alerts.suppressed.connect(self._on_alert_suppressed)
        self.alerts.snoozed.connect(self._on_alert_snoozed)
        self.alerts.alertShown.connect(self._on_alert_shown)
        self.alerts.stateChanged.connect(self._sync_dnd_ui)
        # 场景避让：告警层不自己探 Win32，读主窗口这一轮的快照
        self.alerts.presence_provider = lambda: self._presence_now
        self.alerts.workload_provider = lambda: self._workload_now
        self.alerts.avoided.connect(self._on_scene_avoided)
        self.alerts.guard_protected_ids_provider = self._guard_target_ids

        self.tray_controller = TrayController(self.config, self)
        self.tray_controller.showRequested.connect(self._toggle_visible)
        self.tray_controller.cleanAllRequested.connect(self._clean_all)
        self.tray_controller.settingsRequested.connect(lambda: self._switch_page(2, show=True))
        self.tray_controller.helpRequested.connect(lambda: self._switch_page(3, show=True))
        self.tray_controller.quitRequested.connect(self._quit)
        self.tray_controller.autoScanToggled.connect(self._on_tray_auto)
        self.tray_controller.muteResetRequested.connect(self._on_reset_alert_mutes)
        self.tray_controller.scheduleSkipToggled.connect(self._on_schedule_skip_toggled)
        self.tray_controller.pauseToggled.connect(self._on_tray_pause_toggled)
        self.tray_controller.silentToggled.connect(self._on_tray_silent_toggled)

        # 托盘与告警不是窗口的子控件，主题重放需要显式登记
        self.theme_registry.register(self.tray_controller)
        self.theme_registry.register(self.alerts)

        # 内存趋势（v0.51.0）：库在首次写入时才建文件；这里只登记路径与保留天数
        self.trend_store = TrendStore(
            self.config.trend_path,
            retention_days=clamp_retention(self.config.get("monitor.trend_retention_days", 14)),
        )
        # AP114：高频扫描路径的趋势 / 归因写入交给单线程队列，GUI 线程不再同步写库。
        self.trend_writer = TrendWriter(self.config.trend_path, self)
        self.trend_writer.written.connect(self._on_trend_written)
        # 首次趋势卡查询会打开/建库（冷启动约 30 ms），延后到首屏任务里执行
        self.dashboard.attach_trend_store(self.trend_store, refresh=False)
        self.alerts.attach_trend_store(self.trend_store)
        # 归因事件基线（v0.68.0 / AP75）：首轮扫描 / 首次模型探测只建基线不写事件，
        # 避免把启动时已经存在的进程与模型全部误记成「新出现」。
        self._trend_initial_refresh_done = False
        self._attr_scan_ready = False
        self._attr_running: Dict[str, str] = {}
        self._attr_processes: Dict[str, Set[int]] = {}
        self._attr_llm_known: Optional[
            Dict[Tuple[str, str], Tuple[llm_core.ProviderState, llm_core.LoadedModel]]
        ] = None

        # 省内存模式（v0.53.0）：启动时清掉已退出进程的账本；总开关关闭却留有
        # 账本（上次异常退出没来得及恢复）则按原值恢复，不让进程一直背着低优先级
        try:
            store = self.config.eco_store
            if store.load():
                if bool(self.config.get("eco.enabled", False)):
                    eco.prune_dead(store)
                else:
                    extra_protected = self.config.get("cleanup.protected_process_names", [])
                    if not isinstance(extra_protected, list):
                        extra_protected = []
                    recovered = eco.restore_all(
                        store, protected=[str(name) for name in extra_protected]
                    )
                    if recovered.failed:
                        logger.warning(
                            "启动恢复省内存模式时有 %d 个条目未恢复：%s",
                            len(recovered.failed),
                            recovered.failed[0][1],
                        )
                    logger.info(
                        "启动时恢复上次残留的省内存模式：%d 个进程", recovered.restored_count
                    )
        except Exception as exc:  # noqa: BLE001 - 整理账本失败不能影响启动
            logger.warning("启动时整理省内存账本失败：%s", exc)

    def _setup_tray(self) -> None:
        if not self.tray_controller.setup():
            self.status_strip.show_message(
                with_next_step(
                    _i18n.tr("系统托盘不可用，关闭窗口将直接退出。"), "tray_unavailable"
                ),
                8000,
            )

    def _show_crash_banner(self) -> None:
        """发现上次异常退出时，在状态条给出可操作入口，不弹模态框。"""
        if not self._crash_info:
            return
        from ..session import describe

        self.status_strip.show_crash(describe(self._crash_info))
        self.status_strip.crashPackRequested.connect(self._export_crash_diag)
        self.status_strip.crashLogRequested.connect(self._open_crash_log)

    def _export_crash_diag(self) -> None:
        from ..core.diagnostic import DiagnosticError, build_pack

        documents = Path.home() / "Documents"
        if not documents.is_dir():
            documents = Path.home()
        default = str(documents / time.strftime("RamC-diag-%Y%m%d-%H%M.zip"))
        path, _filter = QFileDialog.getSaveFileName(
            self, "导出诊断包（含上次崩溃标记）", default, "Zip 诊断包 (*.zip)"
        )
        if not path:
            return
        try:
            saved = build_pack(self.config, Path(path), scan=False)
        except DiagnosticError as exc:
            QMessageBox.warning(
                self, "导出失败", escape_qt_text(with_next_step(str(exc), "export_failed"))
            )
            return
        self.status_strip.hide_crash()
        QMessageBox.information(
            self,
            "诊断包已生成",
            escape_qt_text(f"已写入：\n{saved}\n\n上次会话标记已放在 last_crash.json。"),
        )

    def _open_crash_log(self) -> None:
        from ..log import log_dir

        path = log_dir() / "ramc.log"
        if not path.exists():
            self.status_strip.show_message("还没有日志文件，先运行一段时间再查看", 5000)
            return
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.status_strip.hide_crash()
            self.status_strip.show_message(f"已打开日志：{path}", 6000)
        else:
            self.status_strip.show_message(f"无法打开日志，请手动查看：{path}", 8000)

    def _setup_shortcuts(self) -> None:
        """全局快捷键：不碰鼠标也能扫描、切页、开设置、帮助与托盘菜单。

        QShortcut 的生命周期挂在窗口上（parent=self），窗口销毁时自动释放；
        用 WindowShortcut 上下文，只在主窗口激活时生效，不会抢别的程序的键。
        AP86 起切页快捷键会把焦点落到目标页的关键控件，F1 打开帮助，
        Ctrl+Tab / Ctrl+Shift+Tab 按侧栏视觉顺序循环切页。
        """
        bindings = (
            (("F5", "Ctrl+R"), self._manual_refresh),
            (("F1",), lambda: self._switch_page(3, show=True, focus_page=True)),
            (("Ctrl+1",), lambda: self._switch_page(0, show=True, focus_page=True)),
            (("Ctrl+2",), lambda: self._switch_page(1, show=True, focus_page=True)),
            (("Ctrl+3",), lambda: self._switch_page(2, show=True, focus_page=True)),
            (("Ctrl+4",), lambda: self._switch_page(3, show=True, focus_page=True)),
            (("Ctrl+5",), lambda: self._switch_page(4, show=True, focus_page=True)),
            (("Ctrl+6",), lambda: self._switch_page(5, show=True, focus_page=True)),
            (("Ctrl+,",), lambda: self._switch_page(2, show=True, focus_page=True)),
            (("Ctrl+Tab",), lambda: self._cycle_page(1)),
            (("Ctrl+Shift+Tab",), lambda: self._cycle_page(-1)),
            (("Ctrl+F",), self._focus_search),
            (("Ctrl+Shift+M",), self._popup_tray_menu),
        )
        self._shortcut_map: Dict[str, QShortcut] = {}
        for keys, slot in bindings:
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.setObjectName(f"Shortcut_{key}")
                shortcut.activated.connect(slot)
                self._shortcut_map[key] = shortcut

    def _popup_tray_menu(self) -> None:
        if not self.tray_controller.popup_menu():
            self.status_strip.show_message("托盘图标未开启，无法弹出托盘菜单", 4000)

    # ------------------------------------------------------------------
    # 主题
    # ------------------------------------------------------------------
    def _apply_theme(self) -> None:
        self._theme_pending = False
        token = tk.Tokens(self.config)
        self.tokens = token
        tk.set_current(token)

        app = QApplication.instance()
        if app is not None:
            font = token.font(13, 400)
            if app.font() != font:
                app.setFont(font)
            # QApplication.setStyleSheet 不比较内容：同一份样式表重设一次也要
            # 对全部 590 个控件重新 polish（实测 ~620ms）。只改动效这类不进 QSS
            # 的开关时没必要付这笔钱，所以先比字符串。
            qss = build_stylesheet(token)
            if qss != self._last_qss:
                self._last_qss = qss
                self._theme_applied += 1
                # 整表重建时 Qt 会向全部控件派发样式事件；两个应用级 Python
                # 事件过滤器会对每个事件回调一次，实测占掉 40%+ 耗时。此处
                # 只影响 Polish/StyleChange（不涉及滚轮/失焦/Hide），临时摘下，
                # finally 立即恢复，避免主题落地时出现秒级卡顿。
                hover_filter = hover_guard.suspend_installed(app)
                wheel_filter = wheel_guard.suspend_installed(app)
                try:
                    app.setStyleSheet(qss)
                finally:
                    hover_guard.resume_installed(hover_filter, app)
                    wheel_guard.resume_installed(wheel_filter, app)

        # 窗口级尺寸与图标（不适合放进控件自己的 apply_theme）
        self.setWindowIcon(app_icon(token.accent))
        self.setMinimumSize(token.sp(980), token.sp(640))
        if getattr(self, "_sidebar_custom", False):
            self.sidebar.setFixedWidth(max(token.sp(184), min(token.sp(320), self.sidebar.width())))
        else:
            self.sidebar.setFixedWidth(token.sp(236))
        if self.sidebar.layout() is not None:
            layout_of(self.sidebar).setContentsMargins(
                token.sp(14), token.sp(16), token.sp(14), token.sp(14)
            )
            layout_of(self.sidebar).setSpacing(token.sp(6))
        self.status_strip.setFixedHeight(
            max(
                int(token.sp(34)),
                QFontMetrics(token.font(12, 400)).height() + int(token.sp(18)),
            )
        )
        layout_of(self.status_strip).setContentsMargins(token.sp(28), 0, token.sp(28), 0)
        layout_of(self.sidebar).activate()

        # 页面 / 卡片 / 自绘控件：谁实现了 apply_theme 就会被重放，新增控件不用改这里
        self.theme_registry.replay(self)
        self._refresh_sidebar_footer()
        self._update_status_metrics()

    def _on_theme_changed(self) -> None:
        # 主色输入框、字号滑块都会连发 themeChanged；每次重建整表约 620ms，
        # 不合并的话拖一次滑块界面会僵住十几秒。60ms 足够把连发收成一次，
        # 又短到用户感觉不出延迟。
        self._theme_timer.start()
        self._theme_pending = True

    def _on_language_applied(self, _choice: str = "") -> None:
        """界面语言一键应用：立即翻译当前可见页，隐藏页打脏标记，切入时再翻译。"""
        from .accessibility import apply_ui_support

        locale = _i18n.current_locale()
        current_index = self.stack.currentIndex()
        current_widget = self.stack.currentWidget()
        chrome = (self.title_bar, self.sidebar, self.status_strip, self.toast)
        for widget in chrome:
            try:
                apply_ui_support(widget)
            except Exception:  # noqa: BLE001 - 单个框架控件失败不影响整次切换
                logger.exception("框架区域重译失败: %s", type(widget).__name__)
        for placeholder in self._page_placeholders.values():
            for label in placeholder.findChildren(QLabel):
                if label.objectName() == "PlaceholderHint":
                    label.setText(_i18n.tr("正在打开…"))
        self.setProperty("_ui_support_locale", locale)
        app = QApplication.instance()
        if app is not None:
            for widget in app.topLevelWidgets():
                if widget is self or not widget.isVisible():
                    continue
                try:
                    apply_ui_support(widget)
                    widget.setProperty("_ui_support_locale", locale)
                    self._call_dynamic_retranslate(widget)
                except Exception:  # noqa: BLE001 - 单个对话框失败不影响主窗口
                    continue
        # 只立即处理当前可见页；其余已构建页面标记为脏，等切过去再同步
        self._dirty_locale_pages = set()
        for idx in range(6):
            if idx == current_index:
                continue
            if self._page_widget(idx) is not None:
                self._dirty_locale_pages.add(idx)
        current_page = (
            self.dashboard
            if current_index == 0
            else (self._page_widget(current_index) or current_widget)
        )
        if current_page is not None:
            try:
                apply_ui_support(current_page)
            except Exception:  # noqa: BLE001 - 当前页重译失败仍应继续刷新框架文案
                logger.exception("当前页重译失败: %s", type(current_page).__name__)
            if current_index == 2 and hasattr(current_page, "refresh_language_labels"):
                current_page.refresh_language_labels()
            self._retranslate_widget_tree_dynamic(current_page)
        self._refresh_sidebar_footer()
        self._update_status_metrics()
        self._call_dynamic_retranslate(self.status_strip)
        tray_retranslate = getattr(self.tray_controller, "retranslate", None)
        if callable(tray_retranslate):
            tray_retranslate()

    @staticmethod
    def _call_dynamic_retranslate(widget: QWidget) -> None:
        handler = getattr(widget, "retranslate_dynamic", None)
        if not callable(handler):
            return
        try:
            handler()
        except Exception:  # noqa: BLE001 - 单个控件动态重译失败不影响其余界面
            logger.exception("动态文案重译失败: %s", type(widget).__name__)

    def _flush_theme(self) -> None:
        if not self._theme_pending:
            return
        self._theme_pending = False
        self._apply_theme()
        self.status_strip.show_message("外观已更新", 2500)

    def _toggle_theme_mode(self) -> None:
        # AP-171：标题栏直接换肤前先丢弃设置页里尚未应用的外观草稿，
        # 避免草稿在下次「应用」时把标题栏刚切换的明暗模式覆盖回去。
        page = self._settings_page
        discard = getattr(page, "discard_appearance_draft", None)
        if callable(discard):
            discard()
        self.config.set("ui.theme_mode", "light" if self.tokens.is_dark else "dark")
        self._apply_theme()
        mode = self.config.get("ui.theme_mode")
        self._sync_settings_theme_mode()
        self.status_strip.show_message(
            "已切换为" + ("浅色" if mode == "light" else "深色") + "主题", 2500
        )

    def _refresh_sidebar_footer(self) -> None:
        token = self.tokens
        enabled = bool(self.config.get("monitor.auto_scan", True))
        paused = self.alerts.is_paused()
        silent = self.alerts.is_silent()
        scene = scene_avoid_reason(self.config, self._presence_now)
        if not scene:
            time_reason = time_policy.pause_reason(self.config)
            scene = _i18n.tr(time_policy.reason_label(time_reason)) if time_reason else ""
        if not scene and bool(self.config.get("guard.workload_aware", True)):
            busy = (
                self._workload_now.busy_reason()
                if isinstance(self._workload_now, WorkloadSample)
                else ""
            )
            if busy:
                scene = _i18n.tr("系统正在高负载运行，自动清理已避让")
        if paused:
            remain = max(1, (self.alerts.pause_remaining_sec() + 59) // 60)
            color = token.text_faint
            state_text = _i18n.tr("监控已暂停 · 剩 {remain} 分钟", remain=remain)
        elif scene:
            # 让用户知道「不是没在干活，是故意让路」
            color = token.warning
            state_text = _i18n.tr("{scene} · 自动清理已避让", scene=scene)
        elif silent:
            color = token.warning
            state_text = _i18n.tr("静默监控中 · 不弹告警")
        else:
            color = token.accent if enabled else token.text_faint
            state_text = _i18n.tr("后台监控中" if enabled else "自动扫描已暂停")
        dot_key = (str(color), bool(not enabled or paused), token.sp(8))
        if getattr(self, "_footer_dot_key", None) != dot_key:
            self._footer_dot.setPixmap(
                vector.dot_pixmap(color, token.sp(8), hollow=not enabled or paused)
            )
            self._footer_dot_key = dot_key
        if self._footer_state.text() != state_text:
            self._footer_state.setText(state_text)
        interval = int(self.config.get("monitor.scan_interval_sec", 5))
        if self.scanner.last_scan_ms > 0:
            scan_text = _i18n.tr(
                "扫描 {ms} ms · 每 {sec} 秒",
                ms=f"{self.scanner.last_scan_ms:.0f}",
                sec=interval,
            )
        else:
            scan_text = _i18n.tr("等待首次扫描 · 每 {sec} 秒", sec=interval)
        if self.lbl_scan.text() != scan_text:
            self.lbl_scan.setText(scan_text)
        admin = self._is_admin
        privilege_text = _i18n.tr("管理员 · L2 可用" if admin else "普通权限 · 仅 L1")
        privilege_style = "Chip" if admin else "ChipDim"
        if self.lbl_privilege.text() != privilege_text:
            self.lbl_privilege.setText(privilege_text)
        if self.lbl_privilege.objectName() != privilege_style:
            self.lbl_privilege.setObjectName(privilege_style)
            self.lbl_privilege.style().unpolish(self.lbl_privilege)
            self.lbl_privilege.style().polish(self.lbl_privilege)

    # ------------------------------------------------------------------
    # 扫描
    # ------------------------------------------------------------------
    def _effective_scan_interval_ms(self) -> int:
        """AP93：隐藏到托盘时自动扫描降频（配置值 ×2，至少 15 秒、最多 60 秒）。

        可见时严格按用户配置（默认 5 秒）刷新；托盘后台仍保持监控、告警与
        自动清理，只把空闲采样频率降下来，让长时驻留 CPU 落入 <0.5% 预算。
        设置页仍显示用户配置值；窗口露头时立即恢复原间隔。
        """
        configured = max(2, int(self.config.get("monitor.scan_interval_sec", 5) or 5))
        if bool(self.config.get("monitor.low_spec_mode", False)):
            # beta0.0.9（AP156）：低配 / 省电模式降低扫描频率（至少 15 秒一次）
            configured = min(60, max(15, configured * 3))
        if self._self_budget_degraded():
            # beta0.0.10：连续超出自身 CPU / 扫描耗时预算后临时降频（不改用户配置）
            configured = min(60, max(10, configured * 2))
        if not self.isVisible():
            configured = min(60, max(15, configured * 2))
        return configured * 1000

    def _self_budget_degraded(self) -> bool:
        state = getattr(self, "_self_budget", None)
        return bool(state is not None and state.is_degraded())

    def _sync_scan_interval(self) -> None:
        if self._quitting or not self.scan_service.is_running:
            return
        self.scan_service.set_interval(self._effective_scan_interval_ms())

    def _restart_scan(self) -> bool:
        """按配置启停扫描定时器；返回本次是否已经提交了立即扫描。"""
        if not self.config.get("monitor.auto_scan", True):
            self.scan_service.stop()
            return False
        interval = self._effective_scan_interval_ms()
        if self.scan_service.is_running:
            self.scan_service.set_interval(interval)
            return False
        # ScanService.start() 内部已经 request_scan()，调用方不要再补一次 refresh
        self.scan_service.start(interval)
        return True

    def refresh(self, from_timer: bool = False, manual: bool = False) -> None:
        """请求一次扫描（异步）。保留旧签名，避免调用方改动。"""
        if self._quitting:
            return
        if manual:
            self._manual_pending = True
        self.scan_service.request_scan()

    def _manual_refresh(self) -> None:
        boot_pending = not self._boot_done
        self._skip_boot_delay()
        if boot_pending and self._boot_done and bool(self.config.get("monitor.auto_scan", True)):
            # _finish_boot_delay 已经通过 _restart_scan 提交首轮扫描；
            # 这里只标记「手动触发」用于完成后提示，不再排一次补扫。
            self._manual_pending = True
            return
        self.refresh(manual=True)

    # ------------------------------------------------------------------
    # 开机延迟（v0.49.0，阶段 A3）
    # ------------------------------------------------------------------
    def _finish_boot_delay(self) -> None:
        """延迟到点：开始首轮扫描。重复调用/退出中都直接返回。"""
        if self._boot_done or self._quitting:
            return
        self._boot_done = True
        self._boot_timer.stop()
        if not bool(self.config.get("monitor.auto_scan", True)):
            self.scan_service.stop()
            logger.info("开机延迟结束：自动扫描已关闭，不启动首轮扫描")
            self.status_strip.show_message("开机延迟结束；自动扫描已关闭，未开始扫描", 4000)
            return
        started = self._restart_scan()
        if not started:
            # 只有定时器已经在跑时 _restart_scan 不会附带 request_scan
            self.refresh()
        logger.info("开机延迟结束，开始首轮扫描与监控")
        self.status_strip.show_message("开机延迟结束，已开始监控", 4000)

    def _skip_boot_delay(self) -> None:
        """用户主动打开窗口或手动刷新：不必再等开机延迟。"""
        if self._boot_done:
            return
        logger.info("用户主动操作，提前结束开机延迟")
        self._finish_boot_delay()

    def _prime_memory(self) -> None:
        """首帧就填真实内存：否则启动到第一次扫描之间仪表显示 0%、0 GB。"""
        try:
            snapshot = MemorySnapshot.capture()
        except Exception:  # noqa: BLE001 - 取不到就等定时器，不影响启动
            return
        self.dashboard.update_memory(snapshot)
        self._update_status_metrics(snapshot)

    def _show_ignore_scope_notice(self) -> None:
        """旧忽略名单迁移提示：状态条只弹一次，设置页保留到用户点「知道了」。"""
        if self._quitting:
            return
        if not self.config.get("monitor.ignore_scope_notice", False):
            return
        self.status_strip.show_message(
            "旧忽略名单已按进程名迁移；路径级忽略可在「设置 → 运行」里调整",
            9000,
        )
        if not self.config.get("monitor.ignore_scope_toast_shown", False):
            self.config.set("monitor.ignore_scope_toast_shown", True)

    def _capture_scan_context(self) -> Dict[str, object]:
        """AP114：在扫描工作线程里采集场景 / 内存 / 电池快照，随扫描结果回传。

        三项互相独立：任何一项探测失败只把它留空，交给 GUI 侧兜底，不影响
        其它快照与扫描结果本身。
        """
        context: Dict[str, object] = {}
        try:
            context["memory"] = MemorySnapshot.capture()
        except Exception as exc:  # noqa: BLE001 - 探测失败降级到 GUI 兜底
            logger.debug("扫描上下文采集内存快照失败：%s", exc)
        try:
            context["presence"] = self.presence.read()
        except Exception as exc:  # noqa: BLE001
            logger.debug("扫描上下文采集场景快照失败：%s", exc)
        try:
            context["on_battery"] = bool(is_on_battery())
        except Exception as exc:  # noqa: BLE001
            logger.debug("扫描上下文采集电池状态失败：%s", exc)
        return context

    def _on_statuses(
        self,
        statuses: object,
        elapsed_ms: float,
        context: object = None,
    ) -> None:
        if self._quitting:
            return
        self.statuses = list(cast(List[AgentStatus], statuses))
        # 窗口隐藏时跳过设置页状态控件刷新；露头时 showEvent 会补一次最新状态
        if self._settings_page is not None and self.isVisible():
            self._settings_page.update_guard_statuses(self.statuses)
        self._expire_timed_skips()
        self._maybe_disk_reminder()
        ctx = context if isinstance(context, dict) else None
        snapshot = ctx.get("memory") if ctx is not None else None
        if not isinstance(snapshot, MemorySnapshot):
            try:
                snapshot = MemorySnapshot.capture()
            except Exception as exc:  # noqa: BLE001 - 快照失败时沿用上一轮数值
                logger.debug("主线程兜底采集内存快照失败：%s", exc)
                snapshot = self._last_memory_snapshot or MemorySnapshot()
        presence = ctx.get("presence") if ctx is not None else None
        if not isinstance(presence, Presence):
            try:
                presence = self.presence.read()
            except Exception as exc:  # noqa: BLE001 - 探测失败显式标记，守护 fail-closed
                logger.debug("主线程兜底采集场景快照失败：%s", exc)
                presence = Presence(probe_failed=True)
        on_battery = ctx.get("on_battery") if ctx is not None else None
        if not isinstance(on_battery, bool):
            try:
                on_battery = bool(is_on_battery())
            except Exception as exc:  # noqa: BLE001 - 取不到按非电池处理
                logger.debug("主线程兜底采集电池状态失败：%s", exc)
                on_battery = False
        self._last_memory_snapshot = snapshot
        # 场景快照要在告警、侧栏与表格之前更新：一处探测、多处共用；
        # AP82 的「前台生成中」标记也跟随这一轮快照，表格才能直接显示「仅标记」。
        self._apply_presence(presence, on_battery, async_writes=True)
        self._apply_generating_marks()
        # AP114：趋势与归因事件只入队，写入完成由 trend_writer.written 信号触发刷新。
        self._record_trend(snapshot, async_write=True)
        self._record_scan_attribution_events(async_write=True)
        if self.isVisible():
            dashboard_visible = self.stack.currentIndex() == 0
            # 同一轮结果合并成一次更新区间，避免多个控件各自触发重绘 / 布局。
            self.setUpdatesEnabled(False)
            try:
                if dashboard_visible:
                    self.dashboard.set_statuses(self.statuses)
                    self.dashboard.update_memory(snapshot)
                    self._status_ui_dirty = False
                else:
                    # 用户正在设置 / 历史等页：控制台表格暂时不可见，只记峰值并
                    # 打脏标记，切回控制台时再一次性补画，避免每轮做无谓重排。
                    self.dashboard.note_peaks(self.statuses)
                    self._status_ui_dirty = True
                self._update_status_metrics(snapshot)
                self._refresh_sidebar_footer()
            finally:
                self.setUpdatesEnabled(True)
        else:
            # AP93：最小化 / 隐藏到托盘时不重建整张 Agent 表、不刷新图表与侧栏
            # 样式；只保留峰值账本，等 showEvent 再一次性补画（隐藏驻留 CPU
            # 从约 0.9% 降到 0.1% 量级，工作集也不再随每次扫描爬升）。
            self.dashboard.note_peaks(self.statuses)
            self._status_ui_dirty = True
            # 每轮后台扫描结束后稍等片刻再把被扫描触碰的工作集还回去，
            # 避免托盘常驻在两次周期修剪之间慢慢爬高。
            if not self._quitting and bool(self.config.get("ui.trim_on_hide", True)):
                self._trim_retry_timer.start(600)
        self.alerts.check(self.statuses, snapshot)
        running = sum(1 for status in self.statuses if status.running)
        # 托盘是「最小化之后」主要的信息出口：把本轮占用同步过去，
        # 不用打开窗口也能知道 Agent 现在吃了多少内存。
        options = self.config.section("cleanup")
        reclaim_mb, _count, _skipped = reclaimable_summary(
            self.statuses,
            self.config.cleanup_skip_ids(),
            int(options.get("min_process_memory_mb", 50) or 0),
            bool(options.get("process_working_set", True)),
            options.get("protected_process_names", []),
        )
        self.tray_controller.set_scan_summary(
            running,
            len(self.statuses),
            round(sum(status.total_memory_mb for status in self.statuses if status.running), 1),
            sum(status.process_count for status in self.statuses if status.running),
            reclaim_mb,
        )
        if self._manual_pending:
            self._manual_pending = False
            self.status_strip.show_message(
                f"扫描完成 · {running} 个受管应用运行中 · {elapsed_ms:.0f} ms", 3000
            )
        # 成功扫描说明读进程能力已恢复：失败项先放回队列，再逐个结算。
        # 写盘失败也可以安全重试（SettleStore 按 ref_ts 覆盖旧值）。
        if self._settle_failed:
            self._settle_queue.extend(self._settle_failed)
            self._settle_failed.clear()
            self._settle_failed_reason = ""
        # 同一批 statuses 可以结算多个待回读项，逐条写盘，互不覆盖
        while self._settle_queue:
            pending = self._settle_queue.pop(0)
            if not self._complete_settle(pending):
                self._settle_failed.append(pending)
                self._settle_failed_reason = "回读结果写盘失败，点「重试回读」再试一次"
        self._update_settle_badge()

    def _guard_is_enabled(self) -> bool:
        service = getattr(self, "guard_service", None)
        if service is None:
            return bool(self.config.get("guard.enabled", False))
        return bool(service.is_enabled())

    def _guard_target_ids(self) -> set[str]:
        """守护启用期间需要从常规自动路径豁免的受管应用 id。"""
        if not self._guard_is_enabled():
            return set()
        service = getattr(self, "guard_service", None)
        if service is not None:
            return set(service.guard_config().target_rule_ids)
        raw = self.config.get("guard.target_rule_ids", []) or []
        if not isinstance(raw, (list, tuple)):
            return set()
        return {str(item) for item in raw if str(item).strip()}

    def _on_process_samples(self, samples: object) -> None:
        if self._quitting:
            return
        self._process_samples = list(cast(List[ProcessSample], samples or []))
        self._evaluate_guard()

    def _evaluate_guard(self) -> None:
        if not hasattr(self, "guard_service"):
            return
        decision = self.guard_service.evaluate(
            self.statuses,
            self._process_samples,
            self._presence_now,
            workload=self._workload_now,
        )
        self._update_guard_ui(decision)
        if not decision.actions or self._quitting or self.cleanup_service.busy:
            return
        pids = [action.pid for action in decision.actions]
        targets = [(action.pid, float(action.create_time or 0.0)) for action in decision.actions]
        if not pids:
            return
        options = self.guard_service.cleanup_options()
        self._pid_owner = {
            proc.pid: (status.rule_id, status.name)
            for status in self.statuses
            for proc in status.processes
        }
        for action in decision.actions:
            self._pid_owner.setdefault(
                action.pid, (action.rule_id or f"pid:{action.pid}", action.name)
            )
        if self.cleanup_service.run(pids, options, "性能守护", False, targets=targets):
            # AP137：只有清理任务被接受后才写配额 / 冷却，忙或退出时不烧配额
            self.guard_service.commit_actions(decision.actions)
            self._guard_cleanup_actions = list(decision.actions)
            self.dashboard.set_busy(True)
            self.status_strip.show_message(
                _i18n.tr("性能守护：正在回收 {n} 个进程的工作集…", n=len(pids)), 0
            )

    def _on_guard_state_changed(self, decision: object) -> None:
        if self._quitting or not isinstance(decision, GuardDecision):
            return
        self._update_guard_ui(decision)
        previous = self._last_guard_state
        current = decision.state
        self._last_guard_state = current
        if current == "active" and previous in ("off", "idle"):
            self.status_strip.show_message(
                _i18n.tr("性能守护已生效：守护目标不受限，其他进程按上限自动回收"), 4500
            )
        elif current == "idle" and previous == "active":
            self.status_strip.show_message(_i18n.tr("性能守护已结束：守护目标已退出"), 4000)
        elif current == "paused" and previous != "paused":
            reason = decision.blocked_reason
            text = {
                "locked": "已锁屏，性能守护暂停",
                "meeting": "会议或摄像头占用中，性能守护暂停",
                "paused": "监控已暂停，性能守护暂停",
            }.get(reason, "性能守护暂停")
            self.status_strip.show_message(_i18n.tr(text), 4000)

    def _update_guard_ui(self, decision: GuardDecision) -> None:
        page = getattr(self, "_settings_page", None)
        if page is not None:
            sync = getattr(page, "sync_guard_decision", None)
            if callable(sync):
                sync(decision)
        dashboard = getattr(self, "dashboard", None)
        if dashboard is not None:
            setter = getattr(dashboard, "set_guard_status", None)
            if callable(setter):
                setter(decision)
        tray = getattr(self, "tray_controller", None)
        if tray is not None:
            setter = getattr(tray, "set_guard_status", None)
            if callable(setter):
                setter(decision)

    def _record_trend(self, snapshot: MemorySnapshot, *, async_write: bool = False) -> bool:
        """每分钟把系统与各 Agent 的内存写进趋势库（v0.51.0 / 阶段 B1）。

        `TrendStore.record` 自己按分钟去重：同一分钟里的后续扫描直接返回 False，
        所以这里不需要额外的定时器。默认同步写（直接调用 / 测试保持原语义）；
        扫描回调使用 async_write=True 交给后台队列，写成功后再由
        `_on_trend_written` 刷新趋势卡。
        """
        if not bool(self.config.get("monitor.trend_enabled", True)):
            return False
        if bool(self.config.get("monitor.low_spec_mode", False)):
            return False
        if self._self_budget_degraded():
            return False
        store = getattr(self, "trend_store", None)
        if store is None:
            return False
        retention = clamp_retention(self.config.get("monitor.trend_retention_days", 14))
        if async_write:
            writer = getattr(self, "trend_writer", None)
            if writer is not None:
                return bool(writer.submit_record(snapshot, self.statuses, retention))
        store.retention_days = retention
        if store.record(snapshot, self.statuses):
            if self.isVisible():
                self.dashboard.refresh_trend()
            else:
                self._status_ui_dirty = True
            return True
        return False

    def _on_trend_written(self, kind: str) -> None:
        """趋势库后台写入完成：只刷新当前可见的对应卡片。"""
        if self._quitting or not self.isVisible():
            return
        if kind == "trend":
            self.dashboard.refresh_trend()
        elif kind == "event":
            self.dashboard.refresh_attribution()

    def _refresh_status_ui(self) -> None:
        """AP93：窗口从托盘露头时，用隐藏期间最后一轮 statuses 一次性补画界面。"""
        if self._quitting:
            return
        snapshot = self._last_memory_snapshot
        if snapshot is None:
            snapshot = MemorySnapshot.capture()
        self.dashboard.set_statuses(self.statuses)
        self.dashboard.refresh_attribution()
        if getattr(self, "trend_store", None) is not None:
            self.dashboard.refresh_trend()
        self.dashboard.update_memory(snapshot)
        self._update_status_metrics(snapshot)
        self._refresh_sidebar_footer()
        self._status_ui_dirty = False

    # ------------------------------------------------------------------
    # 内存归因事件（v0.68.0 / AP75）
    # ------------------------------------------------------------------
    def _attribution_enabled(self) -> bool:
        if not bool(self.config.get("monitor.trend_enabled", True)):
            return False
        if bool(self.config.get("monitor.low_spec_mode", False)):
            return False
        if self._self_budget_degraded():
            return False
        return getattr(self, "trend_store", None) is not None

    def _add_attribution_event(
        self,
        ts: float,
        kind: str,
        rule_id: str = "",
        label: str = "",
        detail: str = "",
        value: float = 0.0,
        *,
        async_write: bool = False,
    ) -> bool:
        if not self._attribution_enabled():
            return False
        retention = clamp_retention(self.config.get("monitor.trend_retention_days", 14))
        if async_write:
            writer = getattr(self, "trend_writer", None)
            if writer is not None:
                return bool(writer.submit_event(ts, kind, rule_id, label, detail, value, retention))
        store = self.trend_store
        store.retention_days = retention
        return bool(store.add_event(ts, kind, rule_id, label, detail, value))

    def _record_scan_attribution_events(self, *, async_write: bool = False) -> bool:
        """对比上一轮扫描与当前 statuses，记录规则命中变化与新进程。"""
        if not self._attribution_enabled():
            self._attr_scan_ready = False
            self._attr_running = {}
            self._attr_processes = {}
            return False
        running = {s.rule_id: s for s in self.statuses if s.running}
        current_pids = {
            s.rule_id: {int(p.pid) for p in s.processes} for s in self.statuses if s.running
        }
        if not self._attr_scan_ready:
            self._attr_running = {rid: s.name for rid, s in running.items()}
            self._attr_processes = current_pids
            self._attr_scan_ready = True
            return False
        now = time.time()
        wrote = False
        previous_running = self._attr_running
        previous_pids = self._attr_processes
        for rule_id in sorted(running):
            status = running[rule_id]
            if rule_id not in previous_running:
                wrote |= self._add_attribution_event(
                    now,
                    EVENT_RULE_CHANGE,
                    rule_id,
                    "start",
                    status.name,
                    async_write=async_write,
                )
                continue
            old_pids = previous_pids.get(rule_id)
            if old_pids is None:
                continue
            fresh = [proc for proc in status.processes if int(proc.pid) not in old_pids]
            for proc in fresh[:5]:
                wrote |= self._add_attribution_event(
                    now,
                    EVENT_PROCESS_NEW,
                    rule_id,
                    proc.name,
                    f"PID {proc.pid}",
                    float(proc.memory_mb),
                    async_write=async_write,
                )
        for rule_id in sorted(set(previous_running) - set(running)):
            wrote |= self._add_attribution_event(
                now,
                EVENT_RULE_CHANGE,
                rule_id,
                "stop",
                previous_running[rule_id],
                async_write=async_write,
            )
        self._attr_running = {rid: s.name for rid, s in running.items()}
        self._attr_processes = current_pids
        return bool(wrote)

    def _resolve_llm_rule_id(self, provider: str) -> str:
        aliases = {
            "ollama": ("ollama",),
            "lmstudio": ("lm studio", "lmstudio"),
            "comfyui": ("comfyui",),
        }.get(provider, (provider.lower(),))
        try:
            rules = self.config.rules
        except Exception:  # noqa: BLE001 - 规则读取失败不能影响本地模型探测
            rules = []
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            hay = " ".join(
                [
                    str(rule.get("id") or ""),
                    str(rule.get("name") or ""),
                    *[str(item) for item in (rule.get("process_names") or [])],
                    *[str(item) for item in (rule.get("cmdline_keywords") or [])],
                ]
            ).lower()
            if any(alias in hay for alias in aliases):
                return str(rule.get("id") or "")
        return f"llm:{provider}"

    def _record_llm_attribution_events(self, snapshot: llm_core.LlmSnapshot) -> bool:
        """对比上一次本地模型快照，记录模型加载 / 卸载事件。"""
        if not self._attribution_enabled() or not snapshot.enabled:
            self._attr_llm_known = None
            return False
        current: Dict[Tuple[str, str], Tuple[llm_core.ProviderState, llm_core.LoadedModel]] = {}
        for provider in snapshot.providers:
            for model in provider.models:
                current[(provider.provider, model.model_id)] = (provider, model)
        previous = self._attr_llm_known
        self._attr_llm_known = current
        if previous is None:
            return False
        now = time.time()
        wrote = False
        for key, (provider, model) in current.items():
            if key in previous:
                continue
            rule_id = self._resolve_llm_rule_id(provider.provider)
            wrote |= self._add_attribution_event(
                now,
                EVENT_LLM_LOAD,
                rule_id,
                model.title,
                llm_core.PROVIDER_NAMES.get(provider.provider, provider.name or provider.provider),
                float(model.size_bytes or 0) / (1024 * 1024),
            )
        for key, (provider, model) in previous.items():
            if key in current:
                continue
            rule_id = self._resolve_llm_rule_id(provider.provider)
            wrote |= self._add_attribution_event(
                now,
                EVENT_LLM_UNLOAD,
                rule_id,
                model.title,
                llm_core.PROVIDER_NAMES.get(provider.provider, provider.name or provider.provider),
                float(model.size_bytes or 0) / (1024 * 1024),
            )
        return bool(wrote)

    def _record_cleanup_attribution_events(
        self, agents: List[dict], scope: str, timestamp: float
    ) -> bool:
        if not self._attribution_enabled():
            return False
        wrote = False
        for row in agents:
            rule_id = str(row.get("id") or "")
            freed = float(row.get("mb") or 0.0)
            if not rule_id or rule_id.startswith("pid:") or freed <= 0:
                continue
            wrote |= self._add_attribution_event(
                timestamp, EVENT_CLEANUP, rule_id, scope, "", freed
            )
        return bool(wrote)

    def _record_settle_attribution_events(self, result, timestamp: float) -> bool:
        if not self._attribution_enabled():
            return False
        wrote = False
        for row in result.agents:
            rule_id = str(row.get("id") or "")
            before = float(row.get("before_mb") or 0.0)
            dropped = float(row.get("dropped_mb") or 0.0)
            if not rule_id or rule_id.startswith("pid:") or before <= 0 or dropped <= 0:
                continue
            pct = max(0.0, min(100.0, dropped / before * 100.0))
            wrote |= self._add_attribution_event(
                timestamp, EVENT_SETTLE, rule_id, "", f"{dropped:.1f} MB", pct
            )
        return bool(wrote)

    def _on_scan_timings(self, timings: object) -> None:
        """把分阶段耗时交给设置页；信号发送的是不可变快照，避免跨线程读。"""
        if self._quitting:
            return
        if isinstance(timings, ScanTimings):
            if self._settings_page is not None:
                self._settings_page.update_scan_timings(timings)
                self._settings_page.refresh_own_usage(float(timings.total_ms or 0.0))
            else:
                # 设置页还没建：先存着，建出来时补一次，避免「性能卡是空的」
                self._pending_scan_timings = timings
            self._note_self_budget(float(timings.total_ms or 0.0))

    def _note_self_budget(self, scan_ms: float) -> None:
        """beta0.0.10：自身 CPU / 扫描耗时连续超预算时，临时降级非核心刷新。

        不弹窗、不改配置：只降低扫描频率并暂停趋势 / 归因写入，冷却期结束自动恢复。
        """
        state = getattr(self, "_self_budget", None)
        if state is None:
            return
        was = state.is_degraded()
        sample = self._self_usage_meter.sample()
        now_degraded = state.observe(
            cpu_pct=float(sample.cpu_pct),
            memory_mb=float(sample.memory_mb),
            scan_ms=float(scan_ms or 0.0),
            cpu_budget=float(self.config.get("monitor.own_cpu_budget_pct", 3.0) or 3.0),
            memory_budget=float(self.config.get("monitor.own_memory_budget_mb", 120) or 120),
            scan_budget=float(self.config.get("monitor.scan_time_budget_ms", 1500) or 1500),
        )
        if now_degraded != was:
            self._sync_scan_interval()
            if now_degraded:
                logger.info("自身占用连续超出预算：临时降低扫描频率并暂停趋势/归因写入")
            else:
                logger.info("自身占用软降级结束：恢复正常刷新")

    def _on_unmatched(self, processes: object) -> None:
        """未识别进程只影响控制台提示条，不参与告警与清理。"""
        if self._quitting:
            return
        self.unmatched = list(cast(List[ProcessMatch], processes))
        # 建规则对话框是模态的，扫描仍会在后台完成；此时重建卡片会销毁
        # 触发信号的按钮，等对话框关闭后再一次性刷新。
        if self._rule_dialog_open:
            return
        self.dashboard.set_unmatched(self.unmatched)

    def _on_unmatched_quick_add(self, process: object) -> None:
        """未识别的大内存进程：一键创建受管应用规则，不要求用户编辑 JSON。"""
        if not isinstance(process, ProcessMatch):
            return
        name = str(process.name or "").strip()
        if not name:
            return
        lower = name.lower()
        for rule in list(self.config.rules):
            names = {
                str(item).strip().lower()
                for item in (rule.get("process_names", []) or [])
                if str(item).strip()
            }
            if lower in names:
                self.status_strip.show_message(
                    f"「{name}」已在受管应用列表中：{rule.get('name') or rule.get('id')}", 5000
                )
                return
        exe_path = str(process.exe_path or "").strip()
        if not exe_path and process.cmdline:
            first = str(process.cmdline).strip().split()[0].strip('"')
            if first.lower().endswith((".exe", ".com")):
                exe_path = first
        existing_ids = [str(rule.get("id", "")) for rule in self.config.rules]
        rule = suggest_rule_from_process(
            name,
            exe_path=exe_path,
            existing_ids=existing_ids,
            category="other",
        )
        if not self.config.add_rule(rule):
            self.status_strip.show_message(
                f"设为受管应用失败：{self.config.last_rule_error or '保存配置失败'}", 6000
            )
            return
        self.unmatched = [item for item in self.unmatched if item.pid != process.pid]
        self.dashboard.set_unmatched(self.unmatched)
        page = self._settings_page
        if page is not None:
            page._load_rules()
            page.refresh_guard_targets()
            page.rulesChanged.emit()
        else:
            self._on_rules_changed()
        self.status_strip.show_message(
            f"已设为受管应用：{rule.get('name') or name}（可在设置 → 性能守护里加入目标）", 6000
        )

    def _on_unmatched_rule(self, process_name: str) -> None:
        """从「未识别」卡片跳到设置页，直接打开预填了进程名的建规则对话框。"""
        self._rule_dialog_open = True
        try:
            self._switch_page(2, show=True)
            self.settings_page.add_rule_for(process_name)
        finally:
            self._rule_dialog_open = False
            self.dashboard.set_unmatched(self.unmatched)

    def _on_unmatched_ignore(self, process: ProcessMatch, scope: str = "path") -> None:
        """按范围加入忽略名单；默认只忽略当前可执行文件路径。

        只按进程名忽略时，python.exe / node.exe 这类宿主会一次隐藏整类程序；
        因此有可读路径时默认写 path:，没有路径才退回 name:。
        """
        use_path = scope == "path" and bool(process.exe_path)
        kind = KIND_PATH if use_path else KIND_NAME
        entry = make_entry(kind, process.exe_path if use_path else process.name)
        if entry is None:
            return
        entries = normalize_entries(list(self.config.get("monitor.unmatched_ignore", [])) + [entry])
        if entry not in entries:
            # 满了 100 条时 normalize_entries 会把新条目截掉；用户刚点的忽略必须生效，
            # 淘汰最早的一条，而不是静默丢掉最后一条。
            entries = entries[-99:] + [entry]
        self.config.set("monitor.unmatched_ignore", entries)
        if use_path:
            self.unmatched = [p for p in self.unmatched if p.pid != process.pid]
        else:
            self.unmatched = [p for p in self.unmatched if p.name.lower() != process.name.lower()]
        self.dashboard.set_unmatched(self.unmatched)
        if self._settings_page is not None:
            self._settings_page.refresh_unmatched_ignore()
        label = "此路径" if use_path else f"所有 {process.name}"
        self.status_strip.show_message(f"已忽略 {label} · 设置 → 运行 → 监控与告警可逐条恢复", 6000)
        self.refresh()

    def _on_scan_filter_changed(self) -> None:
        self.refresh()

    def _on_scan_failed(self, message: str) -> None:
        self.status_strip.show_message(f"扫描失败：{message}", 5000)
        if self._settle_queue:
            self._fail_settle(f"复扫失败：{message}")

    def _update_status_metrics(self, snapshot: Optional[MemorySnapshot] = None) -> None:
        if snapshot is None:
            snapshot = MemorySnapshot.capture()
        running = sum(1 for status in self.statuses if status.running)
        total = len(self.statuses)
        self.status_strip.set_metrics(
            _i18n.tr(
                "内存 {pct}% · 可用 {avail} GB · 应用 {running}/{total} · v{version}",
                pct=f"{snapshot.percent:.0f}",
                avail=f"{snapshot.available_mb / 1024:.1f}",
                running=running,
                total=total,
                version=APP_VERSION,
            )
        )

    def _on_alert_mutes_changed(self, count: int) -> None:
        self.tray_controller.set_mute_reset_enabled(count > 0)
        self._update_mute_chip()
        if count:
            self.status_strip.show_message(
                f"已在本会话静音 {count} 个应用的提醒 · 托盘菜单「恢复提醒」可撤销", 6000
            )

    def _update_mute_chip(self) -> None:
        """侧栏底部显示本会话静音的 Agent，点一下就恢复。"""
        names = self.alerts.muted_names()
        self.btn_muted.setVisible(bool(names))
        if names:
            self.btn_muted.setText(f"已静音 {len(names)} 个提醒 · 恢复")
            self.btn_muted.setToolTip(
                escape_qt_text(
                    _i18n.tr(
                        "本会话已静音：{names}\n点击恢复全部提醒",
                        names=_i18n.join_list(names),
                    )
                )
            )

    def _on_reset_alert_mutes(self) -> None:
        count = self.alerts.clear_mutes()
        self._update_mute_chip()
        self.status_strip.show_message(
            f"已恢复 {count} 个应用的提醒" if count else "当前没有静音的应用", 4000
        )

    def _on_alert_suppressed(self, count: int) -> None:
        if self._quitting:
            return
        self.status_strip.show_message(
            f"静默模式：已压下 {count} 条提醒（自动回收与记录照常）· 托盘菜单可关闭静默",
            6000,
        )

    def _on_alert_snoozed(self, rule_id: str, seconds: int) -> None:
        if self._quitting:
            return
        name = rule_id
        for status in self.statuses:
            if status.rule_id == rule_id:
                name = status.name
                break
        minutes = max(1, int(round(seconds / 60)))
        self.status_strip.show_message(
            f"「{name}」稍后 {minutes} 分钟再提醒；期间不弹它的告警也不自动回收",
            5000,
        )
        self._notify(
            KIND_ALERT,
            f"「{name}」稍后 {minutes} 分钟再提醒",
            "期间的告警与自动回收已延后。",
            LEVEL_INFO,
            rule_id,
        )

    # ------------------------------------------------------------------
    # 通知中心（v0.55.0）
    # ------------------------------------------------------------------
    def _notify(
        self,
        kind: str,
        title: str,
        body: str = "",
        level: str = LEVEL_INFO,
        rule_id: str = "",
    ) -> None:
        """记录一条通知并刷新未读角标；任何失败都不影响主流程。"""
        if not bool(self.config.get("scene.notifications_enabled", True)):
            return
        try:
            self.notification_store.max_items = max(
                20, min(500, int(self.config.get("scene.max_notifications", 100) or 100))
            )
            self.notification_store.add(kind, title, body, level, rule_id)
            self.dashboard.set_notifications_unread(self.notification_store.unread_count())
        except Exception as exc:  # noqa: BLE001 - 通知只是旁路记录
            logger.debug("记录通知失败：%s", exc)

    def _on_alert_shown(self, rule_id: str, title: str, body: str, level: str) -> None:
        self._notify(KIND_ALERT, title, body, level or LEVEL_WARN, rule_id)

    def _open_notification_center(self) -> None:
        if self._quitting:
            return
        from .notifications_dialog import NotificationCenterDialog

        dialog = NotificationCenterDialog(self.notification_store, self)
        dialog.exec()
        self.dashboard.set_notifications_unread(self.notification_store.unread_count())

    def _refresh_presence(self) -> None:
        """同步探测并刷新场景快照；直接调用 / 测试保持原有的同步写入语义。"""
        self._apply_presence(self.presence.read(), bool(is_on_battery()), async_writes=False)

    def _apply_presence(
        self,
        presence: Presence,
        on_battery: bool,
        *,
        async_writes: bool,
    ) -> None:
        """每轮扫描刷新一次场景快照；推进 AP82 场景准备状态并同步可视化。"""
        previous = self._presence_now
        self._presence_now = presence if isinstance(presence, Presence) else Presence()
        self._on_battery = bool(on_battery)
        try:
            self._workload_now = self.workload.read(
                statuses=getattr(self, "statuses", None) or [],
                foreground_pid=self._presence_now.foreground_pid,
            )
        except Exception:  # noqa: BLE001 - 负载信号异常按 fail-closed 处理
            self._workload_now = WorkloadSample(failed=True)
        old_scene = previous.scene or "none"
        new_scene = self._presence_now.scene or "none"
        if new_scene != old_scene and not self._quitting:
            wrote = self._add_attribution_event(
                time.time(),
                EVENT_SCENE_SWITCH,
                "",
                new_scene,
                old_scene,
                async_write=async_writes,
            )
            if wrote and not async_writes:
                self.dashboard.refresh_attribution()
        event = scene_policy.advance_presence(self.config, self._presence_now, now=time.time())
        if not self._quitting:
            if event.event == "entered":
                label = _i18n.tr(scene_policy.KIND_LABELS.get(event.kind, event.kind))
                self.status_strip.show_message(
                    _i18n.tr(
                        "{scene}进行中：自动路径已避让，场景结束后自动恢复原设置",
                        scene=label,
                    ),
                    5000,
                )
            elif event.event == "restored":
                self._after_scene_restored(event.restore)
            elif event.event == "restore_failed":
                self.status_strip.show_message(_i18n.tr("保存配置失败，原设置未恢复"), 7000)
        if (
            previous.active
            and not self._presence_now.active
            and not self._quitting
            and event.event != "restored"
        ):
            self.status_strip.show_message("场景已结束：自动清理与告警恢复", 4000)
        page = self._settings_page
        if page is not None:
            page.sync_scene_policy_snapshot(self._presence_now, self._on_battery)

    def _after_scene_restored(self, result: Optional[scene_policy.RestoreResult]) -> None:
        """自动恢复场景前设置后，同步设置页控件、定时器与状态提示。"""
        if result is None or not result.ok:
            return
        self._refresh_scene_policy_ui()
        self._on_behavior_changed()
        label = _i18n.tr(scene_policy.KIND_LABELS.get(result.kind, result.kind))
        message = _i18n.tr("已恢复进入{scene}前的设置", scene=label)
        if result.kept_user:
            message += _i18n.tr("；已保留你主动修改的 {count} 项", count=len(result.kept_user))
        if result.skipped_managed:
            message += _i18n.tr(
                "；{count} 项由企业策略管理，保持策略值",
                count=len(result.skipped_managed),
            )
        self.status_strip.show_message(message, 7000)
        self._notify(
            KIND_SCENE,
            _i18n.tr("场景准备已恢复"),
            _i18n.tr("场景已结束：已恢复进入前的设置"),
            LEVEL_INFO,
        )

    def _apply_generating_marks(self) -> None:
        """前台 Agent 生成中只标记不清理：刷新 AgentStatus.cleanup_mark。"""
        idle_cpu_max = float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0)
        self._generating_ids = scene_policy.apply_generating_marks(
            self.statuses, self._presence_now, idle_cpu_max
        )

    def _refresh_scene_policy_ui(self) -> None:
        """场景预设 / 清理配置被 AP82 改写后，把设置页控件同步回真实值。"""
        page = self._settings_page
        if page is None:
            return
        page._sync_bound_widgets()
        if hasattr(page, "sync_scene_preset_widget"):
            page.sync_scene_preset_widget()
        if hasattr(page, "_schedule_times"):
            page._schedule_times = page._read_times()
            page._render_times()
            page._sync_schedule_rows()
        page.sync_scene_policy_snapshot(self._presence_now, self._on_battery)

    def _on_scene_prepare_requested(self, kind: str) -> None:
        """进入游戏 / 会议前：整理一次并切换对应预设；结束后自动恢复。"""
        if self._quitting:
            return
        normalized = scene_policy.normalize_kind(kind)
        if not normalized:
            return
        label = _i18n.tr(scene_policy.KIND_LABELS[normalized])
        existing = scene_policy.armed_state(self.config)
        if existing is not None and existing.get("kind") != normalized:
            old_label = _i18n.tr(
                scene_policy.KIND_LABELS.get(str(existing.get("kind")), str(existing.get("kind")))
            )
            self.status_strip.show_message(
                _i18n.tr("当前已准备进入{scene}，请先恢复原设置再切换", scene=old_label),
                6000,
            )
            return
        result = scene_policy.prepare_scene(self.config, normalized)
        if not result.ok:
            if existing is not None:
                message = _i18n.tr("当前已准备进入{scene}，请先恢复原设置再切换", scene=label)
            elif "保存" in result.message:
                message = _i18n.tr("保存配置失败，场景准备未生效")
            else:
                message = result.message
            self.status_strip.show_message(message, 6000)
            return
        self._refresh_scene_policy_ui()
        if result.already_armed:
            self.status_strip.show_message(
                _i18n.tr("已准备进入{scene}，无需重复整理", scene=label), 5000
            )
            return
        # 用户主动触发的一次整理：手动始终有效，不受场景避让 / 生成中标记拦截。
        pids = self._all_cleanable_pids(set(self.config.cleanup_skip_ids()))
        submitted = self._run_cleanup(pids, _i18n.tr("进入场景前整理"), True, True)
        preset_name = _i18n.tr(scene_policy_text_preset(normalized))
        message = _i18n.tr(
            "已准备进入{scene}：先整理一次并切换为「{preset}」预设，场景结束后自动恢复原设置",
            scene=label,
            preset=preset_name,
        )
        message += "；" + (
            _i18n.tr("进入前整理已提交")
            if submitted
            else _i18n.tr("进入前整理未提交（上一次清理尚未完成或没有可清理对象）")
        )
        self.status_strip.show_message(message, 7000)
        self._on_behavior_changed()

    def _on_scene_restore_requested(self) -> None:
        """手动恢复场景准备前的设置。"""
        if self._quitting:
            return
        result = scene_policy.restore_scene(self.config)
        if not result.ok:
            message = (
                _i18n.tr("保存配置失败，原设置未恢复")
                if "保存" in result.message
                else _i18n.tr("当前没有待恢复的场景准备")
            )
            self.status_strip.show_message(message, 6000)
            return
        self._refresh_scene_policy_ui()
        self._on_behavior_changed()
        label = _i18n.tr(scene_policy.KIND_LABELS.get(result.kind, result.kind))
        message = _i18n.tr("已恢复进入{scene}前的设置", scene=label)
        if result.kept_user:
            message += _i18n.tr("；已保留你主动修改的 {count} 项", count=len(result.kept_user))
        if result.skipped_managed:
            message += _i18n.tr(
                "；{count} 项由企业策略管理，保持策略值",
                count=len(result.skipped_managed),
            )
        self.status_strip.show_message(message, 7000)

    def _on_scene_avoided(self, reason: str) -> None:
        """告警层报告「因为场景压住了提醒」：状态条节流提示一次。"""
        if self._quitting:
            return
        now = time.monotonic()
        if now - self._scene_notice_at < 60.0:
            return
        self._scene_notice_at = now
        self.status_strip.show_message(
            f"{reason}：自动清理与告警已避让，结束后自动恢复（手动优化仍可用）", 6000
        )
        self._notify(
            KIND_SCENE,
            f"场景避让：{reason}",
            "自动清理与告警已暂避让，场景结束后自动恢复；手动一键优化仍可用。",
            LEVEL_INFO,
        )

    def _sync_dnd_ui(self) -> None:
        """暂停 / 静默 / 稍后提醒变化后，同步托盘勾选、侧栏状态与设置页开关。"""
        if self._quitting:
            return
        paused = self.alerts.is_paused()
        remain = self.alerts.pause_remaining_sec()
        self.tray_controller.set_paused(paused, (remain + 59) // 60 if remain else 0)
        silent = self.alerts.is_silent()
        self.tray_controller.set_silent(silent)
        if self._settings_page is not None:
            self._settings_page.sync_silent(silent)
        self._refresh_sidebar_footer()

    def _on_tray_pause_toggled(self, checked: bool) -> None:
        ok = self.alerts.pause_minutes(60) if checked else self.alerts.resume()
        if not ok:
            self._sync_dnd_ui()
            self.status_strip.show_message("保存暂停状态失败：配置未写入磁盘", 6000)
            return
        if checked:
            self.status_strip.show_message(
                "已暂停监控 1 小时：不弹告警、不自动回收；手动优化仍然可用",
                6000,
            )
        else:
            self.status_strip.show_message("已恢复监控", 4000)
        self._sync_dnd_ui()

    def _on_tray_silent_toggled(self, checked: bool) -> None:
        if not self.alerts.set_silent(checked):
            self._sync_dnd_ui()
            self.status_strip.show_message("保存静默模式失败：配置未写入磁盘", 6000)
            return
        if checked:
            self.status_strip.show_message(
                "已开启静默模式：只执行自动回收与记录，不弹告警卡",
                6000,
            )
        else:
            self.status_strip.show_message("已关闭静默模式，恢复告警提醒", 4000)
        self._sync_dnd_ui()

    def _on_system_warning(self, message: str) -> None:
        self.status_strip.show_message(message, 8000)
        self.tray_controller.notify(APP_NAME, message, warning=True)
        self._notify(KIND_SYSTEM, "系统内存占用偏高", message, LEVEL_WARN)

    # ------------------------------------------------------------------
    # 自动扫描三向同步（控制台 / 设置页 / 托盘菜单）
    # ------------------------------------------------------------------
    def _on_dashboard_auto(self, checked: bool) -> None:
        if not self._syncing:
            self._set_auto_scan(checked)

    def _on_tray_auto(self, checked: bool) -> None:
        if not self._syncing:
            self._set_auto_scan(checked)

    def _set_auto_scan(self, enabled: bool) -> None:
        self._syncing = True
        try:
            self.config.set("monitor.auto_scan", enabled)
            self.dashboard.set_auto_scan(enabled)
            if self._settings_page is not None:
                self._settings_page.sync_auto_scan(enabled)
            self.tray_controller.set_auto_scan(enabled)
            self._refresh_sidebar_footer()
            self._restart_scan()
            self.status_strip.show_message(
                "自动扫描已开启" if enabled else "自动扫描已暂停，点击刷新可手动扫描", 3000
            )
        finally:
            self._syncing = False

    def _on_adaptive_requested(self, mode: str, from_onboarding: bool = False) -> None:
        """自适应默认值（v0.68.0 / AP81）：采用推荐或恢复官方默认并即时联动。"""
        rec = adaptive.build_recommendation()
        result = adaptive.apply_defaults(
            self.config,
            mode,
            rec,
            dismiss_prompt=bool(from_onboarding and mode == "recommended"),
        )
        if not result.ok:
            self.status_strip.show_message(_i18n.tr("保存配置失败，自适应默认值未生效"), 6000)
            return
        page = self._settings_page
        if page is not None:
            page._sync_bound_widgets()
            if hasattr(page, "_schedule_times"):
                page._schedule_times = page._read_times()
                page._render_times()
                page._sync_schedule_rows()
            page._refresh_scene_preset_label()
            page.refresh_adaptive_state()
        if result.changed:
            key = (
                "已采用自适应推荐默认值（更新 {count} 项）"
                if mode == "recommended"
                else "已恢复自适应相关的官方默认值（更新 {count} 项）"
            )
            message = _i18n.tr(key, count=len(result.changed))
        else:
            message = _i18n.tr("自适应默认值已是最新，无需改动")
        if result.skipped_managed:
            message += _i18n.tr(
                "；{count} 项由企业策略管理，已保持策略值",
                count=len(result.skipped_managed),
            )
        self.status_strip.show_message(message, 6000)
        self._on_behavior_changed()
        self.dashboard._refresh_onboarding()

    def _on_behavior_changed(self) -> None:
        apply_mode = getattr(self.dashboard, "_apply_experience_mode", None)
        if callable(apply_mode):
            apply_mode()
        page = getattr(self, "_settings_page", None)
        if page is not None and hasattr(page, "apply_experience_mode"):
            page.apply_experience_mode()
        self._restart_scan()
        self._sync_guard_after_config_change()
        self.schedule_controller.sync()
        self._sync_schedule_task()
        self._refresh_sidebar_footer()
        self._sync_update_config_after_change()
        self.tray_controller.set_visible(bool(self.config.get("general.show_tray_icon", True)))
        auto = bool(self.config.get("monitor.auto_scan", True))
        self.dashboard.set_auto_scan(auto)
        self.tray_controller.set_auto_scan(auto)
        # 趋势开关 / 保留天数在设置页改完就刷新一次卡片，不用等下一次采样
        if getattr(self, "trend_store", None) is not None:
            self.dashboard.refresh_trend()
        self._sync_dnd_ui()
        # AP82：规则开关或场景策略变化后，设置页的锁屏 / 电池 / 演示可视化同步刷新
        if self._settings_page is not None:
            self._settings_page.sync_scene_policy_snapshot(self._presence_now, self._on_battery)
        # 本地模型（v0.54.0）：开关 / 端口 / 超时变了就刷新设置页状态并重排扫描
        self._on_llm_config_changed()
        # 省内存模式（v0.53.0）：总开关关掉就把已作用进程恢复默认调度
        if not bool(self.config.get("eco.enabled", False)):
            store = self.config.eco_store
            if store.load():
                result = eco.restore_all(store)
                if result.restored_count:
                    self.status_strip.show_message(
                        f"省内存模式已关闭：已恢复 {result.restored_count} 个进程的默认调度", 5000
                    )
                elif result.expired:
                    self.status_strip.show_message(
                        f"省内存模式已关闭：清理了 {len(result.expired)} 个已退出进程的记录", 4000
                    )
                self._refresh_eco_ui(rebuild_dashboard=bool(result.restored_count))
                return
        self._refresh_eco_ui()

    def _sync_guard_after_config_change(self) -> None:
        """设置页改了守护开关/目标/上限后立即生效，不等用户手动再点。"""
        service = getattr(self, "guard_service", None)
        if service is None:
            return
        page = getattr(self, "_settings_page", None)
        if page is not None:
            refresh = getattr(page, "refresh_guard_targets", None)
            if callable(refresh):
                refresh()
        if not service.is_enabled():
            self._process_samples = []
            decision = service.evaluate(self.statuses, [], self._presence_now)
            self._update_guard_ui(decision)
        else:
            self._evaluate_guard()
        self.dashboard.refresh_cleanup_estimate()

    def _sync_schedule_task(self) -> None:
        """设置页改了时段或开关后立刻同步系统计划任务，不用等下次启动。

        幂等：只有「该有却没有 / 路径或时段不一致 / 该删却还在」时才动
        `schtasks`，普通设置改动只是多一次查询。
        """
        try:
            from ..core import schedule_task

            notice = schedule_task.sync(
                bool(self.config.get("cleanup.schedule_task_backup", False)),
                list(self.config.get("cleanup.schedule_times", ["09:00"]) or []),
                bool(self.config.get("cleanup.schedule_weekdays_only", False)),
                schedule_enabled=bool(self.config.get("cleanup.schedule_enabled", False)),
            )
        except Exception as exc:  # noqa: BLE001 - 同步失败不影响设置本身
            logger.warning("同步定时清理计划任务失败：%s", exc)
            return
        if notice:
            logger.info("定时清理计划任务：%s", notice)
            self.status_strip.show_message(notice, 5000)

    def _on_config_save_failed(self, message: str) -> None:
        """配置落盘失败全局提示：避免设置项看着生效、重启却回退。"""
        if getattr(self, "_quitting", False):
            return
        self.status_strip.show_message(message + "（检查磁盘空间或文件权限）", 8000)

    def _on_rules_changed(self) -> None:
        self.refresh()

    def _on_outcome_skip_requested(self, rule_id: str) -> None:
        """beta0.0.9（AP157）：结果解释卡一键对「清了也白清」的应用限时跳过 24 小时。"""
        rule = self.config.get_rule(rule_id)
        if not rule:
            self.status_strip.show_message(_i18n.tr("没有找到该应用规则，无法限时跳过"), 4000)
            return
        ok = self.config.set_cleanup_skip(rule_id, True, days=1.0)
        name = str(rule.get("name") or rule_id)
        if not ok:
            self.status_strip.show_message(_i18n.tr("保存限时跳过失败，请检查磁盘空间或权限"), 5000)
            return
        self.dashboard.refresh_cleanup_estimate()
        self.dashboard.refresh_outcome()
        if self._settings_page is not None:
            self._settings_page.refresh_cleanup_skip()
        self.status_strip.show_message(
            _i18n.tr("已对「{name}」限时跳过 24 小时，到期后自动恢复", name=name), 5000
        )

    def _on_agent_limit_changed(self, rule_id: str, value: int) -> None:
        """控制台右键改了单 Agent 阈值：同步内存里的状态、设置页规则表，并给一句反馈。"""
        name = rule_id
        for status in self.statuses:
            if status.rule_id == rule_id:
                status.alert_mb = int(value)
                name = status.name
                break
        if self._settings_page is not None:
            self._settings_page._load_rules()
        label = f"{value} MB" if value > 0 else "跟随全局默认"
        self.status_strip.show_message(f"已更新「{name}」告警阈值：{label}", 4000)

    # ------------------------------------------------------------------
    # 省内存模式（实验，v0.53.0）
    # ------------------------------------------------------------------
    def _refresh_eco_ui(self, rebuild_dashboard: bool = False) -> None:
        page = self._settings_page
        if page is not None and hasattr(page, "refresh_eco_status"):
            page.refresh_eco_status()
        if rebuild_dashboard and getattr(self, "statuses", None):
            self.dashboard.set_statuses(self.statuses)

    def _agent_name(self, rule_id: str) -> str:
        for status in self.statuses:
            if status.rule_id == rule_id:
                return status.name
        rule = self.config.get_rule(rule_id) or {}
        return str(rule.get("name") or rule_id)

    def _on_eco_apply(self, rule_id: str) -> None:
        """控制台右键：对某个 Agent 当前进程降调度（只减少调度机会，不减少占用）。"""
        if not bool(self.config.get("eco.enabled", False)):
            self.status_strip.show_message(
                "省内存模式未开启：请到 设置 → 清理策略 打开「省内存模式（实验）」", 5000
            )
            return
        name = self._agent_name(rule_id)
        items = eco.apply_items_from_statuses(self.statuses, rule_id)
        if not items:
            self.status_strip.show_message(f"「{name}」当前没有运行中的进程可作用", 4000)
            return
        options = self.config.section("eco")
        result = eco.apply_to_processes(
            items,
            self.config.eco_store,
            use_qos=bool(options.get("use_eco_qos", True)),
            lower_priority=bool(options.get("lower_priority", True)),
            memory_priority=bool(options.get("memory_priority", True)),
            protected=protected_names(self.config.protected_process_names()),
        )
        self._refresh_eco_ui(rebuild_dashboard=True)
        if self._history_page is not None:
            self._history_page.refresh()
        if result.applied_count:
            message = f"已对「{name}」{result.applied_count} 个进程减少调度机会（不减少内存占用）"
            if result.skipped:
                reasons = _i18n.join_list(sorted({reason for _item, reason in result.skipped}))
                message += f"；跳过 {len(result.skipped)} 个（{reasons}）"
            if result.failed:
                message += f"；失败 {len(result.failed)} 个"
            self.status_strip.show_message(message, 7000)
        elif result.failed:
            self.status_strip.show_message(
                f"「{name}」省内存模式未生效：{result.failed[0][1]}", 6000
            )
        else:
            reasons = _i18n.join_list(sorted({reason for _item, reason in result.skipped}))
            self.status_strip.show_message(f"「{name}」未作用：{reasons or '没有可用进程'}", 6000)

    def _on_eco_restore_rule(self, rule_id: str) -> None:
        """控制台右键：恢复该 Agent 已作用进程的默认调度。"""
        name = self._agent_name(rule_id)
        result = eco.restore_by_rule(self.config.eco_store, rule_id)
        self._refresh_eco_ui(rebuild_dashboard=True)
        if self._history_page is not None:
            self._history_page.refresh()
        if result.restored_count:
            message = f"已恢复「{name}」{result.restored_count} 个进程的默认调度"
            if result.failed:
                message += f"；{len(result.failed)} 个未能恢复（{result.failed[0][1]}）"
            self.status_strip.show_message(message, 6000)
        elif result.failed:
            self.status_strip.show_message(f"「{name}」恢复失败：{result.failed[0][1]}", 6000)
        else:
            self.status_strip.show_message(f"「{name}」当前没有需要恢复的进程", 4000)

    def _on_eco_restore_all(self) -> None:
        """设置页「全部恢复」：把所有已作用进程恢复默认调度。"""
        store = self.config.eco_store
        if not store.load():
            self._refresh_eco_ui(rebuild_dashboard=True)
            self.status_strip.show_message("省内存模式：没有需要恢复的进程", 3000)
            return
        result = eco.restore_all(store)
        self._refresh_eco_ui(rebuild_dashboard=True)
        parts = []
        if result.restored_count:
            parts.append(f"已恢复 {result.restored_count} 个进程的默认调度")
        if result.expired:
            parts.append(f"{len(result.expired)} 个进程已退出（自动销账）")
        if result.failed:
            parts.append(f"{len(result.failed)} 个未能恢复（{result.failed[0][1]}）")
        self.status_strip.show_message("省内存模式：" + "，".join(parts or ["没有变化"]), 6000)

    # ------------------------------------------------------------------
    # 本地 LLM 模型管理（v0.54.0，批次 AP35）
    # ------------------------------------------------------------------
    def _record_llm_trend(self, snapshot: llm_core.LlmSnapshot) -> bool:
        """把本轮本地模型 / 显存采样写进趋势库；关闭趋势或写盘失败都不影响主流程。"""
        if not bool(self.config.get("monitor.trend_enabled", True)):
            return False
        store = getattr(self, "trend_store", None)
        if store is None or snapshot is None or not snapshot.enabled:
            return False
        store.retention_days = clamp_retention(self.config.get("monitor.trend_retention_days", 14))
        return bool(store.record_llm(snapshot))

    def _refresh_llm_insight(self) -> None:
        """从趋势库汇总本地模型趋势与加载 / 卸载事件，刷新到卡片。"""
        store = getattr(self, "trend_store", None)
        if not bool(self.config.get("monitor.trend_enabled", True)) or store is None:
            self.dashboard.set_llm_insight(llm_view.LlmInsight())
            return
        store.retention_days = clamp_retention(self.config.get("monitor.trend_retention_days", 14))
        self.dashboard.set_llm_insight(llm_view.build_insight(store))

    def _on_llm_config_changed(self) -> None:
        """设置页改了开关 / 端口 / 超时：放弃旧请求结果，按需延迟重扫。"""
        self._llm_generation += 1
        self._llm_scanning = False
        self._llm_last_unload_msg = ""
        self._llm_last_snapshot = None
        self._llm_unload_context = None
        self._llm_rescan_after_scan = False
        self._attr_llm_known = None
        self.dashboard.set_llm_insight(None)
        self.dashboard.set_llm_comparison(None)
        page = self._settings_page
        if page is not None and hasattr(page, "refresh_llm_status"):
            page.refresh_llm_status()
        section = self.config.section("llm")
        if not bool(section.get("enabled", True)):
            self._llm_debounce.stop()
            self._llm_last_snapshot = llm_core.scan_llm(section)
            self.dashboard.set_llm_snapshot(self._llm_last_snapshot)
            return
        if self.isVisible():
            self._llm_debounce.start()

    def _on_llm_timer(self) -> None:
        """45 秒节拍：只在窗口可见时轮询，托盘后台零请求。"""
        if self._quitting or not self.isVisible():
            return
        self._request_llm_refresh(force=False)

    def _on_llm_refresh_clicked(self) -> None:
        self._llm_last_unload_msg = ""
        self._request_llm_refresh(force=True)
        if not bool(self.config.get("llm.enabled", True)):
            self.status_strip.show_message(
                "本地模型管理已关闭：可在 设置 → 清理策略 → 本地模型管理 开启", 5000
            )

    def _request_llm_refresh(self, force: bool = True) -> bool:
        """发起一次后台探测；仅当窗口可见且未被节流时真正起线程，返回是否已发起。"""
        if self._quitting:
            return False
        section = self.config.section("llm")
        if not bool(section.get("enabled", True)):
            self._llm_generation += 1
            self._llm_scanning = False
            self._llm_last_snapshot = llm_core.scan_llm(section)
            self.dashboard.set_llm_snapshot(self._llm_last_snapshot)
            return False
        if self._llm_scanning:
            return False
        now = time.monotonic()
        if not force and now - self._llm_last_scan < 15.0:
            return False
        if not self.isVisible():
            return False
        self._llm_scanning = True
        self._llm_last_scan = now
        self._llm_generation += 1
        generation = self._llm_generation
        snapshot_section = dict(section)
        self.dashboard.set_llm_scanning(True)
        scan_fn = llm_core.scan_llm
        bridge = self.llmScanDone
        abort = self._llm_abort

        def worker() -> None:
            try:
                snapshot: object = scan_fn(snapshot_section)
            except Exception as exc:  # noqa: BLE001 - 扫描线程绝不让异常漏到 Qt
                snapshot = ("error", str(exc))
            if abort.is_set():
                return
            emit_signal_if_alive(bridge, (generation, snapshot))

        threading.Thread(target=worker, name="res-llm-scan", daemon=True).start()
        return True

    def _on_llm_scan_done(self, payload: object) -> None:
        if self._quitting or not isinstance(payload, tuple) or len(payload) != 2:
            return
        generation, snapshot = payload
        if generation != self._llm_generation:
            return
        self._llm_scanning = False
        if self._llm_rescan_after_scan:
            self._llm_rescan_after_scan = False
            if self._request_llm_refresh(force=True):
                return
        if isinstance(snapshot, llm_core.LlmSnapshot):
            self._llm_last_snapshot = snapshot
            self.dashboard.set_llm_snapshot(snapshot)
            if self._record_llm_attribution_events(snapshot):
                self.dashboard.refresh_attribution()
            self._record_llm_trend(snapshot)
            self._refresh_llm_insight()
            context = self._llm_unload_context
            if context is not None:
                self._llm_unload_context = None
                provider, requested_ids, before, result = context
                comparison = llm_view.compare_unload(
                    provider, requested_ids, before, snapshot, result
                )
                self.dashboard.set_llm_comparison(comparison)
            if self._llm_last_unload_msg:
                self.dashboard.set_llm_message(
                    self._llm_last_unload_msg, warn=self._llm_last_unload_warn
                )
        else:
            self._llm_unload_context = None
            detail = (
                snapshot[1] if isinstance(snapshot, tuple) and len(snapshot) > 1 else "未知错误"
            )
            self.dashboard.set_llm_scan_failed(f"扫描失败：{detail}")

    def _on_llm_unload(self, provider: str, model_id: str) -> None:
        self._on_llm_unload_all(provider, [model_id])

    def _on_llm_unload_all(self, provider: str, model_ids: object) -> None:
        """控制台点卸载：后台调用对应本机接口，完成后立即重扫。"""
        if self._quitting or self._llm_unloading:
            return
        if not bool(self.config.get("llm.enabled", True)):
            self.status_strip.show_message(
                "本地模型管理已关闭：请到 设置 → 清理策略 开启后再卸载", 5000
            )
            return
        section = self.config.section("llm")
        port = llm_core.port_for(section, provider)
        try:
            timeout = float(section.get("timeout_sec", llm_core.DEFAULT_TIMEOUT_SEC))
        except (TypeError, ValueError):
            timeout = llm_core.DEFAULT_TIMEOUT_SEC
        ids = [str(mid) for mid in model_ids] if isinstance(model_ids, (list, tuple)) else []
        name = llm_core.PROVIDER_NAMES.get(provider, provider)
        self._llm_unload_context = (provider, ids, self._llm_last_snapshot, None)
        self._llm_unloading = True
        self._llm_last_unload_msg = f"{name}：正在卸载…"
        self._llm_last_unload_warn = False
        self.dashboard.set_llm_scanning(True)
        self.dashboard.set_llm_message(f"{name}：正在卸载…")
        unload_fn = llm_core.unload_models
        unload_result_cls = llm_core.UnloadResult
        bridge = self.llmUnloadDone
        abort = self._llm_abort

        def worker() -> None:
            try:
                result: object = unload_fn(provider, port, ids, timeout)
            except Exception as exc:  # noqa: BLE001 - 卸载失败只回报结果
                result = unload_result_cls(
                    provider=provider, failed=1, messages=[f"卸载失败（{exc}）"]
                )
            if abort.is_set():
                return
            emit_signal_if_alive(bridge, result)

        threading.Thread(target=worker, name="res-llm-unload", daemon=True).start()

    def _on_llm_unload_done(self, payload: object) -> None:
        if self._quitting:
            return
        self._llm_unloading = False
        if not isinstance(payload, llm_core.UnloadResult):
            self._llm_unload_context = None
            self.dashboard.set_llm_scan_failed("卸载失败：结果格式异常")
            return
        result = payload
        text = result.summary()
        self._llm_last_unload_msg = text
        self._llm_last_unload_warn = not result.all_ok
        self.status_strip.show_message(text, 5000)
        if result.ok:
            context = self._llm_unload_context
            if context is not None and context[0] == result.provider:
                self._llm_unload_context = (
                    context[0],
                    context[1],
                    context[2],
                    result,
                )
            if not self._request_llm_refresh(force=True):
                if self._llm_scanning:
                    # 有一轮旧扫描在途：等它落完再强制重扫，避免拿卸载前快照做对比
                    self._llm_rescan_after_scan = True
                    self.dashboard.set_llm_message(text)
                else:
                    self.dashboard.set_llm_scanning(False)
                    self.dashboard.set_llm_message(text)
        else:
            self._llm_unload_context = None
            self.dashboard.set_llm_scanning(False)
            self.dashboard.set_llm_message(text, warn=True)

    # ------------------------------------------------------------------
    # 告警回调
    # ------------------------------------------------------------------
    def _on_alert_clean(self, rule_id: str) -> bool:
        """清理提醒指定的 Agent；返回是否真正提交了清理（供告警卡决定文案与冷却）。"""
        status = next((item for item in self.statuses if item.rule_id == rule_id), None)
        if status and status.cleanable_targets:
            # 用户点了「立即回收」，属于显式指定：不再用小进程阈值拦；
            # 目标携带扫描期 create_time，防止 PID 复用误清。
            return self._run_cleanup(status.cleanable_targets, f"{status.name} 提醒清理", False)
        return False

    def _on_alert_open(self, rule_id: str) -> None:
        self.show_and_activate()
        self._switch_page(0)
        self.dashboard.focus_agent(rule_id)

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------
    def _all_cleanable_pids(self, skip_ids: Optional[set] = None) -> List[int]:
        skip = skip_ids or set()
        return [
            pid
            for status in self.statuses
            if status.rule_id not in skip
            for pid in status.cleanable_pids
        ]

    def _all_cleanable_targets(self, skip_ids: Optional[set] = None) -> List[tuple[int, float]]:
        skip = skip_ids or set()
        return [
            target
            for status in self.statuses
            if status.rule_id not in skip
            for target in status.cleanable_targets
        ]

    def _cleanup_targets_for(self, items: List[Any]) -> List[tuple[int, float]]:
        """把 PID / (pid, create_time) 统一成携带扫描期创建时间的目标表。"""
        lookup: Dict[int, float] = {}
        for status in self.statuses:
            for proc in status.processes:
                lookup.setdefault(proc.pid, float(getattr(proc, "create_time", 0.0) or 0.0))
        targets: List[tuple[int, float]] = []
        for item in items or []:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                try:
                    pid = int(item[0])
                    ctime = float(item[1] or 0.0)
                except (TypeError, ValueError):
                    continue
            else:
                try:
                    pid = int(item)
                except (TypeError, ValueError):
                    continue
                ctime = lookup.get(pid, 0.0)
            targets.append((pid, ctime))
        return targets

    def _clean_all(self) -> None:
        # 一键优化遵守「小进程不清理」阈值：收益低、且用户没有逐项指定。
        # 也遵守用户从清理建议里加入的跳过名单；手动「选中清理」不受影响。
        # beta0.0.3：守护启用时守护目标从常规一键优化豁免，避免误清预留内存。
        skip_ids = set(self.config.cleanup_skip_ids()) | self._guard_target_ids()
        self._run_cleanup(self._all_cleanable_targets(skip_ids), "一键优化", True, True)

    # ------------------------------------------------------------------
    # 定时清理
    # ------------------------------------------------------------------
    # 定时触发时「CPU 已经低下来」要持续多久才算真闲：5 分钟能滤掉
    # 「刚切走窗口、后台还在编译/索引」的假空闲（定义在 core.schedule，
    # `--scheduled-clean` 用它保持同一口径）。
    SCHEDULE_MIN_IDLE_SEC = CORE_SCHEDULE_MIN_IDLE_SEC

    def _schedule_pids(self) -> List[int]:
        """定时清理的目标进程：与实际清理保持同一套过滤口径。

        除了跳过名单、前台 Agent 避让与低活跃筛选，还必须套用工作集开关、
        保护名单和最小进程阈值；否则 cleanup 会把它们逐个跳过，而定时账本
        却以为已经清理过并消耗掉当天时段。
        """
        options = self.config.section("cleanup")
        if not bool(options.get("process_working_set", True)):
            return []
        skip_ids = set(self.config.cleanup_skip_ids()) | self._guard_target_ids()
        # v0.48.0：前台 Agent 正在被用（用户刚切过去、正在打字），自动清理会让路。
        # 手动一键优化不走这里，仍然照常清理。
        if bool(self.config.get("cleanup.skip_foreground_agent", True)):
            skip_ids |= foreground_agent_ids(self.statuses, self._presence_now)
        # v0.68.0（AP82）：前台 Agent 生成中只标记不清理；即使关闭上面的
        # 「前台 Agent 正在使用时跳过」，生成中的 Agent 也不能被自动清理。
        skip_ids |= scene_policy.generating_rule_ids(
            self.statuses,
            self._presence_now,
            float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0),
        )
        candidate = set(
            pick_cleanable_pids(
                self.statuses,
                skip_ids,
                quiet_only=bool(self.config.get("cleanup.schedule_quiet_only", True)),
                idle_cpu_max=float(self.config.get("monitor.alert_idle_cpu_max", 5.0)),
                min_idle_sec=self.SCHEDULE_MIN_IDLE_SEC,
            )
        )
        if not candidate:
            return []
        min_mb = float(options.get("min_process_memory_mb", 50) or 0)
        blocked = protected_names(options.get("protected_process_names", []))
        pids: List[int] = []
        for status in self.statuses:
            if str(getattr(status, "rule_id", "")) in skip_ids:
                continue
            for proc in getattr(status, "processes", ()) or ():
                pid = int(getattr(proc, "pid", 0) or 0)
                if pid not in candidate:
                    continue
                if not getattr(proc, "can_clean", False):
                    continue
                if str(getattr(proc, "name", "") or "").lower() in blocked:
                    continue
                if float(getattr(proc, "memory_mb", 0.0) or 0.0) < min_mb:
                    continue
                pids.append(pid)
        return pids

    def _on_schedule_skip_toggled(self, checked: bool) -> None:
        """托盘「今天不再按点清理」。

        只写日期，不写「跳过」这个布尔——跨天后日期对不上就自动失效，
        不需要任何定时清理逻辑。空闲触发不受影响，那是另一条路径。
        """
        if checked:
            today = time.strftime("%Y-%m-%d")
            self.config.set("meta.schedule_skip_date", today)
            self.status_strip.show_message("今天不再按点清理；空闲触发仍然生效，明天自动恢复", 6000)
            logger.info("用户从托盘跳过今天（%s）的按点清理", today)
        else:
            self.config.set("meta.schedule_skip_date", "")
            self.status_strip.show_message("已恢复今天的按点清理", 4000)
            logger.info("用户从托盘恢复了今天的按点清理")
        # 设置页的「下次预计」要立刻反映跳过状态（没建就不用管，建时会重算）
        page = self._settings_page
        refresh = getattr(page, "_refresh_schedule_hint", None) if page is not None else None
        if callable(refresh):
            refresh()

    def _notify_schedule_deferred(self, text: str) -> None:
        """定时清理条件未满足时每 60 秒最多提示一次，避免每 30 秒刷屏。"""
        now = time.monotonic()
        if now - self._schedule_defer_notice_at < 60.0:
            return
        self._schedule_defer_notice_at = now
        self.status_strip.show_message(text, 6000)

    def _on_schedule_due(self, trigger: str) -> None:
        """定时到点 / 空闲达标时执行一次清理。

        只有真正提交了任务（或确认这次没有可清对象）才 mark_run：
        否则「忙碌中跳过」会把今天这次记成已完成，用户以为清过了。
        """
        if self._quitting:
            return
        if self.cleanup_service.busy:
            self.status_strip.show_message("定时清理：上一次清理还没结束，稍后重试", 4000)
            return
        # 全屏 / 演示 / 会议期间整体让路：这条 return 之前不写任何账本，
        # 所以不会把「这次没清」记成「今天已经清过」，场景结束后照常补上。
        scene = scene_avoid_reason(self.config, self._presence_now)
        if scene:
            logger.info("定时清理推迟：%s", scene)
            self._notify_schedule_deferred(f"定时清理推迟：{scene}，结束后自动重试")
            return
        time_reason = time_policy.pause_reason(self.config)
        if time_reason:
            label = _i18n.tr(time_policy.reason_label(time_reason))
            logger.info("定时清理推迟：%s", label)
            self._notify_schedule_deferred(f"定时清理推迟：{label}，稍后自动重试")
            return
        if bool(self.config.get("cleanup.pause_on_battery", False)) and self._on_battery:
            logger.info("定时清理推迟：电池供电")
            self._notify_schedule_deferred("定时清理推迟：电池供电，插电后自动重试")
            return
        if bool(self.config.get("guard.workload_aware", True)):
            busy = (
                self._workload_now.busy_reason()
                if isinstance(self._workload_now, WorkloadSample)
                else ""
            )
            if busy:
                logger.info("定时清理推迟：系统负载较高（%s）", busy)
                self._notify_schedule_deferred("定时清理推迟：系统正在高负载运行，稍后自动重试")
                return
        if not self.statuses:
            # 首次扫描还没回来：不写 schedule_last_ts，否则会消费掉当天的时段
            logger.info("定时清理推迟：还没有扫描结果")
            self._notify_schedule_deferred("定时清理：还没有扫描结果，稍后自动重试")
            return
        pids = self._schedule_pids()
        system_cache = bool(self.config.get("cleanup.system_cache_enabled", True))
        # 系统缓存 L2 需要管理员权限：非管理员且没有可清进程时开了开关也清不动，
        # 不能当成「已执行」去消耗时段
        can_clean_cache = system_cache and bool(self._is_admin)
        if not pids and not can_clean_cache:
            reason = (
                "系统缓存清理需要管理员权限，稍后自动重试"
                if system_cache and not self._is_admin
                else "没有低活跃的可清理 Agent，稍后自动重试"
            )
            logger.info("定时清理推迟：%s", reason)
            self._notify_schedule_deferred(f"定时清理：{reason}")
            return
        logger.info(
            "定时清理执行：触发=%s，进程数=%d，仅低活跃=%s",
            trigger,
            len(pids),
            bool(self.config.get("cleanup.schedule_quiet_only", True)),
        )
        if not self._run_cleanup(pids, "定时清理", True, True):
            # 提交失败（例如临界时刻又忙了）不能先记账，否则时段被白吃掉
            logger.info("定时清理未提交成功，不写入定时账本")
            return
        self.schedule_controller.mark_run(trigger=trigger)
        self._schedule_last_trigger = trigger
        # 时段字段只属于「按点触发」；空闲触发不能沿用上一次按点时段
        if trigger == "time":
            self._schedule_last_slot = str(self.config.get("meta.schedule_last_slot", "") or "")
        else:
            self._schedule_last_slot = ""

    def _on_cleanup_pids(self, pids: object) -> None:
        # 信号是 Signal(list)，Qt 传过来是 list；类型上只能看到 object
        self._run_cleanup(list(cast(List[int], pids)), "选中清理", False)

    def _run_cleanup(
        self,
        pids: List[Any],
        scope: str = "清理",
        respect_min_size: bool = True,
        respect_skip_list: bool = False,
    ) -> bool:
        """提交一次清理；返回是否真正提交成功（busy / 无可清对象返回 False）。"""
        if self._quitting:
            return False
        if self.cleanup_service.busy:
            self.status_strip.show_message("上一次清理尚未完成", 3000)
            return False
        options = self.config.section("cleanup")
        if not pids and not options.get("system_cache_enabled", True):
            self.status_strip.show_message("没有选中可清理的进程，且系统缓存清理已关闭", 4000)
            return False
        targets = self._cleanup_targets_for(pids)
        int_pids = [pid for pid, _ctime in targets]
        # 清理在后台线程里跑，结束后 statuses 可能已被下一轮扫描刷新；
        # 归属表在提交任务这一刻快照下来，才能把每个 PID 的释放量记到当时的 Agent 头上。
        self._pid_owner = {
            proc.pid: (status.rule_id, status.name)
            for status in self.statuses
            for proc in status.processes
        }
        # beta0.0.10：结果解释里的「已跳过」只记录本轮确实参考跳过名单、且当时正在运行的应用。
        self._cleanup_skip_ids_snapshot = (
            set(self.config.cleanup_skip_ids()) if respect_skip_list else set()
        )
        self._cleanup_running_names = {
            status.rule_id: status.name
            for status in self.statuses
            if getattr(status, "running", False)
        }
        if not self.cleanup_service.run(
            int_pids, options, scope, respect_min_size, targets=targets
        ):
            self.status_strip.show_message("上一次清理尚未完成", 3000)
            return False
        self.dashboard.set_busy(True)
        return True

    def _agent_breakdown(self, result) -> List[dict]:
        """把逐 PID 释放量汇总成 [{id, name, mb, procs}]，按释放量降序。

        只统计测到正释放量的进程：0 MB 记进去只会让「次数」虚高。
        """
        totals: dict = {}
        for pid, mb in getattr(result, "per_process_mb", {}).items():
            if mb <= 0:
                continue
            rule_id, name = self._pid_owner.get(pid, ("", f"PID {pid}"))
            entry = totals.get(rule_id or f"pid:{pid}")
            if entry is None:
                entry = {"id": rule_id, "name": name, "mb": 0.0, "procs": 0}
                totals[rule_id or f"pid:{pid}"] = entry
            entry["mb"] += float(mb)
            entry["procs"] += 1
        rows = sorted(totals.values(), key=lambda row: -row["mb"])
        for row in rows:
            row["mb"] = round(row["mb"], 1)
        return rows

    def _on_cleanup_started(self, count: int, scope: str) -> None:
        # 清理前的内存快照要在这里取：清理线程一启动，statuses 就是「过去」的数据了，
        # 但 60 秒后回读要拿它当基准，才能算出「实际回落」。
        self._settle_before = {
            status.rule_id: float(status.total_memory_mb)
            for status in self.statuses
            if status.running
        }
        self._settle_names = {status.rule_id: status.name for status in self.statuses}
        # AP76：清理前系统可用内存基线，60 秒回读后一起算「系统可用内存变化」。
        try:
            self._settle_system_before = float(MemorySnapshot.capture().available_mb)
        except Exception:
            self._settle_system_before = None
        message = f"正在清理 {count} 个进程…" if count else "正在清理系统缓存…"
        self.status_strip.show_message(message, 0)

    def _on_cleanup_finished(self, result, pids: List[int], scope: str) -> None:
        self.dashboard.set_busy(False)
        timestamp = time.time()
        level = "L1 + L2" if result.system_actions else "L1"
        self.config.set("meta.last_cleanup_ts", timestamp, autosave=False)
        self.config.set("meta.last_cleanup_freed_mb", result.freed_mb, autosave=False)
        self.config.save()
        agents = self._agent_breakdown(result)
        self.config.add_history(
            {
                "ts": timestamp,
                "scope": scope,
                "pids": len(pids),
                "cleaned": result.cleaned_processes,
                "skipped": result.skipped_processes,
                "skip_names": list(
                    active_skip_names(
                        getattr(self, "_cleanup_skip_ids_snapshot", ()),
                        getattr(self, "_cleanup_running_names", {}),
                    )
                ),
                "freed": round(float(result.freed_mb), 1),
                "reclaimed": round(float(result.reclaimed_mb), 1),
                "cache": round(float(result.cache_freed_mb), 1),
                "level": level,
                "system": "/".join(result.system_actions),
                # 代价：只报「省了多少」不报「付出了什么」，等于把最贵的那一半藏起来
                "refaults": int(getattr(result, "refaults", 0) or 0),
                "io_read": round(float(getattr(result, "io_read_mb", 0.0) or 0.0), 1),
                "io_write": round(float(getattr(result, "io_write_mb", 0.0) or 0.0), 1),
                # 逐 Agent 明细：没有它，「谁最费」只能靠回忆
                "agents": agents,
            }
        )
        if self._record_cleanup_attribution_events(agents, scope, timestamp):
            self.dashboard.refresh_attribution()
        # 定时清理执行账本（v0.52.0）：周报 / 月报靠它算定时清理成功率；
        # 只记真的跑完的（成功 / 失败），推迟与跳过不记。
        if scope == "定时清理":
            append_schedule_event(
                self.config,
                ts=timestamp,
                trigger=self._schedule_last_trigger,
                slot=self._schedule_last_slot,
                ok=bool(result.success),
                freed_mb=float(result.freed_mb),
                cleaned=int(result.cleaned_processes),
            )
        if self._history_page is not None:
            self._history_page.refresh()
        self.dashboard.refresh_outcome()
        # 报告值只是「清掉的一瞬」；隔 60 秒再扫一次，才知道有没有被系统拉回来。
        # 口径必须与回读一致：回读只统计 Agent 工作集回落，所以这里也只能用 L1 工作集
        # 释放量 reclaimed_mb；把 L2 系统缓存算进来会把纯缓存清理误判成「100% 回弹」。
        process_freed = round(float(result.reclaimed_mb), 1)
        if process_freed > 0 and self._settle_before:
            self._settle_pending[timestamp] = {
                "ref_ts": timestamp,
                "before": dict(self._settle_before),
                "names": dict(self._settle_names),
                "freed": process_freed,
                "system_before": self._settle_system_before,
            }
            QTimer.singleShot(
                SETTLE_DELAY_MS, self, lambda stamp=timestamp: self._settle_check(stamp)
            )
            self._update_settle_badge()
        text, tip = self._last_cleanup_text()
        self.dashboard.set_last_cleanup(text, tip)
        if scope == "性能守护" and hasattr(self, "guard_service"):
            actions = list(self._guard_cleanup_actions)
            self._guard_cleanup_actions = []
            if actions:
                self.guard_service.note_result(result, actions)
                self._update_guard_ui(self.guard_service.last_decision)
        digest = self._cleanup_digest(agents)
        summary = result.summary()
        if scope == "性能守护":
            self.status_strip.show_message(
                _i18n.tr("性能守护：本次回收 {mb:.0f} MB", mb=float(result.freed_mb)), 3500
            )
        else:
            self.status_strip.show_message(
                f"{summary} · 清的是：{digest}" if digest else summary, 9000
            )
        clean_title = (
            f"{scope}完成 · 释放 {result.freed_mb:.0f} MB" if result.success else f"{scope}失败"
        )
        clean_body = (
            f"清的是：{digest}" if digest else "；".join(result.system_actions or [])
        ) or result.summary()
        if scope != "性能守护":
            self._notify(
                KIND_SCHEDULE if scope == "定时清理" else KIND_CLEAN,
                clean_title,
                clean_body,
                LEVEL_OK if result.success else LEVEL_WARN,
            )
        if result.freed_mb > 0 and agents:
            toast = (
                f"已释放 {result.freed_mb:.0f} MB · {agents[0]['name']} {agents[0]['mb']:.0f} MB"
            )
        else:
            toast = f"已释放 {result.freed_mb:.0f} MB" if result.freed_mb > 0 else "清理完成"
        if scope != "性能守护":
            self.toast.show_message(toast, "ok" if result.success else "warn")
        if not self.isVisible() and scope != "性能守护":
            self.tray_controller.notify(APP_NAME, result.summary())
        QTimer.singleShot(400, self, self._refresh_after_cleanup)

    @staticmethod
    def _cleanup_digest(rows: List[dict]) -> str:
        """「刚才清了谁」：最多列两个 Agent，其余收成计数。"""
        if not rows:
            return ""
        parts = [f"{row['name']} {float(row['mb']):.0f} MB" for row in rows[:2]]
        sep = ", " if _i18n.current_locale() == "en" else "、"
        text = sep.join(parts)
        if len(rows) > 2:
            text = _i18n.tr("{names} 等 {n} 个", names=text, n=len(rows))
        return text

    def _settle_check(self, ref_ts: float) -> None:
        """到点回读：入队，下一次扫描结果回来时结算。"""
        pending = self._settle_pending.pop(ref_ts, None)
        if not pending or self._quitting:
            return
        self._settle_queue.append(pending)
        self._update_settle_badge()
        self.refresh(manual=True)

    def _update_settle_badge(self) -> None:
        """底部读数条显示还有几次回读没结算：排队中的在等扫描，失败的可重试。"""
        waiting = len(self._settle_pending) + len(self._settle_queue) + len(self._settle_failed)
        failed = bool(self._settle_failed)
        self.status_strip.set_pending(
            waiting,
            scanning=bool(self._settle_queue),
            failed=failed,
            reason=self._settle_failed_reason,
        )
        if self._settle_queue and not self._quitting:
            self._settle_watchdog.start(SETTLE_WATCHDOG_MS)
        else:
            self._settle_watchdog.stop()

    def _fail_settle(self, reason: str) -> None:
        """把排队中的回读转入失败态：不吞掉，也不一直显示「等待扫描」。"""
        if not self._settle_queue:
            return
        self._settle_failed.extend(self._settle_queue)
        self._settle_queue.clear()
        self._settle_failed_reason = reason
        self._update_settle_badge()
        count = len(self._settle_failed)
        self.status_strip.show_message(f"回读失败 · {count} 次 · 可点「重试回读」", 8000)
        self.toast.show_message(f"回读失败：{reason}", "warn")

    def _on_settle_timeout(self) -> None:
        """回读补扫迟迟不返回：给出失败态，避免待结算条永远挂着。"""
        if self._settle_queue:
            self._fail_settle("复扫超过 30 秒未返回（超时）")

    def _retry_settle(self) -> None:
        """重试失败的回读：放回队列并主动补扫；成功扫描会逐个结算。"""
        if not self._settle_failed:
            return
        count = len(self._settle_failed)
        self._settle_queue.extend(self._settle_failed)
        self._settle_failed.clear()
        self._settle_failed_reason = ""
        self._update_settle_badge()
        self.status_strip.show_message(f"正在重试 {count} 次回读…", 4000)
        self.refresh(manual=True)

    def _complete_settle(self, pending: Dict[str, object]) -> bool:
        """用当前 statuses 与清理前快照算实际回落，并落到 settles.json。"""
        before = cast(Dict[str, float], pending.get("before") or {})
        names = cast(Dict[str, str], pending.get("names") or {})
        freed = float(cast(float, pending.get("freed") or 0.0))
        ref_ts = float(cast(float, pending.get("ref_ts") or 0.0))
        after = {
            status.rule_id: float(status.total_memory_mb) if status.running else 0.0
            for status in self.statuses
        }
        system_before = pending.get("system_before")
        system_before_mb = float(system_before) if isinstance(system_before, (int, float)) else None
        try:
            system_after_mb: Optional[float] = float(MemorySnapshot.capture().available_mb)
        except Exception:
            system_after_mb = None
        result = measure(
            ref_ts,
            before,
            after,
            names,
            freed,
            system_avail_before_mb=system_before_mb,
            system_avail_after_mb=system_after_mb,
        )
        if not self.config.settle_store.put(result):
            return False
        if self._record_settle_attribution_events(result, time.time()):
            self.dashboard.refresh_attribution()
        if self._history_page is not None:
            self._history_page.refresh()
        self.dashboard.refresh_outcome()
        self.status_strip.show_message(f"回读完成 · {result.summary}", 8000)
        self.toast.show_message(result.summary, "ok" if result.rebound_mb <= 0 else "warn")
        return True

    def _refresh_after_cleanup(self) -> None:
        self.refresh()

    def _last_cleanup_text(self) -> Tuple[str, str]:
        """控制台footer的「上次清理」：把代价也摆出来，清完当场就能判断值不值。"""
        timestamp = float(self.config.get("meta.last_cleanup_ts", 0) or 0)
        freed = float(self.config.get("meta.last_cleanup_freed_mb", 0) or 0)
        if not timestamp:
            return "上次清理 —", "还没有执行过清理"
        base = f"上次 {fmt_time(timestamp, '%H:%M:%S')} · {freed:.0f} MB"
        record: Dict = {}
        history = self.config.history()
        if history and isinstance(history[0], dict):
            record = history[0]
        refaults = int(record.get("refaults", 0) or 0)
        read_mb = float(record.get("io_read", 0) or 0)
        write_mb = float(record.get("io_write", 0) or 0)
        if not (refaults or read_mb or write_mb):
            return base, "这条记录没有代价数据（旧版本记录或采样未成功）"
        text = f"{base} · 回读 {fmt_count(refaults)} 缺页 / {read_mb + write_mb:.1f} MB 磁盘"
        tip = (
            "清理后的采样窗口内，被重新读回的页数（缺页）与磁盘读写量。\n"
            "数值越低，说明清掉的内容短期没被读回来，这次清理越值。\n"
            f"缺页 {refaults:,} 次 · 磁盘读 {read_mb:.1f} MB / 写 {write_mb:.1f} MB（点「记录」页可看趋势）"
        )
        return text, tip

    # ------------------------------------------------------------------
    # 页面 / 窗口
    # ------------------------------------------------------------------
    def _switch_page(self, index: int, show: bool = False, focus_page: bool = False) -> None:
        # 切走时取消其它页尚未执行的延迟构建（正在分片构建的设置页除外）
        for other in list(self._page_build_timers):
            if other == index:
                continue
            self._cancel_page_build(other)
            if not (other == 2 and self._pending_settings_page is not None):
                self._drop_page_placeholder(other)
        if show and not self.isVisible():
            self.show_and_activate()
        settings_pending = index == 2 and self._pending_settings_page is not None
        if not self._is_page_built(index) and (self.isVisible() or settings_pending):
            self._ensure_page_placeholder(index)
            self._pending_page_focus = index if focus_page else None
            changed = index != self.stack.currentIndex()
            self.stack.setCurrentIndex(index)
            button = self.nav_group.button(index)
            if button is not None:
                button.setChecked(True)
            if changed:
                self._fade_in(self.stack.currentWidget())
            if not settings_pending:
                self._schedule_page_build(index)
            return
        self._ensure_page(index)
        self._apply_page_locale_if_dirty(index)
        changed = index != self.stack.currentIndex()
        self.stack.setCurrentIndex(index)
        if index == 0 and self._status_ui_dirty:
            self._refresh_status_ui()
        button = self.nav_group.button(index)
        if button is not None:
            button.setChecked(True)
        # 页面刷新延后到首帧之后，并按页做短时间节流，避免连续切页反复扫描
        self._schedule_page_refresh(index)
        if changed:
            self._fade_in(self.stack.currentWidget())
        if show and not self.isVisible():
            self.show_and_activate()
        if focus_page:
            self._focus_page(index)

    def _apply_page_locale_if_dirty(self, index: int) -> None:
        if index not in self._dirty_locale_pages:
            return
        page = self._page_widget(index)
        if page is None:
            self._dirty_locale_pages.discard(index)
            return
        self._support_page(page)
        if index == 2 and hasattr(page, "refresh_language_labels"):
            page.refresh_language_labels()
        self._retranslate_widget_tree_dynamic(page)
        self._dirty_locale_pages.discard(index)

    def _retranslate_widget_tree_dynamic(self, root: QWidget) -> None:
        self._call_dynamic_retranslate(root)
        for widget in root.findChildren(QWidget):
            self._call_dynamic_retranslate(widget)

    def _on_nav_navigate(self, visual_index: int) -> None:
        """侧栏方向键：切到视觉顺序里的目标页，并把焦点留在该导航按钮上。"""
        if not (0 <= visual_index < len(self.nav_buttons)):
            return
        button = self.nav_buttons[visual_index]
        button.setFocus(Qt.FocusReason.TabFocusReason)
        page_index = self._nav_page_order[visual_index]
        self._switch_page(page_index, focus_page=False)

    def _focus_page(self, index: int) -> bool:
        """切页后把键盘焦点放到该页最关键的输入 / 列表控件。"""
        target: Optional[QWidget] = None
        if index == 0:
            target = self.dashboard.search
        elif index == 1:
            target = self.history_page.tree
        elif index == 2:
            settings = self.settings_page
            target = getattr(settings, "seg_section", None) or first_focusable(settings)
        elif index == 3:
            target = self.help_page.strip
        elif index == 4:
            target = self.startup_page.btn_refresh
        elif index == 5:
            target = self.disk_page.btn_scan
        if target is None and 0 <= index < len(self._page_hosts):
            target = first_focusable(self._page_hosts[index])
        return focus_widget(target)

    def _cycle_page(self, step: int) -> None:
        """Ctrl+Tab / Ctrl+Shift+Tab：按侧栏视觉顺序循环切页。"""
        target = cycle_order(self._nav_page_order, self.stack.currentIndex(), step)
        self._switch_page(target, focus_page=True)

    def _focus_search(self) -> None:
        """Ctrl+F：回到控制台并把焦点放进搜索框。"""
        if self.stack.currentIndex() != 0:
            self._switch_page(0, focus_page=True)
        else:
            focus_widget(self.dashboard.search)

    def _fade_in(self, page: Optional[QWidget]) -> None:
        """页面切换不再给整页挂 QGraphicsOpacityEffect。

        大页面（控制台几十张卡片、启动项/磁盘列表）在软件渲染下挂全页透明特效
        会逐帧离屏合成，表现为换页卡顿。这里保留方法名兼容旧调用，直接呈现。
        """
        _ = page

    def attach_server(self, server, name: str) -> None:
        """由 main.py 注入单实例服务，提权重启前需要先让它让出名字。"""
        self._server = server
        self._server_name = name

    def _on_show_guide(self) -> None:
        """设置页「重新显示」：切回控制台并把上手提示露出来。"""
        self._switch_page(0, show=True)
        self.dashboard.show_onboarding()

    def _on_backup_restored(self) -> None:
        """恢复备份后必须以新配置重启。

        提前标记跳过保存并锁定 Config 写盘：磁盘上已经是恢复后的新文件，
        若 new process 拉起失败或退出前有 autosave，旧内存配置绝不能写回去覆盖它。
        """
        self._skip_config_save = True
        self.config.block_save(True)
        if self._server is not None:
            self._server.close()
        ok, message = relaunch_plain()
        if not ok:
            if self._server is not None and self._server_name:
                self._server.listen(self._server_name)
            QMessageBox.warning(
                self,
                "重启失败",
                escape_qt_text(
                    with_next_step(
                        f"配置与规则已恢复到磁盘，但自动重启失败：{message}",
                        "restart_failed",
                    )
                ),
            )
            return
        self.status_strip.show_message(message, 4000)
        QTimer.singleShot(250, self, lambda: self._quit("restart"))

    def _on_elevate_requested(self) -> None:
        if self._is_admin:
            self.status_strip.show_message("当前已经是管理员权限", 4000)
            return
        custom_dir = datadir.override()
        if custom_dir is not None and not datadir.is_under_user_profile(custom_dir):
            answer = QMessageBox.warning(
                self,
                "确认数据目录可信",
                escape_qt_text(
                    f"当前数据目录不在你的用户目录下：\n{custom_dir}\n\n"
                    "提权后的管理员实例会从该目录读取配置和规则。\n"
                    "只有在你信任这个目录（例如自己的 U 盘 / 专用目录）时才继续。"
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        answer = QMessageBox.question(
            self,
            "以管理员身份重启",
            "将通过 UAC 重新启动 RamC。\n重启期间监控会中断几秒，窗口会重新打开。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return

        # 先让出单实例名：否则提权后的新实例会连到旧实例、把自己当副实例退出
        if self._server is not None:
            self._server.close()
        ok, message = relaunch_as_admin()
        if not ok:
            if self._server is not None and self._server_name:
                self._server.listen(self._server_name)
            QMessageBox.warning(
                self, "提权失败", escape_qt_text(with_next_step(message, "elevate_failed"))
            )
            return
        self.status_strip.show_message(message, 5000)
        QTimer.singleShot(300, self, lambda: self._quit("restart"))

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self.title_bar.set_maximized(self.isMaximized())

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.title_bar.set_maximized(self.isMaximized())
            self._sync_motion_state()
        elif event.type() == QEvent.Type.ActivationChange:
            self._sync_motion_state()

    def _enable_rounded_corners(self) -> None:
        """Windows 11 圆角：失败不影响功能（Win10 会保持直角）。"""
        try:
            value = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                int(self.winId()), 33, ctypes.byref(value), ctypes.sizeof(value)
            )
        except Exception:  # noqa: BLE001
            pass

    def show_and_activate(self) -> None:
        # 开机后程序藏在托盘里等着延迟扫描：用户主动点开就要立刻看到数据
        self._skip_boot_delay()
        if not self.isVisible():
            self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.raise_()
        self.activateWindow()

    def _toggle_visible(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_and_activate()

    # ------------------------------------------------------------------
    # 无边框窗口的拖拽缩放
    # ------------------------------------------------------------------
    def nativeEvent(self, eventType, message):  # noqa: N802
        try:
            if bytes(eventType) in (
                b"windows_generic_MSG",
                b"windows_dispatcher_MSG",
            ):
                msg = wintypes.MSG.from_address(int(message))
                # 电源广播与外壳重建和「窗口是否最大化」无关：最先处理并明确
                # 返回 False（不拦截），不能让它们掉进下面的最大化判断
                if msg.message == WM_POWERBROADCAST:
                    self._on_power_broadcast(int(msg.wParam), int(msg.lParam))
                    return False, 0
                taskbar_msg = _taskbar_created_message()
                if taskbar_msg and msg.message == taskbar_msg:
                    self._on_taskbar_recreated()
                    return False, 0
                if msg.message == 0x0084 and not self.isMaximized():  # WM_NCHITTEST
                    x = ctypes.c_short(msg.lParam & 0xFFFF).value
                    y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                    pos = self.mapFromGlobal(QPoint(x, y))
                    # 边框热区按物理像素给（10 px），再折算回逻辑坐标：
                    # 高 DPI 下 Qt 的坐标是逻辑像素，写死 5 会只剩 3~4 个物理像素，很难抓。
                    dpr = max(1.0, self.devicePixelRatioF())
                    border = max(4, int(round(10 / dpr)))
                    if self.rect().contains(pos):
                        left = pos.x() < border
                        right = pos.x() > self.width() - border
                        top = pos.y() < border
                        bottom = pos.y() > self.height() - border
                        hit = 0
                        if top and left:
                            hit = 13
                        elif top and right:
                            hit = 14
                        elif bottom and left:
                            hit = 16
                        elif bottom and right:
                            hit = 17
                        elif left:
                            hit = 10
                        elif right:
                            hit = 11
                        elif top:
                            hit = 12
                        elif bottom:
                            hit = 15
                        if hit:
                            return True, hit
        except Exception:  # noqa: BLE001
            pass
        return super().nativeEvent(eventType, message)

    # ------------------------------------------------------------------
    # 睡眠 / 待机恢复与外壳重建自愈
    # ------------------------------------------------------------------
    def _on_power_broadcast(self, wparam: int, lparam: int) -> None:
        """WM_POWERBROADCAST：记下睡眠起点，恢复时合并去抖后做一轮自愈。

        Windows 进入睡眠 / 现代待机前广播 PBT_APMSUSPEND，恢复时先后广播
        PBT_APMRESUMEAUTOMATIC 和 PBT_APMRESUMESUSPEND（交互解锁）——两条消息
        只处理一次，所以延迟 1200ms 并去抖。
        """
        if wparam == PBT_APMSUSPEND:
            self._suspend_at = time.monotonic()
            if not self._quitting:
                logger.info("系统即将睡眠/待机（窗口%s）", "可见" if self.isVisible() else "已隐藏")
            return
        if wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
            if self._quitting or self._resume_debounce:
                return
            self._resume_debounce = True
            # 等 1200ms：让两条恢复消息合并，也给通知区域一点初始化时间
            QTimer.singleShot(1200, self, lambda: self._on_system_resume("power"))

    def _on_system_resume(self, source: str = "power") -> None:
        """睡眠恢复 / 另一实例的 resume 请求：复核托盘图标、恢复扫描与自修剪。

        睡眠回来以后状态可能已经悄悄失效：shell 那侧的托盘图标可能没了（窗口
        隐藏时的自身修剪定时器也可能漂移）。这里统一重挂一次托盘、补一轮扫描，
        耗时只有几毫秒；不弹窗、不抢焦点。
        """
        self._resume_debounce = False
        if self._quitting:
            return
        away = ""
        if self._suspend_at is not None:
            seconds = max(0.0, time.monotonic() - self._suspend_at)
            self._suspend_at = None
            if seconds >= 60:
                away = f"，离开 {seconds / 60:.0f} 分钟"
            else:
                away = f"，离开 {seconds:.0f} 秒"
        tray_ok = self.tray_controller.reassert()
        logger.info(
            "唤醒复核（来源：%s%s）：托盘图标%s，窗口%s",
            source,
            away,
            "已重新注册" if tray_ok else "未启用",
            "可见" if self.isVisible() else "已隐藏",
        )
        if bool(self.config.get("monitor.auto_scan", True)):
            started = self._restart_scan()
            if not started:
                self.refresh()
        if not self.isVisible():
            self._schedule_self_trim()

    def _on_taskbar_recreated(self) -> None:
        """Explorer（外壳）重建：Windows 广播 TaskbarCreated，需要重挂托盘图标。

        现场日志里睡眠期间出现过 Winlogon 1002「外壳程序意外停止，userinit.exe
        被重新启动」。Qt 自身也会响应 TaskbarCreated 把托盘图标挂回去，但不会
        重新走「提升到可见区」；进程要是没被杀，图标可能落回折叠区，这里补上。
        """
        if self._quitting or self._taskbar_recreate_pending:
            return
        self._taskbar_recreate_pending = True
        logger.info("桌面外壳重建（Explorer 重启），准备重新挂载托盘图标")
        # 等 800ms：广播到达时新外壳的通知区域往往还没就绪
        QTimer.singleShot(800, self, self._reassert_tray_after_shell)

    def _reassert_tray_after_shell(self) -> None:
        self._taskbar_recreate_pending = False
        if self._quitting:
            return
        ok = self.tray_controller.reassert()
        logger.info("外壳重建后重挂托盘图标：%s", "已发起" if ok else "未启用")

    def open_rule_pack_url(self, url: str) -> None:
        """处理 ramc:// 规则包链接：切到设置规则页并只读预览，确认前不写盘。"""
        text = str(url or "").strip()
        logger.info("收到 ramc:// 规则包链接（仅预览，不自动导入）")
        self.show_and_activate()
        self._switch_page(2)
        page = self.settings_page
        page._switch_section(2)
        page.import_rule_pack_from_source(text)

    def on_instance_message(self, message: bytes) -> None:
        """另一个实例通过单实例管道发来的消息。

        activate    手动再次双击：把窗口唤到最前
        autostart   开机自启的重复实例：已有实例在跑，保持安静（别把隐藏窗口弹出来）
        resume      唤醒守护 / 系统重启拉起后的复核请求：只复核托盘、补扫，不弹窗
        rulepack:.. ramc:// 规则包链接：校验格式后唤出窗口并打开只读预览

        本地命名管道可能被同机进程写入任意内容：先按固定上限截断，只接受
        已知命令；未知消息不记录原文、不唤起窗口；规则包链接必须是合法 URL。
        """
        raw_bytes = bytes(message or b"")
        truncated = raw_bytes[:MAX_INSTANCE_MESSAGE_BYTES]
        raw = truncated.decode("utf-8", "replace").strip()
        if len(raw) > MAX_INSTANCE_MESSAGE_CHARS:
            raw = raw[:MAX_INSTANCE_MESSAGE_CHARS]
        if raw.startswith("rulepack:"):
            from ..core.url_protocol import parse_import_url

            url = raw[len("rulepack:") :].strip()
            _path, error = parse_import_url(url)
            if error:
                logger.warning("忽略非法的第二实例规则包链接消息")
                return
            logger.info("收到第二实例消息：规则包链接")
            self.open_rule_pack_url(url)
            return
        kind = raw.lower()
        if kind == "resume":
            logger.info("收到第二实例消息：resume")
            self._on_system_resume("second-instance")
        elif kind in ("autostart", "scheduled"):
            # autostart：已有实例在跑，保持安静；
            # scheduled：计划任务兜底在问「主程序在不在」，在就让它让路
            logger.info("收到第二实例消息：%s", kind)
        elif kind == "activate":
            logger.info("收到第二实例消息：activate")
            self.show_and_activate()
        else:
            # 未知消息不记录原文（防止日志注入），也不默认抢焦点弹窗。
            logger.warning(
                "忽略未知的第二实例消息（%d 字节）",
                len(raw_bytes),
            )

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def notify_startup(self) -> None:
        if not self.isVisible():
            self.tray_controller.notify(
                APP_NAME,
                "已在后台运行，点击托盘图标打开主界面（Windows 11 请在 ^ 折叠区查看）",
            )

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting:
            # 测试夹具会直接置 _quitting 再 close()：这里也要停掉单-shot 看门狗与
            # 尚未安装的延迟设置页，否则窗口销毁后仍可能有 timeout / 分片回调触发。
            self._cancel_pending_settings_build()
            self._settle_watchdog.stop()
            self._startup_tasks.stop()
            self._trim_retry_timer.stop()
            self._page_hibernate_timer.stop()
            self._shutdown_trend_writer(500)
            event.accept()
            return
        can_reside = (
            self.config.get("general.minimize_to_tray_on_close", True)
            and self.tray_controller.is_visible()
        )
        if can_reside:
            event.ignore()
            self.hide()
            self.tray_controller.notify(
                APP_NAME,
                "已驻留后台，双击托盘图标唤回（Windows 11 托盘图标可能折叠在 ^ 中）",
            )
        else:
            event.accept()
            self._quit()

    def _save_session_peaks(self) -> None:
        """退出时把本次会话的峰值落盘；失败只记日志，不打断退出。"""
        try:
            peaks_store.save(self.config.peaks_path, self.dashboard.session_peaks())
        except Exception as exc:  # noqa: BLE001
            logger.warning("保存会话峰值失败：%s", exc)

    def _shutdown_trend_writer(self, timeout_ms: int = 1000) -> bool:
        """停止后台趋势写入队列；重复调用安全。"""
        writer = getattr(self, "trend_writer", None)
        if writer is None:
            return True
        try:
            return bool(writer.shutdown(max(0.0, float(timeout_ms) / 1000.0)))
        except Exception as exc:  # noqa: BLE001 - 退出路径不能因收尾失败卡住
            logger.warning("停止趋势写入线程失败：%s", exc)
            return False

    def _quit(self, reason: str = "exit") -> None:
        if self._quitting:
            return
        self._quitting = True
        self._cancel_pending_settings_build()
        self._startup_tasks.stop()
        self._trim_retry_timer.stop()
        self._page_hibernate_timer.stop()
        if hasattr(self, "_update_check_generation"):
            self._update_check_generation += 1
        self._update_check_running = False
        if self._settings_page is not None:
            self._settings_page._cancel_update_check()
            cancel_online = getattr(self._settings_page, "_cancel_online_update", None)
            if callable(cancel_online):
                cancel_online()
        # 退出前把省内存模式作用过的进程恢复默认调度，不把低优先级留给系统
        try:
            store = self.config.eco_store
            if store.load():
                restored = eco.restore_all(store)
                logger.info("退出时恢复省内存模式：%d 个进程", restored.restored_count)
        except Exception as exc:  # noqa: BLE001 - 恢复失败不能挡住退出
            logger.warning("退出时恢复省内存模式失败：%s", exc)
        # 先把「用户主动退出」落盘：唤醒守护看到标记就不会在下次睡眠恢复时
        # 把刚退出的程序又拉起来（进程被系统杀掉时走不到这里，所以标记不会误留）
        try:
            from .. import session

            session.mark_user_quit(reason)
        except Exception as exc:  # noqa: BLE001 - 写标记失败不能挡住退出
            logger.warning("写主动退出标记失败：%s", exc)
        self._settle_watchdog.stop()
        self._llm_timer.stop()
        self._llm_debounce.stop()
        self._llm_abort.set()
        self._llm_generation += 1
        self.schedule_controller.stop()
        self.scan_service.stop()
        # 先发取消信号、再先等扫描线程：清理线程在等待扫描期间并行收尾。
        # 用 3 秒总预算分配等待，避免两个 2.5 秒串行叠加；清理线程若超时仍
        # 未退出，退出前强制执行 terminate()+wait(500)，防止运行中的 QThread
        # 随父对象销毁触发 Qt abort（0.46.0 审查 R4）。
        deadline = time.monotonic() + 3.0
        self.cleanup_service.request_cancel()
        remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
        scan_done = self.scan_service.shutdown(min(2000, remaining_ms))
        remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
        cleanup_done = self.cleanup_service.shutdown(remaining_ms)
        cleanup_forced = False
        if not cleanup_done:
            cleanup_forced = self.cleanup_service.force_terminate(500)
            cleanup_done = cleanup_forced
        if not (cleanup_done and scan_done):
            logger.warning(
                "退出时仍有后台线程未结束（cleanup=%s scan=%s forced=%s）",
                cleanup_done,
                scan_done,
                cleanup_forced,
            )
        if not self._skip_config_save:
            self.config.save()
        self._save_session_peaks()
        self._shutdown_trend_writer(1000)
        trend_store = getattr(self, "trend_store", None)
        if trend_store is not None:
            trend_store.close()
        self.alerts.close_all()
        self.tray_controller.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()
