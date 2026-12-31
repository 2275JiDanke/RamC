"""motion.py - 全局动效开关与后台暂停。

主打内存节省的程序不能为了好看在后台空转：

  - `ui.motion_level` 三档：`full` 完整动效 / `low` 低动效 / `off` 关闭动效；
  - 窗口隐藏到托盘、最小化或失去激活（用户切到别的窗口）时，`MotionHub` 标记
    为后台状态，所有环境动画定时器与时值插值立刻停下，只保留静态画面；
  - 回到前台且档位允许时再恢复，状态变化通过 `activityChanged` 通知已登记控件。

组件只做两件事：启动动画前问 `allowed(...)` / `duration(...)`，并在
`apply_theme()`、`showEvent()` / `hideEvent()` 里调用 `sync(...)` 同步定时器。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Signal

from . import tokens as tk

MOTION_LEVELS = ("full", "low", "off")
MOTION_LABELS = {"full": "完整动效", "low": "低动效", "off": "关闭动效"}


def normalize_level(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in MOTION_LEVELS else "full"


def current_level() -> str:
    return normalize_level(getattr(tk.current(), "motion_level", "full"))


class MotionHub(QObject):
    """全局动效状态：前台/后台 × 配置档位。"""

    activityChanged = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._foreground = True

    @property
    def foreground(self) -> bool:
        return self._foreground

    def set_foreground(self, foreground: bool) -> None:
        foreground = bool(foreground)
        if foreground == self._foreground:
            return
        self._foreground = foreground
        self.activityChanged.emit(foreground)

    def set_background(self) -> None:
        self.set_foreground(False)

    @property
    def allowed(self) -> bool:
        """当前是否允许任何动效（前台且档位不是 off）。"""
        return (
            self._foreground
            and bool(getattr(tk.current(), "animations", True))
            and current_level() != "off"
        )

    def allows(self, ambient: bool = False) -> bool:
        """ambient=True 表示常驻/循环类动画，低动效档位下不允许。"""
        if not self.allowed:
            return False
        level = current_level()
        return not (ambient and level == "low")

    def duration(self, ms: int, ambient: bool = False) -> int:
        """按档位与前台状态折算动画时长；返回 0 表示应直接跳到终态。"""
        if not self.allows(ambient=ambient):
            return 0
        if current_level() == "low":
            return max(60, int(round(ms * 0.55)))
        return int(ms)


hub = MotionHub()


def allowed(ambient: bool = False) -> bool:
    return hub.allows(ambient=ambient)


def duration(ms: int, ambient: bool = False) -> int:
    return hub.duration(ms, ambient=ambient)


def level_label(level: Optional[str] = None) -> str:
    return MOTION_LABELS[normalize_level(level or current_level())]
