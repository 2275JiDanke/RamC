# 架构概览

RamC 采用 Python + PySide6，分为四层：

- `app/core`：纯逻辑与系统能力（进程扫描、匹配、内存清理、配置、规则包、策略、更新校验、历史、趋势、报告、诊断包等）。
- `app/services`：后台线程编排（扫描服务、清理服务、定时与监控等）。
- `app/ui`：PySide6 界面（主窗口、控制台、历史、磁盘、启动项、设置、帮助与各类对话框）。
- `app/resources`：图标遮罩与矢量绘制资源。

入口为 `main.py`，同时提供 GUI 与 CLI。`tools/` 存放构建、发布、签名、审计与自测脚本；`installer/` 存放图形安装器与部署脚本；`tests/` 存放 pytest 回归用例。

本地数据默认位于 `%APPDATA%\RamC` 与 `%LOCALAPPDATA%\RamC`，支持通过 `--data-dir` / `RAMC_DATA_DIR` 重定向。