"""memory_guard.py - 性能守护决策引擎（纯逻辑、无 Qt、无系统调用）。

beta0.0.3 的核心：把「保护任意受管应用」与「限制其他进程内存」从界面和
清理线程里独立出来，做成可用假时钟 / 假进程快照确定性测试的状态机。

职责边界：
  - 本模块只根据扫描快照给出「应该回收哪些 PID」与原因，不直接调用 Win32；
  - 真正的 L1 工作集回收由 guard_service / CleanupService 在后台线程执行；
  - 永不结束进程、不做系统级强制清缓存，也不把守护目标放进候选集合。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

SESSION_EXIT_GRACE_SEC = 3.0
HYSTERESIS_RATIO = 0.85
MAX_ACTIONS_PER_TICK = 5
MAX_ACTIONS_PER_MINUTE = 12
MIN_CANDIDATE_MEMORY_MB = 10.0
LOW_RECLAIM_RATIO = 0.10
LOW_RECLAIM_MIN_MB = 10.0


class ProcessView(NamedTuple):
    """引擎需要的最小进程字段；scanner.ProcessSample 满足该结构。"""

    pid: int
    name: str
    ppid: int
    memory_mb: float
    private_mb: float
    rule_id: str
    can_clean: bool
    create_time: float = 0.0


def _as_float(value: Any, default: float, low: float, high: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if result != result:  # NaN
        return default
    return max(low, min(high, result))


def _as_int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, result))


@dataclass(frozen=True)
class GuardConfig:
    enabled: bool = False
    mode: str = "guard"
    target_rule_ids: Tuple[str, ...] = ()
    include_target_children: bool = True
    per_app_cap_enabled: bool = True
    per_app_cap_mb: int = 800
    global_cap_enabled: bool = False
    global_cap_mb: int = 4096
    foreground_grace_sec: int = 10
    foreground_protect_forever: bool = False
    cooldown_sec: int = 30
    idle_only: bool = False
    idle_cpu_max: float = 5.0
    idle_sustain_sec: int = 30
    pause_on_meeting: bool = True
    link_gaming_scene: bool = True
    # beta0.0.9（AP154）：负载感知与音频 / 电池信号
    workload_aware: bool = True
    pause_on_audio: bool = True
    pause_on_battery: bool = False

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "GuardConfig":
        source = dict(data or {})
        raw_targets = source.get("target_rule_ids", ())
        targets: List[str] = []
        if isinstance(raw_targets, (list, tuple)):
            for item in raw_targets[:64]:
                if isinstance(item, (dict, list, tuple, set)):
                    continue
                value = str(item).strip()[:128]
                if value and value not in targets:
                    targets.append(value)
        mode = str(source.get("mode", "guard") or "guard").strip().lower()
        if mode not in ("guard", "global"):
            mode = "guard"
        return cls(
            enabled=bool(source.get("enabled", False)),
            mode=mode,
            target_rule_ids=tuple(targets),
            include_target_children=bool(source.get("include_target_children", True)),
            per_app_cap_enabled=bool(source.get("per_app_cap_enabled", True)),
            per_app_cap_mb=_as_int(source.get("per_app_cap_mb"), 800, 100, 32768),
            global_cap_enabled=bool(source.get("global_cap_enabled", False)),
            global_cap_mb=_as_int(source.get("global_cap_mb"), 4096, 512, 262144),
            foreground_grace_sec=_as_int(source.get("foreground_grace_sec"), 10, 0, 300),
            foreground_protect_forever=bool(source.get("foreground_protect_forever", False)),
            cooldown_sec=_as_int(source.get("cooldown_sec"), 30, 5, 600),
            idle_only=bool(source.get("idle_only", False)),
            idle_cpu_max=_as_float(source.get("idle_cpu_max"), 5.0, 0.0, 100.0),
            idle_sustain_sec=_as_int(source.get("idle_sustain_sec"), 30, 0, 3600),
            pause_on_meeting=bool(source.get("pause_on_meeting", True)),
            link_gaming_scene=bool(source.get("link_gaming_scene", True)),
            workload_aware=bool(source.get("workload_aware", True)),
            pause_on_audio=bool(source.get("pause_on_audio", True)),
            pause_on_battery=bool(source.get("pause_on_battery", False)),
        )


@dataclass(frozen=True)
class GuardAction:
    pid: int
    name: str
    rule_id: str
    memory_mb: float
    reason: str  # per_app_cap / global_cap
    group_total_mb: float = 0.0
    limit_mb: float = 0.0
    foreground: bool = False
    create_time: float = 0.0


@dataclass
class GuardDecision:
    state: str = "off"  # off / idle / active / paused
    active: bool = False
    mode: str = "guard"  # guard / global
    target_rule_ids: Tuple[str, ...] = ()
    running_target_rule_ids: Tuple[str, ...] = ()
    protected_pids: Tuple[int, ...] = ()
    non_protected_total_mb: float = 0.0
    exempt_total_mb: float = 0.0
    per_app_over: Dict[str, float] = field(default_factory=dict)
    global_cap_mb: float = 0.0
    global_cap_enabled: bool = False
    actions: List[GuardAction] = field(default_factory=list)
    blocked_reason: str = ""
    now: float = 0.0


class MemoryGuardEngine:
    """守护会话状态机；一个实例对应一个 RamC 进程，由 GuardService 持有。"""

    def __init__(self) -> None:
        self._last_target_seen = 0.0
        self._was_active = False
        self._foreground_pid = 0
        self._foreground_since = 0.0
        self._last_action: Dict[int, float] = {}
        self._backoff: Dict[int, float] = {}
        self._action_times: deque[float] = deque()
        self._session_actions = 0
        self._session_reclaimed_mb = 0.0
        self._session_started_at = 0.0
        self._last_result: Dict[int, Tuple[bool, float, float]] = {}
        self._committed: Dict[int, Tuple[int, float]] = {}

    # ---------- 只读状态 ----------
    @property
    def session_actions(self) -> int:
        return self._session_actions

    @property
    def session_reclaimed_mb(self) -> float:
        return round(self._session_reclaimed_mb, 1)

    @property
    def session_started_at(self) -> float:
        return self._session_started_at

    def reset(self) -> None:
        self.__init__()  # type: ignore[misc]

    def reset_session(self) -> None:
        self._session_actions = 0
        self._session_reclaimed_mb = 0.0
        self._session_started_at = 0.0
        self._was_active = False

    def note_result(
        self,
        pid: int,
        *,
        before_mb: float,
        freed_mb: float,
        ok: bool,
        now: float,
    ) -> None:
        """清理完成后回写实际回落；低回落或失败时指数退避，防止反复清同一进程。"""
        self._last_result[pid] = (bool(ok), float(before_mb), float(freed_mb))
        if not ok:
            # AP137：失败动作的配额 / 冷却已由 rollback_actions 回滚，这里只保留退避
            self._backoff[pid] = min(5.0, self._backoff.get(pid, 1.0) * 2.0)
            return
        self._last_action[pid] = float(now)
        self._session_reclaimed_mb += max(0.0, float(freed_mb))
        threshold = max(LOW_RECLAIM_MIN_MB, float(before_mb) * LOW_RECLAIM_RATIO)
        if float(freed_mb) < threshold:
            self._backoff[pid] = min(5.0, self._backoff.get(pid, 1.0) * 2.0)
        else:
            self._backoff[pid] = 1.0

    def commit_actions(self, actions: Sequence[GuardAction], *, now: float) -> None:
        """清理任务被 CleanupService 接受后再写配额与冷却（AP137）。"""
        for action in actions:
            token = id(action)
            self._last_action[int(action.pid)] = float(now)
            self._action_times.append(float(now))
            self._committed[token] = (int(action.pid), float(now))
            self._session_actions += 1

    def rollback_actions(self, actions: Sequence[GuardAction]) -> None:
        """执行失败时回滚对应动作的配额、冷却与会话计数。"""
        for action in actions:
            token = id(action)
            record = self._committed.pop(token, None)
            if record is None:
                continue
            pid, committed_at = record
            if self._last_action.get(pid) == committed_at:
                self._last_action.pop(pid, None)
            for index, stamp in enumerate(self._action_times):
                if stamp == committed_at:
                    del self._action_times[index]
                    break
            if self._session_actions > 0:
                self._session_actions -= 1

    # ---------- 主决策 ----------
    def evaluate(
        self,
        config: GuardConfig,
        statuses: Sequence[Any],
        samples: Iterable[Any],
        *,
        now: float,
        foreground_pid: int = 0,
        locked: bool = False,
        meeting: bool = False,
        paused: bool = False,
        presence_failed: bool = False,
        protected_names: Iterable[str] = (),
        workload_cpu: Optional[float] = None,
        workload_io_mb_s: Optional[float] = None,
        active_app: str = "",
        audio_active: bool = False,
        workload_failed: bool = False,
        power_plugged: Optional[bool] = None,
        time_pause: str = "",
    ) -> GuardDecision:
        decision = GuardDecision(
            now=now, target_rule_ids=tuple(config.target_rule_ids), mode=config.mode
        )
        if not config.enabled:
            if self._was_active or self._session_actions:
                self.reset_session()
            self._last_target_seen = 0.0
            self._foreground_pid = 0
            decision.state = "off"
            return decision

        target_ids = set(config.target_rule_ids)
        samples_list = _coerce_samples(samples)
        protected_pids: set[int] = set()
        running_target_ids: List[str] = []
        for status in statuses:
            rule_id = str(getattr(status, "rule_id", "") or "")
            if rule_id not in target_ids:
                continue
            running = bool(getattr(status, "running", False))
            procs = list(getattr(status, "processes", []) or [])
            if running or procs:
                running_target_ids.append(rule_id)
                for proc in procs:
                    pid = int(getattr(proc, "pid", 0) or 0)
                    if pid > 0:
                        protected_pids.add(pid)
        for sample in samples_list:
            if sample.rule_id in target_ids:
                protected_pids.add(sample.pid)
                if sample.rule_id not in running_target_ids:
                    running_target_ids.append(sample.rule_id)

        if config.include_target_children and protected_pids:
            children: Dict[int, List[int]] = {}
            for sample in samples_list:
                if sample.ppid > 0:
                    children.setdefault(sample.ppid, []).append(sample.pid)
            stack = list(protected_pids)
            while stack:
                parent = stack.pop()
                for child in children.get(parent, ()):
                    if child not in protected_pids:
                        protected_pids.add(child)
                        stack.append(child)

        if config.mode == "global":
            active = True
            if protected_pids:
                self._last_target_seen = now
        else:
            if protected_pids:
                self._last_target_seen = now
                active = True
            else:
                active = bool(self._last_target_seen) and (
                    now - self._last_target_seen <= SESSION_EXIT_GRACE_SEC
                )
            if not active:
                if self._was_active:
                    self.reset_session()
                    self._last_target_seen = 0.0
                self._foreground_pid = 0
                decision.state = "idle"
                decision.active = False
                decision.running_target_rule_ids = tuple(sorted(set(running_target_ids)))
                return decision

        if not self._was_active:
            self._session_started_at = now
            self._session_actions = 0
            self._session_reclaimed_mb = 0.0
        self._was_active = True
        decision.active = True
        decision.state = "active"
        decision.protected_pids = tuple(sorted(protected_pids))
        decision.running_target_rule_ids = tuple(sorted(set(running_target_ids)))

        if presence_failed:
            decision.state = "paused"
            decision.blocked_reason = "presence_unavailable"
            return decision
        if locked or paused or (meeting and config.pause_on_meeting):
            decision.state = "paused"
            decision.blocked_reason = "locked" if locked else ("meeting" if meeting else "paused")
            return decision
        if time_pause:
            decision.state = "paused"
            decision.blocked_reason = str(time_pause)
            return decision
        if config.pause_on_battery and power_plugged is False:
            decision.state = "paused"
            decision.blocked_reason = "battery"
            return decision
        if config.pause_on_audio and audio_active:
            decision.state = "paused"
            decision.blocked_reason = "audio"
            return decision
        if config.workload_aware:
            if workload_failed:
                decision.state = "paused"
                decision.blocked_reason = "workload_unavailable"
                return decision
            if active_app:
                decision.state = "paused"
                decision.blocked_reason = "workload_active"
                return decision
            if workload_cpu is not None and workload_cpu >= 60.0:
                decision.state = "paused"
                decision.blocked_reason = "workload_cpu"
                return decision
            if workload_io_mb_s is not None and workload_io_mb_s >= 50.0:
                decision.state = "paused"
                decision.blocked_reason = "workload_io"
                return decision

        if foreground_pid != self._foreground_pid:
            self._foreground_pid = foreground_pid
            self._foreground_since = now
        if not foreground_pid:
            self._foreground_since = 0.0

        protected_lower = {
            str(name).strip().lower() for name in protected_names if str(name).strip()
        }
        exempt_pids = set(protected_pids)
        for sample in samples_list:
            if sample.name.lower() in protected_lower:
                exempt_pids.add(sample.pid)

        non_protected = [sample for sample in samples_list if sample.pid not in exempt_pids]
        decision.non_protected_total_mb = round(
            sum(max(0.0, sample.memory_mb) for sample in non_protected), 1
        )
        decision.exempt_total_mb = round(
            sum(max(0.0, sample.memory_mb) for sample in samples_list if sample.pid in exempt_pids),
            1,
        )
        decision.global_cap_enabled = bool(config.global_cap_enabled)
        decision.global_cap_mb = float(config.global_cap_mb)

        # 清理最近一分钟的动作时间，用于每分钟上限。
        cutoff = now - 60.0
        while self._action_times and self._action_times[0] < cutoff:
            self._action_times.popleft()
        remaining_budget = max(
            0,
            min(
                MAX_ACTIONS_PER_TICK,
                MAX_ACTIONS_PER_MINUTE - len(self._action_times),
            ),
        )

        status_by_rule = {str(getattr(status, "rule_id", "") or ""): status for status in statuses}
        eligible: Dict[int, Tuple[ProcessView, bool]] = {}
        blocked_flags: set[str] = set()
        for sample in non_protected:
            if sample.memory_mb < MIN_CANDIDATE_MEMORY_MB:
                continue
            if not sample.can_clean:
                blocked_flags.add("not_cleanable")
                continue
            last = self._last_action.get(sample.pid)
            cooldown = config.cooldown_sec * self._backoff.get(sample.pid, 1.0)
            if last is not None and now - last < cooldown:
                blocked_flags.add("cooldown")
                continue
            is_foreground = bool(foreground_pid and sample.pid == foreground_pid)
            if is_foreground:
                if config.foreground_protect_forever:
                    blocked_flags.add("foreground_protected")
                    continue
                if (
                    self._foreground_since
                    and now - self._foreground_since < config.foreground_grace_sec
                ):
                    blocked_flags.add("foreground_grace")
                    continue
            if config.idle_only:
                if is_foreground:
                    blocked_flags.add("foreground_grace")
                    continue
                status = status_by_rule.get(sample.rule_id)
                if status is None:
                    blocked_flags.add("idle_unknown")
                    continue
                if (
                    float(getattr(status, "cpu_percent", 0.0) or 0.0) > config.idle_cpu_max
                    or float(getattr(status, "idle_sec", 0.0) or 0.0) < config.idle_sustain_sec
                ):
                    blocked_flags.add("busy")
                    continue
            eligible[sample.pid] = (sample, is_foreground)

        def _candidate_sort_key(item: Tuple[ProcessView, bool]) -> Tuple[int, float, float]:
            sample, is_foreground = item
            last = self._last_action.get(sample.pid, -1e18)
            return (1 if is_foreground else 0, -sample.memory_mb, last)

        actions: List[GuardAction] = []
        selected_pids: set[int] = set()

        def _try_add(
            sample: ProcessView, is_foreground: bool, reason: str, group_total: float, limit: float
        ) -> bool:
            if sample.pid in selected_pids or len(actions) >= remaining_budget:
                return False
            actions.append(
                GuardAction(
                    pid=sample.pid,
                    name=sample.name,
                    rule_id=sample.rule_id,
                    memory_mb=round(sample.memory_mb, 1),
                    reason=reason,
                    group_total_mb=round(group_total, 1),
                    limit_mb=round(limit, 1),
                    foreground=is_foreground,
                    create_time=sample.create_time,
                )
            )
            selected_pids.add(sample.pid)
            return True

        # 1) 单应用限值：仅对非守护受管应用生效；守护目标已从 non_protected 排除。
        #    超限判定基于全部非守护进程（含暂时处于冷却/前台宽限的），候选只取 eligible，
        #    这样用户仍能看到「仍超限但正在冷却」等可解释阻塞原因。
        per_app_residual: Dict[str, float] = {}
        if config.per_app_cap_enabled:
            all_groups: Dict[str, List[ProcessView]] = {}
            for sample in non_protected:
                if sample.rule_id:
                    all_groups.setdefault(sample.rule_id, []).append(sample)
            eligible_groups: Dict[str, List[Tuple[ProcessView, bool]]] = {}
            for _pid, item in eligible.items():
                sample, _fg = item
                if sample.rule_id:
                    eligible_groups.setdefault(sample.rule_id, []).append(item)
            for rule_id in sorted(
                all_groups, key=lambda rid: -sum(s.memory_mb for s in all_groups[rid])
            ):
                group_total = sum(max(0.0, sample.memory_mb) for sample in all_groups[rule_id])
                if group_total <= config.per_app_cap_mb:
                    continue
                decision.per_app_over[rule_id] = round(group_total, 1)
                target_total = config.per_app_cap_mb * HYSTERESIS_RATIO
                estimated = group_total
                for sample, is_foreground in sorted(
                    eligible_groups.get(rule_id, []), key=_candidate_sort_key
                ):
                    if estimated <= target_total:
                        break
                    if _try_add(
                        sample,
                        is_foreground,
                        "per_app_cap",
                        group_total,
                        float(config.per_app_cap_mb),
                    ):
                        estimated -= sample.memory_mb
                per_app_residual[rule_id] = max(
                    0.0,
                    group_total
                    - sum(
                        a.memory_mb
                        for a in actions
                        if a.reason == "per_app_cap" and a.rule_id == rule_id
                    ),
                )

        # 2) 全局压制：非保护进程工作集总额超上限时，按后台优先、最大占用优先回收。
        global_over = (
            config.global_cap_enabled and decision.non_protected_total_mb > config.global_cap_mb
        )
        if global_over:
            target_total = config.global_cap_mb * HYSTERESIS_RATIO
            estimated = decision.non_protected_total_mb - sum(a.memory_mb for a in actions)
            for sample, is_foreground in sorted(eligible.values(), key=_candidate_sort_key):
                if estimated <= target_total:
                    break
                if _try_add(
                    sample,
                    is_foreground,
                    "global_cap",
                    decision.non_protected_total_mb,
                    float(config.global_cap_mb),
                ):
                    estimated -= sample.memory_mb

        # AP137：evaluate 只给候选，不写冷却 / 配额；由 commit_actions 在接受后落账
        decision.actions = actions

        # 3) 可解释的阻塞原因：还有超限、但当前预算/候选无法继续收敛。
        remaining_est = decision.non_protected_total_mb - sum(a.memory_mb for a in actions)
        still_over = any(
            residual > config.per_app_cap_mb for residual in per_app_residual.values()
        ) or (global_over and remaining_est > config.global_cap_mb)
        if still_over:
            if len(actions) >= remaining_budget and remaining_budget <= 0:
                decision.blocked_reason = "rate_limited"
            elif "foreground_protected" in blocked_flags:
                decision.blocked_reason = "foreground_protected"
            elif "foreground_grace" in blocked_flags:
                decision.blocked_reason = "foreground_grace"
            elif "cooldown" in blocked_flags:
                decision.blocked_reason = "cooldown"
            elif "not_cleanable" in blocked_flags:
                decision.blocked_reason = "not_cleanable"
            elif "busy" in blocked_flags:
                decision.blocked_reason = "busy"
            elif "idle_unknown" in blocked_flags:
                decision.blocked_reason = "idle_unknown"
            elif remaining_budget <= 0:
                decision.blocked_reason = "rate_limited"
            else:
                decision.blocked_reason = "no_eligible"
        elif len(actions) >= MAX_ACTIONS_PER_TICK and (bool(decision.per_app_over) or global_over):
            decision.blocked_reason = "rate_limited"
        return decision


def _coerce_samples(samples: Iterable[Any]) -> List[ProcessView]:
    result: List[ProcessView] = []
    for item in samples:
        if isinstance(item, ProcessView):
            result.append(item)
            continue
        try:
            result.append(
                ProcessView(
                    pid=int(getattr(item, "pid", 0) or 0),
                    name=str(getattr(item, "name", "") or ""),
                    ppid=int(getattr(item, "ppid", 0) or 0),
                    memory_mb=float(getattr(item, "memory_mb", 0.0) or 0.0),
                    private_mb=float(getattr(item, "private_mb", 0.0) or 0.0),
                    rule_id=str(getattr(item, "rule_id", "") or ""),
                    can_clean=bool(getattr(item, "can_clean", True)),
                    create_time=float(getattr(item, "create_time", 0.0) or 0.0),
                )
            )
        except (TypeError, ValueError):
            continue
    return result
