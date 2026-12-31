"""guard_service.py - 性能守护的 GUI 线程编排层。

- 从 Config 读取当前 guard 配置并交给纯逻辑 MemoryGuardEngine；
- 生成守护专用清理选项（只做 L1 工作集回收，不做系统缓存 L2）；
- 把执行结果回写给引擎，并对外发出状态变化信号给主窗口 / 设置页。

这个类只运行在 GUI 线程；真正的清理由 CleanupService 的后台线程完成。
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Optional, Sequence

from PySide6.QtCore import QObject, Signal

from ..core import memory, scene_policy, time_policy
from ..core.memory_guard import (
    GuardAction,
    GuardConfig,
    GuardDecision,
    MemoryGuardEngine,
)
from ..core.presence import SCENE_MEETING, Presence
from ..core.workload import WorkloadMonitor, WorkloadSample


class GuardService(QObject):
    stateChanged = Signal(object)  # GuardDecision

    def __init__(self, config: Any, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.engine = MemoryGuardEngine()
        self.last_decision = GuardDecision()
        self._last_state_key: Optional[tuple] = None
        self.workload = WorkloadMonitor()

    # ---------- 配置 / 快照 ----------
    def elevated_config_ignored(self) -> bool:
        """提权实例不信任用户目录的 guard 配置；仅策略管理项与默认值生效。"""
        return bool(memory.is_admin())

    def guard_config(self) -> GuardConfig:
        try:
            raw = self.config.section("guard")
        except Exception:  # noqa: BLE001
            raw = {}
        source = raw if isinstance(raw, dict) else {}
        if self.elevated_config_ignored():
            # H-2：普通用户可写 config.json 的 guard.* 不能让管理员进程自动清理；
            # 只有企业策略明确管理的键（Config 已合并策略层）才可采用。
            from ..core.config.schema import DEFAULTS

            defaults = DEFAULTS.get("guard", {})
            effective: Dict[str, Any] = {}
            for name, default_value in defaults.items():
                if self.config.is_managed(f"guard.{name}"):
                    effective[name] = source.get(name, default_value)
                else:
                    effective[name] = default_value
            source = effective
        cfg = GuardConfig.from_dict(source)
        if (
            not self.elevated_config_ignored()
            and not cfg.enabled
            and cfg.link_gaming_scene
            and cfg.target_rule_ids
        ):
            # 原「游戏场景」联动：进入 gaming 场景且已配置目标时，不修改持久化配置，
            # 仅在场景 armed 期间把守护视作启用；退出/恢复场景后自动失效。
            try:
                armed = scene_policy.armed_state(self.config)
            except Exception:  # noqa: BLE001
                armed = None
            if isinstance(armed, dict) and str(armed.get("kind", "")) == "gaming":
                cfg = replace(cfg, enabled=True)
        return cfg

    def is_enabled(self) -> bool:
        return bool(self.guard_config().enabled)

    def protected_names(self) -> List[str]:
        try:
            extra = list(self.config.get("cleanup.protected_process_names", []) or [])
        except Exception:  # noqa: BLE001
            extra = []
        return sorted(memory.protected_names(extra))

    def target_process_names(self, guard_cfg: Optional[GuardConfig] = None) -> List[str]:
        cfg = guard_cfg or self.guard_config()
        target_ids = set(cfg.target_rule_ids)
        names: List[str] = []
        try:
            rules = list(self.config.rules)
        except Exception:  # noqa: BLE001
            rules = []
        for rule in rules:
            if str(rule.get("id", "")) not in target_ids:
                continue
            for name in rule.get("process_names", []) or []:
                value = str(name).strip().lower()
                if value and value not in names:
                    names.append(value)
        return names

    def cleanup_options(self, guard_cfg: Optional[GuardConfig] = None) -> Dict[str, Any]:
        """守护专用清理选项：只做 L1，并追加守护目标进程名二次保护。"""
        cfg = guard_cfg or self.guard_config()
        try:
            options = dict(self.config.section("cleanup"))
        except Exception:  # noqa: BLE001
            options = {}
        options["process_working_set"] = True
        options["system_cache_enabled"] = False
        options["clean_file_cache"] = False
        options["clean_modified_list"] = False
        options["cost_sample_ms"] = 0
        protected = list(memory.protected_names(options.get("protected_process_names", [])))
        for name in self.target_process_names(cfg):
            if name not in protected:
                protected.append(name)
        options["protected_process_names"] = protected
        return options

    # ---------- 决策 ----------
    def _paused(self, now_wall: Optional[float] = None) -> bool:
        try:
            until = float(self.config.get("meta.monitor_paused_until", 0.0) or 0.0)
        except (TypeError, ValueError):
            until = 0.0
        return until > (time.time() if now_wall is None else now_wall)

    def evaluate(
        self,
        statuses: Sequence[Any],
        samples: Iterable[Any],
        presence: Optional[Presence] = None,
        *,
        now: Optional[float] = None,
        paused: Optional[bool] = None,
        protected_names: Optional[Iterable[str]] = None,
        workload: Optional[WorkloadSample] = None,
    ) -> GuardDecision:
        cfg = self.guard_config()
        presence = presence if isinstance(presence, Presence) else Presence(probe_failed=True)
        wall_now = time.time()
        sample = (
            workload
            if isinstance(workload, WorkloadSample)
            else self.workload.read(statuses=statuses, foreground_pid=presence.foreground_pid)
        )
        meeting = bool(presence.scene == SCENE_MEETING or presence.camera or presence.mic)
        audio_active = bool(presence.audio_active or sample.audio_active)
        power_plugged = (
            sample.power_plugged if sample.power_plugged is not None else presence.power_plugged
        )
        names = self.protected_names() if protected_names is None else list(protected_names)
        decision = self.engine.evaluate(
            cfg,
            statuses,
            samples,
            now=time.monotonic() if now is None else float(now),
            foreground_pid=presence.foreground_pid,
            locked=bool(presence.locked or presence.scene == "locked"),
            meeting=meeting,
            paused=self._paused(wall_now) if paused is None else bool(paused),
            presence_failed=bool(getattr(presence, "probe_failed", False)),
            protected_names=names,
            workload_cpu=sample.system_cpu,
            workload_io_mb_s=sample.system_io_mb_s,
            active_app=sample.active_app,
            audio_active=audio_active,
            workload_failed=bool(sample.failed),
            power_plugged=power_plugged,
            time_pause=time_policy.pause_reason(self.config),
        )
        self.last_decision = decision
        state_key = (
            decision.state,
            decision.active,
            decision.blocked_reason,
            decision.protected_pids,
            decision.running_target_rule_ids,
            round(decision.non_protected_total_mb, 1),
            cfg.mode,
            tuple(a.pid for a in decision.actions),
        )
        if state_key != self._last_state_key:
            self._last_state_key = state_key
            self.stateChanged.emit(decision)
        return decision

    def commit_actions(
        self, actions: Sequence[GuardAction], *, now: Optional[float] = None
    ) -> None:
        """清理任务被接受后落账配额 / 冷却（AP137）。"""
        if actions:
            self.engine.commit_actions(
                list(actions), now=time.monotonic() if now is None else float(now)
            )

    def rollback_actions(self, actions: Sequence[GuardAction]) -> None:
        """执行失败时回滚配额 / 冷却。"""
        if actions:
            self.engine.rollback_actions(list(actions))

    def note_result(
        self, result: Any, actions: Sequence[GuardAction], *, now: Optional[float] = None
    ) -> None:
        per_process = getattr(result, "per_process_mb", {}) or {}
        stamp = time.monotonic() if now is None else float(now)
        failed = [action for action in actions if action.pid not in per_process]
        if failed:
            self.engine.rollback_actions(failed)
        for action in actions:
            freed = float(per_process.get(action.pid, 0.0) or 0.0)
            ok = action.pid in per_process
            self.engine.note_result(
                action.pid,
                before_mb=float(action.memory_mb),
                freed_mb=freed,
                ok=ok,
                now=stamp,
            )
        self.stateChanged.emit(self.last_decision)

    def stop(self) -> bool:
        """停止守护：把 guard.enabled 置 False（全局压制也是用户手动停止）。"""
        ok = bool(self.config.set("guard.enabled", False))
        self.engine.reset_session()
        self.last_decision = GuardDecision()
        self._last_state_key = None
        self.stateChanged.emit(self.last_decision)
        return ok

    def state_summary(self) -> str:
        decision = self.last_decision
        if decision.state == "off":
            return "off"
        if decision.state == "idle":
            return "idle"
        if decision.state == "paused":
            return decision.blocked_reason or "paused"
        return "active"
