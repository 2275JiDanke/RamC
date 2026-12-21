
"""
dashboard.py - 控制台页

信息层级（自上而下）：
  1. 系统内存概览：环形仪表 + 总量/可用 + 关键指标，回答「现在有多紧张」；
  2. Agent 监控：可展开的进程树，回答「谁在占内存、能不能清」；
  3. 操作区：清理选中 / 一键优化，回答「现在能做什么」。

设计取舍：
  - 概览不用「四张一样的卡片」，避免模板感；改为单个卡片内的仪表 + 指标带。
  - 数字统一走等宽字体并对齐右侧，方便纵向扫读。
  - 每次刷新只重建树，不重建页面；重建期间关闭重绘，避免闪烁。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import adaptive, eco, i18n, llm_view
from ..core.attribution import build_report
from ..core.attribution import summary_text as attribution_summary
from ..core.config import Config
from ..core.config.rules_store import ALERT_MB_MAX
from ..core.format import fmt_time
from ..core.insights import (
    LEAK_BUCKET_SEC,
    LEAK_WINDOW_SEC,
    RANGES,
    chart_summary,
    detect_leaks,
    format_suspects,
)
from ..core.llm import LlmSnapshot
from ..core.memory import MemoryComposition, MemorySnapshot, reclaimable_summary
from ..core.outcome import latest_outcome, rebound_series
from ..core.scan_export import default_path as default_scan_path
from ..core.scan_export import rows_from_statuses, write_csv
from ..core.scanner import (
    UNMATCHED_MIN_MB,
    UNMATCHED_REFRESH_SEC,
    AgentScanner,
    AgentStatus,
    ProcessMatch,
)
from ..core.trend_store import TrendStore
from ..resources import vector
from . import adaptive_text
from . import tokens as tk
from .components import (
    AttributionCard,
    Combo,
    ConsoleBackdrop,
    ConsoleHeader,
    DawnBadge,
    GlassCard,
    LlmCard,
    MemoryGauge,
    OutcomeCard,
    StatBlock,
    Switch,
    TickerLabel,
    TrendCard,
    chip,
    divider,
    icon_button,
    layout_of,
    search_box,
)
from .components.trend import chart_for_store
from .error_guidance import with_next_step
from .safe_text import escape_qt_text

ROLE_ID = Qt.UserRole
ROLE_LAYER = Qt.UserRole + 1
ROLE_NAME = Qt.UserRole + 2
ROLE_RUNNING = Qt.UserRole + 3
ROLE_HAYSTACK = Qt.UserRole + 4     # 搜索用：名称 + PID + 命令行
ROLE_STYLE = Qt.UserRole + 5        # 样式签名（代次 + 状态），避免每轮扫描重复 setFont

# 排序下拉：键值写进配置 ui.sort_key，标签面向用户
SORT_ITEMS = (
    ("默认顺序", "default"),
    ("可回收 ↓", "reclaim"),
    ("私有 ↓", "private"),
    ("峰值 ↓", "peak"),
    ("名称 A-Z", "name"),
)


def _short_reason(reason: str) -> str:
    """把匹配原因压成列里放得下的短标签；完整文本仍放 tooltip。"""
    text = (reason or "").strip()
    for prefix, short in (
        ("进程名 ", "名字 "),
        ("命令行关键字 ", "命令行 "),
        ("可执行文件路径 ", "路径 "),
    ):
        if text.startswith(prefix):
            return short + text[len(prefix):]
    return text


def _fmt_mb(mb: float, decimals: int = 1) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.0f} MB"


class DashboardPage(QWidget):
    cleanupPids = Signal(list)
    cleanupAll = Signal()
    autoScanChanged = Signal(bool)
    refreshRequested = Signal()
    addAgentRequested = Signal()
    unmatchedRuleRequested = Signal(str)   # 未识别进程名，交给设置页预填规则
    unmatchedIgnoreRequested = Signal(object, str)  # (ProcessMatch, "path"|"name")
    agentLimitChanged = Signal(str, int)   # rule_id, 新的单 Agent 限值（0 = 跟随默认）
    ecoApplyRequested = Signal(str)        # 省内存模式（实验）：对该 Agent 开启/重应用
    ecoRestoreRequested = Signal(str)      # 省内存模式（实验）：恢复该 Agent 的默认调度
    llmRefreshRequested = Signal()         # 本地模型：重新探测本机服务
    llmUnloadRequested = Signal(str, str)  # 本地模型：卸载某个模型（provider, model_id）
    llmUnloadAllRequested = Signal(str, list)  # 本地模型：卸载某服务的全部模型
    notificationsRequested = Signal()      # 通知中心（v0.55.0）
    adaptiveRequested = Signal(str)        # 自适应默认值（v0.68.0 / AP81）：recommended
    statusMessage = Signal(str)

    def __init__(self, config: Config, scanner: AgentScanner, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.scanner = scanner
        self.statuses: List[AgentStatus] = []
        self._pid_checked: Dict[int, bool] = {}
        self._expanded: Set[str] = set()
        self._agent_checks: Dict[str, Qt.CheckState] = {}   # 上一轮的勾选态，用于半选点击
        self._updating = False
        self._busy = False
        self._snapshot: Optional[MemorySnapshot] = None
        # 内联样式缓存：定时刷新值没变时跳过 setStyleSheet，避免整段界面反复 polish
        self._mem_bar_style_cache: Optional[str] = None
        self._commit_bar_style_cache: Optional[str] = None
        self._usage_chip_style_cache: Optional[str] = None
        self._auto_label_style_cache: Optional[str] = None
        # 本会话内每个 Agent 见过的峰值工作集：清理后回补的 Agent 不会「消失」在列表底部
        self._peaks: Dict[str, float] = {}
        # 峰值的发生时间：只显示给用户看，不参与排序
        self._peak_ts: Dict[str, float] = {}
        # 换肤代次：样式只在「首次建行」或「代次变化」时施加，扫描刷新只改文本
        self._style_epoch = 0
        # 省内存账本里已开启的 Agent（v0.53.0）：每轮 set_statuses 重读一次
        self._eco_rules: Set[str] = set()
        # 内存趋势库（v0.51.0）：主窗口建好后通过 attach_trend_store 接入
        self._trend_store: Optional[TrendStore] = None

        self._build_ui()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        outer.setSpacing(token.sp(14))

        self.header = ConsoleHeader("控制台", "识别电脑上的 AI Agent，只回收闲置内存，不中断任务")
        outer.addWidget(self.header)

        # 自动扫描开关（与设置页、托盘菜单三向同步）
        self.auto_switch = Switch(bool(self.config.get("monitor.auto_scan", True)))
        self.auto_switch.toggled.connect(self.autoScanChanged)
        auto_wrap = QWidget()
        auto_row = QHBoxLayout(auto_wrap)
        auto_row.setContentsMargins(0, 0, 0, 0)
        auto_row.setSpacing(token.sp(8))
        self.auto_label = QLabel()
        self.auto_label.setObjectName("FieldDesc")
        auto_row.addWidget(self.auto_label)
        auto_row.addWidget(self.auto_switch)
        self.header.add_action(auto_wrap)

        self.btn_refresh = icon_button(
            "refresh", "立即扫描一次（F5）", icon_size=token.sp(16), box=34,
            level="accent", object_name="ConsoleIcon",
        )
        self.btn_refresh.clicked.connect(self.refreshRequested)
        self.header.add_action(self.btn_refresh)

        self.btn_export = icon_button(
            "download", "把当前扫描结果导出成 CSV（Excel 可直接打开）",
            icon_size=token.sp(16), box=34, object_name="ConsoleIcon",
        )
        self.btn_export.clicked.connect(self._export_scan)
        self.btn_export.setEnabled(False)
        self.header.add_action(self.btn_export)

        self.btn_compare = icon_button(
            "activity", "对比两份扫描 CSV，回答「开了什么之后变胖了」",
            icon_size=token.sp(16), box=34, object_name="ConsoleIcon",
        )
        self.btn_compare.clicked.connect(self._compare_scans)
        self.header.add_action(self.btn_compare)

        # 周报 / 月报（v0.52.0）：把历史、回读、趋势与定时账本汇总成一页可导出的报告
        self.btn_report = icon_button(
            "list", "周报 / 月报：这段时间清了谁、有没有用，可导出 HTML / Markdown / PNG",
            icon_size=token.sp(16), box=34, object_name="ConsoleIcon",
        )
        self.btn_report.clicked.connect(self._open_report)
        self.header.add_action(self.btn_report)

        # 通知中心（v0.55.0）：最近告警 / 场景避让 / 自动回收 / 定时清理记录与未读角标
        self.btn_notifications = icon_button(
            "bell", "通知中心：最近的告警、场景避让、自动回收与定时清理记录",
            icon_size=token.sp(16), box=34, object_name="ConsoleIcon",
        )
        self.btn_notifications.clicked.connect(self._open_notifications)
        self.lbl_notify_badge = DawnBadge(self.btn_notifications)
        self.lbl_notify_badge.hide()
        self.header.add_action(self.btn_notifications)
        self._notification_unread = 0

        self._scroll_area = QScrollArea()
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self._scroll_area, 1)

        content = ConsoleBackdrop()
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(2), token.sp(10), token.sp(10), token.sp(14))
        body.setSpacing(token.sp(18))
        self._scroll_area.setWidget(content)

        self.onboarding_card = self._build_onboarding()
        body.addWidget(self.onboarding_card)
        body.addWidget(self._build_overview())
        body.addWidget(self._build_composition_card())
        self.outcome_card = OutcomeCard()
        body.addWidget(self.outcome_card)
        body.addWidget(self._build_unmatched_card())
        body.addWidget(self._build_agent_card(), 1)
        # 趋势卡（v0.51.0）：放在 Agent 列表之后——首屏优先留给「谁在占、能不能清」
        # 与「一键优化」，趋势是回看型信息，滚动一下就到
        self.trend_card = TrendCard()
        self.trend_card.rangeChanged.connect(self._on_trend_range_changed)
        body.addWidget(self.trend_card)
        # 内存归因（v0.68.0 / AP75）：紧跟在趋势卡后面，先看整体曲线再看「谁和变化时间相邻」
        self.attribution_card = AttributionCard()
        self.attribution_card.agentChanged.connect(self._on_attribution_agent_changed)
        self.attribution_card.rangeChanged.connect(self._on_attribution_range_changed)
        body.addWidget(self.attribution_card)
        # 本地模型（v0.54.0）：放在最后，没开本地模型服务时卡片很矮，不占首屏
        self.llm_card = LlmCard()
        self.llm_card.refreshRequested.connect(self.llmRefreshRequested)
        self.llm_card.unloadRequested.connect(self.llmUnloadRequested)
        self.llm_card.unloadAllRequested.connect(self.llmUnloadAllRequested)
        body.addWidget(self.llm_card)
        self._update_auto_label()
        self._update_composition()
        self._refresh_onboarding()
        self.refresh_outcome()

    def refresh_outcome(self) -> None:
        """重读历史与回读，刷新「最近一次清理效果」对比卡。"""
        records = self.config.history()
        if not records:
            self.outcome_card.set_outcome(None, [])
            return
        self.outcome_card.set_outcome(latest_outcome(records), rebound_series(records))

    # ------------------------------------------------------------------
    # 内存趋势（v0.51.0）
    # ------------------------------------------------------------------
    def attach_trend_store(self, store: TrendStore) -> None:
        """主窗口建好 TrendStore 后接入，并立即画一次已有的曲线与归因。"""
        self._trend_store = store
        self.refresh_trend()
        self.refresh_attribution()

    def _on_trend_range_changed(self, _index: int) -> None:
        self.refresh_trend()

    def _on_attribution_agent_changed(self, _rule_id: str) -> None:
        self.refresh_attribution()

    def _on_attribution_range_changed(self, _index: int) -> None:
        self.refresh_attribution()

    def refresh_attribution(self) -> None:
        """刷新内存归因卡：Agent 选择器 + 当前 Agent 的时间线叠加事件 + Top 证据。"""
        card = self.attribution_card
        store = self._trend_store
        enabled = bool(self.config.get("monitor.trend_enabled", True))
        if store is None:
            card.set_unavailable(
                i18n.tr("还没有接入趋势库：首次扫描完成后会自动开始记录")
            )
            return
        now = time.time()
        agents = store.recent_agents(now - RANGES[-1].span_sec, now, limit=12)
        if not agents:
            card.set_agents([], "")
            if not enabled:
                card.set_unavailable(
                    i18n.tr(
                        "趋势记录已关闭（设置 → 运行 → 监控与告警 → 记录内存趋势）；"
                        "打开后从下一次扫描开始积累"
                    )
                )
            else:
                card.set_unavailable(i18n.tr("还没有 Agent 采样：积累几分钟后再来看归因"))
            return
        selected = card.set_agents(agents)
        if not selected:
            card.set_unavailable(i18n.tr("还没有 Agent 采样：积累几分钟后再来看归因"))
            return
        report = build_report(store, selected, card.current_agent_name(), card.current_spec(), now)
        card.set_report(report)
        if not enabled:
            card.lbl_summary.setText(
                i18n.tr("（趋势记录已关闭，以下为最后一次采样）") + attribution_summary(report)
            )

    def refresh_trend(self) -> None:
        """按当前范围（1 小时 / 24 小时 / 7 天）重查趋势库并刷新卡片。

        泄漏嫌疑固定看过去 24 小时（5 分钟一桶）：与当前选中的范围无关，
        否则切到「1 小时」就永远看不到「过去一天只涨不落」。
        """
        card = self.trend_card
        spec = RANGES[card.current_index()]
        enabled = bool(self.config.get("monitor.trend_enabled", True))
        store = self._trend_store
        if store is None:
            card.set_unavailable("还没有接入趋势库：首次扫描完成后会自动开始记录")
            return
        now = time.time()
        chart = chart_for_store(store, spec, now)
        if chart.empty and not enabled:
            card.set_unavailable(
                "趋势记录已关闭（设置 → 运行 → 监控与告警 → 记录内存趋势）；"
                "打开后从下一次扫描开始积累，几分钟后这里会出现曲线"
            )
            return
        suspects = detect_leaks(
            store.agent_buckets(now - LEAK_WINDOW_SEC, LEAK_BUCKET_SEC),
            now,
        )
        colors = {
            str(rule.get("id")): str(rule.get("color") or "")
            for rule in self.config.rules
            if isinstance(rule, dict)
        }
        summary = chart_summary(chart, spec)
        if not enabled:
            summary = "（趋势记录已关闭，曲线停在最后一次采样）" + summary
        card.set_chart(
            chart,
            summary,
            format_suspects(suspects),
            colors,
            gap_sec=spec.bucket_sec * 1.5,
        )

    # ------------------------------------------------------------------
    # 本地 LLM 模型管理（v0.54.0）
    # ------------------------------------------------------------------
    def set_llm_scanning(self, scanning: bool) -> None:
        self.llm_card.set_scanning(scanning)

    def set_llm_snapshot(self, snapshot: LlmSnapshot) -> None:
        self.llm_card.set_snapshot(snapshot)

    def set_llm_scan_failed(self, message: str) -> None:
        self.llm_card.set_scan_failed(message)

    def set_llm_message(self, message: str, warn: bool = False) -> None:
        self.llm_card.set_message(message, warn)

    def set_llm_insight(self, insight: Optional[llm_view.LlmInsight]) -> None:
        self.llm_card.set_insight(insight)

    def set_llm_comparison(
        self, comparison: Optional[llm_view.UnloadComparison]
    ) -> None:
        self.llm_card.set_comparison(comparison)

    # ------------------------------------------------------------------
    # 通知中心（v0.55.0）
    # ------------------------------------------------------------------
    def set_notifications_unread(self, count: int, animate: bool = True) -> None:
        """更新标题栏事件按钮的 DawnBadge 角标：>0 弹入长大，清零收回消失。"""
        token = tk.current()
        count = max(0, int(count))
        animate = animate and count != self._notification_unread
        self._notification_unread = count
        if count <= 0:
            self.lbl_notify_badge.set_count(0, animate=animate)
            self.btn_notifications.setToolTip(
                "通知中心：最近的告警、场景避让、自动回收与定时清理记录"
            )
            return
        self.lbl_notify_badge.set_count(count, animate=animate)
        bw = self.lbl_notify_badge.width()
        self.lbl_notify_badge.move(max(0, self.btn_notifications.width() - bw + token.sp(2)),
                                  -token.sp(3))
        self.lbl_notify_badge.raise_()
        self.btn_notifications.setToolTip(escape_qt_text(f"通知中心：{count} 条未读"))

    def _open_notifications(self) -> None:
        self.notificationsRequested.emit()

    # ------------------------------------------------------------------
    # 首次上手
    # ------------------------------------------------------------------
    def _build_onboarding(self) -> QWidget:
        """首次启动的三步说明：只在没有清理记录、且没被收起时出现。"""
        token = tk.current()
        card = GlassCard(spacing=10, padding=18, tone="plain")

        head = QHBoxLayout()
        title = QLabel("第一次用？三步就够了")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_onboard_dismiss = QPushButton("知道了")
        self.btn_onboard_dismiss.setObjectName("Soft")
        self.btn_onboard_dismiss.setCursor(Qt.PointingHandCursor)
        self.btn_onboard_dismiss.clicked.connect(self._dismiss_onboarding)
        head.addWidget(self.btn_onboard_dismiss)
        card.body.addLayout(head)

        steps = (
            ("1", "自动扫描默认开着", "它只读进程信息，不改内容；嫌后台开销大可在这里或设置页关掉。"),
            ("2", "想省内存就点「一键优化」", "L1 回收闲置工作集；L2 清系统缓存，需要管理员权限。"),
            ("3", "展开 Agent 看细节", "标「保留」的进程默认不清理，避免打断 Agent 正在执行的任务。"),
        )
        for number, headline, detail in steps:
            row = QHBoxLayout()
            row.setSpacing(token.sp(10))
            badge = QLabel(number)
            badge.setTextFormat(Qt.PlainText)
            badge.setObjectName("Chip")
            badge.setAlignment(Qt.AlignCenter)
            row.addWidget(badge, 0, Qt.AlignTop)
            text = QLabel(f"<b>{headline}</b>　{detail}")
            text.setTextFormat(Qt.PlainText)
            text.setObjectName("FieldDesc")
            text.setWordWrap(True)
            row.addWidget(text, 1)
            card.body.addLayout(row)

        card.body.addWidget(divider())
        self._adaptive_recommendation = adaptive.build_recommendation()
        self.onboard_adaptive_box = QWidget()
        adaptive_layout = QVBoxLayout(self.onboard_adaptive_box)
        adaptive_layout.setContentsMargins(0, 0, 0, 0)
        adaptive_layout.setSpacing(token.sp(5))
        adaptive_title = QLabel(i18n.tr("按这台电脑自动调一组默认值？"))
        adaptive_title.setTextFormat(Qt.PlainText)
        adaptive_title.setObjectName("FieldLabel")
        adaptive_layout.addWidget(adaptive_title)
        self.lbl_onboard_adaptive_device = QLabel("")
        self.lbl_onboard_adaptive_device.setTextFormat(Qt.PlainText)
        self.lbl_onboard_adaptive_device.setWordWrap(True)
        self.lbl_onboard_adaptive_device.setObjectName("FieldDesc")
        adaptive_layout.addWidget(self.lbl_onboard_adaptive_device)
        self.lbl_onboard_adaptive_summary = QLabel("")
        self.lbl_onboard_adaptive_summary.setTextFormat(Qt.PlainText)
        self.lbl_onboard_adaptive_summary.setWordWrap(True)
        self.lbl_onboard_adaptive_summary.setObjectName("FieldDesc")
        adaptive_layout.addWidget(self.lbl_onboard_adaptive_summary)
        adaptive_actions = QHBoxLayout()
        adaptive_actions.setContentsMargins(0, 0, 0, 0)
        adaptive_actions.setSpacing(token.sp(8))
        self.btn_onboard_adaptive_apply = QPushButton(i18n.tr("一键采用推荐"))
        self.btn_onboard_adaptive_apply.setObjectName("Primary")
        self.btn_onboard_adaptive_apply.setCursor(Qt.PointingHandCursor)
        self.btn_onboard_adaptive_apply.clicked.connect(
            lambda: self.adaptiveRequested.emit("recommended")
        )
        self.btn_onboard_adaptive_keep = QPushButton(i18n.tr("先用默认"))
        self.btn_onboard_adaptive_keep.setObjectName("Soft")
        self.btn_onboard_adaptive_keep.setCursor(Qt.PointingHandCursor)
        self.btn_onboard_adaptive_keep.clicked.connect(self._keep_adaptive_defaults)
        adaptive_actions.addWidget(self.btn_onboard_adaptive_apply)
        adaptive_actions.addWidget(self.btn_onboard_adaptive_keep)
        adaptive_actions.addStretch(1)
        adaptive_layout.addLayout(adaptive_actions)
        adaptive_hint = QLabel(i18n.tr("采用后立即生效，之后可在设置页恢复官方默认"))
        adaptive_hint.setTextFormat(Qt.PlainText)
        adaptive_hint.setObjectName("Hint")
        adaptive_hint.setWordWrap(True)
        adaptive_layout.addWidget(adaptive_hint)
        card.body.addWidget(self.onboard_adaptive_box)
        self._refresh_onboard_adaptive()

        tip = QLabel("更完整的说明在「帮助」页；这里收起后可在 设置 → 清理策略 → 新手引导 重新显示。")
        tip.setObjectName("Hint")
        card.body.addWidget(tip)
        return card

    def _refresh_onboard_adaptive(self) -> None:
        """刷新首启卡片里的「自适应默认值」推荐文案与显隐。"""
        if not hasattr(self, "onboard_adaptive_box"):
            return
        self._adaptive_recommendation = adaptive.build_recommendation()
        rec = self._adaptive_recommendation
        self.lbl_onboard_adaptive_device.setText(adaptive_text.device_text(rec.profile))
        self.lbl_onboard_adaptive_summary.setText(adaptive_text.summary_text(rec))
        done = bool(self.config.get("meta.adaptive_prompt_done", False))
        self.onboard_adaptive_box.setVisible(not done)

    def _keep_adaptive_defaults(self) -> None:
        """首启推荐点「先用默认」：只记住不再提示，不改任何默认值。"""
        if adaptive.dismiss_prompt(self.config):
            self._refresh_onboard_adaptive()
            self.statusMessage.emit(i18n.tr(
                "已保留官方默认值，可在 设置 → 监控与告警 随时采用推荐值"
            ))
        else:
            self.statusMessage.emit(i18n.tr("保存配置失败，未能记录你的选择"))

    def _refresh_onboarding(self) -> None:
        if not hasattr(self, "onboarding_card"):
            return
        dismissed = bool(self.config.get("meta.onboarded", False))
        used_before = float(self.config.get("meta.last_cleanup_ts", 0) or 0) > 0
        visible = not dismissed and not used_before
        self.onboarding_card.setVisible(visible)
        if visible:
            self._refresh_onboard_adaptive()

    def _dismiss_onboarding(self) -> None:
        self.config.set("meta.onboarded", True)
        self.onboarding_card.setVisible(False)

    def show_onboarding(self) -> None:
        """设置页「重新显示」：强制露出，并把滚动条拉回顶部。"""
        self.config.set("meta.onboarded", False)
        self.config.set("meta.adaptive_prompt_done", False)
        self.onboarding_card.setVisible(True)
        self._refresh_onboard_adaptive()
        self._scroll_area.verticalScrollBar().setValue(0)

    def _build_overview(self) -> QWidget:
        token = tk.current()
        card = GlassCard(spacing=16, padding=22, tone="hero")
        card.setMinimumHeight(token.sp(184))
        row = QHBoxLayout()
        row.setSpacing(token.sp(24))
        row.setContentsMargins(token.sp(2), token.sp(2), token.sp(4), token.sp(2))

        self.gauge = MemoryGauge("占用率")
        self.gauge.setFixedSize(token.sp(150), token.sp(150))
        self.gauge.set_style(str(self.config.get("ui.memory_gauge", "ring")))
        row.addWidget(self.gauge, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setSpacing(token.sp(10))

        title_row = QHBoxLayout()
        title_row.setSpacing(token.sp(8))
        title = QLabel("系统内存")
        title.setObjectName("CardTitle")
        title_row.addWidget(title)
        self.chip_usage = chip("—", "accent")
        title_row.addWidget(self.chip_usage)
        title_row.addStretch(1)
        column.addLayout(title_row)

        value_row = QHBoxLayout()
        value_row.setSpacing(token.sp(6))
        self.lbl_used = TickerLabel("—")
        self.lbl_used.setObjectName("Mono")
        self.lbl_used.setFont(token.font(32, 700, mono=True))
        value_row.addWidget(self.lbl_used)
        self.lbl_total = QLabel("/ —")
        self.lbl_total.setTextFormat(Qt.PlainText)
        self.lbl_total.setObjectName("Muted")
        value_row.addWidget(self.lbl_total, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        column.addLayout(value_row)

        self.mem_bar = QProgressBar()
        self.mem_bar.setRange(0, 100)
        self.mem_bar.setTextVisible(False)
        self.mem_bar.setFixedHeight(token.sp(8))
        column.addWidget(self.mem_bar)

        metrics = QHBoxLayout()
        metrics.setSpacing(token.sp(10))
        self.stat_avail = StatBlock("可用内存", "—", "GB", tile=True)
        self.stat_agent = StatBlock("Agent 私有", "—", "", tile=True)
        self.stat_reclaim = StatBlock("可回收工作集", "—", "", tile=True)
        self.stat_cache = StatBlock("系统缓存", "—", "", tile=True)
        # 等分四列：旧版用固定 28px 间距左挤，四个指标挤在左半边、
        # 右边空出一大块，看上去像没排完
        for stat in (self.stat_avail, self.stat_agent, self.stat_reclaim, self.stat_cache):
            metrics.addWidget(stat, 1)
        column.addLayout(metrics)

        row.addLayout(column, 1)
        card.body.addLayout(row)
        return card

    def _build_composition_card(self) -> QWidget:
        """内存构成（v0.50.0）：把「提交 / 内核 / 对象」摊开，解释占用率之外的事。"""
        token = tk.current()
        card = GlassCard(spacing=12, padding=20, tone="plain")

        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        title = QLabel("内存构成")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self.chip_commit = chip("—", "accent")
        head.addWidget(self.chip_commit)
        head.addStretch(1)
        self.lbl_commit_note = QLabel("地址空间提交 / 内核分页 / 对象与句柄")
        self.lbl_commit_note.setObjectName("Hint")
        head.addWidget(self.lbl_commit_note)
        card.body.addLayout(head)

        self.commit_bar = QProgressBar()
        self.commit_bar.setRange(0, 100)
        self.commit_bar.setTextVisible(False)
        self.commit_bar.setFixedHeight(token.sp(5))
        card.body.addWidget(self.commit_bar)

        metrics = QHBoxLayout()
        metrics.setSpacing(token.sp(10))
        self.stat_commit = StatBlock("提交量", "—", "", tile=True)
        self.stat_kernel = StatBlock("内核分页", "—", "", tile=True)
        self.stat_nonpaged = StatBlock("内核非分页", "—", "", tile=True)
        self.stat_objects = StatBlock("进程 / 线程", "—", "", tile=True)
        for stat in (self.stat_commit, self.stat_kernel, self.stat_nonpaged, self.stat_objects):
            metrics.addWidget(stat, 1)
        card.body.addLayout(metrics)

        self.lbl_composition_hint = QLabel("—")
        self.lbl_composition_hint.setTextFormat(Qt.PlainText)
        self.lbl_composition_hint.setObjectName("Hint")
        self.lbl_composition_hint.setWordWrap(True)
        card.body.addWidget(self.lbl_composition_hint)
        return card

    def _build_unmatched_card(self) -> QWidget:
        """未识别的大内存进程：规则覆盖不到时，至少让它可见、可一键建规则。"""
        token = tk.current()
        card = GlassCard(spacing=8, padding=18, tone="plain")
        card.body.setContentsMargins(token.sp(18), token.sp(14), token.sp(18), token.sp(12))

        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        title = QLabel("未识别的大内存进程")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self.chip_unmatched = chip("", "warn")
        head.addWidget(self.chip_unmatched)
        head.addStretch(1)
        card.body.addLayout(head)

        self.lbl_unmatched_hint = QLabel(
            i18n.tr(
                "这些进程没有命中任何 Agent 规则，但工作集超过 {min_mb} MB。"
                "可能只是普通大程序，也可能是还没收录的 Agent。"
                "列表每 {refresh_sec} 秒刷新一次；"
                "点「建规则」可预填进程名；点「忽略」可只忽略当前路径，"
                "或忽略所有同名进程（可在设置里逐条恢复）。",
                min_mb=f"{UNMATCHED_MIN_MB:.0f}",
                refresh_sec=f"{UNMATCHED_REFRESH_SEC:.0f}",
            )
        )
        self.lbl_unmatched_hint.setTextFormat(Qt.PlainText)
        self.lbl_unmatched_hint.setObjectName("Hint")
        self.lbl_unmatched_hint.setWordWrap(True)
        card.body.addWidget(self.lbl_unmatched_hint)

        self.unmatched_rows = QVBoxLayout()
        self.unmatched_rows.setContentsMargins(0, 0, 0, 0)
        self.unmatched_rows.setSpacing(token.sp(6))
        card.body.addLayout(self.unmatched_rows)
        self._unmatched_buttons: List[QPushButton] = []
        self._unmatched_ignore_buttons: List[QPushButton] = []
        self._unmatched_processes: List[ProcessMatch] = []
        self._unmatched_sig: Tuple[Tuple[int, str, float, float, str], ...] = ()
        card.setVisible(False)
        self.unmatched_card = card
        return card

    def set_unmatched(self, processes: List[ProcessMatch]) -> None:
        """刷新未识别卡片；空列表时整张卡隐藏，不占版面。

        扫描器每 5 秒回传一次结果，但未识别列表本身 30 秒才重算；
        内容没变时直接返回，避免每轮刷新都销毁重建所有行。
        """
        signature = tuple(
            (p.pid, p.name, p.memory_mb, p.private_mb, p.cmdline) for p in processes
        )
        if signature == self._unmatched_sig:
            return
        self._unmatched_sig = signature
        self._unmatched_processes = list(processes)
        while self.unmatched_rows.count():
            item = self.unmatched_rows.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._unmatched_buttons = []
        self._unmatched_ignore_buttons = []

        for process in self._unmatched_processes:
            frame = QFrame()
            frame.setObjectName("SoftCard")
            row = QHBoxLayout(frame)
            row.setContentsMargins(12, 8, 10, 8)
            row.setSpacing(10)

            text_col = QVBoxLayout()
            text_col.setContentsMargins(0, 0, 0, 0)
            text_col.setSpacing(2)
            name_row = QHBoxLayout()
            name_row.setContentsMargins(0, 0, 0, 0)
            name_row.setSpacing(8)
            name = QLabel(process.name)
            # 进程名/命令行来自本机其它进程，按纯文本渲染防止把 HTML/富文本当界面文案
            name.setTextFormat(Qt.PlainText)
            name.setObjectName("FieldLabel")
            name_row.addWidget(name)
            meta = QLabel(f"PID {process.pid}")
            meta.setTextFormat(Qt.PlainText)
            meta.setObjectName("Hint")
            name_row.addWidget(meta)
            name_row.addStretch(1)
            text_col.addLayout(name_row)
            detail = QLabel(self._cmdline_excerpt(process.cmdline))
            detail.setTextFormat(Qt.PlainText)
            detail.setObjectName("Hint")
            detail.setToolTip(escape_qt_text(process.cmdline or "命令行不可读"))
            text_col.addWidget(detail)
            row.addLayout(text_col, 1)

            memory = QLabel(_fmt_mb(process.memory_mb))
            memory.setTextFormat(Qt.PlainText)
            memory.setObjectName("Mono")
            memory.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            memory.setToolTip(escape_qt_text(f"工作集 {process.memory_mb:.1f} MB · 私有 {process.private_mb:.1f} MB"))
            row.addWidget(memory)

            button = QPushButton("建规则")
            button.setObjectName("Ghost")
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(escape_qt_text(f"到设置页新建规则，预填进程名 {process.name}"))
            button.clicked.connect(
                lambda _checked=False, name=process.name: self.unmatchedRuleRequested.emit(name)
            )
            row.addWidget(button)
            self._unmatched_buttons.append(button)

            ignore = QPushButton("忽略")
            ignore.setObjectName("Ghost")
            ignore.setCursor(Qt.PointingHandCursor)
            ignore.setToolTip(
                "仅忽略此路径：同名但装在别处的进程仍会出现；\n"
                "忽略所有同名进程：适合确定整类程序都不需要监控时使用"
            )
            menu = QMenu(ignore)
            path_action = menu.addAction("仅忽略此路径")
            path_action.setEnabled(bool(process.exe_path))
            path_action.setToolTip(escape_qt_text(process.exe_path or "命令行里没有可读的镜像路径"))
            path_action.triggered.connect(
                lambda _checked=False, item=process: self.unmatchedIgnoreRequested.emit(
                    item, "path"
                )
            )
            name_action = menu.addAction(f"忽略所有 {process.name}")
            name_action.setToolTip("会把同名进程全部从候选里隐藏")
            name_action.triggered.connect(
                lambda _checked=False, item=process: self.unmatchedIgnoreRequested.emit(
                    item, "name"
                )
            )
            ignore.setMenu(menu)
            row.addWidget(ignore)
            self._unmatched_ignore_buttons.append(ignore)
            self.unmatched_rows.addWidget(frame)

        count = len(self._unmatched_processes)
        self.chip_unmatched.setText(f"未收录 {count} 个" if count else "")
        self.unmatched_card.setVisible(count > 0)

    @staticmethod
    def _cmdline_excerpt(cmdline: str, limit: int = 96) -> str:
        text = " ".join((cmdline or "").split())
        if not text:
            return "命令行不可读（可能权限不足）"
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _build_agent_card(self) -> QWidget:
        token = tk.current()
        card = GlassCard(spacing=12, padding=18, tone="plain", hover=False)
        card.body.setContentsMargins(token.sp(18), token.sp(16), token.sp(18), token.sp(12))

        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        title = QLabel("Agent 监控")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self.chip_running = chip("0 / 0", "dim")
        head.addWidget(self.chip_running)
        head.addStretch(1)

        self.search = search_box("搜索 Agent 或进程")
        self.search.textChanged.connect(self._apply_filter)
        head.addWidget(self.search)

        self.sort = Combo()
        self.sort.setToolTip("排序：可回收 / 私有按内存从大到小，运行中的永远排在前面")
        for label, key in SORT_ITEMS:
            self.sort.addItem(label, key)
        self.sort.setFixedWidth(self._sort_width(token))
        current_key = str(self.config.get("ui.sort_key", "default"))
        index = self.sort.findData(current_key)
        self.sort.setCurrentIndex(index if index >= 0 else 0)
        self.sort.currentIndexChanged.connect(self._on_sort_changed)
        # 标题与筛选一行，操作与预估一行：120% 字号下按钮不会再挤出卡片右边缘
        head.addWidget(self.sort)

        actions = QFrame()
        actions.setObjectName("DashboardToolbar")
        action_row = QHBoxLayout(actions)
        action_row.setContentsMargins(token.sp(14), token.sp(8), token.sp(10), token.sp(8))
        action_row.setSpacing(token.sp(8))
        # 清理前的账：不点下去也能知道这次大概能省多少
        self.lbl_estimate = QLabel("预计可释放 —")
        self.lbl_estimate.setTextFormat(Qt.PlainText)
        self.lbl_estimate.setObjectName("Hint")
        self.lbl_estimate.setContentsMargins(0, 0, 0, 0)
        action_row.addWidget(self.lbl_estimate)
        action_row.addStretch(1)

        self.btn_add = QPushButton("添加")
        self.btn_add.setObjectName("ConsoleGhost")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setToolTip("到设置页添加自定义 Agent 规则")
        self.btn_add.clicked.connect(self.addAgentRequested)
        action_row.addWidget(self.btn_add)

        self.btn_selected = QPushButton(i18n.tr("清理选中"))
        self.btn_selected.setObjectName("ConsoleSecondary")
        self.btn_selected.setCursor(Qt.PointingHandCursor)
        self.btn_selected.clicked.connect(self._on_cleanup_selected)
        self.btn_selected.setEnabled(False)
        action_row.addWidget(self.btn_selected)

        self.btn_all = QPushButton("一键优化")
        self.btn_all.setObjectName("ConsolePrimary")
        self.btn_all.setCursor(Qt.PointingHandCursor)
        self.btn_all.setIcon(vector.icon("bolt", tk.current().on_accent, token.sp(15)))
        self.btn_all.setIconSize(QSize(token.sp(15), token.sp(15)))
        self.btn_all.setToolTip("回收全部 Agent 的闲置工作集，并清理系统缓存（需管理员）")
        self.btn_all.clicked.connect(self.cleanupAll)
        action_row.addWidget(self.btn_all)
        card.body.addLayout(head)
        card.body.addWidget(actions)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        self.tree.setHeaderLabels(
            ["", "Agent / 进程", "厂商 / PID", "进程 / 命中", "私有", "可回收", "CPU", "操作"]
        )
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(token.sp(16))
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.SingleSelection)
        self.tree.setSelectionBehavior(QTreeWidget.SelectRows)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setMinimumHeight(token.sp(240))
        header_item = self.tree.headerItem()
        if header_item is not None:
            for column in (3, 4, 5, 6):
                header_item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)

        header = self.tree.header()
        for index in range(8):
            header.setSectionResizeMode(index, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        # 默认会把最后一列（操作）也拉满，整列只剩左边缘一个按钮、右边大片空白
        header.setStretchLastSection(False)
        self._layout_columns(token)

        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemExpanded.connect(self._on_expanded)
        self.tree.itemCollapsed.connect(self._on_collapsed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_menu)
        self.tree.setToolTip("每次扫描只更新变化的行，滚动位置与选中行会保留")
        card.body.addWidget(self.tree, 1)

        # 没有命中任何 Agent 时，整张表是一大片空白，看着像「坏了」。
        # 用一层贴在表格视口上的说明代替：不占布局、不挡鼠标、有数据就自动消失。
        self.empty_hint = QLabel(self.tree)
        self.empty_hint.setTextFormat(Qt.PlainText)
        self.empty_hint.setObjectName("TreeEmpty")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setText(
            "没有检测到正在运行的 Agent\n点「立即扫描」重试，或在设置里添加自定义规则"
        )
        self.empty_hint.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.empty_hint.setVisible(False)
        self.tree.viewport().installEventFilter(self)

        footer = QHBoxLayout()
        footer.setSpacing(token.sp(10))
        legend = QLabel("▍运行中 · 三角展开进程 · 私有 = 独占提交 · 可回收 = 工作集（清理释放此项）")
        legend.setObjectName("Hint")
        legend.setToolTip("点击 Agent 左侧三角可展开其全部进程；清理只释放「可回收」列的工作集")
        footer.addWidget(legend)
        footer.addStretch(1)
        self.lbl_last = QLabel("上次清理 —")
        self.lbl_last.setTextFormat(Qt.PlainText)
        self.lbl_last.setObjectName("Hint")
        footer.addWidget(self.lbl_last)
        card.body.addLayout(footer)
        return card

    def retranslate_dynamic(self) -> None:
        """界面语言就地切换后，重放由代码动态拼接的文案（静态文案由 i18n_ui 处理）。"""
        self._refresh_onboard_adaptive()
        self.gauge.retranslate()
        self._update_auto_label()
        self._update_composition()
        self._update_summary()
        self._update_scope()
        self._update_estimate()
        self.refresh_outcome()
        self.refresh_trend()
        self.refresh_attribution()
        self.llm_card.apply_theme()
        self._rebuild()

    def _sort_width(self, token: tk.Tokens) -> int:
        fm = QFontMetrics(token.font(12, 500))
        widest = max(
            (fm.horizontalAdvance(i18n.tr(label)) for label, _key in SORT_ITEMS),
            default=0,
        )
        # 左右内边距 + 右侧下拉箭头预留，避免大字号下「默认顺序」被裁
        return max(int(token.sp(112)), widest + int(token.sp(56)))

    def _layout_columns(self, token: tk.Tokens) -> None:
        metrics = QFontMetrics(token.font(12, 500, mono=True))
        numeric = max(token.sp(72), metrics.horizontalAdvance("000.00 GB") + token.sp(22))
        self.tree.setColumnWidth(0, token.sp(62))
        self.tree.setColumnWidth(3, max(token.sp(150), QFontMetrics(token.font(12, 400)).horizontalAdvance(i18n.tr("归属依据")) + token.sp(60)))
        self.tree.setColumnWidth(4, numeric)
        self.tree.setColumnWidth(5, numeric)
        self.tree.setColumnWidth(6, max(token.sp(62), metrics.horizontalAdvance("100%") + token.sp(28)))
        self.tree.setColumnWidth(7, max(token.sp(98), self._clean_button_width(token) + token.sp(28)))

    # ------------------------------------------------------------------
    # 主题
    # ------------------------------------------------------------------
    def apply_theme(self) -> None:
        token = tk.current()
        # 代次 +1：所有行下次 _rebuild 会重刷字体与颜色（令牌变了，缓存作废）
        self._style_epoch += 1
        layout_of(self).setContentsMargins(
            token.sp(28), token.sp(18), token.sp(28), token.sp(16)
        )
        layout_of(self).setSpacing(token.sp(14))
        # 卡片 / 自绘控件的换肤由 ThemeRegistry 遍历触发，这里只管页面级尺寸与数据重放
        self.gauge.setFixedSize(token.sp(150), token.sp(150))
        # 个性化 → 内存仪表（环形 / 潮汐）随配置切换，无需重建页面
        self.gauge.set_style(str(self.config.get("ui.memory_gauge", "ring")))
        self.sort.setFixedWidth(self._sort_width(token))
        self._layout_columns(token)
        self.lbl_used.setFont(token.font(32, 700, mono=True))
        self.mem_bar.setFixedHeight(token.sp(8))
        self.commit_bar.setFixedHeight(token.sp(5))
        self.btn_all.setIcon(vector.icon("bolt", token.on_accent, token.sp(15)))
        self.btn_all.setIconSize(QSize(token.sp(15), token.sp(15)))
        self.tree.setIndentation(token.sp(16))
        self._update_auto_label()
        self.outcome_card.apply_theme()
        self.refresh_outcome()
        self.trend_card.apply_theme()
        self.refresh_trend()
        self.attribution_card.apply_theme()
        self.refresh_attribution()
        self.llm_card.apply_theme()
        self.set_notifications_unread(self._notification_unread)
        self._rebuild()
        # 自绘/内联颜色不会自动跟随 QSS，必须按当前令牌重放一次
        if self._snapshot is not None:
            self.update_memory(self._snapshot)
        else:
            self._update_composition()
            self._update_summary()

    def _bar_style(self, color: str, height: int = 8) -> str:
        token = tk.current()
        track = tk.mix(token.surface, token.border_strong, 0.55)
        end = tk.mix(color, "#FFFFFF", 0.28 if token.is_dark else 0.18)
        start = tk.mix(color, "#000000", 0.12 if token.is_dark else 0.0)
        return (
            f"QProgressBar {{ background: {track}; border: none; "
            f"border-radius: {height // 2}px; }}"
            f"QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            f"stop:0 {start}, stop:1 {end}); border-radius: {height // 2}px; }}"
        )

    def _style_bar(self, color: str) -> None:
        token = tk.current()
        # 轨道用「面色往描边色靠一半」：深浅两套主题下都能看见未填充的那一截
        style = self._bar_style(color, max(6, token.sp(8)))
        if style == self._mem_bar_style_cache:
            return
        self._mem_bar_style_cache = style
        self.mem_bar.setStyleSheet(style)

    # ------------------------------------------------------------------
    # 数据更新
    # ------------------------------------------------------------------
    def seed_peaks(self, peaks: Dict[str, Tuple[float, float]]) -> None:
        """载入上次会话的峰值：只补更大的值，绝不覆盖本次已观测到的更高值。"""
        for rule_id, (mb, ts) in peaks.items():
            if mb > self._peaks.get(rule_id, 0.0):
                self._peaks[rule_id] = mb
                self._peak_ts[rule_id] = ts

    def session_peaks(self) -> Dict[str, Tuple[float, float]]:
        """退出时落盘用：峰值 + 它真正发生的时间（不刷新时间戳）。"""
        return {
            rule_id: (mb, self._peak_ts.get(rule_id, 0.0))
            for rule_id, mb in self._peaks.items()
        }

    def note_peaks(self, statuses: List[AgentStatus]) -> None:
        """只更新会话峰值账本（AP93：窗口隐藏时跳过整表重绘，但峰值仍要记）。"""
        for status in statuses:
            if status.running:
                peak = self._peaks.get(status.rule_id, 0.0)
                if status.total_memory_mb > peak:
                    self._peaks[status.rule_id] = status.total_memory_mb
                    self._peak_ts[status.rule_id] = time.time()

    def set_statuses(self, statuses: List[AgentStatus]) -> None:
        self.note_peaks(statuses)
        self.statuses = self._sort_statuses(statuses)
        # 省内存账本每轮只读一次：tooltip 与右键菜单据此标注哪些 Agent 已开启
        self._eco_rules = set(eco.count_by_rule(self.config.eco_store.load()))
        running = sum(1 for status in self.statuses if status.running)
        self.chip_running.setText(
            i18n.tr(
                "{running} 运行中 · 共 {total}",
                running=running,
                total=len(self.statuses),
            )
        )
        self.btn_export.setEnabled(bool(self.statuses))
        self._rebuild()
        self._update_summary()
        self._update_estimate()

    # ------------------------------------------------------------------
    # 导出当前扫描结果
    # ------------------------------------------------------------------
    def _export_scan(self) -> None:
        """把界面上这一次的扫描结果写 CSV（不再重扫，和眼前看到的完全一致）。"""
        if not self.statuses:
            QMessageBox.information(self, "无法导出", with_next_step("还没有扫描结果。", "scan_empty"))
            return
        from ..core import datadir

        suggested = str(default_scan_path(datadir.roaming_root()))
        target, _filter = QFileDialog.getSaveFileName(
            self,
            i18n.tr("导出扫描结果"),
            suggested,
            i18n.tr("CSV 表格 (*.csv);;所有文件 (*)"),
        )
        if not target:
            return
        rows = rows_from_statuses(self.statuses)
        saved, error = write_csv(rows, Path(target))
        if saved is None:
            QMessageBox.warning(self, "导出失败", escape_qt_text(with_next_step(error or "未知错误", "export_failed")))
            return
        QMessageBox.information(
            self,
            "已导出",
            escape_qt_text(
                i18n.tr(
                    "{n} 行扫描结果已写入：\n{path}\n\n"
                    "一行一个进程，未运行的 Agent 也会留一行；Excel 可直接打开。",
                    n=len(rows),
                    path=saved,
                )
            ),
        )

    def _compare_scans(self) -> None:
        """两份 CSV 的对照窗口：选文件、看增减，不依赖当前扫描。"""
        from .scan_compare_dialog import ScanCompareDialog

        ScanCompareDialog(self).exec()

    def _open_report(self) -> None:
        """打开周报 / 月报窗口；数据从本地历史、回读、趋势库与定时账本现场汇总。"""
        from .report_dialog import ReportDialog

        dialog = ReportDialog(self.config, self._trend_store, self)
        dialog.exec()

    def _sort_statuses(self, statuses: List[AgentStatus]) -> List[AgentStatus]:
        """按配置排序，运行中的永远排在前面。

        默认（default）保持扫描器给的顺序：规则表顺序，用户自己排过的位置不会跳。
        其余键都是「稳定排序 + 内存倒序」，数值相同的按名称兜底，避免每次刷新互换。
        """
        key = str(self.config.get("ui.sort_key", "default"))
        if key == "reclaim":
            return sorted(statuses, key=lambda s: (not s.running, -s.total_memory_mb, s.name))
        if key == "private":
            return sorted(statuses, key=lambda s: (not s.running, -s.total_private_mb, s.name))
        if key == "peak":
            return sorted(
                statuses, key=lambda s: (not s.running, -self._peaks.get(s.rule_id, 0.0), s.name)
            )
        if key == "name":
            return sorted(statuses, key=lambda s: (not s.running, s.name.lower()))
        return statuses

    def _on_sort_changed(self, index: int) -> None:
        key = str(self.sort.itemData(index) or "default")
        if key == str(self.config.get("ui.sort_key", "default")):
            return
        self.config.set("ui.sort_key", key)
        self.statuses = self._sort_statuses(self.statuses)
        # 行对象全部复用，_rebuild 里的 _reorder_rows 只搬位置；
        # 展开态记在 _expanded、勾选态记在 _pid_checked，搬动不影响。
        self._rebuild()

    def update_memory(self, snapshot: MemorySnapshot) -> None:
        token = tk.current()
        self._snapshot = snapshot
        percent = snapshot.percent
        if percent >= 90:
            color = token.danger
        elif percent >= 75:
            color = token.warning
        else:
            color = token.accent
        self.gauge.set_value(percent, color, animate=False)
        self._style_bar(color)
        self.mem_bar.setValue(int(percent))
        self.chip_usage.setText(i18n.tr("占用 {pct}%", pct=f"{percent:.0f}"))
        soft = {
            token.danger: (token.danger_soft, token.danger),
            token.warning: (token.warning_soft, token.warning),
        }.get(color, (token.accent_soft, token.accent_text))
        usage_style = (
            f"background: {soft[0]}; color: {soft[1]}; border-radius: {token.sp(999)}px; "
            f"padding: {token.sp(3)}px {token.sp(9)}px; font-weight: 600;"
        )
        if usage_style != self._usage_chip_style_cache:
            self._usage_chip_style_cache = usage_style
            self.chip_usage.setStyleSheet(usage_style)

        self.lbl_used.setText(f"{snapshot.used_mb / 1024:.1f} GB", animate=False)
        self.lbl_total.setText(f"/ {snapshot.total_mb / 1024:.1f} GB")
        self.stat_avail.set_value(f"{snapshot.available_mb / 1024:.1f}", "GB", animate=False)
        self.stat_cache.set_value(_fmt_mb(snapshot.cached_mb), "", animate=False)
        self._update_composition()
        self._update_summary()

    def _update_composition(self) -> None:
        """刷新「内存构成」卡；拿不到性能计数器时只显示 psutil 那部分。"""
        try:
            info = MemoryComposition.capture()
        except Exception:  # noqa: BLE001 - 自检信息失败不该影响主界面
            return
        self.chip_commit.setText(i18n.tr("提交 {pct}%", pct=f"{info.commit_percent:.0f}"))
        self.commit_bar.setValue(max(0, min(100, int(round(info.commit_percent)))))
        token = tk.current()
        commit_color = token.warning if info.commit_percent >= 90 else token.accent
        commit_style = self._bar_style(commit_color, max(4, token.sp(5)))
        if commit_style != self._commit_bar_style_cache:
            self._commit_bar_style_cache = commit_style
            self.commit_bar.setStyleSheet(commit_style)
        self.stat_commit.set_value(
            f"{_fmt_mb(info.commit_used_mb)}", f"/ {_fmt_mb(info.commit_limit_mb)}",
            "warn" if info.commit_percent >= 90 else "text",
            animate=False,
        )
        if info.available:
            self.stat_kernel.set_value(_fmt_mb(info.kernel_paged_mb), "", animate=False)
            self.stat_nonpaged.set_value(_fmt_mb(info.kernel_nonpaged_mb), "", animate=False)
            self.stat_objects.set_value(
                f"{info.processes}/{info.threads}",
                i18n.tr("句柄 {n}", n=f"{info.handles:,}"),
                animate=False,
            )
        else:
            for stat in (self.stat_kernel, self.stat_nonpaged):
                stat.set_value("—", "", animate=False)
            self.stat_objects.set_value("—", "", animate=False)
        self.lbl_composition_hint.setText(
            i18n.tr(
                "系统缓存 {cache}（含可回收的 Standby 页）；"
                "提交量是应用申请到的地址空间，可以超过物理内存——它高不代表内存被占满。",
                cache=_fmt_mb(info.system_cache_mb),
            )
        )

    def _update_summary(self) -> None:
        running = [status for status in self.statuses if status.running]
        private = sum(status.total_private_mb for status in running)
        # 只统计可清理（can_clean）进程、扣掉跳过名单与保护名单，与预估/托盘同口径；
        # 保留进程（如 msedgewebview2）不能清，不应算进「可回收」
        reclaim, _reclaim_count, _reclaim_skipped = reclaimable_summary(
            self.statuses,
            self.config.cleanup_skip_ids(),
            int(self.config.get("cleanup.min_process_memory_mb", 0) or 0),
            bool(self.config.get("cleanup.process_working_set", True)),
            self.config.get("cleanup.protected_process_names", []),
        )
        self.stat_agent.set_value(_fmt_mb(private), "", animate=False)
        self.stat_reclaim.set_value(
            _fmt_mb(reclaim), "", "accent" if reclaim > 0 else "text", animate=False
        )
        if self._snapshot is not None:
            self.stat_cache.set_value(_fmt_mb(self._snapshot.cached_mb), "", animate=False)

    def set_last_cleanup(self, text: str, tip: str = "") -> None:
        self.lbl_last.setText(text)
        if tip:
            self.lbl_last.setToolTip(escape_qt_text(tip))

    def set_auto_scan(self, enabled: bool) -> None:
        if self.auto_switch.isChecked() != enabled:
            self.auto_switch.setChecked(enabled, animate=False)
        self._update_auto_label()

    def _update_auto_label(self) -> None:
        enabled = self.auto_switch.isChecked()
        # 状态胶囊已经写明「实时监控中 / 自动扫描已暂停」，这里只做开关的固定说明，
        # 暂停时用弱化颜色提示，避免同一句话在头部重复两遍
        self.auto_label.setText("自动扫描")
        auto_style = f"color: {tk.current().text if enabled else tk.current().text_faint};"
        if auto_style != self._auto_label_style_cache:
            self._auto_label_style_cache = auto_style
            self.auto_label.setStyleSheet(auto_style)
        self.header.status_pill.set_state(
            "实时监控中" if enabled else "自动扫描已暂停",
            "live" if enabled else "paused",
        )

    # ------------------------------------------------------------------
    # 树：增量同步
    # ------------------------------------------------------------------
    def _rebuild(self) -> None:
        """按 rule_id / pid 做 diff，只更新变化的行。

        旧实现每轮 `tree.clear()` 全量重建：滚动条跳回顶部、展开状态闪烁、
        每行的「清理」按钮反复销毁创建。改为复用节点后，扫描对用户不再可见。
        """
        token = tk.current()
        root = self.tree.invisibleRootItem()
        scroll = self.tree.verticalScrollBar().value()
        current = self.tree.currentItem()
        current_id = current.data(0, ROLE_ID) if current is not None else None
        current_layer = current.data(0, ROLE_LAYER) if current is not None else None

        existing: Dict[str, QTreeWidgetItem] = {}
        for index in range(root.childCount()):
            child = root.child(index)
            if child is None:
                continue
            existing[str(child.data(0, ROLE_ID))] = child

        desired = {status.rule_id for status in self.statuses}
        for rule_id, stale_item in list(existing.items()):
            if rule_id not in desired:
                # 先让视图把该行登记的 itemWidget（persistent editor）摘掉，
                # 否则节点被删后视图里可能还留着它的登记项
                self.tree.removeItemWidget(stale_item, 7)
                root.removeChild(stale_item)
                self._agent_checks.pop(rule_id, None)
                existing.pop(rule_id, None)

        self.tree.setUpdatesEnabled(False)
        self._updating = True
        try:
            for status in self.statuses:
                item = existing.get(status.rule_id)
                if item is None:
                    item = QTreeWidgetItem()
                    item.setData(0, ROLE_ID, status.rule_id)
                    item.setData(0, ROLE_LAYER, "agent")
                    self.tree.addTopLevelItem(item)
                    self._sync_agent(item, status, token)
                    expand = status.rule_id in self._expanded or (
                        status.running and bool(self.config.get("ui.expand_by_default", False))
                    )
                    item.setExpanded(expand)
                else:
                    self._sync_agent(item, status, token)

                self._sync_children(item, status, token)
                self._refresh_check(item)
                if status.running and status.cleanable_pids:
                    if self.tree.itemWidget(item, 7) is None:
                        self.tree.setItemWidget(item, 7, self._clean_button(status, token))
                else:
                    self.tree.removeItemWidget(item, 7)
            self._reorder_rows()
            self._apply_filter()
        finally:
            self._updating = False
            self.tree.setUpdatesEnabled(True)

        # 行顺序保持稳定（新增项追加在末尾），因此直接还原滚动与当前行即可
        self.tree.verticalScrollBar().setValue(scroll)
        if current_id is not None:
            for index in range(root.childCount()):
                item = root.child(index)
                if item is None:
                    continue
                if current_layer == "agent" and item.data(0, ROLE_ID) == current_id:
                    self.tree.setCurrentItem(item)
                    break
                if current_layer == "process":
                    for child_index in range(item.childCount()):
                        child = item.child(child_index)
                        if child is not None and child.data(0, ROLE_ID) == current_id:
                            self.tree.setCurrentItem(child)
                            break
        self._update_scope()
        self._sync_empty_hint()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt 命名
        if watched is self.tree.viewport() and event.type() == QEvent.Resize:
            self._sync_empty_hint()
        return super().eventFilter(watched, event)

    def _sync_empty_hint(self) -> None:
        """空表提示跟着视口走：窗口缩放、筛选后都要重新贴一次。"""
        empty = not self.statuses
        self.empty_hint.setVisible(empty)
        if empty:
            self.empty_hint.setGeometry(self.tree.viewport().geometry())

    def _reorder_rows(self) -> None:
        """把顶层行调整到与 self.statuses 相同的顺序。

        为什么不能复用旧的「清理」按钮（v0.40.0 修的崩溃）：
          `setItemWidget` 装的按钮在视图内部是一份 persistent editor，
          `removeItemWidget` 走的是 `setIndexWidget(index, nullptr)`，会把旧按钮
          `deleteLater()`；如果在同一个事件循环轮次里又把它 `setItemWidget` 回去，
          视图重新登记了这个注定被删的指针，等 DeferredDelete 把它真正析构后，
          视图的 editor 表里就留下悬空指针——下一次 QTreeView 处理定时布局
          （timerEvent → updateGeometries → QHeaderView::resizeSections →
          updateEditorGeometries）会对它调 `editor->show()`，直接 0xC0000005。
        所以搬动时只摘掉旧按钮（让它按 Qt 的约定被安全销毁），重排后按当前
        statuses 为每个仍需要按钮的行**新建**一个按钮，绝不复用旧对象。
        """
        root = self.tree.invisibleRootItem()
        wanted = [status.rule_id for status in self.statuses]
        current: List[str] = []
        items: Dict[str, QTreeWidgetItem] = {}
        had_button: Dict[str, bool] = {}
        expanded: Dict[str, bool] = {}
        for index in range(root.childCount()):
            item = root.child(index)
            if item is None:
                continue
            rule_id = str(item.data(0, ROLE_ID))
            current.append(rule_id)
            items[rule_id] = item
            had_button[rule_id] = self.tree.itemWidget(item, 7) is not None
            expanded[rule_id] = item.isExpanded()

        if current == wanted:
            return

        for rule_id, item in items.items():
            if had_button[rule_id]:
                # 旧按钮交给视图 deleteLater；这里不保留任何 Python 引用
                self.tree.removeItemWidget(item, 7)
            root.takeChild(root.indexOfChild(item))

        by_id = {status.rule_id: status for status in self.statuses}
        token = tk.current()
        ordered = [rule_id for rule_id in wanted if rule_id in items]
        ordered += [rule_id for rule_id in items if rule_id not in wanted]
        for position, rule_id in enumerate(ordered):
            item = items[rule_id]
            root.insertChild(position, item)
            status = by_id.get(rule_id)
            if had_button.get(rule_id) and status is not None and status.running and status.cleanable_pids:
                self.tree.setItemWidget(item, 7, self._clean_button(status, token))
            # takeChild 会把节点收起来，搬完按搬之前的展开态还原
            if expanded.get(rule_id):
                item.setExpanded(True)

    @staticmethod
    def _set_text(item: QTreeWidgetItem, column: int, text: str) -> None:
        """只在文本真的变化时写入，避免每轮扫描触发无意义的重绘。"""
        if item.text(column) != text:
            item.setText(column, text)

    @staticmethod
    def _set_data(item: QTreeWidgetItem, column: int, role: int, value: object) -> None:
        """setData 会发 dataChanged（一次重绘），所以先比后写。"""
        if item.data(column, role) != value:
            item.setData(column, role, value)

    def _sync_agent(self, item: QTreeWidgetItem, status: AgentStatus, token: tk.Tokens) -> None:
        # 行高亮与告警共用单 Agent 限值（含 alert_mb 覆盖），不再固定用全局阈值
        default_limit = float(self.config.get("monitor.agent_limit_mb", 800) or 800)
        limit_row = status.limit_mb(default_limit)
        over_threshold = bool(status.running and status.total_memory_mb >= limit_row)

        self._set_data(item, 1, ROLE_NAME, status.name)
        self._set_data(item, 0, ROLE_RUNNING, status.running)
        self._style_agent(item, status, token, over_threshold)

        generating = getattr(status, "cleanup_mark", "") == "generating"
        title_text = status.name
        if generating:
            title_text = f"{status.name} · {i18n.tr('仅标记')}"
        self._set_text(item, 1, title_text)
        # AP92：第 0 列只放复选框/图标，UIA 默认读不到第 1 列名称；
        # 显式写入 AccessibleTextRole，读屏器才能读出每个 Agent 行。
        self._set_data(item, 0, Qt.AccessibleTextRole, title_text)
        # 第 7 列是操作列的单元格容器，行内清理按钮的读屏名称不能只挂在按钮上
        # 而让单元格本身无名称；同步给单元格一个明确的动作名称。
        self._set_data(
            item,
            7,
            Qt.AccessibleTextRole,
            i18n.tr("清理 {name} 的工作集", name=status.name),
        )
        self._set_text(item, 2, i18n.translate_text(status.vendor) or "—")
        self._set_text(item, 3, str(status.process_count) if status.running else "—")
        self._set_text(item, 4, _fmt_mb(status.total_private_mb) if status.running else "—")
        self._set_text(item, 5, _fmt_mb(status.total_memory_mb) if status.running else "—")
        self._set_text(item, 6, f"{status.cpu_percent:.1f}" if status.running else "—")

        default_limit = float(self.config.get("monitor.agent_limit_mb", 800) or 800)
        limit = status.limit_mb(default_limit)
        limit_src = "自定义" if int(status.alert_mb or 0) > 0 else f"跟随默认 {default_limit:.0f} MB"
        limit_note = f"告警阈值 {limit:.0f} MB（{limit_src}，右键可改）"
        if "alert_mb" in self.config.rule_external_fields(status.rule_id):
            limit_note += " · 由 rules.json 覆盖"
        if status.running:
            peak = self._peaks.get(status.rule_id, status.total_memory_mb)
            peak_ts = self._peak_ts.get(status.rule_id, 0.0)
            peak_note = (
                f"会话峰值 {peak:.0f} MB（{fmt_time(peak_ts, '%m-%d %H:%M')}）"
                if peak_ts else f"会话峰值 {peak:.0f} MB"
            )
            tip = (
                f"{status.name} · {status.vendor}\n"
                f"私有提交 {status.total_private_mb:.0f} MB（进程独占，清理不会改变）\n"
                f"工作集 {status.total_memory_mb:.0f} MB（可回收部分）\n"
                f"{limit_note}\n"
                f"{peak_note}（排序可选「峰值 ↓」）\n"
                f"{status.process_count} 个进程 · CPU 合计 {status.cpu_percent:.1f}%"
                f"（已空闲 {status.idle_sec:.0f} 秒）"
            )
            if status.rule_id in self._eco_rules:
                tip += "\n省内存模式：已开启（减少调度机会，不减少内存占用）"
            if generating:
                tip += "\n" + i18n.tr(
                    "前台 Agent 生成中：仅标记、不自动清理，手动清理仍可用"
                )
        else:
            tip = f"{status.name} 当前未运行"
            if status.last_seen:
                tip += f"\n上次活跃：{fmt_time(status.last_seen, '%m-%d %H:%M')}"
            tip += f"\n{limit_note}"
        if item.toolTip(1) != tip:
            item.setToolTip(1, escape_qt_text(tip))

        haystack = " ".join(
            [status.name, status.vendor, *(proc.name for proc in status.processes)]
            + [proc.cmdline for proc in status.processes]
        )
        self._set_data(item, 2, ROLE_HAYSTACK, haystack.lower())

    def _style_agent(
        self, item: QTreeWidgetItem, status: AgentStatus, token: tk.Tokens, over_threshold: bool
    ) -> None:
        """字体 / 颜色 / 图标 / 行高只在「代次或状态变化」时施加。

        旧实现每 5 秒给 19 行的每一列重设一次 QFont、QColor、QIcon（QIcon 还每次
        重新光栅化 SVG），扫描一多就变成持续的重绘噪声。
        """
        generating = getattr(status, "cleanup_mark", "") == "generating"
        key = (self._style_epoch, status.running, over_threshold, generating)
        if item.data(0, ROLE_STYLE) == key:
            return
        item.setData(0, ROLE_STYLE, key)

        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
        marker = token.accent if status.running else token.border_strong
        item.setIcon(1, QIcon(vector.bar_pixmap(marker, token.sp(3), token.sp(14))))
        # 行高必须写到每一列：只写第 0 列时，第 7 列的常驻「清理」按钮会把行高压回 25px，
        # 按钮被迫缩到 22px 并向下溢出，串到下一行（v0.63.0 修复）
        fm_body = QFontMetrics(token.font(13, 600))
        row_hint = QSize(0, max(int(token.sp(38)), fm_body.height() + int(token.sp(16))))
        for column in range(8):
            item.setSizeHint(column, row_hint)
        item.setFont(1, token.font(13, 600 if status.running else 500))
        name_color = (
            token.warning if generating else (token.text if status.running else token.text_dim)
        )
        item.setForeground(1, QColor(name_color))
        item.setForeground(2, QColor(token.text_dim))
        item.setForeground(3, QColor(token.text_dim))
        for column in (3, 4, 5, 6):
            item.setFont(column, token.font(12, 500, mono=True))
            item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
        item.setForeground(4, QColor(token.text_dim))
        if over_threshold:
            item.setForeground(5, QColor(token.warning))
        else:
            item.setForeground(5, QColor(token.text if status.running else token.text_dim))
        item.setForeground(6, QColor(token.text_dim))

    def _sync_children(self, item: QTreeWidgetItem, status: AgentStatus, token: tk.Tokens) -> None:
        existing: Dict[int, QTreeWidgetItem] = {}
        for index in range(item.childCount()):
            child = item.child(index)
            if child is None:
                continue
            pid = child.data(0, ROLE_ID)
            if isinstance(pid, int):
                existing[pid] = child

        alive = {proc.pid for proc in status.processes}
        for pid, child in list(existing.items()):
            if pid not in alive:
                item.removeChild(child)
                self._pid_checked.pop(pid, None)
                existing.pop(pid, None)

        # 新进程追加在末尾：顺序稳定，不会因为内存数值抖动而整列跳来跳去
        for proc in status.processes:
            child = existing.get(proc.pid)
            if child is None:
                child = QTreeWidgetItem()
                child.setData(0, ROLE_ID, proc.pid)
                child.setData(0, ROLE_LAYER, "process")
                item.addChild(child)
            self._fill_process(child, proc, token)

    def _clean_button_width(self, token: tk.Tokens) -> int:
        metrics = QFontMetrics(token.font(11, 600))
        return max(int(token.sp(54)), metrics.horizontalAdvance(i18n.tr("清理")) + int(token.sp(20)))

    def _clean_button(self, status: AgentStatus, token: tk.Tokens) -> QPushButton:
        button = QPushButton(i18n.tr("清理"))
        button.setObjectName("RowAction")
        button.setCursor(Qt.PointingHandCursor)
        font = token.font(11, 600)
        button.setFont(font)
        metrics = QFontMetrics(font)
        button.setFixedSize(
            self._clean_button_width(token),
            max(int(token.sp(24)), metrics.height() + int(token.sp(8))),
        )
        button.setToolTip(escape_qt_text(i18n.tr("回收 {name} 的可清理进程工作集", name=status.name)))
        button.setAccessibleName(i18n.tr("清理 {name} 的工作集", name=status.name))
        button.setAccessibleDescription(button.toolTip())
        button.clicked.connect(lambda _checked=False, rid=status.rule_id: self._cleanup_rule(rid))
        return button

    def _fill_process(
        self, item: QTreeWidgetItem, proc: ProcessMatch, token: tk.Tokens
    ) -> None:
        self._set_data(item, 1, ROLE_NAME, proc.name)
        self._set_data(item, 0, Qt.AccessibleTextRole, f"{proc.name} (PID {proc.pid})")
        self._set_data(item, 2, ROLE_HAYSTACK, f"{proc.name} pid {proc.pid} {proc.cmdline}".lower())

        # 「保留」进程直接失去勾选能力：可勾但默认不勾，是最容易被误点的设计
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if proc.can_clean:
            flags |= Qt.ItemIsUserCheckable
        if item.flags() != flags:
            item.setFlags(flags)
        if proc.can_clean:
            checked = self._pid_checked.get(proc.pid, True)
            target = Qt.Checked if checked else Qt.Unchecked
            if item.checkState(0) != target:
                item.setCheckState(0, target)
        elif item.checkState(0) != Qt.Unchecked:
            item.setCheckState(0, Qt.Unchecked)

        self._set_text(item, 1, proc.name)
        self._set_text(item, 2, f"PID {proc.pid}")
        reason = _short_reason(proc.match_reason) if proc.match_reason else "—"
        self._set_text(item, 3, reason)
        self._set_text(item, 4, _fmt_mb(proc.private_mb))
        self._set_text(item, 5, _fmt_mb(proc.memory_mb))
        self._set_text(item, 6, f"{proc.cpu_percent:.1f}")
        self._set_text(item, 7, "" if proc.can_clean else "保留")

        self._style_process(item, proc, token)

        tip = (
            f"{proc.name} · PID {proc.pid}\n"
            f"工作集 {proc.memory_mb:.1f} MB\n私有提交 {proc.private_mb:.1f} MB"
        )
        if proc.match_reason:
            tip += f"\n归属依据：{proc.match_reason}"
        if proc.cmdline:
            tip += f"\n命令行 {proc.cmdline}"
        if not proc.can_clean:
            tip += f"\n建议保留：{proc.keep_hint}"
        if item.toolTip(1) != tip:
            item.setToolTip(1, escape_qt_text(tip))
        reason_tip = f"归属依据：{proc.match_reason}" if proc.match_reason else "没有命中依据（内置规则）"
        if item.toolTip(3) != reason_tip:
            item.setToolTip(3, escape_qt_text(reason_tip))

    def _style_process(self, item: QTreeWidgetItem, proc: ProcessMatch, token: tk.Tokens) -> None:
        key = (self._style_epoch, proc.can_clean)
        if item.data(0, ROLE_STYLE) == key:
            return
        item.setData(0, ROLE_STYLE, key)

        fm_proc = QFontMetrics(token.font(12, 400))
        child_hint = QSize(0, max(int(token.sp(30)), fm_proc.height() + int(token.sp(12))))
        for column in range(8):
            item.setSizeHint(column, child_hint)
        item.setFont(1, token.font(12, 400))
        item.setForeground(1, QColor(token.text if proc.can_clean else token.text_faint))
        item.setForeground(2, QColor(token.text_faint))
        item.setFont(3, token.font(10, 400))
        item.setForeground(3, QColor(token.text_dim if proc.match_reason else token.text_faint))
        item.setTextAlignment(3, Qt.AlignLeft | Qt.AlignVCenter)
        for column in (4, 5, 6):
            item.setFont(column, token.font(11, 400, mono=True))
            item.setForeground(column, QColor(token.text_dim))
            item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
        item.setForeground(4, QColor(token.text))
        item.setForeground(7, QColor(token.warning))

    def _refresh_check(self, item: QTreeWidgetItem) -> None:
        """按子项推导父项勾选态，并记住上一轮状态（半选点击需要它）。"""
        states = []
        for index in range(item.childCount()):
            child = item.child(index)
            if child is not None and child.flags() & Qt.ItemIsUserCheckable:
                states.append(child.checkState(0))
        if not states:
            target = Qt.Unchecked
        elif all(state == Qt.Checked for state in states):
            target = Qt.Checked
        elif all(state == Qt.Unchecked for state in states):
            target = Qt.Unchecked
        else:
            target = Qt.PartiallyChecked
        if item.checkState(0) != target:
            item.setCheckState(0, target)
        self._agent_checks[item.data(0, ROLE_ID)] = target

    def _show_tree_menu(self, pos: QPoint) -> None:
        """Agent 行右键：直接设置该 Agent 的告警阈值，不必切到设置页翻规则表。"""
        item = self.tree.itemAt(pos)
        if item is None:
            return
        if item.data(0, ROLE_LAYER) == "process":
            item = item.parent()
        if item is None or item.data(0, ROLE_LAYER) != "agent":
            return
        rule_id = str(item.data(0, ROLE_ID) or "")
        status = next((s for s in self.statuses if s.rule_id == rule_id), None)
        if status is None:
            return
        default_limit = int(self.config.get("monitor.agent_limit_mb", 800) or 800)
        menu = QMenu(self)
        title = menu.addAction(f"{status.name} · 当前阈值 {status.limit_mb(default_limit):.0f} MB")
        title.setEnabled(False)
        menu.addSeparator()
        edit = menu.addAction("设置告警阈值…")
        reset = menu.addAction(f"恢复跟随默认（{default_limit} MB）")
        reset.setEnabled(int(status.alert_mb or 0) > 0)
        # 省内存模式（实验，v0.53.0）：仅 Windows 11 出现；默认关闭时给一句引导
        eco_supported, _eco_reason = eco.is_supported()
        eco_enabled = bool(self.config.get("eco.enabled", False))
        eco_applied = status.rule_id in self._eco_rules
        eco_apply = None
        eco_restore = None
        if eco_supported:
            menu.addSeparator()
            if eco_enabled:
                label = (
                    "重新应用省内存模式（实验）· 减少调度机会"
                    if eco_applied else "开启省内存模式（实验）· 减少调度机会"
                )
                eco_apply = menu.addAction(label)
                eco_apply.setEnabled(bool(status.running and status.processes))
                eco_restore = menu.addAction("恢复默认调度（此 Agent）")
                eco_restore.setEnabled(eco_applied)
            else:
                hint = menu.addAction("省内存模式（实验）：先在 设置 → 清理策略 开启")
                hint.setEnabled(False)
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is edit:
            self._edit_agent_limit(status)
        elif chosen is reset:
            self._apply_agent_limit(status, 0)
        elif eco_apply is not None and chosen is eco_apply:
            self.ecoApplyRequested.emit(status.rule_id)
        elif eco_restore is not None and chosen is eco_restore:
            self.ecoRestoreRequested.emit(status.rule_id)

    def _edit_agent_limit(self, status: AgentStatus) -> None:
        default_limit = int(self.config.get("monitor.agent_limit_mb", 800) or 800)
        current = int(status.alert_mb or 0)
        value, ok = QInputDialog.getInt(
            self,
            "单 Agent 告警阈值",
            f"「{status.name}」占用达到多少 MB 时提醒？\n"
            f"填 0 表示跟随全局默认（{default_limit} MB）",
            current,
            0,
            ALERT_MB_MAX,
            100,
        )
        if ok:
            self._apply_agent_limit(status, int(value))

    def _apply_agent_limit(self, status: AgentStatus, value: int) -> None:
        """写入规则覆盖（rules.json），同步当前行与设置页。"""
        normalized = max(0, min(ALERT_MB_MAX, int(value)))
        if not self.config.update_rule(status.rule_id, {"alert_mb": normalized}):
            self.statusMessage.emit(
                f"阈值未保存：{self.config.last_rule_error or '未知原因'}"
            )
            return
        status.alert_mb = normalized
        token = tk.current()
        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            item = root.child(index)
            if item is None or item.data(0, ROLE_LAYER) != "agent":
                continue
            if str(item.data(0, ROLE_ID) or "") == status.rule_id:
                # 阈值进了 tooltip，清掉旧文本强制重写；样式与勾选不动
                item.setToolTip(1, "")
                self._sync_agent(item, status, token)
                break
        self.agentLimitChanged.emit(status.rule_id, normalized)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column != 0:
            return
        layer = item.data(0, ROLE_LAYER)
        rule_id = item.data(0, ROLE_ID)

        # 半选被点击时 Qt 会切成「不选」，与平台惯例（半选点击 = 全选）相反
        if (
            layer == "agent"
            and self._agent_checks.get(rule_id) == Qt.PartiallyChecked
            and item.checkState(0) != Qt.Checked
        ):
            self._updating = True
            try:
                item.setCheckState(0, Qt.Checked)
            finally:
                self._updating = False

        self._updating = True
        try:
            checked = item.checkState(0) == Qt.Checked
            if layer == "agent":
                for index in range(item.childCount()):
                    child = item.child(index)
                    if child is None or not (child.flags() & Qt.ItemIsUserCheckable):
                        continue
                    child.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
                    pid = child.data(0, ROLE_ID)
                    if isinstance(pid, int):
                        self._pid_checked[pid] = checked
                self._agent_checks[rule_id] = Qt.Checked if checked else Qt.Unchecked
            else:
                pid = item.data(0, ROLE_ID)
                if isinstance(pid, int):
                    self._pid_checked[pid] = checked
                parent = item.parent()
                if parent is not None:
                    self._refresh_check(parent)
        finally:
            self._updating = False
        self._update_scope()

    def _on_expanded(self, item: QTreeWidgetItem) -> None:
        if not self._updating and item.data(0, ROLE_LAYER) == "agent":
            self._expanded.add(item.data(0, ROLE_ID))

    def _on_collapsed(self, item: QTreeWidgetItem) -> None:
        if not self._updating and item.data(0, ROLE_LAYER) == "agent":
            self._expanded.discard(item.data(0, ROLE_ID))

    def _apply_filter(self) -> None:
        text = self.search.text().strip().lower()
        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            agent = root.child(index)
            if agent is None:
                continue
            # 搜索范围包含 Agent 名、厂商、进程名与命令行
            name_hay = str(agent.data(2, ROLE_HAYSTACK) or "").lower()
            name_match = (not text) or (text in name_hay)
            child_match = False
            for child_index in range(agent.childCount()):
                child = agent.child(child_index)
                if child is None:
                    continue
                hay = str(child.data(2, ROLE_HAYSTACK) or "").lower()
                matched = (not text) or name_match or (text in hay)
                child.setHidden(not matched)
                child_match = child_match or matched
            agent.setHidden(bool(text) and not name_match and not child_match)
            if text and child_match and not agent.isExpanded():
                agent.setExpanded(True)

    def _update_scope(self) -> None:
        pids = self._checked_pids()
        self.btn_selected.setEnabled(not self._busy and bool(pids))
        self.btn_selected.setText(
            i18n.tr("清理选中 · {n}", n=len(pids))
            if pids
            else i18n.tr("清理选中")
        )
        if pids:
            selected_mb = sum(
                proc.memory_mb
                for status in self.statuses
                for proc in status.processes
                if proc.pid in pids
            )
            self.btn_selected.setToolTip(
                escape_qt_text(f"已选 {len(pids)} 个进程，预计释放 {_fmt_mb(selected_mb)}"
                "（选中清理不受「跳过小进程」阈值限制）")
            )
        else:
            self.btn_selected.setToolTip("勾选要清理的进程；未勾选时不可用")
        self._update_estimate()

    def _update_estimate(self) -> None:
        """把「预计释放」算给用户看：与一键优化实际执行的口径保持一致。

        一键优化会跳过低于 min_process_memory_mb 的进程，预估也必须跳，
        否则预估永远比实际大，用户会以为清理没生效。
        """
        options = self.config.section("cleanup")
        threshold = int(options.get("min_process_memory_mb", 50) or 0)
        working_set_on = bool(options.get("process_working_set", True))
        cache_on = bool(options.get("system_cache_enabled", True))
        skip_ids = set(self.config.cleanup_skip_ids())

        total_mb, count, skipped = reclaimable_summary(
            self.statuses, skip_ids, threshold, working_set_on,
            self.config.get("cleanup.protected_process_names", []),
        )

        if count:
            text = i18n.tr(
                "预计可释放 {size} · {count} 个进程",
                size=_fmt_mb(total_mb),
                count=count,
            )
        elif working_set_on:
            text = i18n.tr(
                "没有超过 {threshold} MB 的可清理进程", threshold=threshold
            )
        else:
            text = i18n.tr("进程工作集清理已关闭")
        if skipped:
            text += i18n.tr(" · 已跳过 {n} 个 Agent", n=skipped)
        if cache_on:
            text += i18n.tr(" · L2 系统缓存另计（需管理员）")

        self.lbl_estimate.setText(text)
        skip_names = [status.name for status in self.statuses if status.rule_id in skip_ids]
        skip_hint = f"\n已跳过：{'、'.join(skip_names)}。" if skip_names else ""
        self.lbl_estimate.setToolTip(
            escape_qt_text("按当前扫描到的工作集估算，实际释放量以清理后的回读结果为准。\n"
            f"一键优化会跳过小于 {threshold} MB 的进程；工作集清理"
            f"{'开启' if working_set_on else '关闭'}，系统缓存清理"
            f"{'开启' if cache_on else '关闭'}。{skip_hint}\n"
            "L2 需要管理员权限，释放量取决于系统待机缓存，不在这里估值。")
        )

    def refresh_cleanup_estimate(self) -> None:
        """供主窗口在跳过名单变化后立即刷新，不必等下一轮扫描。"""
        self._update_estimate()

    def _checked_pids(self) -> List[int]:
        pids: List[int] = []
        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            agent = root.child(index)
            if agent is None:
                continue
            for child_index in range(agent.childCount()):
                child = agent.child(child_index)
                if child is None:
                    continue
                if child.checkState(0) == Qt.Checked:
                    pid = child.data(0, ROLE_ID)
                    if isinstance(pid, int):
                        pids.append(pid)
        return pids

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _on_cleanup_selected(self) -> None:
        pids = self._checked_pids()
        if pids:
            self.cleanupPids.emit(pids)

    def _cleanup_rule(self, rule_id: str) -> None:
        status = next((item for item in self.statuses if item.rule_id == rule_id), None)
        if status and status.cleanable_pids:
            self.cleanupPids.emit(status.cleanable_pids)

    def focus_agent(self, rule_id: str) -> None:
        root = self.tree.invisibleRootItem()
        for index in range(root.childCount()):
            item = root.child(index)
            if item is not None and item.data(0, ROLE_ID) == rule_id:
                self.tree.setCurrentItem(item)
                item.setExpanded(True)
                self._expanded.add(rule_id)
                self.tree.scrollToItem(item)
                break

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_all.setEnabled(not busy)
        self._update_scope()
