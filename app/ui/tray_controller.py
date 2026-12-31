"""tray_controller.py - 托盘图标与右键菜单。

为什么单独一层：
  托盘长期是「窗口的一部分」：菜单项、图标重绘、自动扫描勾选状态、通知，
  全都用 MainWindow 的私有方法。抽出来以后，托盘只发信号，窗口只做响应，
  以后要加「暂停 30 分钟」「统计面板」之类的菜单项也不用动窗口逻辑。
"""

from __future__ import annotations

import sys
from typing import List, Optional, Tuple

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..core import i18n, tray_promote
from ..core.config import APP_NAME
from ..core.constants import APP_VERSION
from ..core.format import fmt_mb
from ..resources import vector
from ..resources.icons import tray_icon
from . import tokens as tk
from .safe_text import escape_qt_text


class TrayController(QObject):
    showRequested = Signal()
    cleanAllRequested = Signal()
    settingsRequested = Signal()
    helpRequested = Signal()
    quitRequested = Signal()
    autoScanToggled = Signal(bool)
    muteResetRequested = Signal()  # 清除本会话「不再提醒」的应用
    scheduleSkipToggled = Signal(bool)  # 托盘「今天不再按点清理」
    pauseToggled = Signal(bool)  # 托盘「暂停监控 1 小时 / 恢复监控」
    silentToggled = Signal(bool)  # 托盘「静默模式」

    def __init__(self, config, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.tray: Optional[QSystemTrayIcon] = None
        self.act_auto: Optional[QAction] = None
        self._icon_actions: List[Tuple[object, str]] = []
        self._menu: Optional[QMenu] = None
        self._summary: Optional[Tuple[int, int, float, int, float]] = None
        self._paused_mins = 0
        self._guard_line = ""
        # 菜单先建好：无托盘环境（远程桌面、部分测试）也要能通过快捷键弹菜单，
        # 而且「恢复提醒」这类动作的可用状态不该依赖托盘是否存在
        self._build_menu(tk.current())

    # ---------- 构建 ----------
    @property
    def available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def setup(self) -> bool:
        if not self.available:
            return False
        token = tk.current()
        self.tray = QSystemTrayIcon(tray_icon(token.accent), self)
        self.tray.setToolTip(escape_qt_text(f"{APP_NAME}  v{APP_VERSION}"))
        self._apply_summary()
        if self._menu is not None:  # _build_menu 一定会建，类型上是 Optional
            self.tray.setContextMenu(self._menu)
        self.tray.activated.connect(self._on_activated)
        self.set_visible(bool(self.config.get("general.show_tray_icon", True)))
        return True

    def _build_menu(self, token: tk.Tokens) -> None:
        menu = QMenu()
        menu.setToolTipsVisible(True)
        self._menu = menu
        self._icon_actions = []

        # 菜单顶部的只读状态行：不用打开窗口就能看到「现在谁在占内存」。
        # 禁用状态是为了让它不可点，而不是因为它不重要。
        self.act_summary = menu.addAction("尚未扫描")
        self.act_summary.setEnabled(False)
        self.act_summary.setToolTip("最近一次扫描的内存占用摘要")
        menu.addSeparator()

        def add(icon_name: str, text: str, signal, tip: str = "") -> None:
            action = menu.addAction(vector.icon(icon_name, token.text_dim, token.sp(15)), text)
            if tip:
                action.setToolTip(escape_qt_text(tip))
            action.triggered.connect(lambda _checked=False, sig=signal: sig.emit())
            self._icon_actions.append((action, icon_name))

        # 括号里的 &X 是助记键：菜单弹出后按 Alt+X 即可选中，纯键盘也能走完全流程
        add("monitor", "显示主界面(&S)", self.showRequested, "把窗口唤到最前")
        add("bolt", "立即优化(&O)", self.cleanAllRequested, "回收全部可清理应用的工作集")
        menu.addSeparator()

        self.act_auto = menu.addAction("自动扫描(&A)")
        self.act_auto.setCheckable(True)
        self.act_auto.setChecked(bool(self.config.get("monitor.auto_scan", True)))
        self.act_auto.setToolTip("关闭后只在手动刷新时扫描")
        self.act_auto.triggered.connect(self._on_auto_toggled)

        # 勿扰三件套：暂停监控 1 小时 / 静默模式 / 稍后提醒（告警卡上）
        self.act_pause = menu.addAction("暂停监控 1 小时(&P)")
        self.act_pause.setCheckable(True)
        self.act_pause.setToolTip("暂停扫描告警与自动回收；手动优化始终可用")
        self.act_pause.triggered.connect(self._on_pause_toggled)

        self.act_silent = menu.addAction("静默模式(&U)")
        self.act_silent.setCheckable(True)
        self.act_silent.setChecked(bool(self.config.get("monitor.silent_mode", False)))
        self.act_silent.setToolTip("只执行自动回收与记录，不弹告警卡和系统内存提示")
        self.act_silent.triggered.connect(self._on_silent_toggled)

        # 静音是会话级的，必须留一个明确的恢复入口；没有静音时置灰，避免误以为失效
        self.act_reset_mute = menu.addAction("恢复提醒(&M)")
        self.act_reset_mute.setToolTip("清除本会话「不再提醒」的应用")
        self.act_reset_mute.setEnabled(False)
        self.act_reset_mute.triggered.connect(lambda _checked=False: self.muteResetRequested.emit())

        # 「今天不再按点清理」：给「今天要跑编译 / 演示，别清我内存」留一个明确出口。
        # 它只停按点触发，空闲触发照旧——用户说的是「别到点清」，不是「一天都别清」。
        self.act_skip_today = menu.addAction("今天不再按点清理(&K)")
        self.act_skip_today.setCheckable(True)
        self.act_skip_today.setToolTip("只停按点触发；空闲触发仍按你的设置生效，第二天自动恢复")
        self.act_skip_today.triggered.connect(self._on_skip_toggled)
        # 每次弹菜单先按配置校准勾选状态：跨天之后「昨天跳过」不该还打着勾
        menu.aboutToShow.connect(self._sync_skip_state)
        menu.aboutToShow.connect(self._sync_dnd_state)

        menu.addSeparator()
        add("sliders", "设置(&T)", self.settingsRequested)
        add("help", "帮助(&H)", self.helpRequested)
        menu.addSeparator()
        add("power", "退出(&Q)", self.quitRequested)
        # 菜单全部动作都加完后再统一翻译：早期版本在追加设置/帮助/退出前就翻译，
        # 英文等非中文界面启动时这最后三项会残留中文，直到手动切换一次语言。
        from .i18n_ui import translate_widget_tree

        translate_widget_tree(menu)

    # ---------- 状态 ----------
    def set_visible(self, visible: bool) -> None:
        if self.tray is None:
            return
        self.tray.setVisible(visible)
        if visible:
            self._promote_in_tray()

    def is_visible(self) -> bool:
        return self.tray is not None and self.tray.isVisible()

    def _promote_in_tray(self, attempt: int = 0) -> None:
        """让 Windows 把图标放进可见的托盘区。

        只对打包版做：源码运行时 sys.executable 是共用的 pythonw.exe，
        改它的 NotifyIconSettings 记录会连累别的 Python 托盘脚本。
        图标刚 setVisible(True) 时 Explorer 可能还没写出记录，没查到就稍后重试两次。
        """
        if not getattr(sys, "frozen", False) or self.tray is None or not self.tray.isVisible():
            return
        try:
            keys = tray_promote.matching_subkeys(sys.executable)
            if not keys:
                if attempt < 2:
                    QTimer.singleShot(800, self, lambda: self._promote_in_tray(attempt + 1))
                return
            changed = tray_promote.ensure_promoted(sys.executable)
        except Exception:  # noqa: BLE001 - 托盘提升失败不影响主流程
            return
        if changed:
            # Explorer 只在图标注册那一刻读 IsPromoted：隐藏再显示一次让它立刻生效
            self.tray.setVisible(False)
            QTimer.singleShot(250, self, self._reshow_after_promote)

    def _reshow_after_promote(self) -> None:
        if self.tray is not None and bool(self.config.get("general.show_tray_icon", True)):
            self.tray.setVisible(True)
            # 这里不能再调 _promote_in_tray()：它一旦又判定「有改动」就会再次
            # hide → 250ms → reshow，形成藏显死循环。重新注册前注册表已经写好。

    def ensure_visible(self) -> bool:
        """确保托盘对象存在且可见，返回最终是否可见。

        给「程序被系统结束、唤醒守护拉回来」的启动路径重试用：任务计划拉起的
        进程有时比外壳通知区域就绪更早，构造窗口那一刻
        `QSystemTrayIcon.isSystemTrayAvailable()` 仍可能是 False，等一会儿再
        `setup()` 就会成功。用户关掉了「显示系统托盘图标」时直接返回 False。
        """
        if not bool(self.config.get("general.show_tray_icon", True)):
            return False
        if self.tray is None and not self.setup():
            return False
        if not self.is_visible():
            self.set_visible(True)
        return self.is_visible()

    def reassert(self) -> bool:
        """重新注册托盘图标：睡眠恢复 / 外壳重启后 shell 那侧的图标可能已经没了。

        Windows 的通知区域不保证跨睡眠保留图标：进程活着、甚至
        `isVisible()` 仍返回 True，屏幕上却没有图标。QSystemTrayIcon 在
        「不可见 → 可见」切换时才会向 shell 重新发 NIM_ADD，所以先藏 200ms
        再显示，并按需再走一遍可见区提升。返回是否发起了重挂。
        """
        if self.tray is None or not self.available:
            return False
        if not bool(self.config.get("general.show_tray_icon", True)):
            return False
        self.tray.setVisible(False)
        QTimer.singleShot(200, self, self._reshow_after_promote)
        return True

    def set_mute_reset_enabled(self, enabled: bool) -> None:
        if getattr(self, "act_reset_mute", None) is not None:
            self.act_reset_mute.setEnabled(enabled)

    def set_auto_scan(self, enabled: bool) -> None:
        if self.act_auto is not None and self.act_auto.isChecked() != enabled:
            self.act_auto.setChecked(enabled)

    def set_scan_summary(
        self,
        running: int,
        total: int,
        total_mb: float,
        processes: int = 0,
        reclaim_mb: float = 0.0,
    ) -> None:
        """更新托盘提示与菜单首行；每次扫描后由主窗口调用。

        `total_mb` 是所有运行中 Agent 的工作集合计，不是整机内存——
        托盘最该回答「这些 Agent 吃了我多少」，整机占用看界面顶部的仪表。
        `reclaim_mb` 是其中「点一下能拿回来」的部分：占用是现状，可回收才是收益，
        两者分开写，免得用户以为点一下能回收全部。
        """
        self._summary = (running, total, total_mb, processes, reclaim_mb)
        self._apply_summary()

    def _apply_summary(self) -> None:
        summary = self._summary
        if summary is None:
            text = i18n.tr("尚未扫描")
            tip_lines = [f"{APP_NAME}  v{APP_VERSION}"]
        else:
            running, total, total_mb, processes, reclaim_mb = summary
            text = (
                i18n.tr(
                    "{running} 个受管应用 · 占用 {memory}", running=running, memory=fmt_mb(total_mb)
                )
                if running
                else i18n.tr("暂无受管应用运行")
            )
            if running and reclaim_mb > 0:
                text += i18n.tr(" · 可回收 {memory}", memory=fmt_mb(reclaim_mb))
            tip_lines = [
                f"{APP_NAME}  v{APP_VERSION}",
                text + (i18n.tr("（共 {total} 个规则）", total=total) if total else ""),
            ]
            if processes:
                tip_lines.append(i18n.tr("进程 {processes} 个", processes=processes))
            if reclaim_mb > 0:
                tip_lines.append(i18n.tr("可回收 = 点「立即优化」能拿回来的工作集"))
        if getattr(self, "_guard_line", ""):
            tip_lines.append(self._guard_line)
        if self.act_summary is not None:
            self.act_summary.setText(text)
        if self.tray is not None:
            self.tray.setToolTip(escape_qt_text("\n".join(tip_lines)))

    def set_guard_status(self, decision) -> None:
        """托盘 tooltip 追加性能守护状态；不新增菜单项，避免影响既有快捷键。"""
        state = str(getattr(decision, "state", "off") or "off")
        if state == "active":
            mode = str(getattr(decision, "mode", "guard") or "guard")
            line = i18n.tr("性能守护中（全局压制）") if mode == "global" else i18n.tr("性能守护中")
        elif state == "idle":
            line = i18n.tr("性能守护：待机")
        elif state == "paused":
            line = i18n.tr("性能守护：已暂停")
        else:
            line = ""
        if line != getattr(self, "_guard_line", ""):
            self._guard_line = line
            self._apply_summary()

    def retranslate(self) -> None:
        """语言切换后刷新菜单：静态项重译，动态摘要与暂停倒计时按新语言重算。"""
        if self._menu is not None:
            from .i18n_ui import translate_widget_tree

            translate_widget_tree(self._menu)
            self._apply_summary()
        if self.act_pause is not None and self.act_pause.isChecked():
            self.set_paused(True, self._paused_mins or 1)

    def retheme(self) -> None:
        if self.tray is None:
            return
        token = tk.current()
        self.tray.setIcon(tray_icon(token.accent))
        self._apply_summary()
        for action, icon_name in self._icon_actions:
            action.setIcon(vector.icon(icon_name, token.text_dim, token.sp(15)))

    @staticmethod
    def _plain_notice_text(text: str, limit: int = 200) -> str:
        """托盘通知走系统纯文本通道；移除控制字符并限制长度，避免外部文本注入多行/控制序列。"""
        cleaned = " ".join(part for part in str(text or "").replace("\r", "\n").split("\n") if part)
        cleaned = "".join(ch for ch in cleaned if ch >= " " or ch == " ")
        return cleaned[:limit]

    def notify(self, title: str, message: str, warning: bool = False) -> None:
        if not self.is_visible() or self.tray is None:
            return
        icon = QSystemTrayIcon.Warning if warning else QSystemTrayIcon.Information
        self.tray.showMessage(
            self._plain_notice_text(title, 80),
            self._plain_notice_text(message, 240),
            icon,
            5000,
        )

    def hide(self) -> None:
        if self.tray is not None:
            self.tray.hide()

    # ---------- 事件 ----------
    def popup_menu(self) -> bool:
        """在鼠标位置弹出托盘菜单（键盘用户可由主窗口快捷键调用）。"""
        if self._menu is None or not self.is_visible():
            return False
        self._menu.popup(QCursor.pos())
        return True

    def _on_activated(self, reason) -> None:
        # 单击即唤回窗口：托盘程序最常见的期待，也少一次右键
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.showRequested.emit()

    def _on_auto_toggled(self, checked: bool) -> None:
        self.autoScanToggled.emit(bool(checked))

    def _on_skip_toggled(self, checked: bool) -> None:
        self.scheduleSkipToggled.emit(bool(checked))

    def set_skip_today(self, skipped: bool) -> None:
        """由主窗口在每次弹菜单前同步勾选状态（跨天后自动取消）。"""
        if self.act_skip_today is not None and self.act_skip_today.isChecked() != skipped:
            self.act_skip_today.setChecked(skipped)

    def set_paused(self, paused: bool, remaining_min: int = 0) -> None:
        if self.act_pause is None:
            return
        if self.act_pause.isChecked() != paused:
            self.act_pause.setChecked(paused)
        if paused:
            mins = max(1, int(remaining_min))
            self._paused_mins = mins
            self.act_pause.setText(i18n.tr("已暂停监控（剩 {mins} 分钟）· 点击恢复(&P)", mins=mins))
            self.act_pause.setToolTip(i18n.tr("恢复后按当前设置继续扫描、告警与自动回收"))
        else:
            self._paused_mins = 0
            self.act_pause.setText(i18n.tr("暂停监控 1 小时(&P)"))
            self.act_pause.setToolTip(i18n.tr("暂停扫描告警与自动回收；手动优化始终可用"))

    def set_silent(self, enabled: bool) -> None:
        if self.act_silent is not None and self.act_silent.isChecked() != enabled:
            self.act_silent.setChecked(enabled)

    def _on_pause_toggled(self, checked: bool) -> None:
        self.pauseToggled.emit(bool(checked))

    def _on_silent_toggled(self, checked: bool) -> None:
        self.silentToggled.emit(bool(checked))

    def _sync_dnd_state(self) -> None:
        import time as _time

        until = float(self.config.get("meta.monitor_paused_until", 0.0) or 0.0)
        remain = max(0, int(round(until - _time.time())))
        self.set_paused(remain > 0, (remain + 59) // 60 if remain else 0)
        self.set_silent(bool(self.config.get("monitor.silent_mode", False)))

    def _sync_skip_state(self) -> None:
        """菜单弹出前从配置读一次：跨天自动取消勾选，不依赖内存状态。"""
        import time as _time

        today = _time.strftime("%Y-%m-%d")
        value = str(self.config.get("meta.schedule_skip_date", "") or "")
        self.set_skip_today(value == today)
