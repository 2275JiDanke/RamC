# RamC

> **Windows 上面向 AI Agent 的运行时内存清理与监控工具**
>
> 版本：`beta0.0.1` · 许可证：Apache-2.0 · 平台：Windows 10 / 11 (x64) · 项目主页：<https://github.com/2275JiDanke/RamC>

RamC 用于识别本机常驻的 AI Agent（如 Claude Code、Cursor、Cline、Codex、OpenCode、ChatGPT、WorkBuddy 等），按 Agent 归组进程与子进程，清理其冗余工作集，并提供后台驻留、阈值告警、清理记录、周报 / 月报、规则包、磁盘清理与启动项管理等能力。

RamC is a local-first Windows utility for monitoring and reclaiming working-set memory used by AI agents. It never terminates processes, reads conversation content, or uploads telemetry.

---

## 功能特性

- **Agent 识别与归组**：按进程名、命令行、可执行文件路径与父子进程树归组；支持内置规则与自定义规则。
- **内存清理**：L1 工作集回收（普通权限可用）与可选的 L2 系统级清理；清理前后回读验证，并记录实测回落。
- **后台监控与告警**：托盘驻留、阈值告警、场景避让（全屏 / 会议 / 演示 / 锁屏等）、定时清理。
- **历史、周报与月报**：本地清理记录、趋势库、按周 / 按月统计，支持 CSV、Markdown、HTML 导出。
- **规则与规则包**：规则导入导出、模板、规则包校验、可选 RSA 签名与组织信任链。
- **磁盘清理与启动项管理**：白名单缓存目录扫描（默认移入回收站）、启动项影响评估与可恢复禁用。
- **本地模型视图**：只读访问本机 `127.0.0.1` 上的 Ollama / LM Studio / ComfyUI 服务状态。
- **四语界面**：简体中文、繁體中文、English、日本語，支持运行期切换。
- **命令行与便携模式**：`--scan` / `--trim` / `--export-*` 等命令；`--data-dir` 可将全部本地数据收进独立目录。
- **安全加固**：本地优先、不展示或读取对话内容、路径白名单、无跟随文件写入、签名校验、脱敏诊断包与问题快照。
- **在线更新**：安装版可在「设置 → 运行 → 维护 → 软件更新」中检查 GitHub Releases、下载并校验 SHA-256 后静默安装并重启；便携版与单文件版只跳转项目发布页手动下载更新。
- **社区与反馈**：软件内提供 GitHub 项目主页、问题反馈、QQ 群 / Telegram 群与打赏入口；首次启动自动显示欢迎弹窗，可仅关闭本次或选择以后不再弹出。

## 环境要求

- **运行**：Windows 10 22H2 及以上 / Windows 11（x64）
- **源码运行**：Python 3.11+（推荐 3.13）
- **依赖**：PySide6-Essentials、psutil、Pillow、pywin32

## 下载与校验

发布目录包含以下文件：

| 文件 | 说明 |
| --- | --- |
| `RamC-beta0.0.1.exe` | 单文件版，双击即可运行 |
| `RamC-beta0.0.1-portable.zip` | 便携目录版，解压后运行 `RamC/RamC.exe` |
| `RamC-beta0.0.1-Setup.zip` | 安装版压缩包，内含 `RamC-beta0.0.1-Setup.exe` |
| `RamC-beta0.0.1-source.zip` | 对应版本源码 |
| `SHA256SUMS.txt` | 上述文件的 SHA-256 与字节数 |

下载后请先校验：

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.0.1.exe
Get-Content .\SHA256SUMS.txt
```

> **签名状态：`NotSigned`**。当前发布包没有 Authenticode 代码签名证书，Windows 可能显示“未知发布者”或 SmartScreen 提示。请只从官方发布页下载并核对 `SHA256SUMS.txt`；不要绕过系统安全提示运行来源不明的副本。

## 从源码运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
python main.py
```

常用命令行：

```powershell
python main.py --version
python main.py --scan --json
python main.py --trim --agent doubao --layer l1 --apply
python main.py --export-scan .\scan.csv
python main.py --data-dir D:\Portable\RamC
python main.py --lang en
```

## 开发与测试

```powershell
python -m ruff check .
python -m mypy app
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q
python tools\i18n_audit.py
```

