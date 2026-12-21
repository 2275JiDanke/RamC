
"""llm_card.py - 控制台「本地模型」卡（v0.54.0，批次 AP35）。

显示本机 Ollama / LM Studio / ComfyUI 的在线状态与已加载模型，并把「卸载」
意图交给主窗口：卡片本身不发任何网络请求，扫描与卸载都在后台线程完成，
避免 0.8 秒超时卡住界面。
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...core import i18n, llm_view
from ...core import llm as llm_core
from ...core.llm import LlmSnapshot, ProviderState
from ..safe_text import escape_qt_text
from .base import Card, chip, icon_button, t


class LlmCard(Card):
    """标题 + 状态徽标 + 刷新；正文按服务分组列出已加载模型与卸载按钮。"""

    refreshRequested = Signal()
    unloadRequested = Signal(str, str)      # provider, model_id（ComfyUI 为空串）
    unloadAllRequested = Signal(str, list)  # provider, [model_id, ...]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, spacing=10)
        token = t()
        self._snapshot: Optional[LlmSnapshot] = None
        self._insight: Optional[llm_view.LlmInsight] = None
        self._comparison: Optional[llm_view.UnloadComparison] = None
        self._scanning = False
        self._message = ""
        self._message_warn = False
        self._unload_buttons: List[QPushButton] = []

        head = QHBoxLayout()
        head.setSpacing(token.sp(8))
        title = QLabel("本地模型")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self.chip_state = chip("待扫描", "dim")
        head.addWidget(self.chip_state)
        head.addStretch(1)
        self.btn_refresh = icon_button(
            "refresh", "重新探测本机模型服务（只访问 127.0.0.1）", icon_size=token.sp(15), box=30
        )
        self.btn_refresh.clicked.connect(self.refreshRequested)
        head.addWidget(self.btn_refresh)
        self.body.addLayout(head)

        self.lbl_summary = QLabel(i18n.tr("尚未扫描 · 仅访问本机 127.0.0.1"))
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setObjectName("FieldDesc")
        self.lbl_summary.setWordWrap(True)
        self.body.addWidget(self.lbl_summary)

        self.lbl_gpu = QLabel("")
        self.lbl_gpu.setTextFormat(Qt.PlainText)
        self.lbl_gpu.setObjectName("Hint")
        self.lbl_gpu.setWordWrap(True)
        self.lbl_gpu.setVisible(False)
        self.body.addWidget(self.lbl_gpu)

        self.lbl_gpu_processes = QLabel("")
        self.lbl_gpu_processes.setTextFormat(Qt.PlainText)
        self.lbl_gpu_processes.setObjectName("Hint")
        self.lbl_gpu_processes.setWordWrap(True)
        self.lbl_gpu_processes.setVisible(False)
        self.body.addWidget(self.lbl_gpu_processes)

        self.lbl_trend = QLabel("")
        self.lbl_trend.setTextFormat(Qt.PlainText)
        self.lbl_trend.setObjectName("Hint")
        self.lbl_trend.setWordWrap(True)
        self.lbl_trend.setVisible(False)
        self.body.addWidget(self.lbl_trend)

        self.lbl_events = QLabel("")
        self.lbl_events.setTextFormat(Qt.PlainText)
        self.lbl_events.setObjectName("Hint")
        self.lbl_events.setWordWrap(True)
        self.lbl_events.setVisible(False)
        self.body.addWidget(self.lbl_events)

        self._providers_host = QWidget()
        self._providers_layout = QVBoxLayout(self._providers_host)
        self._providers_layout.setContentsMargins(0, 0, 0, 0)
        self._providers_layout.setSpacing(token.sp(6))
        self.body.addWidget(self._providers_host)

        self.lbl_comparison = QLabel("")
        self.lbl_comparison.setTextFormat(Qt.PlainText)
        self.lbl_comparison.setObjectName("Hint")
        self.lbl_comparison.setWordWrap(True)
        self.lbl_comparison.setVisible(False)
        self.body.addWidget(self.lbl_comparison)

        self.lbl_message = QLabel("")
        self.lbl_message.setTextFormat(Qt.PlainText)
        self.lbl_message.setObjectName("Hint")
        self.lbl_message.setWordWrap(True)
        self.lbl_message.setVisible(False)
        self.body.addWidget(self.lbl_message)

        self.lbl_footer = QLabel(
            "仅访问本机 127.0.0.1，不连接外网；端口、超时与开关在 设置 → 清理策略 → 本地模型管理"
        )
        self.lbl_footer.setObjectName("Hint")
        self.lbl_footer.setWordWrap(True)
        self.body.addWidget(self.lbl_footer)
        self._render()

    # ------------------------------------------------------------------
    # 外部接口
    # ------------------------------------------------------------------
    def set_scanning(self, scanning: bool) -> None:
        self._scanning = bool(scanning)
        if self._scanning:
            self._set_chip(i18n.tr("扫描中"), "dim")
        elif self._snapshot is not None:
            self._update_chip(self._snapshot)
        self.btn_refresh.setEnabled(not self._scanning)
        for button in self._unload_buttons:
            button.setEnabled(not self._scanning)

    def set_snapshot(self, snapshot: LlmSnapshot) -> None:
        self._snapshot = snapshot
        self._scanning = False
        self._message = ""
        self.lbl_message.setVisible(False)
        self.btn_refresh.setEnabled(True)
        self._update_chip(snapshot)
        self._update_details()
        self._render()

    def set_insight(self, insight: Optional[llm_view.LlmInsight]) -> None:
        """趋势与加载 / 卸载事件摘要（由主窗口从趋势库汇总后传入）。"""
        self._insight = insight
        self._update_insight()

    def set_comparison(
        self, comparison: Optional[llm_view.UnloadComparison]
    ) -> None:
        """最近一次卸载前后对比；None 表示隐藏。"""
        self._comparison = comparison
        self._update_comparison()

    def _update_details(self) -> None:
        snapshot = self._snapshot
        if snapshot is None:
            self.lbl_summary.setText(i18n.tr("尚未扫描 · 仅访问本机 127.0.0.1"))
            self.lbl_gpu.setText("")
            self.lbl_gpu.setVisible(False)
            self.lbl_gpu_processes.setText("")
            self.lbl_gpu_processes.setVisible(False)
            return
        self.lbl_summary.setText(llm_core.describe_snapshot(snapshot))
        gpu_text = llm_core.format_gpu(snapshot.gpu) if snapshot.enabled else ""
        self.lbl_gpu.setText(gpu_text)
        self.lbl_gpu.setVisible(bool(gpu_text))
        gpu_proc_text = (
            llm_view.format_gpu_processes(snapshot.gpu) if snapshot.enabled else ""
        )
        self.lbl_gpu_processes.setText(gpu_proc_text)
        self.lbl_gpu_processes.setVisible(bool(gpu_proc_text))

    def _update_insight(self) -> None:
        trend_text = llm_view.format_trend_summary(self._insight)
        self.lbl_trend.setText(trend_text)
        self.lbl_trend.setVisible(bool(trend_text))
        events = self._insight.recent_events if self._insight is not None else ()
        events_text = llm_view.format_events(events)
        self.lbl_events.setText(events_text)
        self.lbl_events.setVisible(bool(events_text))

    def _update_comparison(self) -> None:
        text = llm_view.format_comparison(self._comparison)
        self.lbl_comparison.setText(text)
        self.lbl_comparison.setVisible(bool(text))

    def set_message(self, text: str, warn: bool = False) -> None:
        self._message = text
        self._message_warn = bool(warn)
        self.lbl_message.setText(text)
        self.lbl_message.setVisible(bool(text))
        token = t()
        self.lbl_message.setStyleSheet(f"color: {token.warning if warn else token.text_dim};")

    def set_scan_failed(self, message: str) -> None:
        """扫描线程自身异常（正常探测失败不会走到这里）：退回可刷新状态。"""
        self._scanning = False
        self.btn_refresh.setEnabled(True)
        if self._snapshot is not None:
            self._update_chip(self._snapshot)
        else:
            self._set_chip(i18n.tr("未扫描"), "dim")
        self.set_message(message, warn=True)

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------
    def _set_chip(self, text: str, level: str) -> None:
        self.chip_state.setText(text)
        self.chip_state.setObjectName(
            {"accent": "Chip", "warn": "ChipWarn"}.get(level, "ChipDim")
        )
        style = self.chip_state.style()
        if style is not None:
            style.unpolish(self.chip_state)
            style.polish(self.chip_state)

    def _update_chip(self, snapshot: LlmSnapshot) -> None:
        if not snapshot.enabled:
            self._set_chip(i18n.tr("已关闭"), "dim")
        elif snapshot.total_models > 0:
            self._set_chip(i18n.tr("已加载 {n} 个模型", n=snapshot.total_models), "accent")
        elif snapshot.reachable_count > 0:
            self._set_chip(
                i18n.tr("{n} 个服务在线", n=snapshot.reachable_count), "accent"
            )
        else:
            self._set_chip(i18n.tr("未检测到服务"), "dim")

    def _clear_providers(self) -> None:
        while self._providers_layout.count():
            item = self._providers_layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                # 先摘掉父子与隐藏，避免事件循环尚未处理 deleteLater 时新父布局里
                # 仍残留旧按钮（截图与界面都会出现重影）
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._unload_buttons = []

    def _small_button(self, text: str, tooltip: str = "") -> QPushButton:
        token = t()
        button = QPushButton(text)
        button.setObjectName("Soft")
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedHeight(
            max(int(token.sp(24)), QFontMetrics(token.font(12, 500)).height() + int(token.sp(8)))
        )
        if tooltip:
            button.setToolTip(escape_qt_text(tooltip))
        button.setEnabled(not self._scanning)
        return button

    def _add_provider(self, state: ProviderState) -> None:
        token = t()
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(token.sp(4))

        head = QHBoxLayout()
        head.setSpacing(token.sp(8))
        name_label = QLabel(state.name)
        name_label.setTextFormat(Qt.PlainText)
        name_label.setFont(token.font(12, 600))
        head.addWidget(name_label)
        if not state.enabled:
            head.addWidget(chip(i18n.tr("已关闭"), "dim"))
        elif state.reachable:
            head.addWidget(chip(i18n.tr("在线"), "accent"))
        elif state.error:
            head.addWidget(chip(i18n.tr("未连接"), "dim"))
        else:
            head.addWidget(chip(i18n.tr("未运行"), "dim"))
        head.addStretch(1)
        if state.can_unload:
            if state.provider == "comfyui":
                release = self._small_button(
                    i18n.tr("释放显存"),
                    i18n.tr("调用 ComfyUI /free：卸载模型、清空缓存并释放显存"),
                )
                release.clicked.connect(
                    lambda _=False, p=state.provider: self.unloadRequested.emit(p, "")
                )
                self._unload_buttons.append(release)
                head.addWidget(release)
            elif len(state.models) > 1:
                ids = [m.model_id for m in state.models]
                unload_all = self._small_button(
                    i18n.tr("全部卸载（{n}）", n=len(ids)),
                    i18n.tr("逐个调用卸载接口，释放这一服务的全部已加载模型"),
                )
                unload_all.clicked.connect(
                    lambda _=False, p=state.provider, mids=ids: self.unloadAllRequested.emit(p, mids)
                )
                self._unload_buttons.append(unload_all)
                head.addWidget(unload_all)
        layout.addLayout(head)

        if state.reachable:
            if state.processes:
                ownership_text = i18n.tr(
                    "进程归属：{items}",
                    items=llm_view.format_processes(state.processes),
                )
            else:
                ownership_text = i18n.tr(
                    "进程归属：未取得（可能需要更高权限，或服务不是独立进程）"
                )
            ownership = QLabel(ownership_text)
            ownership.setTextFormat(Qt.PlainText)
            ownership.setObjectName("Hint")
            ownership.setWordWrap(True)
            layout.addWidget(ownership)
        if state.can_unload:
            estimate = llm_view.estimate_unload(self._snapshot, state.provider)
            estimate_text = llm_view.format_estimate(estimate)
            if estimate_text:
                estimate_label = QLabel(estimate_text)
                estimate_label.setTextFormat(Qt.PlainText)
                estimate_label.setObjectName("Hint")
                estimate_label.setWordWrap(True)
                layout.addWidget(estimate_label)

        if not state.enabled:
            note = QLabel(i18n.translate_text(state.note or "") or i18n.tr("已在设置中关闭"))
            note.setTextFormat(Qt.PlainText)
            note.setObjectName("Hint")
            layout.addWidget(note)
        elif not state.reachable:
            error = (
                i18n.translate_text(state.error, i18n.current_locale()) if state.error else ""
            ) or i18n.tr("未运行或端口未开放")
            err = QLabel(i18n.tr("端口 {port} · {error}", port=state.port, error=error))
            err.setTextFormat(Qt.PlainText)
            err.setObjectName("Hint")
            err.setWordWrap(True)
            layout.addWidget(err)
        else:
            for model in state.models:
                row = QHBoxLayout()
                row.setContentsMargins(token.sp(10), 0, 0, 0)
                row.setSpacing(token.sp(8))
                title = QLabel(model.title)
                title.setTextFormat(Qt.PlainText)
                title.setToolTip(escape_qt_text(i18n.tr("模型标识：{id}", id=model.model_id)))
                row.addWidget(title, 1)
                bits: List[str] = []
                if model.size_bytes:
                    bits.append(i18n.tr("占用 {size}", size=llm_core.fmt_size(model.size_bytes)))
                if model.vram_bytes:
                    bits.append(i18n.tr("显存 {size}", size=llm_core.fmt_size(model.vram_bytes)))
                if model.detail:
                    bits.append(i18n.translate_text(model.detail, i18n.current_locale()))
                if bits:
                    meta = QLabel(" · ".join(bits))
                    meta.setTextFormat(Qt.PlainText)
                    meta.setObjectName("Hint")
                    row.addWidget(meta)
                unload = self._small_button(
                    i18n.tr("卸载"),
                    i18n.tr(
                        "卸载 {title}（模型标识：{id}）",
                        title=model.title,
                        id=model.model_id,
                    ),
                )
                unload.clicked.connect(
                    lambda _=False, p=state.provider, mid=model.model_id: self.unloadRequested.emit(p, mid)
                )
                self._unload_buttons.append(unload)
                row.addWidget(unload)
                layout.addLayout(row)
            if not state.models and state.note:
                note = QLabel(i18n.translate_text(state.note, i18n.current_locale()))
                note.setTextFormat(Qt.PlainText)
                note.setObjectName("Hint")
                note.setWordWrap(True)
                layout.addWidget(note)
        self._providers_layout.addWidget(block)

    def _render(self) -> None:
        self._clear_providers()
        snapshot = self._snapshot
        if snapshot is None:
            hint = QLabel(i18n.tr("点击右上角刷新，探测本机 Ollama / LM Studio / ComfyUI 是否有已加载模型"))
            hint.setTextFormat(Qt.PlainText)
            hint.setObjectName("Hint")
            hint.setWordWrap(True)
            self._providers_layout.addWidget(hint)
        else:
            for state in snapshot.providers:
                self._add_provider(state)
        if self._message:
            self.lbl_message.setStyleSheet(
                f"color: {t().warning if self._message_warn else t().text_dim};"
            )

    def apply_theme(self) -> None:
        super().apply_theme()
        # Card.__init__ 会在子类控件建好前先调一次 apply_theme，这里必须容错
        if hasattr(self, "_providers_layout"):
            if self._snapshot is not None:
                self._update_chip(self._snapshot)
            elif self._scanning:
                self._set_chip(i18n.tr("扫描中"), "dim")
            else:
                self._set_chip(i18n.tr("待扫描"), "dim")
            self._update_details()
            self._update_insight()
            self._update_comparison()
            self._render()