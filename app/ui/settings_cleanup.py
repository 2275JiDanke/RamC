"""
settings_cleanup.py - 设置页「清理策略」卡

v0.27.0 从 settings.py 拆出的第五块。这里管的是「清什么、多激进、清谁不清谁」：
两级清理开关、Standby 三态、代价采样窗口、一键优化跳过名单、新手引导入口。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性与装配方法；
控件属性名与信号契约不变（主窗口 refresh_cleanup_skip 等调用照旧）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from ..core import eco, i18n, scene_policy, scene_presets, time_policy
from ..core import llm as llm_core
from ..core.config import Config
from . import scene_policy_text
from . import tokens as tk
from .components import Card, Segmented, SettingRow, Switch, make_flow_host
from .safe_text import escape_qt_text
from .settings_dialogs import CleanupSkipDialog

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


_LLM_ENABLED_KEY = {
    "ollama": "ollama_enabled",
    "lmstudio": "lmstudio_enabled",
    "comfyui": "comfyui_enabled",
}


class SettingsCleanupMixin(_PageBase):
    """设置 → 运行 → 清理策略。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    seg_standby: Segmented
    lbl_cleanup_skip: QLabel
    btn_manage_cleanup_skip: QPushButton
    btn_clear_cleanup_skip: QPushButton
    btn_show_guide: QPushButton
    cleanupSkipChanged: Signal
    ecoRestoreRequested: Signal
    scenePrepareRequested: Signal
    sceneRestoreRequested: Signal
    statusMessage: Signal
    guideRequested: Signal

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
    ) -> None:
        raise NotImplementedError

    def _on_choice_changed(
        self,
        key: str,
        value: str,
        widget: Optional[Any] = None,
        options: Optional[List[str]] = None,
    ) -> None:
        raise NotImplementedError

    def _time_window_row(self, card: Card, title: str, prefix: str, desc: str = "") -> None:
        """beta0.0.9（AP155）：HH:MM 起止时间输入，非法值回退旧值并提示。"""
        token = tk.current()
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(token.sp(6))
        edits: list[QLineEdit] = []
        for suffix in ("start", "end"):
            key = f"cleanup.{prefix}_{suffix}"
            edit = QLineEdit(str(self.config.get(key, "09:00")))
            edit.setMaxLength(5)
            edit.setFixedWidth(token.sp(64))
            edit.setAlignment(Qt.AlignCenter)
            edit.setObjectName(f"time_{prefix}_{suffix}")

            def _commit(_text: str = "", k: str = key, w: QLineEdit = edit) -> None:
                raw = w.text().strip()
                parsed = time_policy.parse_hhmm(raw, fallback="")
                # 严格校验输入：parse_hhmm 对非法值返回 fallback，fallback="" 时仍返回 9*60
                parts = raw.split(":")
                valid = False
                if len(parts) == 2:
                    try:
                        hour, minute = int(parts[0]), int(parts[1])
                        valid = 0 <= hour <= 23 and 0 <= minute <= 59
                    except (TypeError, ValueError):
                        valid = False
                if not valid:
                    old = str(self.config.get(k, "09:00"))
                    w.setText(old)
                    self.statusMessage.emit(i18n.tr("时间格式应为 HH:MM，例如 09:00"))
                    return
                normalized = f"{hour:02d}:{minute:02d}"
                w.setText(normalized)
                if normalized != str(self.config.get(k, "")) and not self.config.set(k, normalized):
                    self.statusMessage.emit(i18n.tr("保存设置失败"))
                _ = parsed

            edit.editingFinished.connect(_commit)
            edits.append(edit)
            layout.addWidget(edit)
            if suffix == "start":
                sep = QLabel("–")
                sep.setTextFormat(Qt.PlainText)
                layout.addWidget(sep)
        holder.setFixedWidth(token.sp(160))
        card.body.addWidget(SettingRow(title, desc, holder))
        card.body.addSpacing(token.sp(2))

    # ---- 清理策略 ----
    def _build_cleanup(self) -> None:
        token = tk.current()
        card = self._card("清理策略", "两级清理：L1 进程工作集 · L2 系统缓存（需管理员）")
        self._switch_row(card, "清理选中应用的工作集（L1）", "cleanup.process_working_set")
        self._switch_row(
            card,
            "启用系统缓存清理（L2）",
            "cleanup.system_cache_enabled",
            "需要以管理员身份运行，普通权限会跳过",
        )
        standby_keys = ["off", "low", "all"]
        standby = str(self.config.get("cleanup.standby_mode", "all"))
        self.seg_standby = Segmented(
            ["不清理", "仅低优先级", "全部"],
            standby_keys.index(standby) if standby in standby_keys else 2,
        )
        self.seg_standby.changed.connect(
            lambda index, w=self.seg_standby, keys=standby_keys: self._on_choice_changed(
                "cleanup.standby_mode", keys[index], w, keys
            )
        )
        self._lock_for_policy(self.seg_standby, "cleanup.standby_mode")
        card.body.addWidget(
            SettingRow(
                "Standby 待机列表",
                "待机页是可回收的缓存；「仅低优先级」更温和，清掉后重新加载的代价更小",
                self.seg_standby,
            )
        )
        self._switch_row(
            card,
            "清理 Modified 已修改页",
            "cleanup.clean_modified_list",
            "更激进，可能带来短暂的磁盘读放大",
        )
        self._switch_row(card, "清理系统文件缓存", "cleanup.clean_file_cache")
        self._spin_row(
            card, "忽略小于该值的进程", "cleanup.min_process_memory_mb", 0, 2000, " MB", 10
        )
        self._spin_row(card, "代价采样窗口", "cleanup.cost_sample_ms", 0, 3000, " ms", 50)
        hint = QLabel("清理后等这么久再读缺页与磁盘增量；0 表示不采样，重型应用建议 500~1000 ms")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        card.body.addWidget(hint)
        self._switch_row(
            card,
            "收进托盘后降低自身内存占用",
            "ui.trim_on_hide",
            "窗口不可见时把自己闲置的工作集还给系统（任务管理器显示的内存会掉到 30 MB 上下）；"
            "再打开时需要重新读回页面，首次点击可能慢几十毫秒",
        )

        skip_wrap = QWidget()
        skip_row = QHBoxLayout(skip_wrap)
        skip_row.setContentsMargins(0, 0, 0, 0)
        skip_row.setSpacing(token.sp(8))
        self.lbl_cleanup_skip = QLabel()
        self.lbl_cleanup_skip.setTextFormat(Qt.PlainText)
        self.lbl_cleanup_skip.setObjectName("Hint")
        self.lbl_cleanup_skip.setWordWrap(True)
        skip_row.addWidget(self.lbl_cleanup_skip, 1)
        self.btn_manage_cleanup_skip = QPushButton("管理…")
        self.btn_manage_cleanup_skip.setObjectName("Soft")
        self.btn_manage_cleanup_skip.setCursor(Qt.PointingHandCursor)
        self.btn_manage_cleanup_skip.setFixedHeight(token.sp(26))
        self.btn_manage_cleanup_skip.clicked.connect(self._manage_cleanup_skips)
        skip_row.addWidget(self.btn_manage_cleanup_skip, 0)
        self.btn_clear_cleanup_skip = QPushButton("全部恢复")
        self.btn_clear_cleanup_skip.setObjectName("Soft")
        self.btn_clear_cleanup_skip.setCursor(Qt.PointingHandCursor)
        self.btn_clear_cleanup_skip.setFixedHeight(token.sp(26))
        self.btn_clear_cleanup_skip.clicked.connect(self._clear_cleanup_skips)
        skip_row.addWidget(self.btn_clear_cleanup_skip, 0)
        card.body.addWidget(
            SettingRow(
                "一键优化跳过名单",
                "「清理建议」里点「一键优化跳过」会加入；手动勾选清理不受影响",
                skip_wrap,
            )
        )
        self.refresh_cleanup_skip()

        protect_wrap = QWidget()
        protect_row = QHBoxLayout(protect_wrap)
        protect_row.setContentsMargins(0, 0, 0, 0)
        protect_row.setSpacing(token.sp(8))
        self.lbl_protect = QLabel()
        self.lbl_protect.setTextFormat(Qt.PlainText)
        self.lbl_protect.setObjectName("Hint")
        self.lbl_protect.setWordWrap(True)
        protect_row.addWidget(self.lbl_protect, 1)
        self.btn_manage_protect = QPushButton("管理…")
        self.btn_manage_protect.setObjectName("Soft")
        self.btn_manage_protect.setCursor(Qt.PointingHandCursor)
        self.btn_manage_protect.setFixedHeight(token.sp(26))
        self.btn_manage_protect.clicked.connect(self._manage_protect_list)
        protect_row.addWidget(self.btn_manage_protect, 0)
        card.body.addWidget(
            SettingRow(
                "保护名单",
                "这些进程永远不会被清理；系统关键进程由程序硬保护，只能追加不能移除",
                protect_wrap,
            )
        )
        self.refresh_protect_list()
        self._build_eco_card()
        self._build_llm_card()

        guide_wrap = QWidget()
        guide_row = QHBoxLayout(guide_wrap)
        guide_row.setContentsMargins(0, 0, 0, 0)
        guide_row.addStretch(1)
        self.btn_show_guide = QPushButton("重新显示")
        self.btn_show_guide.setObjectName("Soft")
        self.btn_show_guide.setCursor(Qt.PointingHandCursor)
        self.btn_show_guide.clicked.connect(self.guideRequested.emit)
        guide_row.addWidget(self.btn_show_guide)
        card.body.addWidget(
            SettingRow(
                "新手引导",
                "控制台顶部的「三步上手」收起后，可在这里重新显示",
                guide_wrap,
            )
        )

    # ---- 省内存模式（实验，v0.53.0） ----
    def _build_eco_card(self) -> None:
        """仅 Windows 11 显示；默认关闭，关闭时自动恢复已作用进程。"""
        supported, _reason = eco.is_supported()
        if not supported:
            return
        token = tk.current()
        card = self._card(
            "省内存模式（实验）",
            "减少后台程序的调度机会，把 CPU 与内存页优先权让给前台；不会减少内存占用",
        )
        self._switch_row(
            card,
            "开启省内存模式（实验）",
            "eco.enabled",
            "默认关闭；关闭后会立即恢复所有已作用进程的默认调度。前台窗口、保护名单与本程序自身始终跳过",
        )
        self._switch_row(
            card,
            "EcoQoS 能效调度",
            "eco.use_eco_qos",
            "Windows 11 的 EXECUTION_SPEED 节流：CPU 调度降到「能效」档，前台缺 CPU 时优先让路",
        )
        self._switch_row(
            card,
            "降低进程优先级",
            "eco.lower_priority",
            "进程优先级类降到「低于正常」，恢复时写回原始值",
        )
        self._switch_row(
            card,
            "降低内存页优先级",
            "eco.memory_priority",
            "内存页优先级降到 2（正常 5）：系统内存吃紧时优先换出它的页面",
        )
        status_wrap = QWidget()
        status_row = QHBoxLayout(status_wrap)
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(token.sp(8))
        self.lbl_eco_status = QLabel()
        self.lbl_eco_status.setTextFormat(Qt.PlainText)
        self.lbl_eco_status.setObjectName("Hint")
        self.lbl_eco_status.setWordWrap(True)
        status_row.addWidget(self.lbl_eco_status, 1)
        self.btn_eco_restore = QPushButton("全部恢复")
        self.btn_eco_restore.setObjectName("Soft")
        self.btn_eco_restore.setCursor(Qt.PointingHandCursor)
        self.btn_eco_restore.setFixedHeight(token.sp(26))
        self.btn_eco_restore.clicked.connect(self.ecoRestoreRequested.emit)
        status_row.addWidget(self.btn_eco_restore, 0)
        card.body.addWidget(
            SettingRow(
                "当前状态",
                "在控制台右键某个应用可单独开启或恢复；进程退出后账本条目自动清理",
                status_wrap,
            )
        )
        self.refresh_eco_status()

    def refresh_eco_status(self) -> None:
        """刷新省内存模式状态行与「全部恢复」按钮（主窗口在应用/恢复后调用）。"""
        if not hasattr(self, "lbl_eco_status"):
            return
        store = self.config.eco_store
        entries = store.load()
        if not entries:
            self.lbl_eco_status.setText(i18n.tr("尚未作用于任何进程"))
            self.lbl_eco_status.setToolTip("")
            self.btn_eco_restore.setEnabled(False)
            return
        counts = eco.count_by_rule(entries)
        names: List[str] = []
        for rule_id in counts:
            rule = self.config.get_rule(rule_id) or {}
            names.append(str(rule.get("name") or rule_id))
        preview = i18n.join_list(names[:3]) + ("…" if len(names) > 3 else "")
        self.lbl_eco_status.setText(
            i18n.tr(
                "已作用于 {n} 个应用（{preview}）· {count} 个进程 · 减少调度机会，不减少内存占用",
                n=len(counts),
                preview=preview,
                count=len(entries),
            )
        )
        self.lbl_eco_status.setToolTip(
            escape_qt_text(
                "\n".join(f"· {entry.name}（PID {entry.pid}）" for entry in entries[:20])
            )
        )
        self.btn_eco_restore.setEnabled(True)

    # ---- 本地模型管理（v0.54.0，批次 AP35） ----
    def _llm_provider_row(
        self,
        card: Card,
        title: str,
        desc: str,
        enabled_key: str,
        port_key: str,
        default_port: int,
        attr: str,
    ) -> None:
        """一个本机服务一行：右侧端口号 + 独立开关，主机名固定 127.0.0.1 不可改。"""
        token = tk.current()
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(token.sp(8))
        spin = QSpinBox()
        spin.setRange(1, 65535)
        spin.setValue(int(self.config.get(port_key, default_port) or default_port))
        spin.setSuffix(" 端口")
        spin.setFixedWidth(token.sp(112))
        spin.valueChanged.connect(
            lambda val, k=port_key, w=spin: self._on_llm_port_changed(k, val, w)
        )
        row.addWidget(spin)
        switch = Switch(bool(self.config.get(enabled_key, True)))
        switch.toggled.connect(
            lambda value, k=enabled_key, w=switch: self._on_bool_changed(
                k, value, self._after_llm_toggle, w
            )
        )
        self._lock_for_policy(spin, port_key)
        self._lock_for_policy(switch, enabled_key)
        row.addWidget(switch)
        card.body.addWidget(SettingRow(title, desc, wrap))
        card.body.addSpacing(token.sp(2))
        setattr(self, f"spin_llm_{attr}_port", spin)
        setattr(self, f"sw_llm_{attr}", switch)

    def _build_llm_card(self) -> None:
        token = tk.current()
        card = self._card(
            "本地模型管理",
            "只访问本机 127.0.0.1：查看 Ollama / LM Studio / ComfyUI 已加载的模型并一键卸载；"
            "不连接外网，也不会把数据发到任何远端",
        )
        self.sw_llm_enabled = self._switch_row(
            card,
            "开启本地模型管理",
            "llm.enabled",
            "默认开启；关闭后控制台不再探测本机服务（不发起任何请求），卡片显示「已关闭」",
            on_change=lambda _value: self.refresh_llm_status(),
        )
        self._llm_provider_row(
            card,
            "Ollama",
            "探测 GET /api/ps；卸载调用 POST /api/generate（keep_alive: 0）",
            "llm.ollama_enabled",
            "llm.ollama_port",
            11434,
            "ollama",
        )
        self._llm_provider_row(
            card,
            "LM Studio",
            "探测 GET /api/v1/models（旧版自动回退 /api/v0/models）；卸载调用 POST /api/v1/models/unload",
            "llm.lmstudio_enabled",
            "llm.lmstudio_port",
            1234,
            "lmstudio",
        )
        self._llm_provider_row(
            card,
            "ComfyUI",
            "探测 GET /system_stats；释放调用 POST /free（unload_models + free_memory）",
            "llm.comfyui_enabled",
            "llm.comfyui_port",
            8188,
            "comfyui",
        )
        self.sw_llm_show_gpu = self._switch_row(
            card,
            "显示 NVIDIA 显存",
            "llm.show_gpu",
            "调用本机 nvidia-smi 只读查询显存占用；没有 NVIDIA 显卡时自动隐藏，不影响其它功能",
        )
        timeout_wrap = QWidget()
        timeout_row = QHBoxLayout(timeout_wrap)
        timeout_row.setContentsMargins(0, 0, 0, 0)
        timeout_row.setSpacing(token.sp(8))
        spin_timeout = QDoubleSpinBox()
        spin_timeout.setDecimals(1)
        spin_timeout.setSingleStep(0.1)
        spin_timeout.setRange(0.2, 3.0)
        spin_timeout.setValue(float(self.config.get("llm.timeout_sec", 0.8) or 0.8))
        spin_timeout.setSuffix(" 秒")
        spin_timeout.setFixedWidth(token.sp(112))
        spin_timeout.valueChanged.connect(
            lambda val, w=spin_timeout: self._on_llm_timeout_changed(val, w)
        )
        self._lock_for_policy(spin_timeout, "llm.timeout_sec")
        timeout_row.addWidget(spin_timeout)
        self.spin_llm_timeout = spin_timeout
        card.body.addWidget(
            SettingRow(
                "单次探测超时",
                "每个本机服务单独计时；超时只影响该服务的状态显示，探测在后台线程执行，不阻塞界面",
                timeout_wrap,
            )
        )
        card.body.addSpacing(token.sp(2))
        self.lbl_llm_status = QLabel()
        self.lbl_llm_status.setTextFormat(Qt.PlainText)
        self.lbl_llm_status.setObjectName("Hint")
        self.lbl_llm_status.setWordWrap(True)
        card.body.addWidget(self.lbl_llm_status)
        self.refresh_llm_status()

    def refresh_llm_status(self) -> None:
        """设置页底部状态行：汇总当前开关与端口，并提醒去控制台卡片操作。"""
        if not hasattr(self, "lbl_llm_status"):
            return
        if not bool(self.config.get("llm.enabled", True)):
            self.lbl_llm_status.setText(i18n.tr("已关闭：不会探测任何本机模型服务"))
            return
        parts: List[str] = []
        for provider in llm_core.PROVIDER_ORDER:
            enabled = bool(self.config.get(f"llm.{_LLM_ENABLED_KEY[provider]}", True))
            if not enabled:
                parts.append(i18n.tr("{name} 已关闭", name=llm_core.PROVIDER_NAMES[provider]))
                continue
            port = llm_core.port_for(self.config.section("llm"), provider)
            parts.append(f"{llm_core.PROVIDER_NAMES[provider]} 127.0.0.1:{port}")
        self.lbl_llm_status.setText(
            i18n.tr(
                "当前探测目标：{targets}；在控制台「本地模型」卡查看并一键卸载",
                targets=" · ".join(parts),
            )
        )

    def _on_llm_port_changed(self, key: str, value: int, widget=None) -> bool:
        ok = self._on_value_changed(key, value, widget)
        self.refresh_llm_status()
        return ok

    def _on_llm_timeout_changed(self, value: float, widget=None) -> bool:
        ok = self._on_value_changed("llm.timeout_sec", value, widget)
        self.refresh_llm_status()
        return ok

    def _after_llm_toggle(self, _value: bool) -> None:
        self.refresh_llm_status()

    # ---- 场景避让（v0.48.0） ----
    def _build_scene_avoid(self) -> None:
        from ..core.presence import Presence

        token = tk.current()
        card = self._card(
            "场景避让",
            i18n.tr(
                "进入游戏 / 会议前先整理一次并切换对应预设；场景开始后所有自动清理与告警避让，"
                "场景结束后恢复整理前的设置。场景内自动清理次数为 0，手动优化与手动清理始终可用"
            ),
        )
        # v0.68.0（AP82）：场景策略（进入前整理一次、结束后恢复原设置）
        self._scene_presence_snapshot = Presence()
        self._scene_on_battery = False
        policy_head = QLabel(i18n.tr("进入游戏 / 会议前整理一次，结束后恢复原设置"))
        policy_head.setTextFormat(Qt.PlainText)
        policy_head.setWordWrap(True)
        policy_head.setObjectName("FieldDesc")
        card.body.addWidget(policy_head)

        self.lbl_scene_policy_status = QLabel("")
        self.lbl_scene_policy_status.setTextFormat(Qt.PlainText)
        self.lbl_scene_policy_status.setWordWrap(True)
        self.lbl_scene_policy_status.setObjectName("Hint")
        card.body.addWidget(self.lbl_scene_policy_status)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(token.sp(8))
        self.btn_scene_prepare_gaming = QPushButton(i18n.tr("进入游戏前整理一次"))
        self.btn_scene_prepare_gaming.setObjectName("Primary")
        self.btn_scene_prepare_gaming.setCursor(Qt.PointingHandCursor)
        self.btn_scene_prepare_gaming.setToolTip(
            i18n.tr(
                "先把当前可清理项整理一次并切换到「游戏」预设；"
                "检测到全屏 / 游戏场景结束后自动恢复整理前的设置"
            )
        )
        self.btn_scene_prepare_gaming.clicked.connect(
            lambda: self.scenePrepareRequested.emit(scene_policy.KIND_GAMING)
        )
        self.btn_scene_prepare_meeting = QPushButton(i18n.tr("进入会议前整理一次"))
        self.btn_scene_prepare_meeting.setObjectName("Ghost")
        self.btn_scene_prepare_meeting.setCursor(Qt.PointingHandCursor)
        self.btn_scene_prepare_meeting.setToolTip(
            i18n.tr(
                "先把当前可清理项整理一次并切换到「会议 / 专注」预设；"
                "检测到会议结束后自动恢复整理前的设置"
            )
        )
        self.btn_scene_prepare_meeting.clicked.connect(
            lambda: self.scenePrepareRequested.emit(scene_policy.KIND_MEETING)
        )
        self.btn_scene_restore = QPushButton(i18n.tr("恢复原设置"))
        self.btn_scene_restore.setObjectName("Ghost")
        self.btn_scene_restore.setCursor(Qt.PointingHandCursor)
        self.btn_scene_restore.setToolTip(
            i18n.tr("立即恢复进入场景前的设置；场景期间你主动改动的项会保留")
        )
        self.btn_scene_restore.clicked.connect(self.sceneRestoreRequested.emit)
        actions_host = make_flow_host(
            [
                self.btn_scene_prepare_gaming,
                self.btn_scene_prepare_meeting,
                self.btn_scene_restore,
            ],
            h_spacing=token.sp(8),
            v_spacing=token.sp(8),
        )
        card.body.addWidget(actions_host)

        # 锁屏 / 电池 / 演示 / 会议规则当前状态（四语可视化）
        rules_head = QLabel(i18n.tr("当前规则状态"))
        rules_head.setTextFormat(Qt.PlainText)
        rules_head.setObjectName("FieldDesc")
        card.body.addWidget(rules_head)
        self._scene_rule_rows: dict[str, tuple[QLabel, QLabel]] = {}
        for key in ("lock", "battery", "presentation", "meeting"):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(token.sp(6))
            dot = QLabel("●")
            dot.setTextFormat(Qt.PlainText)
            dot.setFixedWidth(token.sp(12))
            dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            text = QLabel("")
            text.setTextFormat(Qt.PlainText)
            text.setWordWrap(True)
            text.setObjectName("FieldDesc")
            row.addWidget(dot, 0, Qt.AlignTop)
            row.addWidget(text, 1)
            card.body.addLayout(row)
            self._scene_rule_rows[key] = (dot, text)

        self._switch_row(
            card,
            "全屏应用与演示时避让",
            "cleanup.pause_on_fullscreen",
            "全屏游戏、全屏视频、PPT 演示期间不自动清理、不弹告警卡；"
            "系统用「全屏 / 演示」状态标记判断，不读取窗口标题与画面内容",
        )
        self._switch_row(
            card,
            "摄像头或麦克风占用时避让",
            "cleanup.pause_on_meeting",
            "视频会议、语音通话、录屏期间同样让路；"
            "只读系统里的「正在使用」标记，不打开设备、不读取声画",
        )
        self._switch_row(
            card,
            "前台应用正在使用时跳过它",
            "cleanup.skip_foreground_agent",
            "只影响定时清理与告警自动回收；你手动点的一键优化、单个应用清理不受影响",
        )
        self._switch_row(
            card,
            "锁屏时让路",
            "cleanup.pause_when_locked",
            "锁屏后不自动清理、不弹告警卡，解锁后下一次判定会补上；"
            "只看锁屏界面进程与输入桌面能否进入，不记录任何操作内容",
        )
        # beta0.0.9（AP155）：工作 / 游戏时段自动整理避让（手动清理始终可用）
        self._switch_row(
            card,
            "工作时段内不自动整理",
            "cleanup.work_hours_enabled",
            "只影响定时清理、自动回收与守护自动回收；手动一键优化与手动清理照常可用。"
            "支持跨午夜时段，例如 22:00–06:00",
        )
        self._time_window_row(card, "工作时段起止", "work_hours")
        self._switch_row(
            card,
            "工作时段仅工作日生效",
            "cleanup.work_hours_weekdays_only",
            "关闭后周末同样按该时段避让",
        )
        self._switch_row(
            card,
            "游戏时段内不自动整理",
            "cleanup.game_hours_enabled",
            "按固定时段避让；若游戏处于全屏 / 独占全屏，还会自动进入场景避让并恢复原设置",
        )
        self._time_window_row(card, "游戏时段起止", "game_hours")
        # beta0.0.3：性能守护（原游戏模式的通用化升级）
        self._build_guard_card()

    def sync_scene_preset_widget(self) -> None:
        """场景预设被外部（自适应默认 / 场景策略）改写后，同步分段控件选择。"""
        seg = getattr(self, "seg_scene_preset", None)
        if seg is None:
            return
        keys = list(scene_presets.PRESET_ORDER)
        current = scene_presets.preset_for_config(self.config)
        index = keys.index(current) if current in keys else len(keys) - 1
        seg.blockSignals(True)
        try:
            seg.setCurrentIndex(index, animate=False)
        except TypeError:
            seg.setCurrentIndex(index)
        finally:
            seg.blockSignals(False)
        self._refresh_scene_preset_label()

    def sync_scene_policy_snapshot(self, presence, on_battery: bool) -> None:
        """主窗口每轮扫描后同步当前场景 / 供电快照，刷新规则可视化。"""
        self._scene_presence_snapshot = presence
        self._scene_on_battery = bool(on_battery)
        self.refresh_scene_policy_state()

    def refresh_scene_policy_state(self) -> None:
        """刷新场景准备状态、按钮可用态与「当前规则状态」四行。

        AP114：主窗口每轮扫描都会调用一次；内容与样式都没变时直接跳过
        setText / setStyleSheet / 控件重绘，避免隐藏设置页也反复触发 QSS 更新。
        """
        if not hasattr(self, "lbl_scene_policy_status"):
            return
        from ..core.presence import Presence

        token = tk.current()
        presence = getattr(self, "_scene_presence_snapshot", Presence())
        on_battery = bool(getattr(self, "_scene_on_battery", False))
        state = scene_policy.armed_state(self.config)
        active = bool(
            state is not None and scene_policy.scene_matches(str(state.get("kind", "")), presence)
        )
        status_text = scene_policy_text.status_text(self.config, active=active)
        armed = state is not None
        lines = list(scene_policy_text.rule_lines(self.config, presence, on_battery))
        signature = (
            status_text,
            active,
            armed,
            str(self.config.get("scene.preset", "")),
            str(token.warning),
            str(token.text_dim),
            tuple((line.key, line.text, bool(line.blocked)) for line in lines),
        )
        if getattr(self, "_scene_policy_ui_signature", None) == signature:
            return
        self._scene_policy_ui_signature = signature
        self.lbl_scene_policy_status.setText(status_text)
        self.btn_scene_prepare_gaming.setEnabled(not armed)
        self.btn_scene_prepare_meeting.setEnabled(not armed)
        self.btn_scene_restore.setEnabled(armed)
        for line in lines:
            widgets = self._scene_rule_rows.get(line.key)
            if widgets is None:
                continue
            dot, text = widgets
            text.setText(line.text)
            color = token.warning if line.blocked else token.text_dim
            dot.setStyleSheet(f"color: {color};")
        self.sync_scene_preset_widget()

    def refresh_cleanup_skip(self) -> None:
        """把「一键优化跳过名单」同步到设置页，建议卡改动后由主窗口调用。"""
        import time as _time

        self.config.expire_cleanup_skips()
        ids = self.config.cleanup_skip_ids()
        if ids:
            labels: List[str] = []
            for rule_id in ids:
                rule = self.config.get_rule(rule_id) or {}
                name = str(rule.get("name") or rule_id)
                until = self.config.cleanup_skip_until(rule_id)
                if until is not None:
                    when = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(until))
                    labels.append(
                        i18n.tr("限时跳过：{name}（{when} 自动恢复）", name=name, when=when)
                    )
                else:
                    labels.append(name)
            preview = i18n.join_list(labels[:2]) + ("…" if len(labels) > 2 else "")
            self.lbl_cleanup_skip.setText(i18n.tr("{n} 个：{preview}", n=len(ids), preview=preview))
            self.lbl_cleanup_skip.setToolTip(
                escape_qt_text("一键优化会跳过：\n" + "\n".join(f"· {name}" for name in labels))
            )
        else:
            self.lbl_cleanup_skip.setText(i18n.tr("当前没有跳过任何应用"))
            self.lbl_cleanup_skip.setToolTip("")
        self.btn_clear_cleanup_skip.setEnabled(bool(ids))
        self.btn_manage_cleanup_skip.setEnabled(bool(ids))

    def _manage_cleanup_skips(self) -> None:
        dialog = CleanupSkipDialog(self.config, self)
        dialog.changed.connect(self._on_cleanup_skip_dialog_changed)
        dialog.exec()
        self.refresh_cleanup_skip()

    def _on_cleanup_skip_dialog_changed(self) -> None:
        self.refresh_cleanup_skip()
        self.cleanupSkipChanged.emit()

    def _clear_cleanup_skips(self) -> None:
        if self.config.clear_cleanup_skips():
            self.statusMessage.emit(i18n.tr("已恢复所有应用的一键优化清理"))
            self.refresh_cleanup_skip()
            self.cleanupSkipChanged.emit()
        else:
            self.statusMessage.emit(i18n.tr("清空跳过名单失败，请稍后重试"))

    # ---- 保护名单（v0.50.0） ----
    def refresh_protect_list(self) -> None:
        from ..core.memory import HARD_PROTECTED_NAMES

        names = self.config.protected_process_names()
        if names:
            preview = i18n.join_list(names[:3]) + ("…" if len(names) > 3 else "")
            self.lbl_protect.setText(
                i18n.tr("自定义 {n} 个：{preview}", n=len(names), preview=preview)
            )
        else:
            self.lbl_protect.setText(i18n.tr("未追加自定义项，只按内置保护名单跳过"))
        self.lbl_protect.setToolTip(
            escape_qt_text(
                i18n.tr(
                    "内置硬保护 {n} 个进程永远跳过清理：登录会话、桌面合成、安全软件、反作弊、数据库与编译工具。",
                    n=len(HARD_PROTECTED_NAMES),
                )
            )
        )

    def _manage_protect_list(self) -> None:
        from .settings_dialogs import ProtectListDialog

        dialog = ProtectListDialog(self.config, self)
        dialog.exec()
        self.refresh_protect_list()
