"""tray_promote.py - 让 Windows 把本程序的托盘图标放进可见的托盘区（而不是折叠进溢出里）。

背景（真机取证结论）：
  Windows 11 按 exe 路径给每个托盘图标建一条记录，存在
    HKCU\\Control Panel\\NotifyIconSettings\\<hash>
  子键里；`IsPromoted`（DWORD=1）表示「显示在任务栏托盘」，缺省表示折叠在
  「显示隐藏的图标」里。新 exe 路径第一次注册图标时，Windows 建出来的记录
  **没有** IsPromoted —— 所以每个新版本一装，图标又从托盘里消失了；用户得去
  「设置 → 个性化 → 任务栏 → 其他系统托盘图标」里手动打开，换版本后又来一遍。

这里在图标注册之后自愈：
  1. 枚举 NotifyIconSettings，找出 ExecutablePath == 当前 exe 的子键；
  2. 没有 IsPromoted==1 就写一个（REG_DWORD 1）；
  3. 由调用方把图标隐藏再显示一次 —— Explorer 只在图标注册那一刻读 IsPromoted，
     实测只改注册表不重新注册，图标仍不出现；hide→show 之后立刻出现。

纯注册表操作，不依赖 Qt；非 Windows 或任何异常都安静返回，不影响启动。
"""

from __future__ import annotations

import os
import sys
from typing import Any, List

NOTIFY_KEY = r"Control Panel\NotifyIconSettings"


def _reg() -> Any:
    """返回 winreg 模块；非 Windows 返回 None。"""
    if sys.platform != "win32":
        return None
    import winreg

    return winreg


def _norm(path: object) -> str:
    text = str(path or "").strip().strip('"')
    return os.path.normcase(os.path.normpath(text)) if text else ""


def matching_subkeys(exe_path: str) -> List[str]:
    """NotifyIconSettings 下 ExecutablePath 等于 exe_path 的子键名列表。"""
    reg = _reg()
    if reg is None or not exe_path:
        return []
    want = _norm(exe_path)
    found: List[str] = []
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, NOTIFY_KEY) as root:
            index = 0
            while True:
                try:
                    name = reg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with reg.OpenKey(root, name) as sub:
                        value = reg.QueryValueEx(sub, "ExecutablePath")[0]
                except OSError:
                    continue
                if _norm(value) == want:
                    found.append(name)
    except OSError:
        return []
    return found


def ensure_promoted(exe_path: str) -> bool:
    """确保该 exe 在 NotifyIconSettings 里的记录带 IsPromoted=1。

    返回 True 表示这次真的改了注册表（调用方需要隐藏再重显图标让它生效）。
    """
    reg = _reg()
    if reg is None or not exe_path:
        return False
    changed = False
    for name in matching_subkeys(exe_path):
        try:
            # 必须同时要 KEY_QUERY_VALUE：只给 KEY_SET_VALUE 时真实注册表的
            # QueryValueEx 会抛 PermissionError（被下面 except 吞掉 → current=None
            # → 每次都当成「没写过」再写一遍并回报 changed=True），调用方就会
            # 陷入 hide → 250ms → show → 又 changed=True 的死循环，图标一直闪不出来。
            # 假注册表的单测原先不校验访问掩码，所以 v0.38.0 没暴露出来。
            with reg.OpenKey(
                reg.HKEY_CURRENT_USER,
                NOTIFY_KEY + "\\" + name,
                0,
                reg.KEY_QUERY_VALUE | reg.KEY_SET_VALUE,
            ) as sub:
                try:
                    current = reg.QueryValueEx(sub, "IsPromoted")[0]
                except OSError:
                    current = None
                if current != 1:
                    reg.SetValueEx(sub, "IsPromoted", 0, reg.REG_DWORD, 1)
                    changed = True
        except OSError:
            continue
    return changed
