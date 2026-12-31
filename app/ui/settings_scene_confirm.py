"""settings_scene_confirm.py - 场景预设一键套用前的二次确认（beta0.0.12 / AP-175）。

「场景模式预设」会一次改写告警冷却、静默、扫描间隔与自动清理避让等多项配置，
比普通开关影响面大；点击分段控件后先弹确认框，取消则把分段控件回滚到当前预设。
"""

from __future__ import annotations

from typing import Any, List, cast

from PySide6.QtWidgets import QMessageBox

from ..core import i18n, scene_presets


class SettingsSceneConfirmMixin:
    config: Any
    seg_scene_preset: Any

    def _on_scene_preset_changed(self, index: int) -> None: ...

    def _on_scene_preset_requested(self, index: int) -> None:
        keys: List[str] = list(scene_presets.PRESET_ORDER)
        key = keys[index] if 0 <= index < len(keys) else scene_presets.CUSTOM_KEY
        if key == scene_presets.CUSTOM_KEY:
            self._on_scene_preset_changed(index)
            return
        preset = scene_presets.get_preset(key)
        if preset is None:
            self._on_scene_preset_changed(index)
            return
        box = QMessageBox(cast(Any, self))
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(i18n.tr("套用场景预设"))
        box.setText(
            i18n.tr(
                "将套用「{name}」预设：{summary}。确定要覆盖当前相关设置吗？",
                name=i18n.tr(preset.name),
                summary=i18n.tr(preset.summary),
            )
        )
        apply_btn = box.addButton(i18n.tr("套用"), QMessageBox.AcceptRole)
        cancel_btn = box.addButton(i18n.tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        if box.clickedButton() is apply_btn:
            self._on_scene_preset_changed(index)
            return
        current = scene_presets.preset_for_config(self.config)
        target = keys.index(current) if current in keys else keys.index(scene_presets.CUSTOM_KEY)
        self.seg_scene_preset.blockSignals(True)
        try:
            self.seg_scene_preset.setCurrentIndex(target, animate=False)
        except TypeError:
            self.seg_scene_preset.setCurrentIndex(target)
        finally:
            self.seg_scene_preset.blockSignals(False)
