"""settings_draft.py - 外观设置的显式暂存 / 应用 / 重置（beta0.0.11，AP-171）。

外观类设置（明暗、主色、字体、字号、密度、动效、高对比、仪表）改动时会触发
整棵界面树重建，成本高且容易在滚动时误触。本模块把“改控件”和“写配置/换肤”
拆开：控件只改草稿，用户点「应用」时才一次性写盘并触发一次主题重放。

纯逻辑，不依赖 Qt，便于单测覆盖回滚与联动。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

APPEARANCE_KEYS: Tuple[str, ...] = (
    "ui.theme_mode",
    "ui.theme_style",
    "ui.accent",
    "ui.theme_palette",
    "ui.font_family",
    "ui.mono_family",
    "ui.font_scale",
    "ui.density",
    "ui.memory_gauge",
    "ui.motion_level",
    "ui.show_animations",
    "ui.high_contrast",
)

DEFAULT_APPEARANCE: Dict[str, Any] = {
    "ui.theme_mode": "light",
    "ui.theme_style": "minimal",
    "ui.accent": "#18181B",
    "ui.theme_palette": "ink",
    "ui.font_family": "",
    "ui.mono_family": "",
    "ui.font_scale": 100,
    "ui.density": "standard",
    "ui.motion_level": "full",
    "ui.show_animations": True,
    "ui.high_contrast": "auto",
    "ui.memory_gauge": "ring",
}


class AppearanceDraft:
    """收集外观控件的未应用值；commit() 一次写盘，失败整体回滚。"""

    def __init__(self, config: Any, keys: Iterable[str] = APPEARANCE_KEYS) -> None:
        self._config = config
        self._keys = tuple(keys)
        self._draft: Dict[str, Any] = {}

    def value(self, key: str, default: Any = None) -> Any:
        if key in self._draft:
            return self._draft[key]
        return self._config.get(key, default)

    def set(self, key: str, value: Any) -> bool:
        """暂存一个值；与已生效值相同则从草稿移除。策略接管的键返回 False。"""
        if key not in self._keys:
            return False
        if hasattr(self._config, "is_managed") and self._config.is_managed(key):
            return False
        current = self._config.get(key, None)
        if value == current:
            self._draft.pop(key, None)
        else:
            self._draft[key] = value
        return True

    def dirty_keys(self) -> Tuple[str, ...]:
        # 保持 APPEARANCE_KEYS 的稳定顺序，便于 UI/测试比较
        return tuple(key for key in self._keys if key in self._draft)

    @property
    def has_changes(self) -> bool:
        return bool(self._draft)

    def reset(self) -> None:
        self._draft.clear()

    def commit(self) -> Tuple[bool, List[str]]:
        """把草稿写入配置并保存一次；任一环节失败则回滚内存值并返回 (False, [])。"""
        dirty = list(self.dirty_keys())
        if not dirty:
            return True, []
        original: Dict[str, Any] = {
            key: self._config.get(key, DEFAULT_APPEARANCE.get(key)) for key in dirty
        }
        # motion_level 会联动 show_animations；保存旧布尔值以便失败时成对恢复。
        if "ui.motion_level" in original:
            original.setdefault("ui.show_animations", self._config.get("ui.show_animations", True))

        ok = True
        for key in dirty:
            if not self._config.set(key, self._draft[key], autosave=False):
                ok = False
                break
        if ok:
            try:
                ok = bool(self._config.save())
            except Exception:  # noqa: BLE001 - 保存异常与返回 False 同样回滚
                ok = False

        if not ok:
            # 先恢复 show_animations，最后恢复 motion_level，避免 low 被覆盖成 full。
            ordered = [key for key in original if key != "ui.motion_level"]
            if "ui.motion_level" in original:
                ordered.append("ui.motion_level")
            for key in ordered:
                self._config.set(key, original[key], autosave=False)
            return False, []

        self._draft.clear()
        return True, dirty
