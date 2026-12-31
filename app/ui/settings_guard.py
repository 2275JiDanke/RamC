"""settings_guard.py - beta0.0.3 性能守护设置卡。

守护配置（guard.*）单独成卡：启用开关、模式（指定应用 / 全局压制）、
守护目标清单、单应用与全局上限、前台宽限与暂停条件。所有写入直接落到
Config，随后通过 behaviorChanged 通知主窗口立刻重算守护决策。
"""

from __future__ import annotations

from typing import Any, List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..core import i18n, memory
from ..core.app_profiles import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    category_label,
    category_options,
    ordered_rules,
    rule_category,
    suggest_rule_from_process,
)
from . import tokens as tk
from .components import Segmented, SettingRow, Switch, make_flow_host
from .safe_text import escape_qt_text


class GuardProcessPicker(QDialog):
    """从当前运行进程里挑一个创建/选中为受管应用。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(i18n.tr("从运行进程添加"))
        self.setObjectName("AuiDialog")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)
        hint = QLabel(
            i18n.tr("按内存占用从高到低列出当前进程；选择后可设为受管应用并加入守护目标。")
        )
        hint.setTextFormat(Qt.PlainText)
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.list = QListWidget()
        self.list.setMinimumHeight(280)
        rows: List[Tuple[str, int, str, float]] = []
        try:
            import psutil

            for proc in psutil.process_iter(["pid", "name", "exe", "memory_info"]):
                try:
                    info = proc.info
                    pid = int(info.get("pid") or 0)
                    name = str(info.get("name") or "").strip()
                    if pid <= 4 or not name:
                        continue
                    mem = getattr(info.get("memory_info"), "rss", 0) or 0
                    rows.append((name, pid, str(info.get("exe") or ""), float(mem) / (1024 * 1024)))
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            rows = []
        rows.sort(key=lambda item: item[3], reverse=True)
        for name, pid, _exe, mem_mb in rows[:80]:
            item = QListWidgetItem(f"{name}  ·  PID {pid}  ·  {mem_mb:.0f} MB")
            item.setData(Qt.UserRole, (name, _exe))
            self.list.addItem(item)
        if not rows:
            self.list.addItem(i18n.tr("无法读取当前进程列表"))
        layout.addWidget(self.list, 1)
        cat_row = QHBoxLayout()
        cat_row.setContentsMargins(0, 0, 0, 0)
        cat_label = QLabel(i18n.tr("分类"))
        cat_label.setTextFormat(Qt.PlainText)
        cat_label.setObjectName("FieldLabel")
        cat_row.addWidget(cat_label)
        self.cmb_category = QComboBox()
        for key in CATEGORY_ORDER:
            self.cmb_category.addItem(i18n.tr(CATEGORY_LABELS[key]), key)
        self.cmb_category.setCurrentIndex(self.cmb_category.findData("other"))
        cat_row.addWidget(self.cmb_category, 1)
        layout.addLayout(cat_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(i18n.tr("设为受管应用"))
        buttons.button(QDialogButtonBox.Ok).setObjectName("Primary")
        buttons.button(QDialogButtonBox.Cancel).setText(i18n.tr("取消"))
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        if self.list.currentItem() is None or not self.list.currentItem().data(Qt.UserRole):
            QMessageBox.information(
                self, i18n.tr("请选择进程"), i18n.tr("请先在列表里选择一个进程。")
            )
            return
        self.accept()

    def selected(self) -> Tuple[str, str, str]:
        item = self.list.currentItem()
        if item is None:
            return "", "", "other"
        data = item.data(Qt.UserRole) or ("", "")
        return str(data[0]), str(data[1]), str(self.cmb_category.currentData() or "other")


class SettingsGuardMixin:
    """性能守护设置卡（与 SettingsPage 多 mixin 结构保持一致）。"""

    # ---- 卡片 ----
    def _build_guard_card(self) -> None:
        token = tk.current()
        card = self._card(
            i18n.tr("性能守护"),
            i18n.tr(
                "守护目标运行时，只回收其他应用的多余工作集（L1 EmptyWorkingSet，不结束进程、不注入、不加硬上限）。"
                "全局压制会把除守护目标外的全部进程纳入同一预算，超限时按滞回与冷却自动回收。"
            ),
        )
        self.lbl_guard_status = QLabel("")
        self.lbl_guard_status.setTextFormat(Qt.PlainText)
        self.lbl_guard_status.setObjectName("FieldLabel")
        self.lbl_guard_status.setWordWrap(True)
        card.body.addWidget(self.lbl_guard_status)
        self._guard_decision: Any = None
        self._sync_guard_status_label()

        # 启用开关：全局模式下开启前二次确认
        self.sw_guard_enabled = Switch(bool(self.config.get("guard.enabled", False)))
        self.sw_guard_enabled.toggled.connect(self._on_guard_enabled_toggled)
        card.body.addWidget(
            SettingRow(
                i18n.tr("启用性能守护"),
                i18n.tr("守护目标运行时自动限制并回收其他进程内存；退出目标后自动待机"),
                self.sw_guard_enabled,
            )
        )
        card.body.addSpacing(token.sp(2))
        self._bound_widgets["guard.enabled"] = self.sw_guard_enabled
        self._lock_for_policy(self.sw_guard_enabled, "guard.enabled")

        # 模式
        self.seg_guard_mode = Segmented(
            [i18n.tr("指定应用运行时"), i18n.tr("全局压制")],
            1 if str(self.config.get("guard.mode", "guard")) == "global" else 0,
        )
        self.seg_guard_mode.changed.connect(self._on_guard_mode_changed)
        card.body.addWidget(
            SettingRow(
                i18n.tr("压制模式"),
                i18n.tr(
                    "指定应用运行时：仅守护目标在运行时限制其他应用；"
                    "全局压制：只要守护启用，除守护目标外的所有进程都受单应用/总额上限约束"
                ),
                self.seg_guard_mode,
            )
        )

        # 守护目标清单
        target_head = QLabel(i18n.tr("守护目标（完全不限制的受管应用）"))
        target_head.setTextFormat(Qt.PlainText)
        target_head.setObjectName("FieldDesc")
        card.body.addWidget(target_head)
        target_hint = QLabel(
            i18n.tr(
                "可守护任意受管应用：游戏、本地 AI 助手、MATLAB、IDE、设计软件等；勾选多个时任一运行即生效。"
            )
        )
        target_hint.setTextFormat(Qt.PlainText)
        target_hint.setObjectName("Hint")
        target_hint.setWordWrap(True)
        card.body.addWidget(target_hint)
        self.edt_guard_search = QLineEdit()
        self.edt_guard_search.setObjectName("GuardTargetSearch")
        self.edt_guard_search.setPlaceholderText(i18n.tr("搜索守护目标、厂商或进程名"))
        self.edt_guard_search.setClearButtonEnabled(True)
        self.edt_guard_search.textChanged.connect(self.refresh_guard_targets)
        card.body.addWidget(self.edt_guard_search)
        self.cmb_guard_category = QComboBox()
        self.cmb_guard_category.setObjectName("GuardTargetCategory")
        self.cmb_guard_category.addItem(i18n.tr("全部分类"), "all")
        for key, label in category_options():
            self.cmb_guard_category.addItem(i18n.tr(label), key)
        self.cmb_guard_category.currentIndexChanged.connect(self.refresh_guard_targets)
        self.cmb_guard_sort = QComboBox()
        self.cmb_guard_sort.setObjectName("GuardTargetSort")
        for label, key in (
            ("已守护分组", "guarded"),
            ("内存从高到低", "memory"),
            ("最近使用", "recent"),
            ("按名称", "name"),
        ):
            self.cmb_guard_sort.addItem(i18n.tr(label), key)
        self.cmb_guard_sort.currentIndexChanged.connect(self.refresh_guard_targets)
        self.chk_guard_only = QCheckBox(i18n.tr("只看已守护"))
        self.chk_guard_only.toggled.connect(self.refresh_guard_targets)
        # Phase U：搜索独占一行，分类/排序/仅看已守护按宽度折行
        filter_host = make_flow_host(
            [self.cmb_guard_category, self.cmb_guard_sort, self.chk_guard_only],
            h_spacing=token.sp(8),
            v_spacing=token.sp(8),
        )
        card.body.addWidget(filter_host)
        self.lbl_guard_empty = QLabel("")
        self.lbl_guard_empty.setTextFormat(Qt.PlainText)
        self.lbl_guard_empty.setObjectName("Hint")
        self.lbl_guard_empty.setWordWrap(True)
        self.lbl_guard_empty.hide()
        card.body.addWidget(self.lbl_guard_empty)
        self._guard_statuses: dict[str, Any] = {}
        self._guard_last_used: dict[str, float] = {}
        self.list_guard_targets = QListWidget()
        self.list_guard_targets.setObjectName("GuardTargetList")
        self.list_guard_targets.setMinimumHeight(token.sp(140))
        self.list_guard_targets.setMaximumHeight(token.sp(220))
        self.list_guard_targets.itemChanged.connect(self._on_guard_target_changed)
        self._guard_targets_refreshing = False
        card.body.addWidget(self.list_guard_targets)
        target_actions = QHBoxLayout()
        target_actions.setContentsMargins(0, 0, 0, 0)
        target_actions.setSpacing(token.sp(8))
        self.btn_guard_protect_foreground = QPushButton(i18n.tr("守护当前前台窗口"))
        self.btn_guard_protect_foreground.setObjectName("ConsoleGhost")
        self.btn_guard_protect_foreground.setCursor(Qt.PointingHandCursor)
        self.btn_guard_protect_foreground.setToolTip(
            i18n.tr("识别当前前台窗口所属应用；未收录时自动创建自定义规则并加入守护目标")
        )
        self.btn_guard_protect_foreground.clicked.connect(self._guard_protect_foreground)
        target_actions.addWidget(self.btn_guard_protect_foreground)
        self.btn_guard_pick_process = QPushButton(i18n.tr("从运行进程添加…"))
        self.btn_guard_pick_process.setObjectName("ConsoleGhost")
        self.btn_guard_pick_process.setCursor(Qt.PointingHandCursor)
        self.btn_guard_pick_process.clicked.connect(self._guard_pick_process)
        self.btn_guard_refresh_targets = QPushButton(i18n.tr("刷新目标列表"))
        self.btn_guard_refresh_targets.setObjectName("ConsoleGhost")
        self.btn_guard_refresh_targets.setCursor(Qt.PointingHandCursor)
        self.btn_guard_refresh_targets.clicked.connect(self.refresh_guard_targets)
        target_host = make_flow_host(
            [
                self.btn_guard_protect_foreground,
                self.btn_guard_pick_process,
                self.btn_guard_refresh_targets,
            ],
            h_spacing=token.sp(8),
            v_spacing=token.sp(8),
        )
        card.body.addWidget(target_host)

        # 上限与节流
        self._switch_row(
            card,
            i18n.tr("启用单应用上限"),
            "guard.per_app_cap_enabled",
            i18n.tr("单个非守护应用的内存超过此值后，在冷却允许时回收其闲置工作集"),
        )
        self._spin_row(
            card,
            i18n.tr("单应用上限（工作集）"),
            "guard.per_app_cap_mb",
            100,
            32768,
            " MB",
            100,
        )
        self._switch_row(
            card,
            i18n.tr("启用全局压制总额"),
            "guard.global_cap_enabled",
            i18n.tr("所有非守护应用内存合计超过此值后，从占用最高的进程开始回收"),
        )
        self._spin_row(
            card,
            i18n.tr("全局上限（合计工作集）"),
            "guard.global_cap_mb",
            512,
            262144,
            " MB",
            512,
        )
        self._spin_row(
            card,
            i18n.tr("前台进程宽限"),
            "guard.foreground_grace_sec",
            0,
            300,
            " s",
            5,
        )
        self._switch_row(
            card,
            i18n.tr("会议 / 摄像头占用时暂停"),
            "guard.pause_on_meeting",
            i18n.tr("与场景避让共用系统占用标记；不会打开设备或读取画面"),
        )
        self._switch_row(
            card,
            i18n.tr("进入游戏场景时自动启用守护"),
            "guard.link_gaming_scene",
            i18n.tr("仅在已配置守护目标且通过「进入游戏前整理一次」进入游戏场景期间把守护视作启用"),
        )

        status_actions = QHBoxLayout()
        status_actions.setContentsMargins(0, 0, 0, 0)
        status_actions.addStretch(1)
        self.btn_guard_stop = QPushButton(i18n.tr("停止守护"))
        self.btn_guard_stop.setObjectName("ConsoleSecondary")
        self.btn_guard_stop.setCursor(Qt.PointingHandCursor)
        self.btn_guard_stop.clicked.connect(self._stop_guard)
        status_actions.addWidget(self.btn_guard_stop)
        card.body.addLayout(status_actions)

        self.refresh_guard_targets()
        self._sync_guard_status_label()
        self.rulesChanged.connect(self.refresh_guard_targets)

    # ---- 读写 ----
    def update_guard_statuses(self, statuses: Any) -> None:
        """接收主窗口最新扫描结果，用于内存排序与最近使用；不保存任何新配置。"""
        mapping: dict[str, Any] = {}
        for status in list(statuses or []):
            rid = str(getattr(status, "rule_id", "") or "")
            if not rid:
                continue
            mapping[rid] = status
            if bool(getattr(status, "running", False)):
                seen = float(getattr(status, "last_seen", 0.0) or 0.0)
                if seen > self._guard_last_used.get(rid, 0.0):
                    self._guard_last_used[rid] = seen
        self._guard_statuses = mapping
        sort_key = (
            str(self.cmb_guard_sort.currentData() or "") if hasattr(self, "cmb_guard_sort") else ""
        )
        if sort_key in ("memory", "recent", "guarded"):
            self.refresh_guard_targets()

    def refresh_guard_targets(self, *_args: Any) -> None:
        view = getattr(self, "list_guard_targets", None)
        if view is None:
            return
        try:
            rules = ordered_rules(list(self.config.rules))
        except Exception:  # noqa: BLE001
            rules = []
        selected = set()
        raw = self.config.get("guard.target_rule_ids", []) or []
        if isinstance(raw, (list, tuple)):
            selected = {str(item) for item in raw if str(item).strip()}
        query = (
            self.edt_guard_search.text().strip().lower()
            if hasattr(self, "edt_guard_search")
            else ""
        )
        category = (
            str(self.cmb_guard_category.currentData() or "all")
            if hasattr(self, "cmb_guard_category")
            else "all"
        )
        sort_key = (
            str(self.cmb_guard_sort.currentData() or "guarded")
            if hasattr(self, "cmb_guard_sort")
            else "guarded"
        )
        only_guarded = bool(
            self.chk_guard_only.isChecked() if hasattr(self, "chk_guard_only") else False
        )
        rows = []
        for rule in rules:
            rid = str(rule.get("id", "") or "")
            if not rid:
                continue
            name = str(rule.get("name") or rid)
            vendor = str(rule.get("vendor", "") or "")
            cat_key = rule_category(rule)
            if category != "all" and cat_key != category:
                continue
            haystack = " ".join(
                [
                    name,
                    vendor,
                    rid,
                    " ".join(str(item) for item in (rule.get("process_names", []) or [])),
                ]
            ).lower()
            if query and query not in haystack:
                continue
            is_guarded = rid in selected
            if only_guarded and not is_guarded:
                continue
            status = getattr(self, "_guard_statuses", {}).get(rid)
            memory = (
                float(getattr(status, "total_memory_mb", 0.0) or 0.0)
                if status is not None and bool(getattr(status, "running", False))
                else 0.0
            )
            last_used = max(
                float(getattr(status, "last_seen", 0.0) or 0.0) if status is not None else 0.0,
                float(getattr(self, "_guard_last_used", {}).get(rid, 0.0) or 0.0),
            )
            rows.append((rule, rid, name, cat_key, is_guarded, memory, last_used))
        if sort_key == "memory":
            rows.sort(key=lambda row: (-row[5], row[2].lower(), row[1]))
        elif sort_key == "recent":
            rows.sort(key=lambda row: (-row[6], -row[5], row[2].lower()))
        elif sort_key == "name":
            rows.sort(key=lambda row: (row[2].lower(), row[1]))
        else:
            rows.sort(key=lambda row: (not row[4], -row[5], row[2].lower()))
        self._guard_targets_refreshing = True
        view.blockSignals(True)
        try:
            view.clear()
            for rule, rid, name, cat_key, is_guarded, memory, _last_used in rows:
                label = f"{name}  ·  {i18n.tr(category_label(cat_key))}"
                if memory > 0:
                    label += f"  ·  {memory:.0f} MB"
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, rid)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if is_guarded else Qt.Unchecked)
                tips: List[str] = []
                if not bool(rule.get("enabled", True)):
                    tips.append(i18n.tr("该规则当前未启用，运行时不会被识别"))
                if not bool(rule.get("auto_trim_allowed", True)):
                    tips.append(i18n.tr("共享宿主或受保护应用：只识别与观测，不自动清理"))
                if is_guarded:
                    tips.append(i18n.tr("已加入守护目标，运行时不会被限制"))
                if tips:
                    item.setToolTip(escape_qt_text("\n".join(tips)))
                view.addItem(item)
        finally:
            view.blockSignals(False)
            self._guard_targets_refreshing = False
        empty = getattr(self, "lbl_guard_empty", None)
        if empty is not None:
            if rows:
                empty.hide()
            else:
                empty.setText(i18n.tr("没有匹配的守护目标；清空搜索或切换分类后再试。"))
                empty.show()

    def _selected_guard_target_ids(self) -> List[str]:
        view = getattr(self, "list_guard_targets", None)
        if view is None:
            return []
        ids: List[str] = []
        for index in range(view.count()):
            item = view.item(index)
            if item is not None and item.checkState() == Qt.Checked:
                rid = str(item.data(Qt.UserRole) or "")
                if rid and rid not in ids:
                    ids.append(rid)
        return ids

    def _on_guard_target_changed(self, _item: Any) -> None:
        if getattr(self, "_guard_targets_refreshing", False):
            return
        if not self.config.set("guard.target_rule_ids", self._selected_guard_target_ids()):
            self._warn_save_failed()
            self.refresh_guard_targets()
            return
        self.behaviorChanged.emit()

    def _guard_mode_value(self) -> str:
        return "global" if str(self.config.get("guard.mode", "guard")) == "global" else "guard"

    def _confirm_global_mode(self) -> bool:
        # 仅真实可见窗口弹出模态确认；无界面测试不阻塞
        if not self.isVisible() or not self.window().isActiveWindow():
            return True
        from PySide6.QtWidgets import QWidget

        parent = self if isinstance(self, QWidget) else None
        answer = QMessageBox.question(
            parent,
            i18n.tr("确认启用全局压制"),
            i18n.tr(
                "全局压制会把除守护目标外的所有进程纳入内存预算，超限时自动回收闲置工作集。"
                "请确认已选好守护目标（例如游戏或本地 Agent）。\n\n是否继续？"
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _on_guard_enabled_toggled(self, value: bool) -> None:
        if value and self._guard_mode_value() == "global" and not self._confirm_global_mode():
            self._rollback_bool("guard.enabled", self.sw_guard_enabled)
            return
        self._on_bool_changed("guard.enabled", value, None, self.sw_guard_enabled)

    def _on_guard_mode_changed(self, index: int) -> None:
        mode = "global" if int(index) == 1 else "guard"
        if (
            mode == "global"
            and self._guard_mode_value() != "global"
            and not self._confirm_global_mode()
        ):
            seg = self.seg_guard_mode
            seg.blockSignals(True)
            try:
                seg.setCurrentIndex(0, animate=False)
            except TypeError:
                seg.setCurrentIndex(0)
            finally:
                seg.blockSignals(False)
            return
        if not self.config.set("guard.mode", mode):
            self._rollback_choice("guard.mode", self.seg_guard_mode, ["guard", "global"])
            self._warn_save_failed()
            return
        self.behaviorChanged.emit()

    def _guard_pick_process(self) -> None:
        dialog = GuardProcessPicker(self)
        if dialog.exec() != QDialog.Accepted:
            return
        name, exe_path, category = dialog.selected()
        if not name:
            return
        lower = name.lower()
        chosen_id = ""
        for rule in list(self.config.rules):
            names = [str(item).strip().lower() for item in (rule.get("process_names") or [])]
            if lower in names:
                chosen_id = str(rule.get("id", ""))
                break
        if not chosen_id:
            existing = [str(rule.get("id", "")) for rule in self.config.rules]
            suggestion = suggest_rule_from_process(
                name,
                exe_path=exe_path,
                existing_ids=existing,
                category=category,
            )
            suggestion["id"] = f"custom_{int(__import__('time').time_ns() // 1000)}"
            suggestion.setdefault("enabled", True)
            suggestion.setdefault("include_children", True)
            if not self.config.add_rule(suggestion):
                self._warn_save_failed(i18n.tr("添加受管应用失败"))
                return
            chosen_id = str(suggestion["id"])
        raw = self.config.get("guard.target_rule_ids", []) or []
        ids = (
            [str(item) for item in raw if str(item).strip()]
            if isinstance(raw, (list, tuple))
            else []
        )
        if chosen_id not in ids:
            ids.append(chosen_id)
            if not self.config.set("guard.target_rule_ids", ids):
                self._warn_save_failed()
                return
        self.refresh_guard_targets()
        self.rulesChanged.emit()
        self.statusMessage.emit(i18n.tr("已把 {name} 加入守护目标", name=name))
        self.behaviorChanged.emit()

    def _guard_protect_foreground(self) -> None:
        """一键守护当前前台窗口；识别失败时给出可操作提示而不是静默失败。"""
        from ..core import onboarding

        ok, message, _names = onboarding.protect_process(self.config)
        if not ok:
            self.statusMessage.emit(
                i18n.tr("未能识别当前前台窗口：请先把要守护的应用切到前台再试，或从运行进程添加。")
            )
            return
        self.refresh_guard_targets()
        self.rulesChanged.emit()
        self.statusMessage.emit(message)
        self.behaviorChanged.emit()

    def _stop_guard(self) -> None:
        if not self.config.set("guard.enabled", False):
            self._warn_save_failed()
            return
        if hasattr(self, "sw_guard_enabled"):
            self._rollback_bool("guard.enabled", self.sw_guard_enabled)
        self._guard_decision = None
        self._sync_guard_status_label()
        self.statusMessage.emit(i18n.tr("性能守护已停止"))
        self.behaviorChanged.emit()

    def sync_guard_decision(self, decision: Any) -> None:
        self._guard_decision = decision
        if (
            hasattr(self, "sw_guard_enabled")
            and not self.sw_guard_enabled.signalsBlocked()
            and bool(self.config.get("guard.enabled", False))
            != bool(self.sw_guard_enabled.isChecked())
        ):
            self.sw_guard_enabled.blockSignals(True)
            try:
                self.sw_guard_enabled.setChecked(
                    bool(self.config.get("guard.enabled", False)), animate=False
                )
            except TypeError:
                self.sw_guard_enabled.setChecked(bool(self.config.get("guard.enabled", False)))
            finally:
                self.sw_guard_enabled.blockSignals(False)
        seg = getattr(self, "seg_guard_mode", None)
        if seg is not None:
            want = 1 if self._guard_mode_value() == "global" else 0
            try:
                current = int(seg.currentIndex())
            except Exception:  # noqa: BLE001
                current = want
            if current != want:
                seg.blockSignals(True)
                try:
                    seg.setCurrentIndex(want, animate=False)
                except TypeError:
                    seg.setCurrentIndex(want)
                finally:
                    seg.blockSignals(False)
        self._sync_guard_status_label()

    def _sync_guard_status_label(self) -> None:
        label = getattr(self, "lbl_guard_status", None)
        if label is None:
            return
        decision = getattr(self, "_guard_decision", None)
        state = str(getattr(decision, "state", "") or "")
        if not state or state == "off":
            text = i18n.tr("状态：未启用")
        elif state == "idle":
            text = i18n.tr("状态：待机（守护目标未运行）")
        elif state == "paused":
            reason = str(getattr(decision, "blocked_reason", "") or "")
            reason_text = {
                "locked": i18n.tr("已锁屏"),
                "meeting": i18n.tr("会议 / 摄像头占用中"),
                "paused": i18n.tr("监控已暂停"),
            }.get(reason, i18n.tr("已暂停"))
            text = i18n.tr("状态：已暂停（{reason}）", reason=reason_text)
        else:
            total = float(getattr(decision, "non_protected_total_mb", 0.0) or 0.0)
            actions = len(list(getattr(decision, "actions", []) or []))
            text = i18n.tr(
                "状态：守护中 · 其他应用合计 {total} MB · 本轮计划回收 {n} 个进程",
                total=f"{total:.0f}",
                n=actions,
            )
        if memory.is_admin():
            text += " · " + i18n.tr(
                "管理员实例：已忽略用户目录的守护 / 自动清理配置，仅采用企业策略或默认值"
            )
        if label.text() != text:
            label.setText(text)
        btn = getattr(self, "btn_guard_stop", None)
        if btn is not None:
            btn.setEnabled(state in ("active", "idle", "paused"))
