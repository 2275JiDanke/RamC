"""accessibility.py - 无障碍名称补齐与顶层窗口自动支持。

Qt 的屏幕阅读器依赖 accessibleName / accessibleDescription。本项目有大量
自绘控件（Switch / Segmented / SwatchRow）和纯图标按钮，视觉上有 tooltip，
但读屏器读不出来。这里做三件事：

  1. `ensure_accessible_names(root)`：给所有可交互控件补齐名称与说明；
  2. `apply_ui_support(root)`：翻译静态文案 + 补无障碍名称，主窗口 / 懒加载
     页面构造函数末尾调用；
  3. `install_ui_support(app)`：安装应用级事件过滤器，对话框等顶层窗口在
     首次 Show 时自动获得同样处理（主入口 main.py 调用）。
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QDialog,
    QLineEdit,
    QSlider,
    QWidget,
)

from ..core import i18n
from .i18n_ui import translate_widget_tree
from .keyboard import is_tab_focusable

# 可交互但无文字/提示时的兜底名称（同样进翻译目录，避免英文界面出现中文兜底）
_FALLBACK_BUTTON = "按钮"
_FALLBACK_LINE = "文本输入框"
_FALLBACK_COMBO = "下拉选择"
_FALLBACK_SPIN = "数值输入"
_FALLBACK_VIEW = "选项列表"
_FALLBACK_SLIDER = "滑块"
_FALLBACK_CONTROL = "控件"


def _strip_mnemonic(text: str) -> str:
    return str(text or "").replace("&", "").strip()


def _first_line(text: str) -> str:
    return str(text or "").strip().splitlines()[0].strip() if str(text or "").strip() else ""


def _source_of(widget: QWidget, attr: str, current: str) -> str:
    raw = widget.property(attr)
    return str(raw) if raw else current


def _fallback_name_source(widget: QWidget) -> str:
    """返回兜底名称的源文案（中文），实际名称按当前语言翻译，便于切换语言重放。"""
    tip = _first_line(widget.toolTip())
    tip_src = _source_of(widget, "_i18n_src_tip", tip) if tip else ""
    if isinstance(widget, QAbstractButton):
        text = _strip_mnemonic(widget.text())
        if text:
            return _source_of(widget, "_i18n_src_text", text)
        if tip_src:
            return tip_src
        # 图标按钮常见命名：objectName 是样式名不是语义，退回统一兜底
        return _FALLBACK_BUTTON
    if isinstance(widget, QLineEdit):
        placeholder = widget.placeholderText().strip()
        if placeholder:
            return _source_of(widget, "_i18n_src_text", placeholder)
        return tip_src or _FALLBACK_LINE
    if isinstance(widget, QComboBox):
        return tip_src or _FALLBACK_COMBO
    if isinstance(widget, QAbstractSpinBox):
        return tip_src or _FALLBACK_SPIN
    if isinstance(widget, QAbstractItemView):
        return tip_src or _FALLBACK_VIEW
    if isinstance(widget, QSlider):
        return tip_src or _FALLBACK_SLIDER
    if tip_src:
        return tip_src
    return _FALLBACK_CONTROL


def ensure_accessible_name(widget: QWidget) -> bool:
    """补齐单个控件的 accessibleName / accessibleDescription；有改动返回 True。"""
    if not isinstance(widget, QWidget):
        return False
    changed = False
    name = widget.accessibleName().strip()
    if not name:
        try:
            source = _fallback_name_source(widget)
            widget.setProperty("_i18n_src_a11y", source)
            widget.setAccessibleName(i18n.translate_text(source))
            changed = True
        except Exception:  # noqa: BLE001 - 个别只读/销毁中的控件跳过
            return changed
    if not widget.accessibleDescription().strip():
        desc = _first_line(widget.toolTip())
        if desc:
            try:
                widget.setAccessibleDescription(desc[:300])
                changed = True
            except Exception:  # noqa: BLE001
                return changed
    return changed


def _needs_accessibility(widget: QWidget) -> bool:
    """只给可交互/可聚焦控件命名，不给纯装饰 QLabel 与卡片容器制造噪音。"""
    if isinstance(
        widget,
        (
            QAbstractButton,
            QLineEdit,
            QComboBox,
            QAbstractSpinBox,
            QAbstractItemView,
            QSlider,
        ),
    ):
        return True
    return widget.focusPolicy() != Qt.FocusPolicy.NoFocus


def ensure_accessible_names(root: QWidget) -> int:
    """给界面树里所有可交互控件补齐名称；返回补了多少个。"""
    changed = 0
    widgets = [root, *root.findChildren(QWidget)]
    for widget in widgets:
        if isinstance(widget, QDialog):
            if not widget.accessibleName().strip() and widget.windowTitle().strip():
                widget.setAccessibleName(widget.windowTitle().strip())
                changed += 1
            continue
        if not _needs_accessibility(widget):
            continue
        if ensure_accessible_name(widget):
            changed += 1
    return changed


def _widget_label(widget: QWidget) -> str:
    """给审计问题生成可定位的控件描述（不暴露用户输入文本）。"""
    name = widget.objectName().strip()
    text = ""
    if isinstance(widget, QAbstractButton):
        text = _strip_mnemonic(widget.text())[:24]
    return f"{type(widget).__name__}({name or '-'}:{text or '-'})"


def audit_accessible_names(root: QWidget, *, visible_only: bool = True) -> List[str]:
    """返回缺少 accessibleName 的交互控件列表；空列表表示通过。

    只检查已启用且（按需）可见、真正需要被读屏器朗读的控件；
    纯装饰 QLabel / 卡片容器不参与，避免产生噪音。
    """
    issues: List[str] = []
    for widget in [root, *root.findChildren(QWidget)]:
        if isinstance(widget, QDialog) or not _needs_accessibility(widget):
            continue
        if not widget.isEnabled():
            continue
        if visible_only and root is not widget and not widget.isVisibleTo(root):
            continue
        if not widget.accessibleName().strip():
            issues.append(_widget_label(widget))
    return issues


def preview_tab_order(root: QWidget, *, limit: int = 80) -> List[QWidget]:
    """沿 Qt 焦点链返回当前可见、可 Tab 聚焦的控件顺序（供审计与自检）。"""
    order: List[QWidget] = []
    seen: set[int] = set()
    widget = root
    max_steps = max(limit * 4, len(root.findChildren(QWidget)) * 2 + 8)
    for _ in range(max_steps):
        nxt = widget.nextInFocusChain()
        if nxt is None or nxt is root:
            break
        widget = nxt
        marker = id(widget)
        if marker in seen:
            break
        seen.add(marker)
        if is_tab_focusable(widget) and widget.isVisibleTo(root):
            order.append(widget)
            if len(order) >= limit:
                break
    return order


def accessibility_snapshot(root: QWidget, *, visible_only: bool = True) -> Dict[str, Any]:
    """汇总界面树的无障碍覆盖情况，供真实窗口自检与诊断日志使用。"""
    interactive = 0
    named = 0
    generic = 0
    for widget in [root, *root.findChildren(QWidget)]:
        if isinstance(widget, QDialog) or not _needs_accessibility(widget):
            continue
        if not widget.isEnabled():
            continue
        if visible_only and root is not widget and not widget.isVisibleTo(root):
            continue
        interactive += 1
        name = widget.accessibleName().strip()
        if name:
            named += 1
            if name in (
                _FALLBACK_BUTTON,
                _FALLBACK_LINE,
                _FALLBACK_COMBO,
                _FALLBACK_SPIN,
                _FALLBACK_VIEW,
                _FALLBACK_SLIDER,
                _FALLBACK_CONTROL,
                i18n.translate_text(_FALLBACK_BUTTON),
                i18n.translate_text(_FALLBACK_LINE),
                i18n.translate_text(_FALLBACK_COMBO),
                i18n.translate_text(_FALLBACK_SPIN),
                i18n.translate_text(_FALLBACK_VIEW),
                i18n.translate_text(_FALLBACK_SLIDER),
                i18n.translate_text(_FALLBACK_CONTROL),
            ):
                generic += 1
    missing = audit_accessible_names(root, visible_only=visible_only)
    tab_order = preview_tab_order(root)
    return {
        "interactive": interactive,
        "named": named,
        "generic_names": generic,
        "missing": missing[:20],
        "missing_count": len(missing),
        "tab_order_count": len(tab_order),
        "tab_order_named": sum(1 for item in tab_order if item.accessibleName().strip()),
        "passed": not missing and bool(named),
    }


def apply_ui_support(root: QWidget) -> None:
    """翻译静态文案并补齐无障碍名称（幂等，可对同一棵树重复调用）。"""
    translate_widget_tree(root)
    ensure_accessible_names(root)


def _locale_ready(root: QWidget) -> Optional[str]:
    return str(root.property("_ui_support_locale") or "")


class UiSupportFilter(QObject):
    """顶层窗口首次显示时自动补翻译与无障碍名称（覆盖运行时弹出的对话框）。"""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget):
            if watched.isWindow():
                # 只对顶层窗口做一次；子控件由顶层树遍历覆盖
                current = i18n.current_locale()
                if _locale_ready(watched) != current:
                    apply_ui_support(watched)
                    watched.setProperty("_ui_support_locale", current)
            elif _needs_accessibility(watched):
                # AP92：运行期动态创建 / 懒加载的按钮（如规则表行内「清理」）
                # 在子控件 Show 时补名称，避免只处理顶层窗口导致读屏器读到空名。
                ensure_accessible_name(watched)
        return False


_filter: Optional[UiSupportFilter] = None


def install_ui_support(app: QObject) -> None:
    """在 QApplication 上安装 UI 支持过滤器（重复调用不叠加）。"""
    global _filter
    if _filter is not None and _filter.parent() is app:
        return
    if _filter is not None:
        with suppress(Exception):
            _filter.deleteLater()
    _filter = UiSupportFilter(app)
    app.installEventFilter(_filter)
