# RamC

> **Windows 上面向 AI Agent、IDE、工程与设计软件的运行时内存清理与性能守护工具**
>
> 版本：`beta0.1.0` · 许可证：Apache-2.0 · 平台：Windows 10 / 11 (x64) · 项目主页：<https://github.com/2275JiDanke/RamC>
>
> 简体中文 · [English](README.en.md) · [安装 / 升级 / 卸载](docs/DISTRIBUTION.md) · [Security & Privacy (EN)](docs/en/SECURITY_PRIVACY.md)

RamC 用于识别本机常驻的受管应用：既有 AI Agent（Claude Code、Cursor、Cline、Codex、OpenCode、ChatGPT、WorkBuddy 等），也内置 MATLAB、PyCharm、CLion、IntelliJ IDEA、VS Code、Visual Studio、Keil、Adobe 全家桶等大内存应用档案。它按应用归组进程与子进程，清理冗余工作集，并提供性能守护 / 全局压制、后台驻留、阈值告警、清理记录、周报 / 月报、规则包、磁盘清理与启动项管理等能力。

RamC is a local-first Windows utility for monitoring and reclaiming working-set memory used by AI agents and other memory-heavy apps (IDEs, engineering and design software). It never terminates processes, reads conversation content, or uploads telemetry.

---

## 功能特性

- **受管应用识别与归组**：按进程名、命令行、可执行文件路径与父子进程树归组；49 个内置应用档案（12 分类）覆盖 Agent、IDE、工程与设计软件、浏览器、办公通讯、游戏平台、容器/虚拟化、网盘与直播工具，支持自定义规则、分类筛选、签名主体约束与匹配优先级。
- **应用档案 v1**：共享宿主、反作弊、数据库、编译工具与受保护子进程默认不自动清理；档案包支持 SHA-256 完整性校验与隐私检查。
- **内存清理**：L1 工作集回收（普通权限可用）与可选的 L2 系统级清理；支持按受管应用设置超限自动清理（CPU 空闲判定、前台跳过）；清理前后回读验证并记录实测回落。
- **性能守护 / 全局压制**：可把任意受管应用（游戏、本地 Agent、MATLAB、IDE 等）设为完全不限制的守护目标；目标运行时自动限制并回收其他应用的工作集；全局压制模式把除守护目标外的所有进程纳入单应用 / 总额预算，按滞回、冷却与每分钟限流执行，不结束进程、不注入、不加硬上限。
- **后台监控与告警**：托盘驻留、阈值告警、场景避让（全屏 / 会议 / 演示 / 锁屏等）、守护目标自动豁免、守护目标搜索/分类/排序与一键守护当前前台窗口、未识别高内存进程一键设为受管应用、游戏场景联动与定时清理。
- **负载感知、时段与低配模式**：系统高负载、音频播放、电池供电或负载信号缺失时自动暂停守护回收；支持工作时段 / 游戏时段避让（含跨午夜与仅工作日）；低配 / 省电模式降低扫描频率与界面开销，并展示自身占用与预算对照；自身 CPU 或单次扫描耗时连续超预算时自动软降级并在 180 秒后恢复。
- **深度自用稳定性**：高频扫描下负载感知持续计时不丢失；结果解释只展示本轮实际跳过且正在运行的应用；诊断包预览与导出内容严格一致。
- **结果解释与诊断预览**：结果卡说明被跳过的进程与原因，支持 24 小时限时跳过；周报 / 历史提供本地价值解释；导出诊断包前可逐项勾选内容，并标注含路径 / 用户名的脱敏条目。
- **历史、周报与月报**：本地清理记录、趋势库、按周 / 按月统计，支持 CSV、Markdown、HTML 导出。
- **规则与规则包**：规则导入导出、模板、规则包校验、可选 RSA 签名与组织信任链。
- **磁盘清理与启动项管理**：白名单缓存目录扫描（默认移入回收站）、启动项影响评估与可恢复禁用。
- **本地模型视图**：只读访问本机 `127.0.0.1` 上的 Ollama / LM Studio / ComfyUI 服务状态。
- **四语界面**：简体中文、繁體中文、English、日本語，支持运行期切换。
- **命令行与便携模式**：`--scan` / `--trim` / `--export-*` 等命令；`--data-dir` 可将全部本地数据收进独立目录。
- **安全加固**：本地优先、不展示或读取对话内容、路径白名单、无跟随文件写入、签名校验、脱敏诊断包与问题快照。
- **在线更新**：安装版可在「设置 → 运行 → 维护 → 软件更新」中检查 GitHub Releases，下载后校验 `SHA256SUMS.txt`；若发布页附带 `update-manifest.json`，还会校验 RSA 签名与本机信任公钥，通过后经确认静默安装并重启。便携版与单文件版只跳转项目发布页手动下载更新。
- **本地 MCP Server（Agent 集成）**：`RamC --mcp` 或 `python -m app.mcp_server` 通过 stdio 暴露 5 个只读工具（状态、受管应用、进程解释、清理预览、守护状态）与 2 个受控写工具（安全 L1 后台整理、设置守护目标）。入口默认关闭，开启后默认只读，写工具需在「设置 → 运行 → 维护 → 关于与信任 → Agent 集成（MCP）」二次授权；不监听端口、不联网，所有调用写入本地 `mcp_audit.jsonl`。
- **关于与信任**：「设置 → 运行 → 维护 → 关于与信任」展示版本与构建类型、Windows 真实 Authenticode 签名状态（未签名明确标记 `NotSigned`）、更新来源与受信公钥、生效策略来源、用户数据目录、隐私声明与诊断包内容说明。
- **社区与反馈**：软件内提供 GitHub 项目主页、问题反馈、QQ 群 / Telegram 群与打赏入口；首次启动自动显示欢迎弹窗，可仅关闭本次或选择以后不再弹出。

