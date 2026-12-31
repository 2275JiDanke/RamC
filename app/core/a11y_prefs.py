"""a11y_prefs.py - Windows 辅助功能偏好探测（高对比 / 减少动效）。

只读系统设置，不修改注册表、不写系统参数：
  - SPI_GETHIGHCONTRAST：Windows「高对比度」是否开启；
  - SPI_GETCLIENTAREAANIMATION：系统「显示动画」是否关闭（关闭视为减少动效）；
  - 支持环境变量 RAMC_A11Y_HIGH_CONTRAST / RAMC_A11Y_REDUCE_MOTION
    覆盖（1/0），以及测试用的 override_preferences 上下文；
  - 非 Windows 或 API 失败时安全回退为 False，不让辅助功能探测拖垮启动。

探测结果带短 TTL 缓存，避免动画循环每秒多次调用 Win32 API。
"""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional, Tuple

SPI_GETHIGHCONTRAST = 0x0042
SPI_GETCLIENTAREAANIMATION = 0x1042
HCF_HIGHCONTRASTON = 0x0001
_CACHE_TTL_SEC = 2.0

_ENV_HIGH_CONTRAST = "RAMC_A11Y_HIGH_CONTRAST"
_ENV_REDUCE_MOTION = "RAMC_A11Y_REDUCE_MOTION"


@dataclass(frozen=True)
class SystemPreferences:
    """一次系统辅助功能偏好快照。"""

    platform: str
    high_contrast: bool
    reduce_motion: bool
    source: str


_CACHE: Optional[Tuple[float, SystemPreferences]] = None
_OVERRIDE: Optional[SystemPreferences] = None


def _env_bool(name: str) -> Optional[bool]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return None


def _win_probe() -> Tuple[Optional[bool], Optional[bool]]:
    """读取 Windows SPI 设置；任一项失败返回 None 交由上层回退。"""
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes

        class HIGHCONTRASTW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("lpszDefaultScheme", wintypes.LPWSTR),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        high: Optional[bool] = None
        info = HIGHCONTRASTW()
        info.cbSize = ctypes.sizeof(HIGHCONTRASTW)
        if user32.SystemParametersInfoW(SPI_GETHIGHCONTRAST, info.cbSize, ctypes.byref(info), 0):
            high = bool(info.dwFlags & HCF_HIGHCONTRASTON)

        anim = wintypes.BOOL(1)
        reduce_motion: Optional[bool] = None
        if user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(anim), 0):
            reduce_motion = not bool(anim.value)
        return high, reduce_motion
    except Exception:  # noqa: BLE001 - 非 Windows / 受限环境安全回退
        return None, None


def reset_cache() -> None:
    """清空探测缓存（系统设置变更或测试前后调用）。"""
    global _CACHE
    _CACHE = None


def _detect(force: bool = False) -> SystemPreferences:
    global _CACHE
    if not force and _CACHE is not None:
        stamp, cached = _CACHE
        if time.monotonic() - stamp < _CACHE_TTL_SEC:
            return cached

    platform = sys.platform
    env_high = _env_bool(_ENV_HIGH_CONTRAST)
    env_reduce = _env_bool(_ENV_REDUCE_MOTION)
    probed_high, probed_reduce = _win_probe()

    high = env_high if env_high is not None else (probed_high if probed_high is not None else False)
    reduce = (
        env_reduce
        if env_reduce is not None
        else (probed_reduce if probed_reduce is not None else False)
    )

    if env_high is not None or env_reduce is not None:
        source = "env"
    elif probed_high is not None or probed_reduce is not None:
        source = "windows-spi"
    elif platform == "win32":
        source = "windows-fallback"
    else:
        source = "non-windows"

    result = SystemPreferences(
        platform=platform,
        high_contrast=bool(high),
        reduce_motion=bool(reduce),
        source=source,
    )
    _CACHE = (time.monotonic(), result)
    return result


def system_preferences(force: bool = False) -> SystemPreferences:
    """返回当前系统辅助功能偏好；测试覆盖优先于系统探测。"""
    if _OVERRIDE is not None:
        return _OVERRIDE
    return _detect(force=force)


def normalize_high_contrast_mode(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in ("auto", "on", "off") else "auto"


def high_contrast_active(mode: object = "auto") -> bool:
    """按配置模式决定是否启用高对比：auto 跟随系统，on 强制，off 忽略。"""
    normalized = normalize_high_contrast_mode(mode)
    if normalized == "on":
        return True
    if normalized == "off":
        return False
    return system_preferences().high_contrast


def reduce_motion_active() -> bool:
    """系统是否要求减少动效（Windows 关闭了显示动画）。"""
    return system_preferences().reduce_motion


@contextmanager
def override_preferences(
    *,
    high_contrast: Optional[bool] = None,
    reduce_motion: Optional[bool] = None,
    platform: str = "test",
    source: str = "override",
) -> Iterator[SystemPreferences]:
    """测试 / 诊断用：在作用域内固定系统辅助功能偏好。"""
    global _OVERRIDE
    previous = _OVERRIDE
    _OVERRIDE = SystemPreferences(
        platform=platform,
        high_contrast=bool(high_contrast),
        reduce_motion=bool(reduce_motion),
        source=source,
    )
    try:
        yield _OVERRIDE
    finally:
        _OVERRIDE = previous
