"""
settings_schedule.py - 设置页「定时清理」卡

v0.26.0 从 settings.py 拆出：设置页已经到 1,242 行的上限边缘，而定时清理
是一块边界清楚的新功能（一组开关 + 三个数值 + 一行说明），适合直接独立成块。

v0.29.0 起「每天几点」不再是一个 QTimeEdit，而是若干时段：
  - 时段显示成可点击的胶囊，点掉即删除；
  - 下面一行是「新时刻 + 添加」，避免为了加一个时段去开对话框；
  - 只剩一个时段时不再给删除入口——定时清理至少要有一个时刻，
    不想要就关上面的总开关，这比弹「不能删除」的提示更省事。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性与装配方法；
控件属性名与信号契约都在这里定义，settings.py 只负责在装配时调一次。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, List, Optional

from PySide6.QtCore import Qt, QTime, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ..core.config import Config
from ..core.schedule import (
    MAX_TIMES,
    format_hhmm,
    is_on_battery,
    next_run_hint,
    normalize_times,
)
from . import tokens as tk
from .components import Card, SettingRow, Switch
from .safe_text import escape_qt_text

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


class SettingsScheduleMixin(_PageBase):
    """设置 → 运行 → 定时清理。"""

    # ---- 以下属性与方法由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    sw_schedule: Switch
    sw_schedule_quiet: Switch
    sw_schedule_weekdays: Switch
    sw_schedule_battery: Switch
    spin_schedule_idle: QSpinBox
    spin_schedule_cooldown: QSpinBox
    lbl_schedule_hint: QLabel
    _schedule_hint_timer: QTimer

    # ---- 本 mixin 自己的控件 ----
    _schedule_times: List[str]
    times_container: QWidget
    times_row: QWidget
    times_layout: QHBoxLayout
    time_new: QTimeEdit
    btn_add_time: QPushButton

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

    def _on_value_changed(self, key: str, value: Any, widget: Any = None) -> bool:
        raise NotImplementedError

    def _lock_for_policy(self, widget: Any, key: str) -> None:
        raise NotImplementedError

    def _warn_policy_blocked(self, key: str) -> None:
        raise NotImplementedError

    # ---- 定时清理 ----
    def _build_schedule(self) -> None:
        token = tk.current()
        card = self._card("定时清理", "到点或空闲时自动跑一次「一键优化」，不用你记得点")
        self.sw_schedule = self._switch_row(
            card,
            "启用定时清理",
            "cleanup.schedule_enabled",
            "范围与一键优化一致：遵守跳过名单与小进程阈值",
            on_change=lambda _value: self._sync_schedule_rows(),
        )

        self._schedule_times = self._read_times()
        self._task_hint_text = ""
        self._task_hint_key: Optional[tuple] = None
        self._task_hint_ts = 0.0
        self._task_hint_ttl = 600.0
        # 这一块不用 SettingRow：右侧控件是「若干胶囊 + 一行添加」两行结构，
        # 挤在 SettingRow 的右侧会被左侧两行说明文字顶得错位（实测截图就是这个效果）。
        # 改成整宽自上而下：标题 → 说明 → 胶囊行 → 添加行。
        block = QWidget()
        column = QVBoxLayout(block)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(token.sp(4))

        title = QLabel("每天几点")
        title.setObjectName("FieldLabel")
        column.addWidget(title)
        desc = QLabel(
            f"到点后 120 分钟内触发一次；点标签上的「×」删除，至少保留一个（最多 {MAX_TIMES} 个）。"
            "上一班错过宽限（例如下午才开机）就顺延到下一个时段"
        )
        desc.setTextFormat(Qt.PlainText)
        desc.setObjectName("FieldDesc")
        desc.setWordWrap(True)
        column.addWidget(desc)

        self.times_container = QWidget()
        self.times_row = QWidget()
        self.times_layout = QHBoxLayout(self.times_row)
        self.times_layout.setContentsMargins(0, 0, 0, 0)
        self.times_layout.setSpacing(token.sp(4))
        self.times_layout.setAlignment(Qt.AlignLeft)
        outer = QHBoxLayout(self.times_container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.times_row)
        outer.addStretch(1)
        column.addWidget(self.times_container)

        toolbar = QWidget()
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(token.sp(6))
        self.time_new = QTimeEdit()
        self.time_new.setDisplayFormat("HH:mm")
        self.time_new.setTime(QTime(12, 0))
        self.time_new.setFixedWidth(token.sp(96))
        self.btn_add_time = QPushButton("添加时刻")
        self.btn_add_time.setObjectName("Ghost")
        self.btn_add_time.setCursor(Qt.PointingHandCursor)
        self.btn_add_time.clicked.connect(self._on_add_time)
        self._lock_for_policy(self.time_new, "cleanup.schedule_times")
        self._lock_for_policy(self.btn_add_time, "cleanup.schedule_times")
        bar.addWidget(self.time_new)
        bar.addWidget(self.btn_add_time)
        bar.addStretch(1)
        column.addWidget(toolbar)

        card.body.addWidget(block)
        card.body.addSpacing(token.sp(4))

        self.spin_schedule_idle = QSpinBox()
        self.spin_schedule_idle.setRange(0, 240)
        self.spin_schedule_idle.setSingleStep(5)
        self.spin_schedule_idle.setSuffix(" 分钟")
        self.spin_schedule_idle.setSpecialValueText("关闭")
        self.spin_schedule_idle.setValue(int(self.config.get("cleanup.schedule_idle_min", 0)))
        self.spin_schedule_idle.setFixedWidth(token.sp(122))
        self.spin_schedule_idle.valueChanged.connect(
            lambda value, w=self.spin_schedule_idle: self._on_value_changed(
                "cleanup.schedule_idle_min", value, w
            )
        )
        self.spin_schedule_idle.valueChanged.connect(lambda _value: self._refresh_schedule_hint())
        card.body.addWidget(
            SettingRow(
                "空闲多久后自动整理",
                "按系统无键鼠输入计时；0 表示只用上面的固定时刻（旧字段 cleanup.schedule_idle_min）",
                self.spin_schedule_idle,
            )
        )
        card.body.addSpacing(token.sp(2))

        self.spin_schedule_cooldown = QSpinBox()
        self.spin_schedule_cooldown.setRange(5, 720)
        self.spin_schedule_cooldown.setSingleStep(5)
        self.spin_schedule_cooldown.setSuffix(" 分钟")
        self.spin_schedule_cooldown.setValue(
            int(self.config.get("cleanup.schedule_cooldown_min", 60))
        )
        self.spin_schedule_cooldown.setFixedWidth(token.sp(122))
        self.spin_schedule_cooldown.valueChanged.connect(
            lambda value, w=self.spin_schedule_cooldown: self._on_value_changed(
                "cleanup.schedule_cooldown_min", value, w
            )
        )
        self.spin_schedule_cooldown.valueChanged.connect(
            lambda _value: self._refresh_schedule_hint()
        )
        card.body.addWidget(
            SettingRow(
                "空闲触发至少间隔",
                "只约束空闲触发：空闲清过一次后，要隔这么久才会再清。按点触发按你设的时刻走，不受它限制",
                self.spin_schedule_cooldown,
            )
        )
        card.body.addSpacing(token.sp(2))

        self.sw_schedule_quiet = self._switch_row(
            card,
            "只清理低活跃 Agent",
            "cleanup.schedule_quiet_only",
            "定时触发没有人工确认，CPU 还在忙的 Agent 先不动",
        )

        self.sw_schedule_weekdays = self._switch_row(
            card,
            "只在工作日按点触发",
            "cleanup.schedule_weekdays_only",
            "周末不按固定时刻清理；「空闲多久后触发」不受影响，人离开照样会清",
            on_change=lambda _value: self._on_schedule_plan_changed(),
        )

        self.sw_schedule_battery = self._switch_row(
            card,
            "电池供电时跳过",
            "cleanup.schedule_skip_on_battery",
            "笔记本用电池时不清内存，避免刚清完又被拉回、白耗续航；台式机不受影响",
            on_change=lambda _value: self._refresh_schedule_hint(),
        )

        # v0.49.0：计划任务兜底。只在打包版有效，且必须用户显式打开（登记系统任务
        # 属于写系统状态）；关掉会立刻把任务删掉，不留隐形入口。
        self.sw_schedule_task = self._switch_row(
            card,
            "用系统计划任务兜底",
            "cleanup.schedule_task_backup",
            "程序完全退出后，Windows 计划任务到点拉起一次清理，跑完即退、不驻留进程；"
            "电池 / 锁屏 / 全屏 / 会议仍然让路，手动优化不受影响",
            on_change=lambda _value: self._on_schedule_plan_changed(),
        )
        self.lbl_schedule_task = QLabel("")
        self.lbl_schedule_task.setTextFormat(Qt.PlainText)
        self.lbl_schedule_task.setObjectName("Hint")
        self.lbl_schedule_task.setWordWrap(True)
        card.body.addWidget(self.lbl_schedule_task)

        # 「下次预计」：每 30 秒跟着控制器的节拍刷新一次，用户改完设置立刻就能看到口径变化。
        # 用 QTimer(self) 挂父对象，设置页销毁时定时器自动停，不需要额外收尾。
        self.lbl_schedule_hint = QLabel("")
        self.lbl_schedule_hint.setTextFormat(Qt.PlainText)
        self.lbl_schedule_hint.setObjectName("Hint")
        self.lbl_schedule_hint.setWordWrap(True)
        card.body.addWidget(self.lbl_schedule_hint)

        self._schedule_hint_timer = QTimer(self)
        self._schedule_hint_timer.setInterval(30_000)
        # 定时器只重算本地「下次预计」，不再每 30 秒同步调用 schtasks.exe。
        self._schedule_hint_timer.timeout.connect(self._refresh_schedule_hint)
        self._schedule_hint_timer.start()

        hint = QLabel(
            "定时清理在程序运行时由内置定时器执行；打开上面的「用系统计划任务兜底」后，"
            "程序完全退出也会由 Windows 到点拉起一次。结果写进记录页"
            "（来源显示「定时清理」或「定时清理（计划任务兜底）」）；"
            "清理只回收工作集，文件里未保存的内容不受影响。"
        )
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        card.body.addWidget(hint)
        self._render_times()
        self._sync_schedule_rows()

    # ---- 时段编辑 ----
    def _read_times(self) -> List[str]:
        raw = self.config.get("cleanup.schedule_times", ["09:00"])
        if not isinstance(raw, (list, tuple)):
            raw = ["09:00"]
        return normalize_times(raw) or ["09:00"]

    def _render_times(self) -> None:
        """按当前时段重建胶囊行。每次重建而不是增量改：条目最多 6 个，代价可忽略。"""
        while self.times_layout.count():
            item = self.times_layout.takeAt(0)
            if item is None:  # 理论上不会发生，类型上也允许
                break
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        removable = len(self._schedule_times) > 1
        times_managed = self.config.is_managed("cleanup.schedule_times")
        for text in self._schedule_times:
            if removable:
                button = QPushButton(f"{text}  ×")
                button.setObjectName("Chip")
                button.setCursor(Qt.PointingHandCursor)
                button.setToolTip("点击删除这个时刻")
                button.clicked.connect(lambda _checked=False, value=text: self._remove_time(value))
                if times_managed:
                    self._lock_for_policy(button, "cleanup.schedule_times")
                self.times_layout.addWidget(button)
            else:
                # 只剩一个时段时不给删除入口：定时清理至少要有一个时刻，
                # 不想要就关上面的总开关，比弹「不能删除」更省事。
                label = QLabel(text)
                label.setTextFormat(Qt.PlainText)
                label.setObjectName("ChipStatic")
                label.setToolTip("至少保留一个时刻；不想定时清理请关掉上面的开关")
                self.times_layout.addWidget(label)

        full = len(self._schedule_times) >= MAX_TIMES
        if times_managed:
            self._lock_for_policy(self.btn_add_time, "cleanup.schedule_times")
        else:
            self.btn_add_time.setEnabled(not full)
            self.btn_add_time.setToolTip(
                escape_qt_text(f"最多 {MAX_TIMES} 个时刻" if full else "把左边的时间加入列表")
            )

    def _on_add_time(self) -> None:
        if self.config.is_managed("cleanup.schedule_times"):
            self._warn_policy_blocked("cleanup.schedule_times")
            return
        moment = self.time_new.time()
        value = format_hhmm(moment.hour(), moment.minute())
        if value in self._schedule_times or len(self._schedule_times) >= MAX_TIMES:
            return
        previous = list(self._schedule_times)
        self._schedule_times = normalize_times([*self._schedule_times, value]) or [value]
        self._persist_times(previous)

    def _remove_time(self, value: str) -> None:
        if self.config.is_managed("cleanup.schedule_times"):
            self._warn_policy_blocked("cleanup.schedule_times")
            return
        if value not in self._schedule_times or len(self._schedule_times) <= 1:
            return
        previous = list(self._schedule_times)
        self._schedule_times.remove(value)
        self._persist_times(previous)

    def _persist_times(self, previous: Optional[List[str]] = None) -> bool:
        old = list(previous) if previous is not None else list(self._schedule_times)
        candidate = normalize_times(self._schedule_times) or ["09:00"]
        if self.config.is_managed("cleanup.schedule_times"):
            self._schedule_times = old
            self._warn_policy_blocked("cleanup.schedule_times")
            self._render_times()
            self._refresh_schedule_hint()
            self._refresh_task_hint()
            return False
        if not self._on_value_changed("cleanup.schedule_times", list(candidate)):
            self._schedule_times = old
            self._render_times()
            self._refresh_schedule_hint()
            self._refresh_task_hint()
            return False
        self._schedule_times = candidate
        self._render_times()
        self._refresh_schedule_hint()
        self._refresh_task_hint()
        return True

    def _on_schedule_plan_changed(self) -> None:
        self._refresh_schedule_hint()
        self._refresh_task_hint()

    def _sync_schedule_rows(self) -> None:
        """关闭总开关时把子项置灰：避免看起来改了却永远不生效。"""
        enabled = bool(self.config.get("cleanup.schedule_enabled", False))
        times_managed = self.config.is_managed("cleanup.schedule_times")
        for widget in (
            self.times_container,
            self.time_new,
            self.spin_schedule_idle,
            self.spin_schedule_cooldown,
            self.sw_schedule_quiet,
            self.sw_schedule_weekdays,
            self.sw_schedule_battery,
            self.sw_schedule_task,
        ):
            widget.setEnabled(enabled)
        if times_managed:
            # 策略托管的时段控件始终保持禁用，不能被总开关重新启用。
            for widget in (self.times_container, self.time_new, self.btn_add_time):
                self._lock_for_policy(widget, "cleanup.schedule_times")
        elif enabled:
            # 置灰是全组一起的；重新按上限决定添加按钮能不能点
            self.btn_add_time.setEnabled(len(self._schedule_times) < MAX_TIMES)
        else:
            self.btn_add_time.setEnabled(False)
        self._refresh_schedule_hint()
        self._refresh_task_hint()

    def _refresh_schedule_hint(self) -> None:
        """按当前配置算一句「下次预计」。与控制器 tick 共用 core 的同一套判定。

        这里只算本地纯函数，不再顺带同步调用 schtasks.exe；数值框每次变化、
        30 秒定时器和窗口隐藏时都不会触发外部进程。
        """
        cfg = self.config.section("cleanup")
        meta = self.config.section("meta")
        text = next_run_hint(
            datetime.now(),
            enabled=bool(cfg.get("schedule_enabled", False)),
            times=tuple(self._schedule_times),
            idle_min=int(cfg.get("schedule_idle_min", 0) or 0),
            last_ts=float(meta.get("schedule_last_ts", 0.0) or 0.0),
            last_slot=str(meta.get("schedule_last_slot", "") or ""),
            cooldown_min=int(cfg.get("schedule_cooldown_min", 60) or 60),
            weekdays_only=bool(cfg.get("schedule_weekdays_only", False)),
            on_battery=is_on_battery(),
            skip_on_battery=bool(cfg.get("schedule_skip_on_battery", True)),
            skip_date=str(meta.get("schedule_skip_date", "") or ""),
        )
        self.lbl_schedule_hint.setText(text)

    def _refresh_task_hint(self, force: bool = False) -> None:
        """计划任务兜底状态行：缓存 describe 结果，仅在输入变化或过期时查询。

        schtasks /Query 在部分机器上可耗时数秒，不能跟 30 秒定时器或每个数值框
        valueChanged 绑定；这里按 (总开关、兜底开、工作日、时段) 做键缓存。
        """
        from ..core import schedule_task

        plan_key = (
            bool(self.config.get("cleanup.schedule_task_backup", False)),
            bool(self.config.get("cleanup.schedule_enabled", False)),
            bool(self.config.get("cleanup.schedule_weekdays_only", False)),
            tuple(self._schedule_times),
        )
        now = time.monotonic()
        cached_ok = (
            not force
            and self._task_hint_key == plan_key
            and self._task_hint_text
            and (now - self._task_hint_ts) < self._task_hint_ttl
        )
        if not cached_ok:
            text, _ready = schedule_task.describe(
                bool(self.config.get("cleanup.schedule_task_backup", False)),
                list(self._schedule_times),
                bool(self.config.get("cleanup.schedule_weekdays_only", False)),
                bool(self.config.get("cleanup.schedule_enabled", False)),
            )
            self._task_hint_text = text
            self._task_hint_key = plan_key
            self._task_hint_ts = now
        self.lbl_schedule_task.setText(self._task_hint_text)