## 环境要求

- **运行**：Windows 10 22H2 及以上 / Windows 11（x64）
- **源码运行**：Python 3.11+（推荐 3.13）
- **依赖**：PySide6-Essentials、psutil、Pillow、pywin32

## 下载与校验

发布目录包含以下文件：

| 文件 | 说明 |
| --- | --- |
| `RamC-beta0.1.0.exe` | 单文件版，双击即可运行 |
| `RamC-beta0.1.0-portable.zip` | 便携目录版，解压后运行 `RamC/RamC.exe` |
| `RamC-beta0.1.0-Setup.zip` | 安装版压缩包，内含 `RamC-beta0.1.0-Setup.exe` |
| `RamC-beta0.1.0-source.zip` | 对应版本源码 |
| `SHA256SUMS.txt` | 上述文件的 SHA-256 与字节数 |
| `update-manifest.json`（可选） | 发布方离线私钥签名的更新清单；存在时客户端会在安装前验签 |

下载后请先校验：

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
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
python main.py --guard-status --json
python main.py --export-scan .\scan.csv
python main.py --data-dir D:\Portable\RamC
python main.py --lang en
python main.py --mcp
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

- 默认仓库为 `2275JiDanke/RamC`；Fork 或自建镜像可通过环境变量 `RAMC_GITHUB_REPO=owner/repo` 覆盖。若仍是占位值，联网更新会提示尚未配置，不会向占位地址发请求。
- QQ 群号 `121280571`；Telegram 群 <https://t.me/RamC_11223>。群二维码展示在下方「反馈与社区」。
- 打赏入口放在 GitHub 项目页，软件内「打赏支持」跳转项目主页。

发布 GitHub Release 时请上传全部四个产物、`SHA256SUMS.txt`，以及可选的签名更新清单 `update-manifest.json`。软件在线更新只接受 HTTPS 下载并核对 SHA-256；若发布页提供签名清单，还会验证 RSA 签名、本机信任公钥与资产哈希，任一步失败都会删除下载文件并中止。应用内安装仅支持安装版；便携 zip 与单文件 exe 只提示新版本并打开项目发布页。如何用离线私钥生成签名清单见 [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) 与 `tools/make_update_manifest.py`。

## 反馈与社区

- **问题反馈**：优先在 [GitHub Issues](https://github.com/2275JiDanke/RamC/issues) 提交，附上 RamC 版本、Windows 版本与复现步骤；安全漏洞请勿公开张贴，按 [SECURITY.md](SECURITY.md) 私下报告。
- **QQ 群**：`121280571`（软件内点击「QQ 群」会复制群号并提示）。
- **Telegram 群**：[`RamC_11223`](https://t.me/RamC_11223)（软件内点击「Telegram 群」直接打开）。

<table>
  <tr>
    <td align="center"><img src="docs/assets/qq-group-qr.jpg" width="260" alt="RamC QQ 群二维码"><br>QQ 群 121280571</td>
    <td align="center"><img src="docs/assets/telegram-group-qr.png" width="260" alt="RamC Telegram 群二维码"><br>Telegram 群 @RamC_11223</td>
  </tr>
</table>

## 打赏支持

RamC 是免费开源软件，不提供付费功能，也不会上传任何遥测或使用数据。如果它帮到了你，欢迎在 [GitHub 项目主页](https://github.com/2275JiDanke/RamC) 通过打赏入口支持项目持续维护；软件内「打赏支持」会跳转到该页面。

打赏完全自愿，不影响任何功能或更新。

## 安全

- 权限模型、漏洞报告流程、发布包校验与已知限制见 [SECURITY.md](SECURITY.md) 与 [English Security & Privacy](docs/en/SECURITY_PRIVACY.md)。
- 安装、静默安装、升级、卸载与 winget / Scoop 分发说明见 [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) 与 [docs/en/INSTALL.md](docs/en/INSTALL.md)；常见问题见 [docs/en/TROUBLESHOOTING.md](docs/en/TROUBLESHOOTING.md)。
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