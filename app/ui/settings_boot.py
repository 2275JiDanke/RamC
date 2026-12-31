"""settings_boot.py - 设置页开机延迟下拉、开机自启状态与自动扫描同步。

AP-170 从 settings.py 拆出的启动/开机相关交互，控制设置页主模块预算。
"""

from __future__ import annotations

from ..core import autostart, i18n, watchdog


class SettingsBootMixin:
    """开机延迟档位下拉、开机自启/唤醒守护状态与自动扫描开关同步。"""

    _boot_delay_committed: int

    def _boot_delay_label(self, seconds: int) -> str:
        presets = {
            0: "不延迟",
            30: "30 秒",
            60: "1 分钟",
            180: "3 分钟",
            300: "5 分钟",
            600: "10 分钟",
        }
        if seconds in presets:
            return i18n.tr(presets[seconds])
        return i18n.tr("自定义（当前 {current_delay} 秒）", current_delay=seconds)

    def refresh_boot_delay_labels(self) -> None:
        """按当前语言重写开机延迟下拉的档位名与无障碍名称（含动态自定义档）。"""
        combo = getattr(self, "cmb_boot_delay", None)
        if combo is None:
            return
        combo.blockSignals(True)
        try:
            for index in range(combo.count()):
                try:
                    seconds = int(combo.itemData(index))
                except (TypeError, ValueError):
                    continue
                combo.setItemText(index, self._boot_delay_label(seconds))
        finally:
            combo.blockSignals(False)
        combo.setAccessibleName(i18n.tr("开机后延迟开始监控"))

    def _on_boot_delay_changed(self, index: int) -> None:
        """AP-170：开机延迟使用下拉档位，立即保存；失败回到上一次成功值。"""
        if index < 0:
            return
        try:
            value = int(self.cmb_boot_delay.itemData(index))
        except (TypeError, ValueError):
            return
        if value == int(self._boot_delay_committed):
            return
        if not self.config.set("monitor.start_delay_seconds", value):
            previous = int(self._boot_delay_committed)
            old_index = self.cmb_boot_delay.findData(previous)
            self.cmb_boot_delay.blockSignals(True)
            self.cmb_boot_delay.setCurrentIndex(old_index if old_index >= 0 else 0)
            self.cmb_boot_delay.blockSignals(False)
            if self.config.is_managed("monitor.start_delay_seconds"):
                self._warn_policy_blocked("monitor.start_delay_seconds")
            else:
                self._warn_save_failed("开机延迟")
            return
        self._boot_delay_committed = value
        self.behaviorChanged.emit()
        self.statusMessage.emit(
            i18n.tr(
                "开机后延迟开始监控已设为：{label}",
                label=self.cmb_boot_delay.itemText(index),
            )
        )

    def _refresh_startup_state(self) -> None:
        """把 Run 项与唤醒守护的真实登记情况写到开关下方的提示行。"""
        text, valid = autostart.describe()
        wd_text, wd_ready = watchdog.describe()
        if not valid and text.startswith("已登记的路径已失效："):
            text = i18n.tr(
                "已登记的路径已失效：{path}（程序启动时会自动改回当前版本）",
                path=text.split("：", 1)[-1].rsplit("（", 1)[0],
            )
        else:
            text = i18n.translate_text(text)
            if text.startswith("已登记："):
                text = i18n.tr("已登记：{path}", path=text.split("：", 1)[-1])
        self.lbl_startup_state.setText(("✓ " if valid else "· ") + text)
        self.lbl_watchdog_state.setText(("✓ " if wd_ready else "· ") + wd_text)
        self.lbl_startup_state.setToolTip(
            i18n.tr(
                "开机自启写在 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 的「RamC」值；"
                "程序每次启动都会检查并改成当前版本的 exe 路径"
            )
        )

    def sync_auto_scan(self, checked: bool) -> None:
        if self.sw_auto_scan.isChecked() != checked:
            self.sw_auto_scan.setChecked(checked, animate=False)
