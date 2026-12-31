"""alert_manager.py - 冗余内存告警的判定、冷却与弹窗生命周期。

为什么单独一层：
  旧版把「冷却字典 + 弹窗列表 + 系统级告警时间戳 + 三个回调」全塞在 MainWindow，
  它既是窗口又是告警调度器。抽出来之后：
    - 判定与冷却可以脱离窗口测试；
    - 弹窗的创建/销毁只在这一处，不会出现「关掉了还留在列表里」；
    - 窗口只关心两个信号：要清理谁、要打开哪个 Agent。
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication

try:  # 判定 C++ 对象是否已销毁，避免访问已释放的弹窗
    from shiboken6 import isValid as _is_valid
except Exception:  # noqa: BLE001

    def _is_valid(_obj) -> bool:  # type: ignore[misc]
        return True


from ..core import i18n, memory, scene_policy, time_policy
from ..core.baseline import BaselineAnomaly, BaselineTracker
from ..core.config import Config
from ..core.config.schema import DEFAULTS
from ..core.memory import MemorySnapshot
from ..core.presence import Presence
from ..core.presence import avoid_reason as scene_avoid_reason
from ..core.scanner import AgentStatus
from ..core.workload import WorkloadSample
from .components import AlertPopup

# 同屏最多显示几张卡：再多就会盖住内容，也没人真的一条条点
MAX_POPUPS = 3


class AlertManager(QObject):
    cleanRequested = Signal(str)  # rule_id：请求清理该 Agent 的可清理进程
    openRequested = Signal(str)  # rule_id：请求在控制台定位该 Agent
    systemWarning = Signal(str)  # 系统整体内存过高的提示语
    muteChanged = Signal(int)  # 本会话静音的 Agent 数：托盘据此启用「恢复提醒」
    stateChanged = Signal()  # 暂停监控 / 静默模式 / 稍后提醒发生变化
    suppressed = Signal(int)  # 静默模式下被压下的提醒条数
    snoozed = Signal(str, int)  # rule_id, 秒数
    avoided = Signal(str)  # 场景避让原因（全屏 / 演示 / 会议）
    alertShown = Signal(str, str, str, str)  # rule_id, 标题, 正文, 级别（供通知中心留档）

    def __init__(self, config: Config, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self._last_alert: Dict[str, float] = {}
        self._alerts: List[AlertPopup] = []
        self._system_alert_ts = 0.0
        self._screen = None
        # 主窗口注入的同步清理回调：返回是否真正提交了清理；没有注入时退回旧信号
        self.clean_handler: Optional[Callable[[str], bool]] = None
        # beta0.0.3：守护目标在守护启用期间跳过自动回收/自动清理（手动清理除外）
        self.guard_protected_ids_provider: Optional[Callable[[], set[str]]] = None
        # 只在本进程内生效：重启即恢复，避免把「这次先不清」变成永久的静音
        self._muted: Dict[str, str] = {}  # rule_id -> 显示名，供控制台提示用
        # 稍后提醒：只在本次运行内有效，rule_id -> 截止时间戳
        self._snoozed_until: Dict[str, float] = {}
        self._suppressed_count = 0
        # 场景感知（v0.48.0）：由主窗口注入「当前场景」读取器，
        # 不在告警层自己探 Win32——同一轮扫描里主窗口只探一次，避免多处口径不一。
        self.presence_provider: Optional[Callable[[], Presence]] = None
        # beta0.0.9（AP154）：负载快照提供器，活跃编译 / 渲染 / 游戏时跳过自动回收
        self.workload_provider: Optional[Callable[[], WorkloadSample]] = None
        # 场景期间一轮扫描最多记一次，用于「避让了多久」与提示节流
        self._avoided_rounds = 0
        self._avoided_last_pending = 0
        self._last_avoided_at = 0.0
        # v0.68.0（AP82）：前台生成中被标记的 Agent（只标记、不自动清理）
        self._generating_ids: set[str] = set()
        # v0.68.0（AP80）：按 Agent × 时段学习本地基线；主窗口在建好 TrendStore 后注入
        self.baseline_tracker: Optional[BaselineTracker] = None

    def attach_trend_store(self, store: object) -> None:
        """注入本地趋势库；缺失或关闭趋势记录时基线检测自动退化为不告警。"""
        self.baseline_tracker = BaselineTracker(store)

    # ---------- 暂停 / 静默 / 稍后提醒 ----------
    def paused_until(self) -> float:
        try:
            return float(self.config.get("meta.monitor_paused_until", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def is_paused(self, now: Optional[float] = None) -> bool:
        return self.paused_until() > (time.time() if now is None else now)

    def pause_remaining_sec(self, now: Optional[float] = None) -> int:
        current = time.time() if now is None else now
        return max(0, int(round(self.paused_until() - current)))

    def pause_minutes(self, minutes: int = 60) -> bool:
        """暂停监控 N 分钟；写进 meta 以便重启后仍尊重这次选择。"""
        minutes = max(1, int(minutes))
        ok = bool(self.config.set("meta.monitor_paused_until", time.time() + minutes * 60.0))
        if ok:
            self.stateChanged.emit()
        return ok

    def resume(self) -> bool:
        ok = bool(self.config.set("meta.monitor_paused_until", 0.0))
        if ok:
            self.stateChanged.emit()
        return ok

    def is_silent(self) -> bool:
        return bool(self.config.get("monitor.silent_mode", False))

    def set_silent(self, enabled: bool) -> bool:
        ok = bool(self.config.set("monitor.silent_mode", bool(enabled)))
        if not ok:
            return False
        if not enabled:
            self._suppressed_count = 0
        self.stateChanged.emit()
        return True

    @property
    def suppressed_count(self) -> int:
        return self._suppressed_count

    def snooze_remaining_sec(self, rule_id: str, now: Optional[float] = None) -> int:
        current = time.time() if now is None else now
        return max(0, int(round(self._snoozed_until.get(rule_id, 0.0) - current)))

    def is_snoozed(self, rule_id: str, now: Optional[float] = None) -> bool:
        return self.snooze_remaining_sec(rule_id, now) > 0

    def snooze(self, rule_id: str, seconds: int = 600) -> int:
        """稍后提醒：seconds 秒内不再为该 Agent 弹卡，也不执行自动回收。"""
        seconds = max(1, int(seconds))
        self._snoozed_until[rule_id] = time.time() + seconds
        for popup in self._alerts:
            if _is_valid(popup) and popup._rule_id == rule_id:
                popup.close()
        self._prune()
        self._restack()
        self.snoozed.emit(rule_id, seconds)
        self.stateChanged.emit()
        return seconds

    def _count_suppressed(self) -> None:
        self._suppressed_count += 1
        self.suppressed.emit(self._suppressed_count)

    # ---------- 场景避让 ----------
    def current_scene(self) -> Optional[Presence]:
        provider = self.presence_provider
        if provider is None:
            return None
        try:
            return provider()
        except Exception:  # noqa: BLE001 - 场景探测失败不能让告警通道停摆
            return None

    def avoid_reason(self) -> str:
        """当前是否需要因为场景压住告警；不需要时返回空串。"""
        scene = scene_avoid_reason(self.config, self.current_scene())
        if scene:
            return scene
        try:
            reason = time_policy.pause_reason(self.config)
        except Exception:  # noqa: BLE001 - 时段读取异常不能阻断告警通道
            reason = ""
        return i18n.tr(time_policy.reason_label(reason)) if reason else ""

    def _workload_busy_reason(self) -> str:
        """负载感知：返回跳过自动回收的原因；无信号或未启用时为空串。"""
        provider = self.workload_provider
        if provider is None:
            return ""
        try:
            sample = provider()
        except Exception:  # noqa: BLE001 - 探测异常按信号缺失 fail-closed
            return "workload_unavailable"
        if not isinstance(sample, WorkloadSample):
            return ""
        if sample.failed:
            return "workload_unavailable"
        if sample.system_busy:
            return sample.busy_reason()
        return ""

    @property
    def avoided_rounds(self) -> int:
        return self._avoided_rounds

    def _note_avoided(self, reason: str, now: float, pending: int) -> None:
        """记一次避让。提示按 60 秒节流：场景可能持续几小时，不能每轮扫都弹。

        这里只是「不打扰」，不缓存被压住的卡片——场景结束后补弹一堆过期告警
        比不弹更烦人，用户真要知道可以直接看控制台。
        """
        self._avoided_rounds += 1
        self._avoided_last_pending = pending
        if now - self._last_avoided_at < 60.0:
            return
        self._last_avoided_at = now
        self.avoided.emit(reason)

    def _count_would_alert(self, statuses: List[AgentStatus]) -> int:
        """场景期间本来会弹几张卡：只用于日志，说明「确实压住了东西」。"""
        limit_on = bool(self.config.get("monitor.agent_limit_enabled", True))
        default_limit = float(self.config.get("monitor.agent_limit_mb", 800) or 0)
        idle_on = bool(self.config.get("monitor.alert_enabled", True))
        threshold = float(self.config.get("monitor.alert_threshold_mb", 800) or 800)
        idle_cpu = float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0)
        sustain = float(self.config.get("monitor.alert_sustain_sec", 60) or 0)
        count = 0
        for status in statuses:
            if status.rule_id in self._muted or self.is_snoozed(status.rule_id):
                continue
            if (
                limit_on
                and status.is_over_limit(default_limit)
                or idle_on
                and status.is_redundant(threshold, idle_cpu, sustain)
            ):
                count += 1
        if (
            self.config.get("monitor.baseline_alert_enabled", True)
            and self.baseline_tracker is not None
        ):
            try:
                for anomaly in self.baseline_tracker.check_statuses(statuses):
                    if anomaly.rule_id in self._muted or self.is_snoozed(anomaly.rule_id):
                        continue
                    count += 1
            except Exception:  # noqa: BLE001 - 仅用于避让计数，失败不影响主流程
                pass
        return count

    # ---------- 判定 ----------
    def check(self, statuses: List[AgentStatus], snapshot: MemorySnapshot) -> None:
        now = time.time()
        self._prune()
        # v0.68.0（AP82）：前台 Agent 生成中只标记不清理；即使暂停 / 场景避让，
        # 也先把标记刷新到本轮状态，控制台行与设置页可视化能看到同一口径。
        idle_cpu_max = float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0)
        presence = self.presence_provider() if self.presence_provider is not None else None
        self._generating_ids = scene_policy.apply_generating_marks(statuses, presence, idle_cpu_max)
        if self.is_paused(now):
            return
        # 全屏 / 演示 / 会议：整体压住告警与自动回收。自动回收会打断正在跑的应用，
        # 所以这里连「限值自动清理」也一起跳过；手动点「立即回收」不经过这里。
        scene_reason = self.avoid_reason()
        if scene_reason:
            self._note_avoided(scene_reason, now, self._count_would_alert(statuses))
            return
        silent = self.is_silent()
        workload_busy = self._workload_busy_reason()
        cooldown = int(self.config.get("monitor.alert_cooldown_sec", 120) or 120)
        # v0.37.0：单个应用限值单独一套冷却。高占用的 Agent 会长时间在线，
        # 跟着 120 秒的「冗余」冷却走会反复弹卡，默认放宽到 15 分钟。
        limit_on = bool(self.config.get("monitor.agent_limit_enabled", True))
        default_limit = float(self.config.get("monitor.agent_limit_mb", 800) or 0)
        limit_cooldown = int(self.config.get("monitor.agent_limit_cooldown_sec", 900) or 900)
        auto_clean = bool(self.config.get("monitor.agent_limit_auto_clean", False))
        elevated = bool(memory.is_admin())
        if elevated:
            # 提权实例只采用企业策略明确管理的自动清离开关，忽略用户配置。
            auto_clean = auto_clean and self.config.is_managed("monitor.agent_limit_auto_clean")
            if not self.config.is_managed("monitor.agent_limit_mb"):
                default_limit = float(DEFAULTS["monitor"]["agent_limit_mb"])
            if not self.config.is_managed("monitor.agent_limit_enabled"):
                limit_on = bool(DEFAULTS["monitor"]["agent_limit_enabled"])
            if not self.config.is_managed("monitor.agent_limit_cooldown_sec"):
                limit_cooldown = int(DEFAULTS["monitor"]["agent_limit_cooldown_sec"])
        if workload_busy and bool(self.config.get("guard.workload_aware", True)):
            auto_clean = False

        self._prune()

        # 两条提醒通道彼此独立：设置页里「单个应用限值提醒」与「Agent 冗余内存提醒」
        # 是两个开关，关掉后者不能连带把限值提醒也静默掉。
        # 限值只看内存有没有过线，不看 CPU 是否空闲——旧的 is_redundant 要求
        # 「超阈值 + CPU≤5% + 空闲≥60s」三条同时成立，正在干活的 Agent 永远等不到。
        limit_fired: set[str] = set()
        idle_fired: set[str] = set()
        guard_protected = self._guard_protected_ids()
        if limit_on:
            for status in statuses:
                if status.rule_id in self._muted or self.is_snoozed(status.rule_id, now):
                    continue
                if status.rule_id in guard_protected:
                    continue
                if not status.is_over_limit(default_limit):
                    continue
                limit_fired.add(status.rule_id)
                key = f"{status.rule_id}|limit"
                if now - self._last_alert.get(key, 0.0) < limit_cooldown:
                    continue
                if auto_clean:
                    if status.rule_id in self._generating_ids:
                        # 前台 Agent 正在生成：只标记不清理，不消耗清理冷却外的记账；
                        # 仍按限值冷却提醒一次，卡片文案保持普通超限（未宣称已回收）。
                        if now - self._last_alert.get(key, 0.0) >= limit_cooldown:
                            self._last_alert[key] = now
                            if silent:
                                self._count_suppressed()
                            elif not self._has_visible_popup(status.rule_id):
                                self._show(
                                    status,
                                    reason="limit",
                                    limit_mb=status.limit_mb(default_limit),
                                    auto_cleaned=False,
                                )
                        continue
                    cleaned = self._try_request_clean(status.rule_id)
                    if cleaned:
                        # 真正提交成功才写冷却并宣称已清理
                        self._last_alert[key] = now
                        if silent:
                            self._count_suppressed()
                        else:
                            self._show(
                                status,
                                reason="limit",
                                limit_mb=status.limit_mb(default_limit),
                                auto_cleaned=True,
                            )
                    else:
                        # 未提交（清理忙 / 无可清理进程）：不写冷却，下次扫描重试；
                        # 同一 Agent 失败卡还开着时不重复堆叠
                        if silent:
                            if (
                                now - self._last_alert.get(key + "|silent_fail", 0.0)
                                >= limit_cooldown
                            ):
                                self._last_alert[key + "|silent_fail"] = now
                                self._count_suppressed()
                        elif not self._has_visible_popup(status.rule_id):
                            self._show(
                                status,
                                reason="limit",
                                limit_mb=status.limit_mb(default_limit),
                                auto_cleaned=False,
                            )
                else:
                    self._last_alert[key] = now
                    if silent:
                        self._count_suppressed()
                    else:
                        self._show(
                            status,
                            reason="limit",
                            limit_mb=status.limit_mb(default_limit),
                            auto_cleaned=False,
                        )

        if self.config.get("monitor.alert_enabled", True):
            threshold = float(self.config.get("monitor.alert_threshold_mb", 800) or 800)
            idle_cpu = float(self.config.get("monitor.alert_idle_cpu_max", 5.0) or 0.0)
            sustain = float(self.config.get("monitor.alert_sustain_sec", 60) or 0)
            for status in statuses:
                if status.rule_id in self._muted or self.is_snoozed(status.rule_id, now):
                    continue
                if status.rule_id in guard_protected:
                    continue
                # 已经过线的 Agent 由限值通道负责（即使处于限值冷却期），
                # 不再用空闲路径重复弹卡，避免同一条 Agent 一次弹两张
                if status.rule_id in limit_fired:
                    continue
                if not status.is_redundant(threshold, idle_cpu, sustain):
                    continue
                idle_fired.add(status.rule_id)
                key = f"{status.rule_id}|idle"
                if now - self._last_alert.get(key, 0.0) < cooldown:
                    continue
                self._last_alert[key] = now
                if silent:
                    self._count_suppressed()
                else:
                    self._show(status, reason="idle", limit_mb=status.limit_mb(default_limit))

        # beta0.0.4：提权实例不采用用户 rules.json 的 auto_trim 自动清理。
        # beta0.0.9（AP154）：活跃编译 / 渲染 / 游戏或负载信号缺失时跳过 L1 自动回收。
        auto_trim_blocked = bool(
            workload_busy and bool(self.config.get("guard.workload_aware", True))
        )
        for status in statuses if not elevated and not auto_trim_blocked else []:
            if not bool(getattr(status, "auto_trim", False)) or not status.running:
                continue
            if not bool(getattr(status, "auto_trim_allowed", True)):
                continue
            if status.rule_id in guard_protected:
                continue
            if status.rule_id in self._muted or self.is_snoozed(status.rule_id, now):
                continue
            if status.rule_id in self._generating_ids:
                continue
            limit = status.limit_mb(default_limit)
            if limit <= 0 or status.total_memory_mb < limit:
                continue
            idle_need = max(0, int(getattr(status, "trim_idle_sustain_sec", 60) or 0))
            if status.idle_sec < idle_need:
                continue
            if bool(getattr(status, "trim_skip_foreground", True)) and self._target_foreground(
                status, presence
            ):
                continue
            key = f"{status.rule_id}|auto_trim"
            if now - self._last_alert.get(key, 0.0) < limit_cooldown:
                continue
            if self._try_request_clean(status.rule_id):
                self._last_alert[key] = now

        # v0.68.0（AP80）：时段基线异常通道。只对「显著偏离自己该时段常态」的
        # Agent 提醒；可在设置里关闭；同一 Agent 本轮若已走限值 / 冗余通道则跳过。
        if (
            self.config.get("monitor.baseline_alert_enabled", True)
            and self.baseline_tracker is not None
        ):
            baseline_cooldown = int(self.config.get("monitor.baseline_cooldown_sec", 1800) or 1800)
            try:
                anomalies = self.baseline_tracker.check_statuses(statuses, now)
            except Exception:  # noqa: BLE001 - 基线数据异常不能让原有告警停摆
                anomalies = []
            for anomaly in anomalies:
                rid = anomaly.rule_id
                if rid in self._muted or self.is_snoozed(rid, now):
                    continue
                if rid in limit_fired or rid in idle_fired:
                    continue
                key = f"{rid}|baseline"
                if now - self._last_alert.get(key, 0.0) < baseline_cooldown:
                    continue
                self._last_alert[key] = now
                if silent:
                    self._count_suppressed()
                else:
                    self._show_baseline(anomaly)

        if self.config.get("monitor.system_alert_enabled", False):
            threshold_pct = float(self.config.get("monitor.system_alert_threshold_pct", 90) or 90)
            if snapshot.percent >= threshold_pct and now - self._system_alert_ts >= cooldown:
                self._system_alert_ts = now
                if silent:
                    self._count_suppressed()
                else:
                    self.systemWarning.emit(
                        f"系统内存占用 {snapshot.percent:.0f}%，建议执行一键优化"
                    )

    def _has_visible_popup(self, rule_id: str) -> bool:
        return any(
            _is_valid(popup) and popup.isVisible() and popup._rule_id == rule_id
            for popup in self._alerts
        )

    def _guard_protected_ids(self) -> set[str]:
        provider = self.guard_protected_ids_provider
        if provider is None:
            return set()
        try:
            return {str(item) for item in provider()}
        except Exception:  # noqa: BLE001
            return set()

    def _target_foreground(self, status: AgentStatus, presence: Optional[Presence]) -> bool:
        if presence is None or not presence.foreground_pid:
            return False
        return any(int(proc.pid) == int(presence.foreground_pid) for proc in status.processes)

    def _try_request_clean(self, rule_id: str) -> bool:
        """请求清理；返回是否真正提交成功。"""
        if self.clean_handler is not None:
            try:
                return bool(self.clean_handler(rule_id))
            except Exception:  # noqa: BLE001 - 回调异常不能让告警通道崩掉
                return False
        self.cleanRequested.emit(rule_id)
        return True

    # ---------- 弹窗 ----------
    def _prune(self) -> None:
        self._alerts = [popup for popup in self._alerts if _is_valid(popup) and popup.isVisible()]
        if self._snoozed_until:
            now = time.time()
            self._snoozed_until = {
                key: until for key, until in self._snoozed_until.items() if until > now
            }

    def _target_screen(self):
        """弹卡跟随用户当前所在的屏幕，而不是永远弹主屏。"""
        app = QApplication.instance()
        window = app.activeWindow() if app is not None else None
        screen = window.screen() if window is not None else None
        if screen is None:
            screen = QGuiApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        return screen

    def _show(
        self,
        status: AgentStatus,
        reason: str = "idle",
        limit_mb: float = 0.0,
        auto_cleaned: bool = False,
        anomaly: Optional[BaselineAnomaly] = None,
    ) -> None:
        # 已经 3 张：先关掉最旧的一张，再把窗口重新排位，保证永不重叠
        while len(self._alerts) >= MAX_POPUPS:
            oldest = self._alerts.pop(0)
            if _is_valid(oldest):
                oldest.close()
        self._screen = self._target_screen()
        dwell = float(self.config.get("monitor.alert_dwell_sec", 22) or 22)
        # 限值判定比的是工作集，卡片上就显示工作集；旧的「空闲冗余」卡沿用
        # 私有提交，避免用户拿两个口径的数字去对同一条限值。
        if reason == "limit":
            memory_mb = status.total_memory_mb
        elif reason == "baseline" and anomaly is not None:
            memory_mb = anomaly.current_mb
        else:
            memory_mb = status.total_private_mb
        popup = AlertPopup(
            status.rule_id,
            status.name,
            memory_mb,
            len(self._alerts),
            self._screen,
            dwell_sec=dwell,
            reason=reason,
            limit_mb=limit_mb,
            auto_cleaned=auto_cleaned,
            baseline_median_mb=anomaly.median_mb if anomaly is not None else 0.0,
            baseline_threshold_mb=anomaly.threshold_mb if anomaly is not None else 0.0,
            baseline_hour=anomaly.hour if anomaly is not None else 0,
        )
        popup.cleanClicked.connect(self._on_clean)
        popup.openClicked.connect(self._on_open)
        popup.dismissClicked.connect(self._on_dismiss)
        popup.muteClicked.connect(self._on_mute)
        popup.snoozeClicked.connect(self._on_snooze)
        popup.show()
        self._alerts.append(popup)
        self._restack()
        if reason == "baseline" and anomaly is not None:
            title = i18n.tr(
                "「{name}」偏离时段基线",
                name=status.name,
            )
            body = i18n.tr(
                "当前 {now} MB，{hour} 点基线 {base} MB（{ratio} 倍，阈值 {threshold} MB）。",
                now=f"{memory_mb:.0f}",
                hour=f"{anomaly.hour:02d}",
                base=f"{anomaly.median_mb:.0f}",
                ratio=f"{anomaly.ratio:.1f}",
                threshold=f"{anomaly.threshold_mb:.0f}",
            )
            level = "warn"
        elif reason == "limit":
            if auto_cleaned:
                title = f"「{status.name}」超过限值，已自动回收"
                body = (
                    f"当前占用 {memory_mb:.0f} MB，限值 {limit_mb:.0f} MB；已尝试回收闲置工作集。"
                )
            else:
                title = f"「{status.name}」超过单个应用限值"
                body = f"当前占用 {memory_mb:.0f} MB，超过设定限值 {limit_mb:.0f} MB。"
            level = "warn"
        else:
            title = f"「{status.name}」闲置占用偏高"
            body = f"私有占用 {memory_mb:.0f} MB 且持续空闲，可以考虑回收。"
            level = "warn"
        self.alertShown.emit(status.rule_id, title, body, level)

    def _show_baseline(self, anomaly: BaselineAnomaly) -> None:
        status = AgentStatus(
            rule_id=anomaly.rule_id,
            name=anomaly.name,
            running=True,
            total_memory_mb=anomaly.current_mb,
            total_private_mb=anomaly.current_mb,
        )
        self._show(status, reason="baseline", anomaly=anomaly)

    def _restack(self) -> None:
        for index, popup in enumerate(self._alerts):
            if _is_valid(popup):
                popup.relocate(self._screen, index)

    def _on_clean(self, rule_id: str) -> None:
        self.cleanRequested.emit(rule_id)
        self._close_sender()

    def _on_open(self, rule_id: str) -> None:
        self.openRequested.emit(rule_id)
        self._close_sender()

    def _on_dismiss(self, _rule_id: str) -> None:
        self._close_sender()

    def _on_mute(self, rule_id: str) -> None:
        """本会话不再提醒：关掉该 Agent 已经弹出来的卡，后续扫描直接跳过。"""
        popup = self.sender()
        name = getattr(popup, "_name", rule_id) if popup is not None else rule_id
        self._muted[rule_id] = str(name)
        for popup in self._alerts:
            if _is_valid(popup) and popup._rule_id == rule_id:
                popup.close()
        self._prune()
        self._restack()
        self.muteChanged.emit(len(self._muted))

    def _on_snooze(self, rule_id: str) -> None:
        """稍后提醒：关掉这张卡，10 分钟内这个 Agent 不再打扰。"""
        self.snooze(rule_id, 600)

    def clear_mutes(self) -> int:
        """恢复本会话的全部提醒，返回被恢复的 Agent 数。"""
        count = len(self._muted)
        self._muted.clear()
        if count:
            self.muteChanged.emit(0)
        return count

    @property
    def muted(self) -> set[str]:
        return set(self._muted)

    def muted_names(self) -> List[str]:
        return list(self._muted.values())

    def _close_sender(self) -> None:
        popup = self.sender()
        if isinstance(popup, AlertPopup) and _is_valid(popup):
            popup.close()

    def retheme(self) -> None:
        """告警卡是自绘顶层窗口，主题切换后需要显式重绘。"""
        for popup in self._alerts:
            if _is_valid(popup):
                popup.update()

    def close_all(self) -> None:
        for popup in self._alerts:
            if _is_valid(popup):
                popup.close()
        self._alerts.clear()