发布链（检查 → PyInstaller → 目录版 / 便携版 → 安装器 → 校验归档）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\release_all.ps1
```

## 数据与隐私

- 默认只在本机工作；不上传遥测、不结束进程、不读取对话内容、不需要云端账户。只有在你主动检查或下载在线更新、点击 GitHub / 反馈 / 打赏链接时才会访问 GitHub。
- 配置、历史、日志、规则与备份默认保存在 `%APPDATA%\RamC` 与 `%LOCALAPPDATA%\RamC`；可用 `--data-dir` 或环境变量 `RAMC_DATA_DIR` 覆盖。
- 本地模型卡只访问写死的 `127.0.0.1` 端点，不走系统代理、不跟随重定向。
- 详情见 [docs/PRIVACY.md](docs/PRIVACY.md) 与 [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md)。

## 在线更新、反馈与打赏

项目链接集中在 `app/core/project_links.py`（也可通过环境变量覆盖）：

- 默认仓库为 `2275JiDanke/RamC`（`app/core/project_links.py` 的 `DEFAULT_REPO`）；Fork 或自建镜像可用 `RAMC_GITHUB_REPO=owner/repo` 覆盖。若仍是 `OWNER/REPO` 占位，联网更新会提示尚未配置，不会向占位地址发请求。
- QQ 群默认群号为 `121280571`（`app/core/project_links.py` 的 `DEFAULT_QQ_GROUP`）；`RAMC_FEEDBACK_QQ_GROUP` 可覆盖为其他群号或群链接。
- Telegram 群默认链接为 `https://t.me/RamC_11223`（`app/core/project_links.py` 的 `DEFAULT_TELEGRAM_URL`）；`RAMC_FEEDBACK_TELEGRAM_URL` 可覆盖为其他链接。
- 群二维码存放在 `docs/assets/` 并在下方「反馈与社区」展示；打赏二维码待补充后放在「打赏支持」区块。

发布 GitHub Release 时请上传 `RamC-<版本>-Setup.zip`（或 `RamC-<版本>-Setup.exe`）以及 `SHA256SUMS.txt`，其中校验清单需包含安装包文件名；软件在线更新只接受 HTTPS 下载并核对 SHA-256，校验不一致会删除下载文件。应用内安装仅支持安装版；便携 zip 与单文件 exe 只提示新版本并打开项目发布页。

## 反馈与社区

- **问题反馈**：优先在 [GitHub Issues](https://github.com/2275JiDanke/RamC/issues) 提交，附上 RamC 版本、Windows 版本与复现步骤；安全漏洞请勿公开张贴，按 [SECURITY.md](SECURITY.md) 私下报告。
- **QQ 群**：`121280571`（软件内点击「QQ 群」会复制群号并提示）。
- **Telegram 群**：[`@RamC_11223`](https://t.me/RamC_11223)（软件内点击「Telegram 群」直接打开）。

<table>
  <tr>
    <td align="center"><img src="docs/assets/qq-group-qr.jpg" width="260" alt="RamC QQ 群二维码"><br>QQ 群 121280571</td>
    <td align="center"><img src="docs/assets/telegram-group-qr.png" width="260" alt="RamC Telegram 群二维码"><br>Telegram 群 @RamC_11223</td>
  </tr>
</table>

## 打赏支持

RamC 是免费开源软件，不提供付费功能，也不会上传任何遥测或使用数据。如果它帮到了你，欢迎通过下方打赏二维码支持项目持续维护：

<!-- 发布前请在此处放置微信 / 支付宝打赏二维码图片，例如 ![打赏二维码](docs/assets/donate.png) -->

打赏完全自愿，不影响任何功能或更新。

## 安全

- 权限模型、漏洞报告流程、发布包校验与已知限制见 [SECURITY.md](SECURITY.md)。
- 威胁模型与残余风险见 [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md)。
- 依赖与安全基线见 [docs/SECURITY_BASELINE.md](docs/SECURITY_BASELINE.md)。

## 清理边界速览

| 项目 | 说明 |
| --- | --- |
| Agent 工作集清理 | L1 默认仅清理工作集、不结束进程；L2 视权限与设置启用 |
| 磁盘清理 | 仅六类白名单缓存目录；清理扫描不扫描文档 / 桌面 / 下载目录，只读分析会统计这些用户目录；年龄阈值默认 0 天即全部，可选 1 / 7 / 14 / 30 / 90 天；0 天 = 全部；默认移入系统回收站，永久删除需显式勾选；计划提醒只提醒，不自动删除任何文件 |
| 启动项 | 禁用前备份到本地清单，可恢复；不删除原始启动项配置 |
| 系统保护 | 关键系统进程、受保护目录与重解析点路径默认跳过 |
| 网络 | 在线更新仅在你主动检查 / 下载更新时通过 HTTPS 访问 GitHub Releases 与校验清单；本地模型状态查询只访问 `127.0.0.1`；不上传遥测 |

## 许可证与致谢

本项目以 [Apache License 2.0](LICENSE) 开源，版权声明与第三方组件许可见 [NOTICE](NOTICE)。

设计灵感与思路参考：

- **Argus**（<https://github.com/Ray-lea/Argus>，AGPL-3.0-or-later）：借鉴了“按可执行文件路径与进程树归组”和“信息层级清晰的监控界面”两类产品设计思路。本项目为 Python / PySide6 独立实现，**未复制或修改 Argus 的源代码**；Argus 的 AGPL 许可不适用于本项目，但在此明确致谢。

运行时依赖：PySide6（LGPL-3.0）、psutil（BSD-3-Clause）、Pillow（MIT-CMU）、pywin32（PSF）、Qt 运行时（LGPL-3.0）等，完整声明见 [NOTICE](NOTICE)。

## 参与贡献

欢迎提交 Issue 与 Pull Request。开始前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开张贴利用细节。