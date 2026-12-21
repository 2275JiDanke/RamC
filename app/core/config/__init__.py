"""config - 配置门面。

对外只暴露 Config：调用方继续用 `get("ui.density")` / `set(...)` 这套点路径 API，
不需要知道背后被拆成了 schema（类型/默认值）、migrations（版本链）、store（落盘）。

线程模型（重要）：
  Config 只在 GUI 线程读写；后台线程一律通过 `snapshot()` / `section()` 拿深拷贝。
  这样避免了给每个字段加锁，也避免后台线程读到写了一半的 dict。
"""

from __future__ import annotations

import copy
import math
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ...log import get_logger
from .. import datadir, eco, history_store, peaks, settle
from ..constants import APP_NAME, APP_VERSION, CONFIG_VERSION
from ..ignore_rules import is_legacy_bare_entry
from . import migrations, rules_store, store
from .rules import DEFAULT_RULES
from .schema import DEFAULTS, KNOWN_KEYS, coerce_value, normalize

logger = get_logger("config")

DEFAULT_CONFIG = DEFAULTS

# 表示「这个字段原本不存在」，与 None 区分开（None 可能是用户显式设置的值）
_MISSING = object()


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """递归合并：override 覆盖 base，缺字段用 base 兜底。"""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
        elif isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _has_legacy_ignore(data: Dict[str, Any]) -> bool:
    """配置里是否还留着 v0.14 之前的裸进程名忽略项。"""
    monitor = data.get("monitor")
    if not isinstance(monitor, dict):
        return False
    entries = monitor.get("unmatched_ignore")
    if not isinstance(entries, list):
        return False
    return any(is_legacy_bare_entry(entry) for entry in entries)


