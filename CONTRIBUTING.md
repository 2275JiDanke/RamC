# 贡献指南

感谢你愿意改进 RamC。提交 Issue 或 Pull Request 前，请先阅读本指南与 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 报告问题

- 使用清晰的标题，说明操作系统版本、RamC 版本（`python main.py --version` 或程序「关于」页）以及复现步骤。
- 泄露隐私前请先脱敏：不要在公开 Issue 中粘贴对话内容、用户名、完整路径、访问令牌或未脱敏诊断包。
- 安全漏洞不要公开张贴，请按 [SECURITY.md](SECURITY.md) 私下报告。

## 开发环境

要求 Windows 10 22H2+ / Windows 11（x64）与 64 位 Python 3.11+（推荐 3.13 x64）。

一键创建 `.venv` 并安装依赖与开发工具：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -Dev
.\start.bat
```

也可以手动创建环境。Python 3.13 x64 使用带哈希校验的锁定依赖，Python 3.11 / 3.12 使用 `requirements-dev.txt`：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock   # Python 3.13 x64
# Python 3.11 / 3.12: python -m pip install -r requirements-dev.txt
```

`requirements-dev.txt` 已包含运行依赖与 pytest、pytest-qt、ruff、mypy、types-psutil、pyinstaller。

## 提交前检查

统一入口是 `tools/preflight.py`（详细说明见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)）：

```powershell
python tools\preflight.py --fast
```

提交涉及界面、扫描、清理、存储或安装器的改动时，请运行完整门禁：

```powershell
python tools\preflight.py --full
```

`--fast` 会依次执行 Ruff check / format check、mypy（app / tools / installer）、i18n 审计、安全变体静态检查与无障碍审计；`--full` 还会运行全量 pytest、微基准（`tools/perf_regression.py`）与界面基准（`tools/perf_ui.py`）。发布前使用 `python tools\preflight.py --release`，其中包含发布清洁检查与干净快照 SBOM 校验。

涉及界面文本时，请同时更新简体中文、繁體中文、English、日本語四种语言，并确保 `tools/i18n_audit.py` 输出 `issues: 0`。

## 代码约定

- 目标 Python 版本为 3.11+，支持 Windows 10 / 11。
- 保持核心逻辑（`app/core`）、服务编排（`app/services`）与界面（`app/ui`）分层。
- 所有落盘路径遵循现有的安全文件工具与白名单校验；不要绕过 `safe_fs`、无跟随打开、独占写入与重解析点检查。
- 不要在代码、测试或文档中写入个人绝对路径、真实用户名、密钥、令牌或私有地址。
- 面向用户的字符串必须支持四语本地化；动态文本进入 Qt 富文本控件时要显式设置 `Qt.PlainText` 或转义。
- 新增行为请补充对应测试；修复缺陷请添加回归用例。

## 提交 Pull Request

1. 从主分支创建主题分支，保持改动聚焦。
2. 在 PR 描述中说明动机、行为变化、验证方式与影响范围。
3. 确认不包含构建产物、缓存、日志或敏感信息。
4. 新文件默认采用项目现有的注释风格与 Apache-2.0 许可。

提交贡献即表示你同意按 [Apache License 2.0](LICENSE) 授权你的贡献。