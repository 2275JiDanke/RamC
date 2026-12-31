"""
settings_monitor.py - 设置页「监控与告警」「扫描性能」两张卡

v0.27.0 从 settings.py 拆出的第四块。这两张卡都只「看」运行时状态：
后台扫描频率、告警阈值、未识别进程忽略名单，以及分阶段耗时。
它们与外观、清理策略、规则表之间没有共享状态，边界最清楚。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性与装配方法；
控件属性名与信号契约不变，main_window 里 `settings_page.update_scan_timings(...)`
等调用照旧可用。
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import adaptive, i18n, onboarding
from ..core.config import Config
from ..core.config.rules_store import ALERT_MB_MAX
from ..core.constants import APP_VERSION
from ..core.ignore_rules import parse_entries
from ..core.scanner import ScanTimings
from ..core.self_usage import SelfUsageMeter
from . import adaptive_text
from . import tokens as tk
from .components import Card, SettingRow, Switch, divider
from .ignore_dialog import IgnoreListDialog
from .safe_text import escape_qt_text

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object

# 扫描阶段与界面文案分离：核心层只产出稳定的英文键，中文由 UI 决定。
_SCAN_STAGE_ROWS: Tuple[Tuple[str, str, str], ...] = (
    ("enumerate", "枚举进程", "遍历系统进程，只取 pid / name / ppid"),
    ("cmdline", "读取命令行", "首次读取并缓存；进程存活期间不重复读取"),
    ("match", "规则匹配", "进程名、安装路径与命令行关键字"),
    ("memory", "采集内存", "命中规则后读取工作集、私有提交与 CPU"),
    ("children", "子进程归属", "把应用派生的渲染器、辅助进程并入"),
    ("unmatched", "未识别探测", "每 30 秒重算一次高内存候选，窗口内直接复用"),
    ("summarize", "状态汇总", "聚合、排序并清理已退出进程缓存"),
)


class SettingsMonitorMixin(_PageBase):
    """设置 → 运行 → 监控与告警 / 扫描性能。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    sw_auto_scan: Switch
    sw_silent: Switch
    lbl_unmatched_ignore: QLabel
    lbl_ignore_scope_notice: QLabel
    ignore_scope_notice: QWidget
    btn_manage_unmatched: QPushButton
    btn_restore_unmatched: QPushButton
    btn_ack_ignore_notice: QPushButton
    lbl_scan_total: QLabel
    lbl_scan_meta: QLabel
    lbl_scan_cache: QLabel
    btn_copy_scan: QPushButton
    lbl_adaptive_device: QLabel
    lbl_adaptive_summary: QLabel
    lbl_adaptive_reason: QLabel
    lbl_adaptive_status: QLabel
    btn_adaptive_apply: QPushButton
    btn_adaptive_restore: QPushButton
    adaptiveRequested: Signal
    _adaptive_recommendation: adaptive.Recommendation
    _timing_rows: Dict[str, Tuple[QLabel, QProgressBar, QLabel]]
    _last_timings: Optional[ScanTimings]
    statusMessage: Signal
    scanFilterChanged: Signal

    def _card(self, title: str, desc: str = "", stretch: int = 0) -> Card:
        raise NotImplementedError

    def _switch_row(
        self,
        card: Card,
        title: str,
        key: str,
        desc: str = "",
        on_change: Optional[Callable[[bool], None]] = None,
    ) -> Switch:
        raise NotImplementedError

    def _spin_row(
        self,
        card: Card,
        title: str,
        key: str,
        minimum: Any,
        maximum: Any,
        suffix: str,
        step: float = 1,
        is_float: bool = False,
        description: str = "",
    ) -> None:
        raise NotImplementedError

    # ---- 监控与告警 ----
    def _build_adaptive_defaults_card(self) -> None:
        """自适应默认值（v0.68.0 / AP81）：按本机硬件推荐一组默认值，可一键采用或恢复。"""
        token = tk.current()
        card = self._card(
            "自适应默认",
            i18n.tr(
                "按这台电脑的内存、磁盘类型和供电方式推荐一组更合适的默认值；"
                "不会开启定时清理，也不改你的规则与名单"
            ),
        )
        self.lbl_adaptive_device = QLabel("")
        self.lbl_adaptive_device.setTextFormat(Qt.PlainText)
        self.lbl_adaptive_device.setWordWrap(True)
        self.lbl_adaptive_device.setObjectName("FieldDesc")
        card.body.addWidget(self.lbl_adaptive_device)

        self.lbl_adaptive_summary = QLabel("")
        self.lbl_adaptive_summary.setTextFormat(Qt.PlainText)
        self.lbl_adaptive_summary.setWordWrap(True)
        self.lbl_adaptive_summary.setObjectName("FieldDesc")
        card.body.addWidget(self.lbl_adaptive_summary)

        self.lbl_adaptive_reason = QLabel("")
        self.lbl_adaptive_reason.setTextFormat(Qt.PlainText)
        self.lbl_adaptive_reason.setWordWrap(True)
        self.lbl_adaptive_reason.setObjectName("Hint")
        card.body.addWidget(self.lbl_adaptive_reason)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(token.sp(8))
        self.btn_adaptive_apply = QPushButton(i18n.tr("一键采用推荐"))
        self.btn_adaptive_apply.setObjectName("Primary")
        self.btn_adaptive_apply.setCursor(Qt.PointingHandCursor)
        self.btn_adaptive_apply.clicked.connect(lambda: self.adaptiveRequested.emit("recommended"))
        self.btn_adaptive_restore = QPushButton(i18n.tr("恢复官方默认"))
        self.btn_adaptive_restore.setObjectName("Ghost")
        self.btn_adaptive_restore.setCursor(Qt.PointingHandCursor)
        self.btn_adaptive_restore.setToolTip(
            i18n.tr(
                "把阈值、冷却、扫描间隔、小进程阈值与定时频率恢复为官方默认值；"
                "企业策略接管的项会保持策略值"
            )
        )
        self.btn_adaptive_restore.clicked.connect(lambda: self.adaptiveRequested.emit("factory"))
        actions.addWidget(self.btn_adaptive_apply)
        actions.addWidget(self.btn_adaptive_restore)
        actions.addStretch(1)
        card.body.addLayout(actions)

        self.lbl_adaptive_status = QLabel("")
        self.lbl_adaptive_status.setTextFormat(Qt.PlainText)
        self.lbl_adaptive_status.setWordWrap(True)
        self.lbl_adaptive_status.setObjectName("Hint")
        card.body.addWidget(self.lbl_adaptive_status)
        self._refresh_adaptive_card()

    def refresh_adaptive_state(self) -> None:
        """重新探测（电池状态可能变化）并刷新推荐卡动态文案。"""
        if hasattr(self, "lbl_adaptive_device"):
            self._refresh_adaptive_card()

    def _refresh_adaptive_card(self) -> None:
        rec = adaptive.build_recommendation()
        self._adaptive_recommendation = rec
        self.lbl_adaptive_device.setText(adaptive_text.device_text(rec.profile))
        self.lbl_adaptive_summary.setText(adaptive_text.summary_text(rec))
        self.lbl_adaptive_reason.setText(adaptive_text.reason_text(rec))
        self.lbl_adaptive_status.setText(adaptive_text.state_text(self.config, rec))

    def refresh_own_usage(self, last_scan_ms: Optional[float] = None) -> None:
        """beta0.0.9（AP156）：展示自身 CPU / 内存 / 扫描耗时与预算对照。"""
        label = getattr(self, "lbl_own_usage", None)
        if label is None:
            return
        mem_mb = 0.0
        cpu_pct = 0.0
        meter = getattr(self, "_own_usage_meter", None)
        if meter is None:
            meter = SelfUsageMeter()
            self._own_usage_meter = meter
        sample = meter.sample()
        if sample.ok:
            cpu_pct = float(sample.cpu_pct)
            mem_mb = float(sample.memory_mb)
        if last_scan_ms is not None:
            with contextlib.suppress(TypeError, ValueError):
                self._last_own_scan_ms = max(0.0, float(last_scan_ms))
        cpu_budget = float(self.config.get("monitor.own_cpu_budget_pct", 3.0) or 3.0)
        mem_budget = float(self.config.get("monitor.own_memory_budget_mb", 120) or 120)
        scan_budget = float(self.config.get("monitor.scan_time_budget_ms", 1500) or 1500)
        scan_ms = float(getattr(self, "_last_own_scan_ms", 0.0) or 0.0)
        over = []
        if cpu_pct > cpu_budget:
            over.append(i18n.tr("CPU"))
        if mem_mb > mem_budget:
            over.append(i18n.tr("内存"))
        if scan_ms > 0 and scan_ms > scan_budget:
            over.append(i18n.tr("扫描耗时"))
        status = (
            i18n.tr("已超出预算：{items}", items=i18n.tr("、").join(over))
            if over
            else i18n.tr("在预算内")
        )
        # 占位符不带格式说明（format_spec），这样语言切换后界面树也能按模板反查重译。
        label.setText(
            i18n.tr(
                "自身占用：CPU {cpu} / 预算 {cpu_budget} · 内存 {mem} / 预算 {mem_budget} · 上次扫描 {scan} / 预算 {scan_budget} · {status}",
                cpu=f"{cpu_pct:.1f}%",
                cpu_budget=f"{cpu_budget:.1f}%",
                mem=f"{mem_mb:.0f} MB",
                mem_budget=f"{mem_budget:.0f} MB",
                scan=f"{scan_ms:.0f} ms",
                scan_budget=f"{scan_budget:.0f} ms",
                status=status,
            )
        )

    def _build_monitor(self) -> None:
        self._build_adaptive_defaults_card()
        card = self._card("监控与告警", "后台扫描频率与冗余内存提醒")
        self.sw_auto_scan = self._switch_row(
            card,
            "启用自动扫描",
            "monitor.auto_scan",
            "关闭后仅在点击刷新时扫描，后台开销最低",
        )
        self.sw_low_spec = self._switch_row(
            card,
            "低配 / 省电模式",
            "monitor.low_spec_mode",
            "降低扫描频率（至少 15 秒一次），暂停高成本趋势分析与可视化刷新，并减少界面动画；核心守护、手动清理与告警仍可用",
        )
        self._spin_row(
            card,
            "自身 CPU 预算",
            "monitor.own_cpu_budget_pct",
            0.2,
            50.0,
            " %",
            0.1,
            is_float=True,
            description="设置页与诊断用于展示本程序目标占用；超出时自动降级非核心刷新",
        )
        self._spin_row(
            card,
            "自身内存预算",
            "monitor.own_memory_budget_mb",
            30,
            2048,
            " MB",
            10,
            description="本程序自身常驻内存的目标上限，仅本机展示与诊断，不上传",
        )
        self._spin_row(
            card,
            "单次扫描耗时预算",
            "monitor.scan_time_budget_ms",
            100,
            10000,
            " ms",
            100,
            description="扫描耗时超过该预算时，诊断与状态栏会标出，便于定位卡顿",
        )
        self.lbl_own_usage = QLabel("")
        self.lbl_own_usage.setTextFormat(Qt.PlainText)
        self.lbl_own_usage.setWordWrap(True)
        self.lbl_own_usage.setObjectName("Hint")
        card.body.addWidget(self.lbl_own_usage)
        self.refresh_own_usage()
        self._spin_row(
            card,
            "多久检查一次",
            "monitor.scan_interval_sec",
            2,
            120,
            " 秒",
            1,
            description="扫描间隔（旧字段 monitor.scan_interval_sec）：检查越频繁越及时，但扫描本身也占一点 CPU",
        )
        self._switch_row(
            card,
            "记录内存趋势",
            "monitor.trend_enabled",
            "按分钟把系统与各受管应用的内存占用写进本地 trend.db，控制台可看 1 小时 / 24 小时 / 7 天堆叠曲线并识别「只涨不落」；只存本机、不上传，关闭后已有曲线仍可查看",
        )
        self._spin_row(card, "趋势保留天数", "monitor.trend_retention_days", 7, 30, " 天", 1)
        self._switch_row(
            card,
            "单个应用超限提醒",
            "monitor.agent_limit_enabled",
            "任一受管应用占用超过自己的限值就弹窗，不看 CPU 是否空闲；在控制台右键该应用，或到规则对话框 / 规则表「限值 MB」列都能改，关掉下方「受管应用闲置内存提醒」不影响这里的超限提醒",
        )
        self._spin_row(
            card,
            "单个应用最多用多少",
            "monitor.agent_limit_mb",
            100,
            ALERT_MB_MAX,
            " MB",
            100,
            description="单个应用限值（旧字段 monitor.agent_limit_mb）",
        )
        self._spin_row(
            card, "限值提醒冷却", "monitor.agent_limit_cooldown_sec", 60, 86400, " 秒", 60
        )
        self._switch_row(
            card,
            "超限自动回收",
            "monitor.agent_limit_auto_clean",
            "超过限值时顺手回收该应用的闲置工作集；可能打断正在跑的任务，默认关闭",
        )
        self._switch_row(
            card,
            "受管应用闲置内存提醒",
            "monitor.alert_enabled",
            "当受管应用内存高但 CPU 空闲时弹出右下角提醒",
        )
        self._spin_row(
            card,
            "系统内存用到多少时提醒我",
            "monitor.alert_threshold_mb",
            100,
            ALERT_MB_MAX,
            " MB",
            100,
            description="冗余判定阈值（旧字段 monitor.alert_threshold_mb）：受管应用闲置内存超过此值才提醒",
        )
        self._spin_row(card, "提醒冷却时间", "monitor.alert_cooldown_sec", 10, 3600, " 秒", 10)
        self._spin_row(
            card,
            "空闲 CPU 上限",
            "monitor.alert_idle_cpu_max",
            0.0,
            50.0,
            " %",
            0.5,
            is_float=True,
        )
        self._spin_row(card, "持续空闲多久才提醒", "monitor.alert_sustain_sec", 0, 3600, " 秒", 10)
        self._spin_row(card, "提醒卡停留时长", "monitor.alert_dwell_sec", 5, 120, " 秒", 1)
        self._switch_row(card, "系统整体内存告警", "monitor.system_alert_enabled")
        self._spin_row(
            card,
            "整机内存用到多少时提醒我（百分比）",
            "monitor.system_alert_threshold_pct",
            50,
            99,
            " %",
            description="系统内存告警阈值（旧字段 monitor.system_alert_threshold_pct）",
        )
        self.sw_baseline_alert = self._switch_row(
            card,
            "时段基线异常提醒",
            "monitor.baseline_alert_enabled",
            "用本地趋势库学习每个受管应用每天各小时段的常态；至少积累 3 天历史后，"
            "只有占用同时达到基线的 1.5 倍且高出 150 MB 才提醒。可随时关闭，不影响其他告警",
        )
        self._spin_row(card, "基线异常冷却", "monitor.baseline_cooldown_sec", 60, 86400, " 秒", 60)
        self.sw_silent = self._switch_row(
            card,
            "静默模式（只清不弹）",
            "monitor.silent_mode",
            "限值超限的自动回收与扫描照常进行，但不弹告警卡、不发系统内存提示；"
            "被压下的提醒会汇总到状态条。也可从托盘菜单切换",
        )
        self._build_unmatched_ignore_row(card)
        mapping = QLabel(onboarding.threshold_mapping_text())
        mapping.setObjectName("Hint")
        mapping.setTextFormat(Qt.PlainText)
        mapping.setWordWrap(True)
        mapping.setToolTip(
            i18n.tr("界面用日常语言描述四项阈值；配置文件仍沿用括号里的旧字段，行为不变")
        )
        card.body.addWidget(mapping)

    def sync_silent(self, enabled: bool) -> None:
        """托盘切换静默模式后同步设置页开关（不反向触发写盘）。"""
        switch = getattr(self, "sw_silent", None)
        if switch is not None and switch.isChecked() != enabled:
            switch.blockSignals(True)
            switch.setChecked(enabled)
            switch.blockSignals(False)

    def _build_unmatched_ignore_row(self, card: Card) -> None:
        """未识别进程忽略名单：控制台点「忽略」后在这里统一恢复。"""
        token = tk.current()
        notice = QWidget()
        notice_row = QHBoxLayout(notice)
        notice_row.setContentsMargins(0, 0, 0, 0)
        notice_row.setSpacing(token.sp(10))
        self.lbl_ignore_scope_notice = QLabel(
            "旧忽略名单已按「进程名」迁移；只隐藏某个路径时，点「管理…」改成路径级。"
        )
        self.lbl_ignore_scope_notice.setObjectName("Hint")
        self.lbl_ignore_scope_notice.setWordWrap(True)
        self.lbl_ignore_scope_notice.setStyleSheet(
            f"font-size: {token.sp(12)}px; color: {token.text_dim};"
        )
        notice_row.addWidget(self.lbl_ignore_scope_notice, 1)
        self.btn_ack_ignore_notice = QPushButton("知道了")
        self.btn_ack_ignore_notice.setObjectName("Ghost")
        self.btn_ack_ignore_notice.setCursor(Qt.PointingHandCursor)
        self.btn_ack_ignore_notice.clicked.connect(self._ack_ignore_scope_notice)
        notice_row.addWidget(self.btn_ack_ignore_notice)
        self.ignore_scope_notice = notice
        card.body.addWidget(notice)
        self.refresh_ignore_scope_notice()

        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(10))
        self.lbl_unmatched_ignore = QLabel()
        self.lbl_unmatched_ignore.setObjectName("Hint")
        self.lbl_unmatched_ignore.setTextFormat(Qt.PlainText)
        self.lbl_unmatched_ignore.setMaximumWidth(token.sp(280))
        row.addWidget(self.lbl_unmatched_ignore)
        self.btn_manage_unmatched = QPushButton("管理…")
        self.btn_manage_unmatched.setObjectName("Ghost")
        self.btn_manage_unmatched.setCursor(Qt.PointingHandCursor)
        self.btn_manage_unmatched.setToolTip(
            "查看、添加或移除某个进程名 / 路径 / 命令行关键字；也可导出成模板发给同事"
        )
        self.btn_manage_unmatched.clicked.connect(self._manage_unmatched_ignore)
        row.addWidget(self.btn_manage_unmatched)
        self.btn_restore_unmatched = QPushButton("全部恢复")
        self.btn_restore_unmatched.setObjectName("Ghost")
        self.btn_restore_unmatched.setCursor(Qt.PointingHandCursor)
        self.btn_restore_unmatched.setToolTip("清空忽略名单，让这些进程重新出现在控制台")
        self.btn_restore_unmatched.clicked.connect(self._restore_unmatched_ignore)
        row.addWidget(self.btn_restore_unmatched)
        card.body.addWidget(
            SettingRow(
                "未识别进程忽略名单",
                "控制台「忽略」默认只忽略当前路径，不影响同名程序；也可按进程名或命令行关键字忽略",
                wrap,
            )
        )
        self.refresh_unmatched_ignore()

    def refresh_unmatched_ignore(self) -> None:
        rules = parse_entries(self.config.get("monitor.unmatched_ignore", []))
        if rules:
            labels = [rule.label for rule in rules]
            preview = i18n.join_list(labels[:2]) + ("…" if len(labels) > 2 else "")
            self.lbl_unmatched_ignore.setText(
                i18n.tr("{n} 个：{preview}", n=len(rules), preview=preview)
            )
            self.lbl_unmatched_ignore.setToolTip(
                escape_qt_text("已忽略：\n" + "\n".join(f"· {rule.label}" for rule in rules))
            )
        else:
            self.lbl_unmatched_ignore.setText(i18n.tr("当前没有忽略任何进程"))
            self.lbl_unmatched_ignore.setToolTip("")
        self.btn_restore_unmatched.setEnabled(bool(rules))
        self.btn_manage_unmatched.setEnabled(True)

    def refresh_ignore_scope_notice(self) -> None:
        """只在旧配置真正发生迁移时显示提示；用户点过「知道了」就永久收起。"""
        pending = bool(self.config.get("monitor.ignore_scope_notice", False))
        self.ignore_scope_notice.setVisible(pending)

    def _ack_ignore_scope_notice(self) -> None:
        if not self.config.set("monitor.ignore_scope_notice", False):
            if self.config.is_managed("monitor.ignore_scope_notice"):
                self._warn_policy_blocked("monitor.ignore_scope_notice")
            else:
                self._warn_save_failed("忽略名单迁移说明")
            return
        self.ignore_scope_notice.setVisible(False)
        self.statusMessage.emit(i18n.tr("已确认忽略名单迁移说明"))

    def _manage_unmatched_ignore(self) -> None:
        dialog = IgnoreListDialog(list(self.config.get("monitor.unmatched_ignore", [])), self)
        dialog.entriesChanged.connect(self._apply_unmatched_entries)
        dialog.exec()

    def _apply_unmatched_entries(self, entries: List[str]) -> bool:
        if not self.config.set("monitor.unmatched_ignore", list(entries)):
            self.refresh_unmatched_ignore()
            if self.config.is_managed("monitor.unmatched_ignore"):
                self._warn_policy_blocked("monitor.unmatched_ignore")
            else:
                self._warn_save_failed("忽略名单")
            return False
        self.refresh_unmatched_ignore()
        self.scanFilterChanged.emit()
        self.statusMessage.emit(i18n.tr("忽略名单已更新：{n} 条", n=len(entries)))
        return True

    def _restore_unmatched_ignore(self) -> bool:
        if not self.config.set("monitor.unmatched_ignore", []):
            self.refresh_unmatched_ignore()
            if self.config.is_managed("monitor.unmatched_ignore"):
                self._warn_policy_blocked("monitor.unmatched_ignore")
            else:
                self._warn_save_failed("忽略名单")
            return False
        self.refresh_unmatched_ignore()
        self.scanFilterChanged.emit()
        self.statusMessage.emit(i18n.tr("已恢复全部未识别进程，下一轮扫描会重新出现"))
        return True

    # ---- 扫描性能 ----
    def _build_scan_performance(self) -> None:
        """分阶段耗时诊断：把「扫描慢」拆成可定位的数字，而不是一个总数。"""
        token = tk.current()
        card = self._card("扫描性能", "最近一轮扫描的分阶段耗时，用来定位卡顿与验证优化")

        summary = QWidget()
        row = QVBoxLayout(summary)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(6))

        column = QVBoxLayout()
        column.setSpacing(token.sp(2))
        self.lbl_scan_total = QLabel("等待首次扫描")
        self.lbl_scan_total.setTextFormat(Qt.PlainText)
        self.lbl_scan_total.setObjectName("StatValue")
        self.lbl_scan_total.setWordWrap(True)
        column.addWidget(self.lbl_scan_total)
        self.lbl_scan_meta = QLabel("扫描完成后显示进程数与归属进程数")
        self.lbl_scan_meta.setTextFormat(Qt.PlainText)
        self.lbl_scan_meta.setObjectName("Hint")
        self.lbl_scan_meta.setWordWrap(True)
        column.addWidget(self.lbl_scan_meta)
        self.lbl_scan_cache = QLabel("命令行缓存：等待首轮扫描")
        self.lbl_scan_cache.setTextFormat(Qt.PlainText)
        self.lbl_scan_cache.setObjectName("Hint")
        self.lbl_scan_cache.setWordWrap(True)
        self.lbl_scan_cache.setToolTip(
            "缓存按进程记录命令行，命中即免读；死进程、连续 12 轮未命中或超过 2000 条会被淘汰"
        )
        column.addWidget(self.lbl_scan_cache)
        row.addLayout(column)

        self.btn_copy_scan = QPushButton("复制诊断")
        self.btn_copy_scan.setObjectName("Ghost")
        self.btn_copy_scan.setCursor(Qt.PointingHandCursor)
        self.btn_copy_scan.setToolTip("复制当前分阶段耗时，便于反馈或对比优化前后")
        self.btn_copy_scan.clicked.connect(self._copy_scan_timings)
        self.btn_copy_scan.setEnabled(False)
        row.addWidget(self.btn_copy_scan, 0, Qt.AlignLeft | Qt.AlignVCenter)
        card.body.addWidget(summary)
        card.body.addWidget(divider())

        for key, label_text, description in _SCAN_STAGE_ROWS:
            line = QWidget()
            line_row = QHBoxLayout(line)
            line_row.setContentsMargins(0, token.sp(2), 0, token.sp(2))
            line_row.setSpacing(token.sp(10))

            label = QLabel(label_text)
            label.setTextFormat(Qt.PlainText)
            label.setObjectName("FieldLabel")
            label.setFixedWidth(token.sp(88))
            line_row.addWidget(label)

            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(token.sp(6))
            bar.setToolTip(escape_qt_text(description))
            line_row.addWidget(bar, 1)

            value = QLabel("—")
            value.setObjectName("Mono")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setFixedWidth(token.sp(122))
            line_row.addWidget(value)

            self._timing_rows[key] = (label, bar, value)
            card.body.addWidget(line)

        hint = QLabel(
            "首轮要为存活进程建立命令行缓存，通常比后续扫描慢；"
            "未识别探测每 30 秒重算一次，窗口内显示「复用」不是 0 开销。"
        )
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        card.body.addWidget(hint)

    def update_scan_timings(self, timings: Optional[ScanTimings]) -> None:
        """接收后台扫描的耗时快照；没有数据时保留占位文案。"""
        if timings is None:
            return
        self._last_timings = timings
        self.btn_copy_scan.setEnabled(True)
        self.lbl_scan_total.setText(self._fmt_ms(timings.total_ms))
        self.lbl_scan_meta.setText(
            i18n.tr(
                "{proc} 个候选进程 · {matched} 个归属进程 · {rules} 条规则 · {running} 个运行中",
                proc=timings.processes,
                matched=timings.matched_processes,
                rules=timings.rules,
                running=timings.running_agents,
            )
        )
        self._update_scan_cache(timings)
        total = max(float(timings.total_ms), 0.0)
        stages = dict(timings.stages())
        for key, _label, description in _SCAN_STAGE_ROWS:
            row = self._timing_rows.get(key)
            if row is None:
                continue
            _title, bar, value = row
            elapsed = max(float(stages.get(key, 0.0)), 0.0)
            if key == "unmatched" and timings.unmatched_reused:
                bar.setValue(0)
                value.setText(i18n.tr("复用 · 0 ms"))
                value.setToolTip("本轮未识别探测未执行，直接复用上一轮结果")
                _title.setToolTip(escape_qt_text(description + "\n本轮：复用缓存"))
                continue
            share = elapsed / total if total > 0 else 0.0
            bar.setValue(max(0, min(1000, int(round(share * 1000)))))
            value.setText(
                i18n.tr("{ms} · {share}%", ms=self._fmt_ms(elapsed), share=f"{share * 100:.0f}")
            )
            value.setToolTip(
                escape_qt_text(
                    i18n.tr(description)
                    + "\n"
                    + i18n.tr(
                        "本轮：{ms}，占 {share}%",
                        ms=self._fmt_ms(elapsed),
                        share=f"{share * 100:.1f}",
                    )
                )
            )
            _title.setToolTip(escape_qt_text(description))

    def _update_scan_cache(self, timings: ScanTimings) -> None:
        """缓存状态单独一行：条数接近上限、淘汰量突然增大都是异常信号。"""
        entries = int(timings.cache_entries)
        removed = int(timings.cache_removed)
        limit = int(timings.cache_max or 2000)
        ratio = entries / limit if limit > 0 else 0.0
        text = i18n.tr("命令行缓存：{entries} / {limit} 条", entries=entries, limit=limit)
        if removed:
            text += i18n.tr(" · 本轮淘汰 {n} 条", n=removed)
        self.lbl_scan_cache.setText(text)
        self.lbl_scan_cache.setToolTip(
            escape_qt_text(
                i18n.tr(
                    "当前缓存 {entries} 条（上限 {limit}，占用 {ratio}%）；本轮淘汰 {removed} 条。\n"
                    "淘汰来源：进程已退出 / 连续 12 轮未命中 / 超过上限按最旧代次压缩。",
                    entries=entries,
                    limit=limit,
                    ratio=f"{ratio * 100:.0f}",
                    removed=removed,
                )
            )
        )

    @staticmethod
    def _fmt_ms(ms: float) -> str:
        value = max(float(ms), 0.0)
        if value < 0.1:
            return "<0.1 ms"
        if value < 100:
            return f"{value:.1f} ms"
        return f"{value:.0f} ms"

    def _copy_scan_timings(self) -> None:
        timings = self._last_timings
        if timings is None:
            return
        stages = dict(timings.stages())
        lines = [
            f"RamC {APP_VERSION} 扫描诊断",
            f"总耗时：{self._fmt_ms(timings.total_ms)}",
            f"进程：{timings.processes} · 归属：{timings.matched_processes} · "
            f"规则：{timings.rules} · 运行中：{timings.running_agents}",
            f"命令行缓存：{timings.cache_entries} / {timings.cache_max} 条"
            f"（本轮淘汰 {timings.cache_removed} 条）",
            "",
        ]
        for key, label, _description in _SCAN_STAGE_ROWS:
            elapsed = float(stages.get(key, 0.0))
            if key == "unmatched" and timings.unmatched_reused:
                lines.append(f"{label}：复用上一轮（0 ms）")
            else:
                share = elapsed / timings.total_ms * 100 if timings.total_ms > 0 else 0
                lines.append(f"{label}：{self._fmt_ms(elapsed)}（{share:.1f}%）")
        QApplication.clipboard().setText("\n".join(lines))
        self.statusMessage.emit(i18n.tr("扫描诊断已复制到剪贴板"))
