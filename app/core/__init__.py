"""
core - 纯逻辑层

约定（后续维护请遵守）：
  1. 这一层**不允许 import PySide6 / Qt**，只依赖标准库、psutil、ctypes；
  2. 这一层不弹窗、不弹 toast、不碰控件，需要反馈就返回数据或抛异常；
  3. UI 与 services 可以依赖 core，core 不反向依赖它们。

当前内容：
  constants.py   应用标识与版本（单一来源）
  format.py      数值/时间格式化（供 UI 复用，避免各页面各写一份）
  matcher.py     进程分类与规则匹配（纯函数，可单测）
  scanner.py     Agent 扫描（psutil）
  memory.py      内存测量与两级清理（Win32 + psutil）
  config/        配置：类型化 schema / 存储 / 迁移链
"""

from .constants import APP_NAME, APP_VERSION, CONFIG_VERSION

__all__ = ["APP_NAME", "APP_VERSION", "CONFIG_VERSION"]
