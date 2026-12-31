"""设置页分片构建 mixin（AP116）。

把设置页首次打开时的重分区与规则表拆成按事件循环分片执行的小步骤，
避免在 `_switch_page` 当前事件循环里一次性同步构造全部控件。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QStackedWidget, QVBoxLayout, QWidget

from ..core import i18n
from ..core.config import Config
from .components import GlassCard

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


class SettingsDeferredMixin(_PageBase):
    """设置页延迟构建：先出外观分区，再逐片补齐运行分区与规则表。"""

    config: Config
    body: QVBoxLayout
    pages: QStackedWidget
    seg_section: Any
    buildFinished: Signal
    _bodies: List[QVBoxLayout]
    _runtime_bodies: Dict[str, QVBoxLayout]
    _runtime_tabs: List[str]
    _runtime_stack: Any
    _deferred_steps: List[Callable[[], None]]
    _deferred_sections_pending: bool
    _deferred_timer: QTimer

    def _build_rules(self) -> None: ...

    def _mark_last_setting_rows(self) -> None: ...

    def _refresh_section_hint(self, index: int) -> None: ...

    def _switch_section(self, index: int) -> None: ...

    def _build_runtime_section_step(
        self,
        builders: Dict[str, Callable[[], None]],
        tab_name: str,
        section_name: str,
        last_in_tab: bool,
    ) -> None:
        """Phase P：按单个卡片分片构建；页签最后一片才收尾 stretch 与翻译。"""
        self.body = self._runtime_bodies[tab_name]
        builders[section_name]()
        if not last_in_tab:
            return
        self.body.addStretch(1)
        if self._deferred_sections_pending:
            index = self._runtime_tabs.index(tab_name)
            scroll = self._runtime_stack.widget(index)
            if scroll is not None:
                self._translate_subtree(scroll)

    def _build_runtime_group(
        self,
        builders: Dict[str, Callable[[], None]],
        tab_name: str,
        section_names: List[str],
    ) -> None:
        self.body = self._runtime_bodies[tab_name]
        for section_name in section_names:
            builders[section_name]()
        self.body.addStretch(1)
        if self._deferred_sections_pending:
            index = self._runtime_tabs.index(tab_name)
            scroll = self._runtime_stack.widget(index)
            if scroll is not None:
                self._translate_subtree(scroll)

    def _build_rules_stage(self) -> None:
        self.body = self._bodies[2]
        notice = GlassCard(padding=12, spacing=4, tone="plain", hover=False)
        label = QLabel(
            i18n.tr(
                "当前为简单模式：应用规则已隐藏；需要增删改规则时请在「外观 → 体验模式」切换到高级模式。"
            )
        )
        label.setObjectName("Hint")
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        notice.body.addWidget(label)
        self.simple_rules_notice = notice
        self.body.addWidget(notice)
        self._build_rules()
        if self._deferred_sections_pending:
            rules_scroll = self.pages.widget(2)
            if rules_scroll is not None:
                self._translate_subtree(rules_scroll)

    def _translate_subtree(self, root: QWidget, *, set_locale: bool = False) -> None:
        from ..core import i18n as _i18n
        from .accessibility import apply_ui_support

        apply_ui_support(root)
        if set_locale:
            self.setProperty("_ui_support_locale", _i18n.current_locale())

    def _run_deferred_step(self) -> None:
        if not self._deferred_sections_pending:
            return
        if not self._deferred_steps:
            self._finish_deferred_build()
            return
        step = self._deferred_steps.pop(0)
        step()
        if self._deferred_steps:
            self._deferred_timer.start()
        else:
            self._finish_deferred_build()

    def finish_deferred_now(self) -> None:
        """供同步访问 / 启动退出路径调用：立刻完成剩余分片，避免半成品页面。"""
        if not self._deferred_sections_pending:
            return
        self._deferred_timer.stop()
        while self._deferred_sections_pending:
            if not self._deferred_steps:
                self._finish_deferred_build()
                break
            step = self._deferred_steps.pop(0)
            step()

    def _finish_deferred_build(self) -> None:
        if not self._deferred_sections_pending:
            return
        self._finalize_built_sections(translate_root=False)
        from ..core import i18n as _i18n

        if str(self.property("_ui_support_locale") or "") != _i18n.current_locale():
            # 分片期间用户切换了语言：补齐整页翻译与无障碍名称
            self._translate_subtree(self, set_locale=True)
        self.buildFinished.emit()

    def _finalize_built_sections(self, *, translate_root: bool) -> None:
        self.body = self._runtime_bodies["基本"]
        self._bodies[1] = self.body
        self._bodies[0].addStretch(1)
        # 卡片内最后一行不再画底部分隔线，收口更干净。
        self._mark_last_setting_rows()

        # 回到上次停的分区（默认外观）。放在最后做：各分区内容都装配完了，
        # 切过去不会遇到还没建好的控件。
        last = int(self.config.get("ui.settings_section", 0) or 0)
        if 0 < last < self.pages.count():
            self.seg_section.setCurrentIndex(last, animate=False)
            self._switch_section(last)
        else:
            self._refresh_section_hint(0)
        self._deferred_sections_pending = False
        apply_mode = getattr(self, "apply_experience_mode", None)
        if callable(apply_mode):
            apply_mode()
        if translate_root:
            self._translate_subtree(self, set_locale=True)