class Config:
    """配置管理器（线程安全性见模块 docstring）。"""

    MAX_HISTORY = history_store.MAX_RECORDS

    def __init__(
        self,
        path: Optional[str] = None,
        policy_path: Optional[Any] = None,
        policy_trust_path: Optional[Any] = None,
    ) -> None:
        self.path = Path(path).expanduser() if path else store.default_path()
        self.migrated = False          # 本次加载是否改动了结构（需要尽快落盘）
        self.legacy_ignore_detected = False
        self._warned_keys: set = set()
        # 恢复备份成功但自动重启失败时，磁盘上已是新配置；锁定写盘防止旧内存覆盖它
        self._save_blocked = False
        # 最近一次规则 / 配置写盘失败或冲突的说明；UI 据此提示，不再静默失败
        self.last_rule_error = ""
        # 最近一次尝试修改企业策略管理项被拒的说明（v0.59.0）
        self.last_policy_error = ""
        # 启动时 rules.json 解析/结构错误（空串=正常）；设置页规则区与启动状态条据此常驻提示
        self.rules_load_error = ""
        self._save_failed_listeners: List[Callable[[str], None]] = []
        # 规则外置文件与配置同目录（测试/多实例时不会污染真实 APPDATA）
        self.rules_path = rules_store.default_path(self.path if path else None)
        # 自定义配置路径（测试/多实例）时历史放在同目录，避免污染真实的 LOCALAPPDATA
        self.history_store = history_store.HistoryStore(
            str(self.path.with_name("history.jsonl")) if path else None
        )
        # 会话峰值与历史同目录：测试/多实例时不会写到真实的 LOCALAPPDATA
        self.peaks_path = (
            str(self.path.with_name("peaks.json")) if path else str(peaks.default_path())
        )
        # 清理后的回读结果：与环境绑定，测试时同样落在临时目录
        self.settle_store = settle.SettleStore(
            str(self.path.with_name("settles.json")) if path else None
        )
        # 按分钟的内存趋势库（v0.51.0）：自定义配置路径时跟着配置走，避免污染真实 LOCALAPPDATA
        self.trend_path = (
            str(self.path.with_name("trend.db"))
            if path
            else str(datadir.trend_path())
        )
        # 省内存模式账本（v0.53.0）：自定义配置路径时同目录，避免污染真实 LOCALAPPDATA
        self.eco_store = eco.EcoStore(
            str(self.path.with_name("eco.json")) if path else None
        )
        # 应用内通知中心记录（v0.55.0）：自定义配置路径时同目录，避免污染真实 LOCALAPPDATA
        self.notifications_path = (
            str(self.path.with_name("notifications.json"))
            if path
            else str(datadir.notifications_path())
        )
        self.data: Dict[str, Any] = self._load()
        # 规则覆盖层放在最后：首次运行（没有 config.json）时也要让 rules.json 生效
        self.rules_load_error = self._apply_rules_file(self.data)
        # 企业策略只读层（v0.59.0）：默认读 ProgramData；显式配置路径（测试 / 多实例）
        # 时默认读同目录 policy.json，不污染真实机器策略；仍可用 policy_path 指定。
        from .. import policy as policy_module

        if policy_path is not None:
            resolved_policy: Optional[Path] = Path(policy_path).expanduser()
        elif path:
            resolved_policy = self.path.with_name("policy.json")
        else:
            resolved_policy = datadir.runtime_policy_path()
        self.policy_path = resolved_policy
        if policy_trust_path is not None:
            resolved_trust: Path = Path(policy_trust_path).expanduser()
        else:
            resolved_trust = policy_module.default_trust_path(resolved_policy)
        self.policy_trust_path = resolved_trust
        self.policy = policy_module.load_policy(resolved_policy, trust_path=resolved_trust)
        self.policy_pending_change: Optional[policy_module.PolicyChange] = None
        self.policy_pending: Optional[policy_module.Policy] = None
        self._policy_user_values: Dict[str, tuple[bool, Any]] = {}
        self._apply_policy_layer()

    # ---------- 企业策略只读层（v0.59.0） ----------
    def _raw_get(self, key_path: str, default: Any = _MISSING) -> Any:
        node: Any = self.data
        for part in key_path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def _raw_set(self, key_path: str, value: Any) -> None:
        parts = key_path.split(".")
        node = self.data
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = value

    def _raw_delete(self, key_path: str) -> None:
        parts = key_path.split(".")
        node: Any = self.data
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return
            node = node[part]
        if isinstance(node, dict):
            node.pop(parts[-1], None)

    def _apply_policy_layer(self) -> None:
        """把策略值盖到内存配置上，同时记住用户层原值（保存时写回用户层）。"""
        policy = self.policy
        if policy.error:
            logger.warning("企业策略无效：%s", policy.error)
        if policy.trust_error:
            logger.warning("企业策略信任表无效：%s", policy.trust_error)
        if policy.registry_error:
            logger.warning("企业策略：%s", policy.registry_error)
        for warning in policy.warnings:
            logger.warning("企业策略：%s", warning)
        if not policy.settings:
            return
        for key, value in policy.settings.items():
            current = self._raw_get(key)
            if current is _MISSING:
                self._policy_user_values[key] = (False, None)
            else:
                self._policy_user_values[key] = (True, copy.deepcopy(current))
            self._raw_set(key, copy.deepcopy(value))
        logger.info(
            "企业策略已生效：%d 项（来源 %s，组织：%s）← %s",
            len(policy.settings),
            policy.source,
            policy.organization or "未填写",
            policy.path,
        )

    def is_managed(self, key_path: str) -> bool:
        """该配置项是否由企业策略接管（只读）。"""
        return self.policy.is_managed(key_path)

    def policy_managed_keys(self) -> set:
        return set(self.policy.settings)

    def policy_origin(self, key_path: str) -> str:
        return self.policy.origin_label(key_path)

    def check_policy_change(self) -> Any:
        """重新读取磁盘策略并比较启动时快照；不热更新，仅返回变更并标记待重启。"""
        from .. import policy as policy_module

        fresh = policy_module.load_policy(
            self.policy_path, trust_path=self.policy_trust_path
        )
        change = policy_module.compare_policy_snapshots(self.policy, fresh)
        if change.changed:
            self.policy_pending_change = change
            self.policy_pending = fresh
        else:
            self.policy_pending_change = None
            self.policy_pending = None
        return change

    def policy_compliance_report(self) -> Dict[str, Any]:
        """生成当前生效策略的合规结论（可导出 JSON）。"""
        from .. import policy as policy_module

        effective = {key: self.get(key) for key in self.policy.settings}
        return policy_module.compliance_report(
            self.policy,
            effective=effective,
            app_version=APP_VERSION,
            pending_change=self.policy_pending_change,
        )

    # ---------- 持久化 ----------
    def _load(self) -> Dict[str, Any]:
        raw, error = store.load(self.path)
        if error is not None:
            store.quarantine(self.path, error)
            return copy.deepcopy(DEFAULTS)
        if raw is None:                 # 首次运行：不写盘，等 UI 首次保存
            return copy.deepcopy(DEFAULTS)

        # 旧版的裸进程名在 schema 里会被规范化成 name:；先记一笔，
        # 让 UI 只在真正发生迁移时提示一次，而不是每次启动都打扰。
        legacy_ignore = _has_legacy_ignore(raw)
        self.legacy_ignore_detected = legacy_ignore

        # v5 起历史改存 history.jsonl：在做迁移（会摘掉 meta.history）之前先把旧记录取出来
        legacy_history = None
        meta = raw.get("meta")
        if isinstance(meta, dict):
            legacy_history = meta.pop("history", None)

        # 先迁移「用户真实数据」，再补默认值：否则 DEFAULTS 预先把新键填好，
        # 迁移就分不清「用户本来就有」和「默认值补的」（density vs compact_mode 即如此）。
        data, migrated = migrations.run(raw)
        data = deep_merge(DEFAULTS, data)
        fixed = normalize(data)
        # agents.rules 里混入非对象条目时，任何按 rule.get(...) 读规则的路径都会
        # 抛 AttributeError（连 Config() 和规则页都起不来）。加载时统一滤掉。
        agents = data.get("agents")
        if isinstance(agents, dict):
            rules = agents.get("rules")
            if isinstance(rules, list) and any(not isinstance(rule, dict) for rule in rules):
                agents["rules"] = [rule for rule in rules if isinstance(rule, dict)]
                fixed = True
        if legacy_ignore:
            monitor = data.setdefault("monitor", {})
            monitor["ignore_scope_notice"] = True
            monitor.setdefault("ignore_scope_toast_shown", False)
            migrated = True
        self.migrated = migrated or fixed
        if self.migrated:
            logger.info(
                "配置已升级到 v%d%s", CONFIG_VERSION, "（并修正了越界/非法值）" if fixed else ""
            )
        if isinstance(legacy_history, list) and self.history_store.migrate_from(legacy_history):
            self.migrated = True
        return data

    def _apply_rules_file(self, data: Dict[str, Any]) -> str:
        """把 rules.json 覆盖层合进规则表（字段级覆盖，新 id 追加）。

        只在内存里合，不写回 config.json——否则「删掉 rules.json」就回不去了。
        为了做到这点这里记两本账：文件新增的 id、文件改过的字段的原始值。
        `_rules_for_disk()` 在保存时把这两类改动撤掉，config.json 里永远只有
        「UI 的结果」，rules.json 永远是唯一来源。

        返回 rules.json 的解析错误（空串表示没问题）：坏文件被静默忽略时，
        用户点「重载」看到「已重载 N 条规则」会以为改动生效了。
        """
        self._external_rule_ids: set = set()
        self._external_fields: Dict[str, Dict[str, Any]] = {}
        overrides, error = rules_store.load(self.rules_path)
        if not overrides:
            return error
        agents = data.get("agents")
        if not isinstance(agents, dict):
            agents = {}
            data["agents"] = agents
        base = [rule for rule in (agents.get("rules") or []) if isinstance(rule, dict)]
        index = {str(rule.get("id")): rule for rule in base}
        for override in overrides:
            rule_id = str(override.get("id"))
            target = index.get(rule_id)
            if target is None:
                self._external_rule_ids.add(rule_id)
                continue
            originals = self._external_fields.setdefault(rule_id, {})
            for field in override:
                if field in ("id", "builtin"):
                    continue
                if field not in originals:
                    original = target.get(field, _MISSING)
                    # 注意不要 deepcopy 哨兵：deepcopy(object()) 会造出一个新对象，
                    # 后面 `is _MISSING` 就失效了（曾因此把 object() 写进 JSON）
                    originals[field] = _MISSING if original is _MISSING else copy.deepcopy(original)
        agents["rules"] = rules_store.apply(base, overrides)
        logger.info(
            "rules.json 已生效：%d 条覆盖/追加（新增 %d 条）← %s",
            len(overrides),
            len(self._external_rule_ids),
            self.rules_path,
        )
        return ""

    def _rules_for_disk(self) -> List[Dict[str, Any]]:
        """保存到 config.json 的规则：剔除 rules.json 新增的条目、还原它改过的字段。"""
        if not self._external_rule_ids and not self._external_fields:
            return copy.deepcopy(self.rules)
        result: List[Dict[str, Any]] = []
        for rule in self.rules:
            rule_id = str(rule.get("id"))
            if rule_id in self._external_rule_ids:
                continue
            cleaned = copy.deepcopy(rule)
            for field, original in self._external_fields.get(rule_id, {}).items():
                if original is _MISSING:
                    cleaned.pop(field, None)
                else:
                    cleaned[field] = copy.deepcopy(original)
            result.append(cleaned)
        return result

    def block_save(self, blocked: bool = True) -> None:
        """锁定 / 解锁配置写盘；恢复备份后重启失败时用它保护磁盘上的新配置。"""
        self._save_blocked = bool(blocked)

    def add_save_failed_listener(self, callback: Callable[[str], None]) -> None:
        """登记配置写盘失败回调（GUI 用它给出全局提示）。"""
        if callback not in self._save_failed_listeners:
            self._save_failed_listeners.append(callback)

    def _notify_save_failed(self, message: str) -> None:
        for callback in list(self._save_failed_listeners):
            try:
                callback(message)
            except Exception:  # noqa: BLE001 - 提示失败不能反过来打断保存流程
                logger.exception("配置保存失败回调异常")

    def _rule_error(self, message: str) -> bool:
        self.last_rule_error = message
        logger.warning("规则修改失败：%s", message)
        return False

    def rule_external_fields(self, rule_id: str) -> set:
        """返回该规则中由 rules.json 覆盖的字段名集合（供 UI 提示）。"""
        return set(self._external_fields.get(str(rule_id), {}).keys())

    def is_external_rule(self, rule_id: str) -> bool:
        """该规则是否由 rules.json 追加（config.json 不保存它）。"""
        return str(rule_id) in self._external_rule_ids

    def save(self) -> bool:
        """落盘。config.json 里不保留 rules.json 带来的改动（见 `_rules_for_disk`）。"""
        if self._save_blocked:
            logger.warning("配置写入已锁定（等待手动重启），本次保存已跳过")
            return False
        try:
            # 企业策略值只在内存生效：写盘前把策略管理的键换回用户层原值，
            # 写完再恢复，保证 config.json 永远不固化策略值（取消策略后用户设置照旧）。
            policy_saved: List[tuple[str, Any]] = []
            for key in self._policy_user_values:
                policy_saved.append((key, self._raw_get(key)))
                had, original = self._policy_user_values[key]
                if had:
                    self._raw_set(key, copy.deepcopy(original))
                else:
                    self._raw_delete(key)
            live_rules = None
            if self._external_rule_ids or self._external_fields:
                agents = self.data.setdefault("agents", {})
                live_rules = agents.get("rules")
                agents["rules"] = self._rules_for_disk()
            try:
                store.save(self.path, self.data)
            finally:
                if live_rules is not None:
                    self.data.setdefault("agents", {})["rules"] = live_rules
                for key, value in policy_saved:
                    if value is _MISSING:
                        self._raw_delete(key)
                    else:
                        self._raw_set(key, value)
            self.migrated = False
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("保存配置失败: %s", exc)
            self._notify_save_failed(f"保存配置失败：{exc}")
            return False

    # ---------- 读写 ----------
    def get(self, key_path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in key_path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, key_path: str, value: Any, autosave: bool = True) -> bool:
        """写入配置项；autosave 时返回是否落盘成功，失败会回滚内存值。

        企业策略管理的键是只读的：直接拒绝并记录 `last_policy_error`，不改内存也不写盘。
        """
        if self.is_managed(key_path):
            self.last_policy_error = (
                f"配置项 {key_path} 由企业策略管理（{self.policy_origin(key_path)}），本地修改已忽略"
            )
            logger.info(self.last_policy_error)
            return False
        self.last_policy_error = ""
        parts = key_path.split(".")
        node = self.data
        for part in parts[:-1]:
            if part not in node or not isinstance(node[part], dict):
                node[part] = {}
            node = node[part]

        if key_path not in KNOWN_KEYS and key_path not in self._warned_keys:
            # 不阻止写入（保持扩展性），但要能把拼错键暴露出来
            self._warned_keys.add(key_path)
            logger.warning("写入未在 schema 中登记的配置键: %s", key_path)

        # 已知键一律过一遍类型/范围校验，非法值回落到该字段默认值（而不是 None）
        section_default = DEFAULTS.get(parts[0], {}).get(parts[-1]) if len(parts) == 2 else None
        value = coerce_value(key_path, value, section_default)

        last = parts[-1]
        had_old = last in node
        old = copy.deepcopy(node.get(last)) if had_old else _MISSING
        # ui.motion_level 与旧键 ui.show_animations 双向同步：老脚本 / 旧配置只写
        # 布尔键时也要得到一致的三档结果，写盘失败时一起回滚。
        companion_key: Optional[str] = None
        companion_old: Any = _MISSING
        companion_value: Any = None
        if key_path == "ui.motion_level":
            companion_key, companion_value = "show_animations", value != "off"
        elif key_path == "ui.show_animations":
            companion_key, companion_value = "motion_level", "full" if value else "off"
        if companion_key is not None:
            companion_old = copy.deepcopy(node.get(companion_key)) if companion_key in node else _MISSING
            node[companion_key] = companion_value
        node[last] = value
        if not autosave:
            return True
        if self.save():
            return True
        if had_old:
            node[last] = old
        else:
            node.pop(last, None)
        if companion_key is not None:
            if companion_old is _MISSING:
                node.pop(companion_key, None)
            else:
                node[companion_key] = companion_old
        return False

    def snapshot(self) -> Dict[str, Any]:
        """整份深拷贝，供后台线程安全读取（配置大时可改用 section()）。"""
        return copy.deepcopy(self.data)

    def section(self, name: str) -> Dict[str, Any]:
        """单个分组的深拷贝，避免为了 8 个键拷贝 120 条历史。"""
        node = self.data.get(name, {})
        return copy.deepcopy(node) if isinstance(node, dict) else {}

    # ---------- 规则管理 ----------
    @property
    def rules(self) -> List[Dict[str, Any]]:
        return self.data.setdefault("agents", {}).setdefault("rules", [])

    def get_rule(self, rule_id: str) -> Optional[Dict[str, Any]]:
        return next((r for r in self.rules if r.get("id") == rule_id), None)

    # ---------- 一键优化跳过名单 ----------
    def _raw_cleanup_skip_ids(self) -> List[str]:
        """配置里原始跳过规则 id（去重、保留顺序，不做过期 / 存在性过滤）。"""
        values = self.get("cleanup.skip_rule_ids", [])
        if not isinstance(values, list):
            return []
        result: List[str] = []
        for value in values:
            rule_id = str(value or "").strip()
            if rule_id and rule_id not in result:
                result.append(rule_id)
        return result

    def _cleanup_skip_until_map(self) -> Dict[str, float]:
        """限时跳过到期时间表；丢掉非法条目，避免坏数据拖垮整份名单。"""
        raw = self.get("cleanup.skip_until", {})
        if not isinstance(raw, dict):
            return {}
        result: Dict[str, float] = {}
        for key, value in raw.items():
            rule_id = str(key or "").strip()
            try:
                until = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if rule_id and math.isfinite(until) and until > 0:
                result[rule_id] = until
        return result

    def cleanup_skip_ids(self, now: Optional[float] = None) -> List[str]:
        """返回仍然生效的跳过规则 id（去重、过滤已删除规则与已到期限时项）。

        配置里可能留着已被删除的自定义规则 id，或限时跳过已经到期的条目；
        直接拿来做集合判断会让「跳过 N 个」的计数虚高，所以对外统一走这里。
        读取时按 `now` 过滤，不写盘；需要把到期项落盘请调用
        `expire_cleanup_skips()`（主窗口扫描、CLI 与对话框都会触发）。
        """
        valid = {str(rule.get("id")) for rule in self.rules if rule.get("id")}
        cutoff = time.time() if now is None else float(now)
        until_map = self._cleanup_skip_until_map()
        managed = self.is_managed("cleanup.skip_rule_ids")
        result: List[str] = []
        for rule_id in self._raw_cleanup_skip_ids():
            if rule_id not in valid or rule_id in result:
                continue
            until = until_map.get(rule_id)
            if not managed and until is not None and until <= cutoff:
                continue
            result.append(rule_id)
        return result

    def cleanup_skip_until(self, rule_id: str, now: Optional[float] = None) -> Optional[float]:
        """当前生效的限时跳过到期时间戳；永久跳过或未跳过返回 None。"""
        rule_id = str(rule_id or "").strip()
        if not rule_id or rule_id not in self.cleanup_skip_ids(now=now):
            return None
        return self._cleanup_skip_until_map().get(rule_id)

    def cleanup_skip_remaining(self, rule_id: str, now: Optional[float] = None) -> Optional[float]:
        """限时跳过剩余秒数；永久跳过或未跳过返回 None。"""
        cutoff = time.time() if now is None else float(now)
        until = self.cleanup_skip_until(rule_id, now=cutoff)
        if until is None:
            return None
        return max(0.0, until - cutoff)

    def expire_cleanup_skips(self, now: Optional[float] = None) -> List[str]:
        """把已到期的限时跳过移出名单并落盘；返回本次恢复的规则 id。

        企业策略托管 `cleanup.skip_rule_ids` 时不改动名单（策略优先）。
        写盘失败会回滚内存中的名单与到期表，避免界面显示已恢复、重启后又回来。
        """
        if self.is_managed("cleanup.skip_rule_ids"):
            return []
        cutoff = time.time() if now is None else float(now)
        valid = {str(rule.get("id")) for rule in self.rules if rule.get("id")}
        raw_before = self.get("cleanup.skip_rule_ids", [])
        before_list = list(raw_before) if isinstance(raw_before, list) else []
        until_before = self._cleanup_skip_until_map()
        raw_ids = self._raw_cleanup_skip_ids()
        expired: List[str] = []
        keep: List[str] = []
        for rule_id in raw_ids:
            until = until_before.get(rule_id)
            if rule_id in valid and until is not None and until <= cutoff:
                expired.append(rule_id)
                continue
            keep.append(rule_id)
        if not expired:
            return []
        after_until = {
            rule_id: until
            for rule_id, until in until_before.items()
            if rule_id not in expired
        }
        if not self.set("cleanup.skip_rule_ids", keep, autosave=False):
            return []
        if not self.set("cleanup.skip_until", after_until, autosave=False):
            self.set("cleanup.skip_rule_ids", before_list, autosave=False)
            return []
        if self.save():
            return expired
        self.set("cleanup.skip_rule_ids", before_list, autosave=False)
        self.set("cleanup.skip_until", until_before, autosave=False)
        return []

    def is_cleanup_skipped(self, rule_id: str, now: Optional[float] = None) -> bool:
        return rule_id in self.cleanup_skip_ids(now=now)

    def set_cleanup_skip(
        self,
        rule_id: str,
        skipped: bool,
        *,
        days: Optional[float] = None,
        until: Optional[float] = None,
        now: Optional[float] = None,
    ) -> bool:
        """加入/移出「一键优化跳过名单」并落盘；成功返回 True。

        - 默认加入为永久跳过；传 `days`（天数）或 `until`（epoch 秒）为限时跳过，
          到期后由 `expire_cleanup_skips()` 自动恢复。
        - 只对存在的规则生效；写盘失败会回滚内存值（名单与到期表一起），
          避免界面显示已跳过、重启后却恢复原样。
        - 已经在名单里再加入 / 不在名单里再移出按幂等处理，返回 False 且不写盘。
        """
        rule_id = str(rule_id or "").strip()
        if not rule_id or not self.get_rule(rule_id):
            return False
        cutoff = time.time() if now is None else float(now)
        current = self.cleanup_skip_ids(now=cutoff)
        raw_before = self.get("cleanup.skip_rule_ids", [])
        before_list = list(raw_before) if isinstance(raw_before, list) else []
        until_before_raw = self.get("cleanup.skip_until", {})
        before_until = (
            copy.deepcopy(until_before_raw) if isinstance(until_before_raw, dict) else {}
        )
        if skipped:
            if rule_id in current:
                return False
            if days is not None and until is not None:
                return False
            until_ts: Optional[float]
            if days is not None:
                try:
                    day_value = float(days)
                except (TypeError, ValueError, OverflowError):
                    return False
                if not math.isfinite(day_value) or day_value <= 0:
                    return False
                until_ts = cutoff + day_value * 86400.0
            elif until is not None:
                try:
                    until_ts = float(until)
                except (TypeError, ValueError, OverflowError):
                    return False
                if not math.isfinite(until_ts) or until_ts <= cutoff:
                    return False
            else:
                until_ts = None
            after = current + [rule_id]
            before_map = self._cleanup_skip_until_map()
            after_until = {rid: ts for rid, ts in before_map.items() if rid in current}
            if until_ts is not None:
                after_until[rule_id] = until_ts
            else:
                after_until.pop(rule_id, None)
        else:
            if rule_id not in current:
                return False
            after = [value for value in current if value != rule_id]
            before_map = self._cleanup_skip_until_map()
            after_until = {
                rid: ts for rid, ts in before_map.items() if rid in after
            }
        if not self.set("cleanup.skip_rule_ids", after, autosave=False):
            return False
        if not self.set("cleanup.skip_until", after_until, autosave=False):
            self.set("cleanup.skip_rule_ids", before_list, autosave=False)
            return False
        if self.save():
            return True
        self.set("cleanup.skip_rule_ids", before_list, autosave=False)
        self.set("cleanup.skip_until", before_until, autosave=False)
        return False

    def clear_cleanup_skips(self) -> bool:
        """清空整份跳过名单与限时到期表；本来为空或写盘失败返回 False。"""
        raw_before = self.get("cleanup.skip_rule_ids", [])
        before_list = list(raw_before) if isinstance(raw_before, list) else []
        until_before_raw = self.get("cleanup.skip_until", {})
        before_until = (
            copy.deepcopy(until_before_raw) if isinstance(until_before_raw, dict) else {}
        )
        if not before_list and not before_until:
            return False
        if not self.set("cleanup.skip_rule_ids", [], autosave=False):
            return False
        if not self.set("cleanup.skip_until", {}, autosave=False):
            self.set("cleanup.skip_rule_ids", before_list, autosave=False)
            return False
        if self.save():
            return True
        self.set("cleanup.skip_rule_ids", before_list, autosave=False)
        self.set("cleanup.skip_until", before_until, autosave=False)
        return False

    # ---- 保护名单（v0.50.0）----
    def protected_process_names(self) -> List[str]:
        """用户追加的保护进程名：去重、小写、跳过硬保护里已有的。

        硬保护名单在 `memory.HARD_PROTECTED_NAMES` 里写死并永远生效；
        这里只关心用户自己加的，界面上也只让删这些。
        """
        from ..memory import HARD_PROTECTED_NAMES

        values = self.get("cleanup.protected_process_names", [])
        if not isinstance(values, list):
            return []
        result: List[str] = []
        for value in values:
            name = str(value or "").strip().lower()
            if name and name not in HARD_PROTECTED_NAMES and name not in result:
                result.append(name)
        return result

    def set_protected_process_names(self, names: Any) -> bool:
        """整份替换保护名单并落盘；写盘失败回滚内存值，返回 False。"""
        before = self.get("cleanup.protected_process_names", [])
        before_list = list(before) if isinstance(before, list) else []
        clean: List[str] = []
        for value in names or []:
            name = str(value or "").strip().lower()
            if name and name not in clean:
                clean.append(name)
        if not self.set("cleanup.protected_process_names", clean, autosave=False):
            return False
        if self.save():
            return True
        self.set("cleanup.protected_process_names", before_list, autosave=False)
        return False

    def add_rule(self, rule: Dict[str, Any]) -> bool:
        self.last_rule_error = ""
        if not rule.get("id"):
            return self._rule_error("规则缺少 id")
        if self.get_rule(rule["id"]):
            return self._rule_error("规则 id 重复")
        rule = copy.deepcopy(rule)
        rule.setdefault("builtin", False)
        rule.setdefault("enabled", True)
        rule.setdefault("color", "#00E5CC")
        self.rules.append(rule)
        if not self.save():
            self.rules.pop()
            return self._rule_error("保存配置失败，规则未添加")
        return True

    def add_rules(self, rules: Sequence[Dict[str, Any]]) -> int:
        """批量追加规则，只落盘一次；返回实际新增条数。

        导入模板时逐条 add_rule 会写 N 次 config.json，还会在 UI 侧触发 N 次重扫。
        这里跳过缺 id / id 重复的条目，其余一次写盘。
        """
        added = 0
        existing = {str(rule.get("id")) for rule in self.rules}
        new_ids: set = set()
        for raw in rules:
            rule = copy.deepcopy(raw)
            rule_id = str(rule.get("id") or "")
            if not rule_id or rule_id in existing:
                continue
            rule.setdefault("builtin", False)
            rule.setdefault("enabled", True)
            rule.setdefault("color", "#00E5CC")
            self.rules.append(rule)
            existing.add(rule_id)
            new_ids.add(rule_id)
            added += 1
        if added and not self.save():
            # 写盘失败时回滚本次新增，避免界面显示“已导入”但重启后全丢
            self.rules[:] = [
                rule for rule in self.rules if str(rule.get("id")) not in new_ids
            ]
            self._rule_error("保存配置失败，导入的规则未写入")
            return 0
        return added

    def update_rule(self, rule_id: str, changes: Dict[str, Any]) -> bool:
        """修改规则并落盘；写盘失败回滚内存；rules.json 覆盖的字段拒绝静默改写。"""
        self.last_rule_error = ""
        rule = self.get_rule(rule_id)
        if not rule:
            return self._rule_error("规则不存在")
        if self.is_external_rule(rule_id):
            return self._rule_error("该规则由 rules.json 追加，请直接编辑 rules.json")
        blocked = sorted(
            key for key in changes
            if key not in ("id", "builtin")
            and key in self._external_fields.get(str(rule_id), {})
        )
        if blocked:
            return self._rule_error(
                f"字段 {', '.join(blocked)} 由 rules.json 覆盖，请先编辑 rules.json 关闭覆盖"
            )
        before = {
            key: copy.deepcopy(rule.get(key, _MISSING))
            for key in changes
            if key not in ("id", "builtin")
        }
        for key, value in changes.items():
            if key in ("id", "builtin"):
                continue
            rule[key] = value
        if self.save():
            return True
        for key, old in before.items():
            if old is _MISSING:
                rule.pop(key, None)
            else:
                rule[key] = old
        return self._rule_error("保存配置失败，规则修改未生效")

    def move_rule(self, rule_id: str, delta: int) -> bool:
        """在规则表里上移 / 下移一位；顺序即匹配优先级（先命中者生效）。

        返回 False 表示没动：id 不存在、delta 为 0、已经在顶 / 底，或触碰
        rules.json 追加规则（它们固定排在末尾，只能改 rules.json）。
        """
        self.last_rule_error = ""
        rules = self.rules
        rule_id = str(rule_id)
        index = next((pos for pos, rule in enumerate(rules) if rule.get("id") == rule_id), -1)
        if index < 0 or not delta:
            return False
        if self.is_external_rule(rule_id):
            return self._rule_error("该规则由 rules.json 追加，请编辑 rules.json 调整位置")
        target = index + int(delta)
        if target < 0 or target >= len(rules):
            return False
        current = [str(rule.get("id", "")) for rule in rules]
        external_count = sum(1 for rid in current if rid in self._external_rule_ids)
        non_external_end = len(rules) - external_count
        if target >= non_external_end:
            return self._rule_error(
                "rules.json 追加的规则固定排在末尾，不能用上移/下移跨越，请直接编辑 rules.json"
            )
        rules[index], rules[target] = rules[target], rules[index]
        if self.save():
            return True
        rules[index], rules[target] = rules[target], rules[index]
        return self._rule_error("保存配置失败，规则顺序未改变")

    def reorder_rules(self, ordered_ids: Sequence[str]) -> bool:
        """按给定 id 顺序整体重排；必须恰好覆盖当前全部规则，否则拒绝。

        rules.json 追加规则固定连续排在末尾，且相互顺序不能改；普通规则之间
        可自由重排（包括拖拽 / 上移 / 撤销）。只有把外部规则插到普通规则中间、
        或调整外部规则顺序时才拒绝。
        """
        self.last_rule_error = ""
        rules = self.rules
        current = [str(rule.get("id", "")) for rule in rules]
        ordered = [str(rule_id) for rule_id in ordered_ids]
        if len(ordered) != len(current) or set(ordered) != set(current):
            return False
        external_current = [
            rule_id for rule_id in current if rule_id in self._external_rule_ids
        ]
        if external_current:
            external_ordered = [
                rule_id for rule_id in ordered if rule_id in self._external_rule_ids
            ]
            if external_ordered != external_current or ordered[-len(external_current):] != external_current:
                return self._rule_error(
                    "rules.json 追加的规则固定排在末尾，不能与其它规则混排，请直接编辑 rules.json"
                )
        before = list(rules)
        by_id = {str(rule.get("id", "")): rule for rule in rules}
        if [by_id[rule_id] for rule_id in ordered] == rules:
            return True
        rules[:] = [by_id[rule_id] for rule_id in ordered]
        if self.save():
            return True
        rules[:] = before
        return self._rule_error("保存配置失败，规则顺序未改变")

    def remove_rule(self, rule_id: str) -> bool:
        """内置规则只允许禁用，不允许删除；rules.json 追加的规则也需改文件。"""
        self.last_rule_error = ""
        rule = self.get_rule(rule_id)
        if not rule:
            return False
        if rule.get("builtin"):
            return self._rule_error("内置规则不允许删除，可取消启用")
        if self.is_external_rule(rule_id):
            return self._rule_error("该规则来自 rules.json，请直接编辑 rules.json 删除")
        before = list(self.rules)
        self.rules[:] = [r for r in self.rules if r.get("id") != rule_id]
        if self.save():
            return True
        self.rules[:] = before
        return self._rule_error("保存配置失败，规则未删除")

    def enabled_rules(self) -> List[Dict[str, Any]]:
        return [copy.deepcopy(r) for r in self.rules if r.get("enabled", True)]

    def reset_rules(self) -> bool:
        """恢复内置规则：保留自定义规则，重置内置规则为默认值并重新启用。

        有 rules.json 时要按重置后的 config 基线重新合入覆盖层，否则重置只改了
        内存、覆盖字段仍被旧账本锁死，且和下次启动的结果不一致。
        """
        self.last_rule_error = ""
        before = list(self.rules)
        before_ext_ids = set(self._external_rule_ids)
        before_ext_fields = copy.deepcopy(self._external_fields)
        disk_rules = self._rules_for_disk()
        custom = [copy.deepcopy(r) for r in disk_rules if not r.get("builtin")]
        self._external_rule_ids = set()
        self._external_fields = {}
        self.data.setdefault("agents", {})["rules"] = copy.deepcopy(DEFAULT_RULES) + custom
        if self.save():
            self.rules_load_error = self._apply_rules_file(self.data)
            return True
        self._external_rule_ids = before_ext_ids
        self._external_fields = before_ext_fields
        self.data.setdefault("agents", {})["rules"] = before
        return self._rule_error("保存配置失败，规则未恢复")

    def export_rules(self, path: Optional[str] = None) -> Optional[Path]:
        """把当前生效的规则导出成 rules.json；返回写出的路径，失败返回 None。"""
        target = Path(path).expanduser() if path else self.rules_path
        return rules_store.export(self.rules, target)

    def reload_rules_file(self) -> str:
        """重新读一次 rules.json，只替换规则表，返回错误说明（成功为空串）。

        旧实现直接 `self.data = self._load()`：整份重读 config.json，会把内存里
        尚未落盘的改动（设置页数值框有 400 ms 合并写盘窗口）一并回滚。用户在
        输入间隔里点了「重载 rules.json」，刚改的扫描间隔就静默消失了。
        现在只从磁盘取「规则基线」，其余分组保持内存现状。
        """
        base = copy.deepcopy(DEFAULT_RULES)
        raw, load_error = store.load(self.path)
        if load_error is None and raw is not None:
            migrated, _changed = migrations.run(copy.deepcopy(raw))
            rules = deep_merge(DEFAULTS, migrated).get("agents", {}).get("rules")
            if isinstance(rules, list) and rules:
                base = copy.deepcopy(rules)
        self.data.setdefault("agents", {})["rules"] = base
        error = self._apply_rules_file(self.data)
        self.rules_load_error = error
        return error

    # ---------- 清理历史（v5 起存在 history.jsonl，不再随配置写盘） ----------
    def history(self) -> List[Dict[str, Any]]:
        """按时间倒序的清理记录；有回读结果的挂到同一条上（`settle` 字段）。"""
        records = self.history_store.records()
        settles: Dict[str, Dict[str, Any]] = {}
        for row in self.settle_store.load():
            stamp = row.get("ref_ts")
            if stamp is None:
                continue
            try:
                settles[f"{float(stamp):.3f}"] = row
            except (TypeError, ValueError):
                continue
        if settles:
            for record in records:
                stamp = record.get("ts")
                if stamp is None:
                    continue
                try:
                    key = f"{float(stamp):.3f}"
                except (TypeError, ValueError):
                    continue
                match = settles.get(key)
                if match:
                    record["settle"] = match
        return records

    def add_history(self, record: Dict[str, Any]) -> None:
        self.history_store.append(record)

    def clear_history(self) -> bool:
        """清空全部清理历史；返回是否真的写盘成功。"""
        return bool(self.history_store.clear())

    def export_history_csv(
        self, path: str, records: Optional[List[Dict[str, Any]]] = None
    ) -> str:
        """把历史写 CSV，返回落盘的绝对路径（失败抛 OSError，由调用方提示）。

        records 为空时导出全部；记录页传入当前视图，导出才和表格一致。
        """
        data = self.history() if records is None else records
        target = history_store.write_history_csv(Path(path), data)
        return str(target)


__all__ = [
    "APP_NAME",
    "APP_VERSION",
    "CONFIG_VERSION",
    "DEFAULT_CONFIG",
    "DEFAULT_RULES",
    "Config",
    "deep_merge",
]
