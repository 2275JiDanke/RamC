# 开发与发布流程

本文说明 RamC 的本地开发门禁、发布打包顺序与清洁检查，目标是在本机就能复现 CI / Release 的关键检查，避免把环境差异或开发残留带到公开仓库。

## 1. 环境准备

- 目标运行环境：Windows 10 22H2 及以上 / Windows 11（x64），64 位 Python 3.11+（发布构建使用 3.13 x64）。
- 一键创建 `.venv` 并安装依赖（推荐）：`powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -Dev`；不加 `-Dev` 只安装运行依赖，`-PythonExe` 可指定解释器，`-CheckOnly` 只显示安装计划。
- 运行依赖：`python -m pip install -r requirements.txt`（PySide6-Essentials、psutil、Pillow、pywin32）。
- 开发与打包依赖：`python -m pip install -r requirements-dev.txt`（含 pytest、pytest-qt、ruff、mypy、types-psutil、pyinstaller）。
- 锁定安装：Windows x64 + CPython 3.13 使用 `python -m pip install --require-hashes -r requirements.lock`；`requirements.lock` 的 wheel 哈希对应 CPython 3.13，3.11 / 3.12 请使用 `requirements.txt` 或 `requirements-dev.txt`。
- 无桌面跑 UI 测试时设置 `QT_QPA_PLATFORM=offscreen`，建议同时设置 `PYTHONUTF8=1` 与 `PYTHONDONTWRITEBYTECODE=1`。

## 2. 统一预检（preflight）

所有静态与测试门禁集中在 `tools/preflight.py`：

```powershell
python tools/preflight.py --fast      # Ruff check/format、mypy、i18n、static guard、a11y
python tools/preflight.py --full      # fast + 全量 pytest + 微基准 + 界面基准
python tools/preflight.py --release   # full + 发布清洁检查 + 干净快照 SBOM 校验
```

界面基准 `tools/perf_ui.py` 覆盖主窗口构造、50/150/300 Agent 仪表盘同步、五个懒加载页面首开、稳态切页与四语切换，基线位于 `tests/baselines/perf_baseline_v0_0_2.json`。调整性能相关代码后，可用 `python tools/perf_ui.py --json` 对比前后数据；确认有意变更后再执行 `python tools/perf_ui.py --update-baseline` 并提交基线文件。

可选：`--release-dir release/v<version>` 会额外复核归档目录的 `SHA256SUMS.txt` 与源码压缩包；`--json` 输出机器可读摘要。

提交前至少运行 `--fast`；涉及 UI、扫描、清理、存储或安装器的改动运行 `--full`；发版前运行 `--release`。

## 3. 代码格式与类型约定

- `ruff format` 是唯一格式基线；提交前必须通过 `ruff format --check .`，不要手工维持不同风格。
- `ruff check .` 保持零告警；`mypy` 覆盖 `app`、`main.py`、`tools` 与 `installer/setup_app.py`。
- 布局、主题与无障碍由 `tools/a11y_audit.py`、`tools/i18n_audit.py`、`tools/static_guard.py` 共同约束。
- 面向用户文案必须同时补齐简体中文、繁體中文、English、日本語。

## 4. 发布清洁检查

`tools/check_release_clean.py` 检查“准备进入源码包的内容”：

- 不允许出现开发记录（例如 `scratch/`、`docs/ap80_baseline_eval.json`、`tools/benchmark_ap80_baseline.py`）、缓存、构建产物、日志、数据库或密钥文件。
- 不允许源码/文档中出现个人绝对路径、用户名、令牌或私钥块。
- 校验 `app/core/constants.py`、`pyproject.toml`、`installer/_build_version.py` 与 `CHANGELOG.md` 的版本一致。
- 指定 `--release-dir` 时还会校验 `SHA256SUMS.txt` 与源码 zip 的条目和内容。

源码包收集逻辑位于 `tools/make_release.py::collect_source_files()`，排除目录、前缀与文件清单与本文保持一致；新增开发目录时请同步更新该清单和清洁检查规则。

## 5. 发版顺序

1. 同步版本：更新 `app/core/constants.py` 的 `APP_VERSION`、`pyproject.toml` 的数值版本、`installer/_build_version.py` 与 `CHANGELOG.md` 标题。
2. 更新 `CHANGELOG.md`、`docs/RELEASE_NOTES.md` 与必要文档。
3. 执行 `python tools/release_sbom.py` 重新生成 `docs/SBOM.json`、`docs/SBOM.md`、`docs/VULNERABILITY_REPORT.md`（源码树干净、无本地 `dist/` 干扰时生成）。
4. 执行 `python tools/preflight.py --release`，确认全部通过。
5. 执行发布链打包：`powershell -ExecutionPolicy Bypass -File tools/release_all.ps1`（按需加 `-Force`）。
6. 再次运行 `python tools/check_release_clean.py --release-dir release/v<version>` 并核对 `SHA256SUMS.txt`。
7. 仅在源码树、版本号、校验清单与文档都一致后，再同步公开仓库、创建标签并上传 Release 资产。

## 6. 环境等价注意点

- 命令行与工具脚本统一走 UTF-8 输出（含重定向管道与英文系统代码页）。
- 文件路径检查会展开 Windows 8.3 短路径，并拒绝符号链接 / 重解析点；测试与安装器不要假设长路径或管理员上下文。
- 不依赖当前用户目录或本机固定盘符路径；测试临时目录统一使用 `tmp_path` 或系统临时目录。
- CI 与 `release_all.ps1` 都调用 `tools/preflight.py --fast`，避免本地与 CI 命令漂移。