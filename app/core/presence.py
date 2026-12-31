"""presence.py - 场景感知（只读）：前台程序、全屏 / 演示、摄像头与麦克风占用。

为什么单独一层：
  「别在我打游戏 / 开会 / 放 PPT 的时候清内存」是用户能直接感受到的礼貌，
  但这件事的判断全在 Win32 与注册表里，混进窗口或告警调度器会有两个后果：
    - 每个调用点各自探测一次，注册表被反复遍历；
    - 探测失败时很难保证「失败即无场景」的降级行为一致。

设计约束（沿用路线图 A2 的风险控制）：
  - 只读：不注入、不挂钩、不改系统设置；
  - 不读取窗口标题与内容：只取 PID 与进程名，避免把用户正在看的东西写进日志；
  - 所有探测包在 try/except 里，异常或非 Windows 一律视为「无场景」，
    宁可少避让一次，也不能因为探测失败把自动清理整条链路卡死。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import platform
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

IS_WINDOWS = platform.system() == "Windows"

# 这些进程即使满屏也不算「需要避让」：桌面本身与本程序的无边框最大化窗口
_SELF_EXES = {"ramc.exe"}
# 源码运行时是 python.exe，打包后是 RamC.exe
with contextlib.suppress(Exception):
    _SELF_EXES.add(os.path.basename(sys.executable).lower())

# 场景标识。空串表示「没有需要避让的场景」，调用方不用再判空
SCENE_NONE = ""
SCENE_FULLSCREEN = "fullscreen"
SCENE_PRESENTATION = "presentation"
SCENE_MEETING = "meeting"
SCENE_LOCKED = "locked"

SCENE_LABELS = {
    SCENE_FULLSCREEN: "全屏应用",
    SCENE_PRESENTATION: "演示模式",
    SCENE_MEETING: "会议中",
    SCENE_LOCKED: "已锁屏",
}

# 锁屏界面：Win10/11 的 LogonUI（经典）与 LockApp（UWP 锁屏）都算
_LOCK_EXES = {"logonui.exe", "lockapp.exe"}

# SHQueryUserNotificationState 的返回值（shlobj_core.h）
QUNS_ACCEPTS_NOTIFICATIONS = 5
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4
QUNS_QUIET_TIME = 6
QUNS_APP = 7

# 注册表里 LastUsedTimeStop == 0 且 Start != 0 表示「此刻正在使用」
_CONSENT_ROOT = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion"
    r"\CapabilityAccessManager\ConsentStore"
)
# 正常机器上 NonPackaged 一般在几十项以内；上限只防异常注册表把一次扫描拖慢
_MAX_CAPABILITY_KEYS = 200

# 几何全屏判定：窗口边框与实际显示器尺寸的允许误差（像素）
_FULLSCREEN_TOLERANCE = 2
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_MONITOR_DEFAULTTONEAREST = 2


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", ctypes.c_long * 4),
        ("rcWork", ctypes.c_long * 4),
        ("dwFlags", ctypes.c_ulong),
    ]


@dataclass(frozen=True)
class Presence:
    """一次场景快照。字段全部可默认，方便「探测失败」时直接返回空对象。"""

    scene: str = SCENE_NONE
    foreground_pid: int = 0
    foreground_exe: str = ""
    camera: bool = False
    mic: bool = False
    locked: bool = False
    # AP137（L-4）：前台 / 锁屏探测失败标记；守护遇到它必须本轮 fail-closed 暂停
    probe_failed: bool = False
    # beta0.0.9（AP154）：音频占用（麦克风 / 摄像头采集）与电源状态（插电 True / 电池 False / 未知 None）
    audio_active: bool = False
    power_plugged: Optional[bool] = None

    @property
    def active(self) -> bool:
        return self.scene in (
            SCENE_FULLSCREEN,
            SCENE_PRESENTATION,
            SCENE_MEETING,
            SCENE_LOCKED,
        )

    @property
    def label(self) -> str:
        return SCENE_LABELS.get(self.scene, "")

    def describe(self) -> str:
        """一句给状态条 / 侧栏看的原因，不做避让时返回空串。"""
        if not self.active:
            return ""
        if self.scene == SCENE_MEETING:
            source = "摄像头" if self.camera else "麦克风"
            return f"会议中（{source}占用）"
        return self.label


# ---------------------------------------------------------------------------
# Win32 / 注册表探测：全部返回「取不到就当中性值」，不抛异常
# ---------------------------------------------------------------------------
def _load_lib(name: str):
    try:
        return ctypes.WinDLL(name, use_last_error=True)
    except Exception:  # noqa: BLE001 - 非 Windows 或系统库缺失
        return None


_user32 = _load_lib("user32") if IS_WINDOWS else None
_shell32 = _load_lib("shell32") if IS_WINDOWS else None


def _foreground_status() -> Tuple[int, str, bool]:
    """前台窗口的 (PID, 小写进程名, 探测是否成功)。

    AP137：API 调用本身抛异常 / 系统库缺失属于探测失败（ok=False），与
    「当前确实没有前台窗口」（hwnd=0，ok=True）区分开，供守护 fail-closed。
    """
    if _user32 is None:
        return 0, "", False
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return 0, "", True
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        value = int(pid.value)
        if value <= 0:
            return 0, "", False
    except Exception:  # noqa: BLE001
        return 0, "", False
    name = ""
    try:
        import psutil

        name = psutil.Process(value).name().lower()
    except Exception:  # noqa: BLE001 - 进程刚好退出 / 权限不足
        name = ""
    return value, name, True


def _foreground() -> Tuple[int, str]:
    """前台窗口的 (PID, 小写进程名)。取不到返回 (0, "")。"""
    pid, name, _ok = _foreground_status()
    return pid, name


def _input_desktop_status() -> Optional[bool]:
    """能否打开当前输入桌面；返回 None 表示探测失败（无法判断）。"""
    if _user32 is None:
        return None
    try:
        handle = _user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        if not handle:
            return False
        _user32.CloseDesktop(handle)
        return True
    except Exception:  # noqa: BLE001
        return None


def _input_desktop_available() -> bool:
    """能否打开当前输入桌面。锁屏时输入桌面切到 Winlogon，普通进程打不开。

    打不开只当「可能锁屏」的一半证据：还必须「没有前台进程」才判锁屏，
    这样远程桌面、UAC 安全桌面等边缘情况不会把普通使用误判成锁屏。
    """
    status = _input_desktop_status()
    return True if status is None else bool(status)


def _locked_state_status(exe: str) -> Tuple[bool, bool]:
    """返回 (是否锁屏, 探测是否失败)。"""
    if exe in _LOCK_EXES:
        return True, False
    if exe:
        return False, False
    status = _input_desktop_status()
    if status is None:
        return False, True
    return (not status), False


def _locked_state(exe: str) -> bool:
    """是否锁屏：锁屏界面进程命中，或「没有前台 + 输入桌面打不开」。"""
    locked, _failed = _locked_state_status(exe)
    return locked


def _notification_state() -> int:
    """SHQueryUserNotificationState；取不到返回 0（未知，不当场景用）。"""
    if _shell32 is None:
        return 0
    try:
        state = ctypes.c_int(0)
        hr = _shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr != 0:
            return 0
        return int(state.value)
    except Exception:  # noqa: BLE001
        return 0


def _is_fullscreen_rect(
    window: Tuple[int, int, int, int],
    monitor: Tuple[int, int, int, int],
    has_caption: bool,
) -> bool:
    """纯几何判定：窗口是否完整覆盖所在显示器且没有标题栏。

    为什么不只信 SHQueryUserNotificationState：它返回的 D3D 全屏只覆盖独占全屏，
    浏览器 F11、视频全屏、无边框游戏常常只报「正常」。几何判定补上这一段，
    但必须有「无标题栏」这一条——否则最大化的普通窗口也会被算成全屏。
    """
    if has_caption:
        return False
    wl, wt, wr, wb = window
    ml, mt, mr, mb = monitor
    return (
        wl <= ml + _FULLSCREEN_TOLERANCE
        and wt <= mt + _FULLSCREEN_TOLERANCE
        and wr >= mr - _FULLSCREEN_TOLERANCE
        and wb >= mb - _FULLSCREEN_TOLERANCE
    )


def _window_fullscreen(hwnd: int) -> bool:
    """指定窗口是否无标题栏满屏（给定 HWND 的几何判定）。"""
    if _user32 is None or not hwnd:
        return False
    try:
        rect = ctypes.c_long * 4
        window = rect()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(window)):
            return False
        monitor_handle = _user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        if not monitor_handle:
            return False
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(monitor_handle, ctypes.byref(info)):
            return False
        style = int(_user32.GetWindowLongW(hwnd, _GWL_STYLE))
        has_caption = bool(style & _WS_CAPTION)
        window_rect = (
            int(window[0]),
            int(window[1]),
            int(window[2]),
            int(window[3]),
        )
        monitor_rect = (
            int(info.rcMonitor[0]),
            int(info.rcMonitor[1]),
            int(info.rcMonitor[2]),
            int(info.rcMonitor[3]),
        )
        return _is_fullscreen_rect(window_rect, monitor_rect, has_caption)
    except Exception:  # noqa: BLE001
        return False


def _foreground_fullscreen() -> bool:
    """前台窗口是否无标题栏满屏（浏览器 F11 / 视频全屏 / 无边框游戏）。"""
    if _user32 is None:
        return False
    try:
        hwnd = _user32.GetForegroundWindow()
    except Exception:  # noqa: BLE001
        return False
    return _window_fullscreen(int(hwnd)) if hwnd else False


def _key_last_used(key) -> Tuple[int, int]:
    """读一个 ConsentStore 子键的 (Start, Stop)；缺值当 0。"""
    import winreg

    values = []
    for name in ("LastUsedTimeStart", "LastUsedTimeStop"):
        try:
            raw, _type = winreg.QueryValueEx(key, name)
        except OSError:
            values.append(0)
            continue
        try:
            if isinstance(raw, bytes):
                raw = int.from_bytes(raw[:8], "little")
            values.append(int(raw))
        except (TypeError, ValueError):
            values.append(0)
    return values[0], values[1]


def _key_in_use(key) -> bool:
    start, stop = _key_last_used(key)
    # Start 为 0 说明这台机器上从没用过这一项，Stop 也是 0，不能当成「正在用」
    return start != 0 and stop == 0


def _capability_in_use(kind: str) -> bool:
    """摄像头 / 麦克风是否被某个应用占用（CapabilityAccessManager，只读 HKCU）。"""
    if not IS_WINDOWS:
        return False
    try:
        import winreg
    except Exception:  # noqa: BLE001
        return False
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{_CONSENT_ROOT}\\{kind}")
    except OSError:
        return False
    visited = 0
    try:
        if _key_in_use(root):
            return True
        index = 0
        while visited < _MAX_CAPABILITY_KEYS:
            try:
                sub_name = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            visited += 1
            try:
                sub = winreg.OpenKey(root, sub_name)
            except OSError:
                continue
            with sub:
                if _key_in_use(sub):
                    return True
                if sub_name.lower() != "nonpackaged":
                    continue
                # NonPackaged 下面才是普通桌面程序（微信 / 腾讯会议 / 浏览器）
                inner = 0
                while visited < _MAX_CAPABILITY_KEYS:
                    try:
                        exe_name = winreg.EnumKey(sub, inner)
                    except OSError:
                        break
                    inner += 1
                    visited += 1
                    try:
                        child = winreg.OpenKey(sub, exe_name)
                    except OSError:
                        continue
                    with child:
                        if _key_in_use(child):
                            return True
    except Exception:  # noqa: BLE001 - 注册表权限 / 结构异常
        return False
    finally:
        root.Close()
    return False


def _scene_from(
    state: int,
    camera: bool,
    mic: bool,
    fullscreen: bool = False,
    locked: bool = False,
) -> str:
    """把几路信号折成一个场景；锁屏最高，其次会议，再次全屏，最后演示。

    锁屏排最前：锁屏时前台是 LogonUI / LockApp，别的信号都没意义；而且用户
    就是离开了，这时候既不该弹卡，也没必要自动清理去和登录过程抢 IO。
    """
    if locked:
        return SCENE_LOCKED
    if camera or mic:
        return SCENE_MEETING
    if fullscreen or state in (QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_APP):
        return SCENE_FULLSCREEN
    if state == QUNS_PRESENTATION_MODE:
        return SCENE_PRESENTATION
    return SCENE_NONE


def detect() -> Presence:
    """探测一次。普通信号失败仍按中性值降级；唯独前台 / 锁屏探测失败会置
    probe_failed=True，让性能守护本轮 fail-closed 暂停，而不是误以为前台 PID=0。
    """
    pid, exe, fg_ok = _foreground_status()
    camera = _capability_in_use("webcam")
    mic = _capability_in_use("microphone")
    locked, lock_failed = _locked_state_status(exe)
    # 桌面 / 任务栏本身就是「满屏且无标题栏」；本程序自己是无边框窗口，
    # 最大化后同样满足几何条件——两者都不该算作需要避让的场景。
    fullscreen = (
        fg_ok
        and not locked
        and bool(exe)
        and exe != "explorer.exe"
        and exe not in _SELF_EXES
        and _foreground_fullscreen()
    )
    power_plugged: Optional[bool] = None
    try:
        import psutil

        battery = psutil.sensors_battery()
        power_plugged = True if battery is None else bool(getattr(battery, "power_plugged", True))
    except Exception:  # noqa: BLE001 - 台式机 / 读取失败保持 None
        power_plugged = None
    return Presence(
        scene=_scene_from(_notification_state(), camera, mic, fullscreen, locked),
        foreground_pid=pid,
        foreground_exe=exe,
        camera=camera,
        mic=mic,
        locked=locked,
        probe_failed=bool(not fg_ok or lock_failed),
        audio_active=bool(mic),
        power_plugged=power_plugged,
    )


# ---------------------------------------------------------------------------
# 避让判定：场景 + 用户开关 -> 一句原因
# ---------------------------------------------------------------------------
def avoid_reason(config, presence: Optional[Presence]) -> str:
    """需要避让时返回中文原因，否则空串。

    开关都读 `cleanup.*`：默认全开，但每一条都能在设置页单独关掉。
    「演示模式」与「全屏」共用 `pause_on_fullscreen`：
    对用户来说它们都是「现在别打断我」，拆成两个开关只会增加理解成本。
    """
    if presence is None or not presence.active:
        return ""
    try:
        if presence.scene == SCENE_MEETING:
            enabled = bool(config.get("cleanup.pause_on_meeting", True))
        elif presence.scene == SCENE_LOCKED:
            enabled = bool(config.get("cleanup.pause_when_locked", True))
        else:
            enabled = bool(config.get("cleanup.pause_on_fullscreen", True))
    except Exception:  # noqa: BLE001 - 配置读不到时不避让，保持可用
        return ""
    return presence.describe() if enabled else ""


def foreground_agent_ids(statuses, presence: Optional[Presence]) -> set:
    """前台进程属于哪个 Agent：返回需要「不自动清理」的 rule_id 集合。

    只看 PID 归属，不比较标题 / 内容；前台进程没被任何规则命中时返回空集合。
    """
    if presence is None or presence.foreground_pid <= 0 or not statuses:
        return set()
    pid = presence.foreground_pid
    return {
        status.rule_id
        for status in statuses
        if any(proc.pid == pid for proc in getattr(status, "processes", ()))
    }


class PresenceMonitor:
    """带短缓存的探测器：同一轮扫描里的多处判定共用一份快照。

    缓存的意义不是省 CPU（一次探测不到 1 ms），而是保证「定时清理」与
    「告警判定」看到的是同一个瞬间，不会出现一边避让、一边已经清了的割裂。
    """

    def __init__(
        self,
        probe: Optional[Callable[[], Presence]] = None,
        clock: Optional[Callable[[], float]] = None,
        max_age: float = 3.0,
    ) -> None:
        self._probe = probe or detect
        self._clock = clock or time.monotonic
        self._max_age = max(0.0, float(max_age))
        self._cached = Presence()
        self._stamp = 0.0
        self._primed = False

    def read(self, force: bool = False) -> Presence:
        now = self._clock()
        if not force and self._primed and now - self._stamp < self._max_age:
            return self._cached
        try:
            value = self._probe()
            self._cached = value if isinstance(value, Presence) else Presence(probe_failed=True)
        except Exception:  # noqa: BLE001 - 探测失败必须显式标记，供守护 fail-closed
            self._cached = Presence(probe_failed=True)
        self._stamp = now
        self._primed = True
        return self._cached

    def invalidate(self) -> None:
        self._primed = False
