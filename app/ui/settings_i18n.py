"""settings_i18n.py - 设置页运行期语言切换的动态文案刷新入口。

静态标题/按钮由 i18n_ui.translate_widget_tree 统一处理；设置页各子卡片的
统计、自检结论、策略状态、定时提示与规则表等动态文案在这里按当前语言重算。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from ..core import i18n
from . import tokens as tk

if TYPE_CHECKING:
    from .settings import SettingsPage


class SettingsRetranslateMixin:
    def _refresh_section_hint(self, index: int) -> None:
        page = cast("SettingsPage", self)
        if not hasattr(page, "lbl_section_hint"):
            return
        hints = (
            "主题、字体与动效先暂存后应用，语言切换即时生效",
            "基本、告警、清理、维护四个运行子页",
            "内置与自定义受管应用规则、规则包与试算",
        )
        if 0 <= index < len(hints):
            page.lbl_section_hint.setText(i18n.tr(hints[index]))
        # 大字号下隐藏重复的分区提示，把纵向空间留给设置内容（文本仍保留可访问）
        page.lbl_section_hint.setVisible(tk.current().font_scale < 1.3)

    def retranslate_dynamic(self) -> None:
        """语言切换后重算设置页所有子卡片的动态状态文案。"""
        page = cast("SettingsPage", self)
        pages = getattr(page, "pages", None)
        index = pages.currentIndex() if pages is not None else 0
        page._refresh_section_hint(index)
        page._refresh_scene_preset_label()
        page.refresh_adaptive_state()
        page.refresh_scene_policy_state()
        page._refresh_policy_state()
        page._refresh_startup_state()
        page._refresh_protocol_state()
        page.refresh_eco_status()
        page.refresh_own_usage()
        page.refresh_llm_status()
        page.refresh_cleanup_skip()
        page.refresh_protect_list()
        page.refresh_unmatched_ignore()
        page.refresh_ignore_scope_notice()
        if page._last_timings is not None:
            page.update_scan_timings(page._last_timings)
        page._render_times()
        page._refresh_schedule_hint()
        page._refresh_task_hint(force=True)
        page._load_rules()
        refresh_boot = getattr(page, "refresh_boot_delay_labels", None)
        if callable(refresh_boot):
            refresh_boot()
        page.retranslate_doctor()
        page._refresh_appearance_preview()
        refresh_bar = getattr(page, "_update_appearance_apply_bar", None)
        if callable(refresh_bar):
            refresh_bar()
        retranslate_search = getattr(page, "retranslate_search_texts", None)
        if callable(retranslate_search):
            retranslate_search()
        page._refresh_runtime_hint()
        page._retranslate_update_card()
        page._refresh_trust_center()
