# RamC

> Windows 上的运行时内存清理与性能守护工具，面向 AI Agent、IDE、工程与设计软件等大内存应用。
>
> 版本：`beta0.1.0` · 许可证：Apache-2.0 · 平台：Windows 10 / 11 (x64)

[下载](#下载) · [升级说明](#升级说明) · [从源码运行](#从源码运行) · [English](README.en.md) · [安装 / 升级 / 卸载](docs/DISTRIBUTION.md) · [更新日志](CHANGELOG.md)

## 简介

RamC 用来管理电脑里那些占用大量内存的桌面软件：AI Agent（Claude Code、Cursor、Cline、Codex、OpenCode、ChatGPT、WorkBuddy 等）、IDE 与编辑器、MATLAB、Keil、Adobe 全家桶以及其他常见的大型应用。

它按应用把主进程和子进程归为一组，回收闲置的工作集内存；当某个游戏、本地 Agent 或工程软件正在运行时，也可以让其他应用给它让出内存。RamC 不结束进程、不注入 DLL、不读取对话内容，也不会上传遥测数据。

## 主要功能

- **应用规则**：内置 125 条常用大内存应用规则，覆盖 AI 助手、IDE、工程计算、设计创作、浏览器、办公通讯、游戏、网盘和容器虚拟化等类别。支持按进程名、命令行、安装路径、发布者、父进程和子进程树匹配，也可以自己添加规则；提供「发现本机大内存应用」。
- **内存清理**：L1 工作集回收普通权限即可使用，L2 系统级清理为可选项。可以为受管应用设置内存上限，超过后自动回收；支持 CPU 空闲检测、前台跳过和清理前后回读。
- **性能守护 / 全局压制**：把游戏、本地 Agent、MATLAB 等任意受管应用设为守护目标，目标运行时自动限制其他应用；全局压制模式把除守护目标外的所有进程纳入单应用 / 总内存预算，按滞回和冷却执行。不结束进程。
- **首启向导**：首次启动按五步完成界面语言、外观、常驻与启动、使用场景和首个动作设置；每一步都可以跳过或自动选择。
- **界面与主题**：简体中文、繁體中文、English、日本語，运行时可切换；提供简约和经典微光两种界面风格，以及墨白、霓虹紫等 8 套配色主题。
- **监控与记录**：托盘驻留、阈值告警、全屏 / 会议 / 演示 / 锁屏避让、定时清理、历史记录、周报 / 月报，可导出 CSV、Markdown、HTML。
- **其他工具**：规则导入导出与规则包校验、磁盘白名单缓存清理、启动项影响评估与可恢复禁用、本地模型服务状态（仅访问 `127.0.0.1` 上的 Ollama / LM Studio / ComfyUI）。
- **MCP Server**：`RamC --mcp` 或 `python -m app.mcp_server` 通过 stdio 提供 5 个只读工具和 2 个受控写工具。入口默认关闭，写工具需在「设置 → 运行 → 维护 → 关于与信任 → Agent 集成（MCP）」二次授权；不监听端口、不联网，调用写入本地 `mcp_audit.jsonl`。
- **命令行**：支持 `--scan`、`--trim`、`--guard-status`、`--export-*`、`--data-dir` 等参数，方便脚本调用。

## 下载

| 文件 | 说明 |
| --- | --- |
| `RamC-beta0.1.0-Setup.zip` | 安装版压缩包，内含 `RamC-beta0.1.0-Setup.exe` |
| `RamC-beta0.1.0-portable.zip` | 便携版，解压后运行 `RamC/RamC.exe` |
| `RamC-beta0.1.0.exe` | 单文件版，双击运行 |
| `RamC-beta0.1.0-source.zip` | 对应版本源码 |
| `SHA256SUMS.txt` | 上述文件的 SHA-256 与字节数 |

下载后建议先校验：

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
Get-Content .\SHA256SUMS.txt
```

> **签名状态：`NotSigned`**。当前发布包没有 Authenticode 代码签名证书，Windows 可能显示“未知发布者”或 SmartScreen 提示。请只从官方发布页下载并核对 `SHA256SUMS.txt`，不要绕过系统安全提示运行来源不明的文件。

如果发布页附带 `update-manifest.json`，安装版会在安装前校验其 RSA 签名和下载文件哈希；没有签名清单时只校验 SHA-256，界面中会明确标注。

## 安装与首次启动

- **安装版（推荐）**：解压 `RamC-beta0.1.0-Setup.zip`，运行 `RamC-beta0.1.0-Setup.exe`，按提示选择目录和快捷方式。
- **便携版**：解压 `RamC-beta0.1.0-portable.zip` 到可写目录，运行 `RamC\RamC.exe`。需要把数据放在程序旁边时使用 `--data-dir <目录>` 或环境变量 `RAMC_DATA_DIR`。
- **单文件版**：直接运行 `RamC-beta0.1.0.exe`。

首次启动会打开五步向导，依次设置界面语言、外观、常驻与启动、使用场景和首个动作；所有选项完成后一次性保存，之后都可以在设置中修改。静默安装、卸载和包管理器说明见 [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md)。

## 升级说明

可以从 `beta0.0.1` 或任意 `beta0.0.x` 直接升级，旧配置、规则、清理记录和 MCP 设置都会保留：

- **安装版**：先退出所有 RamC 实例，再运行 `RamC-beta0.1.0-Setup.exe`，按原安装目录覆盖安装；配置结构会自动迁移到 v14。
- **便携版 / 单文件版**：退出 RamC 后替换程序文件，保留原数据目录即可；如果使用 `--data-dir`，新版本继续指向同一目录。
- 升级前建议备份 `%APPDATA%\RamC` 和 `%LOCALAPPDATA%\RamC`（或自定义数据目录）。

`beta0.1.0` 相对 `beta0.0.1` 的功能变化和升级注意事项见 [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)，逐版本记录见 [CHANGELOG.md](CHANGELOG.md)。

## 命令行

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

## 从源码运行

安装版、便携版和单文件版已经包含 Python 运行时，普通用户不需要安装 Python 或依赖；本节只用于从源码运行、开发和打包。

**环境要求**

- Windows 10 22H2 及以上 / Windows 11（x64）
- 64 位 Python 3.11 及以上，推荐 3.13 x64（与发布构建一致）；下载：<https://www.python.org/downloads/windows/>
- 运行时依赖（`requirements.txt`）：`PySide6-Essentials`、`psutil`、`Pillow`、`pywin32`；只在安装依赖时需要网络
- 开发与打包依赖（`requirements-dev.txt`）：`pytest`、`pytest-qt`、`ruff`、`mypy`、`types-psutil`、`pyinstaller`
- `requirements.lock` 是带 SHA-256 校验的完整锁定清单，适用于 Windows x64 + CPython 3.13；Python 3.11 / 3.12 使用 `requirements.txt` 或 `requirements-dev.txt`

**方式一：一键创建环境并安装依赖（推荐）**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -Dev
.\start.bat
```

脚本会自动查找 Python、创建 `.venv` 并安装依赖；不加 `-Dev` 只安装运行依赖。需要指定解释器位置时加 `-PythonExe "C:\Path\python.exe"`；只想查看安装计划可加 `-CheckOnly`。

**方式二：手动安装**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock   # Python 3.13 x64
# Python 3.11 / 3.12 改用: python -m pip install -r requirements.txt
python main.py
```

安装后可运行以下命令确认环境：

```powershell
python main.py --version
python -c "import PySide6, psutil, PIL, win32api; print('ok')"
```

### 开发与测试

```powershell
python -m ruff check .
python -m mypy app
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q
python tools\i18n_audit.py
```

打包发布（可用 `-PythonExe` 指定解释器；未指定时会按虚拟环境、常见安装目录、PATH 依次查找）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\release_all.ps1
```

## 数据与隐私

- 默认只在本机工作，不上传遥测、不读取对话内容、不需要账户；只有主动检查更新或打开外部链接时才会访问网络。
- 配置、历史、日志、规则与备份默认保存在 `%APPDATA%\RamC` 与 `%LOCALAPPDATA%\RamC`，可用 `--data-dir` 或 `RAMC_DATA_DIR` 修改。
- 本地模型状态只访问固定写死的 `127.0.0.1` 端点，不走系统代理、不跟随重定向。
- 诊断包只在手动导出时生成，导出前会脱敏，分享前仍建议检查。详见 [docs/PRIVACY.md](docs/PRIVACY.md) 与 [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md)。
- 权限模型、漏洞报告与依赖基线见 [SECURITY.md](SECURITY.md)、[docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) 与 [docs/SECURITY_BASELINE.md](docs/SECURITY_BASELINE.md)。

## 反馈

- **问题反馈**：[GitHub Issues](https://github.com/2275JiDanke/RamC/issues)。反馈时请附上 RamC 版本、Windows 版本和复现步骤；安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。
- **QQ 群**：`121280571`
- **Telegram 群**：<https://t.me/RamC_11223>

软件内的「关于与信任」和更新设置中也提供相同的反馈入口。如果 RamC 对你有帮助，可以在 [GitHub 项目主页](https://github.com/2275JiDanke/RamC) 支持项目维护。

## 清理边界速览

| 项目 | 说明 |
| --- | --- |
| 受管应用清理 | L1 默认只回收工作集、不结束进程；L2 视权限与设置启用 |
| 磁盘清理 | 仅六类白名单缓存目录；清理扫描不扫描文档 / 桌面 / 下载目录，只读分析会统计这些用户目录；年龄阈值默认 0 天即全部，可选 1 / 7 / 14 / 30 / 90 天；0 天 = 全部；默认移入系统回收站，永久删除需显式勾选；计划提醒只提醒，不自动删除任何文件 |
| 启动项 | 禁用前备份到本地清单，可恢复；不删除原始启动项配置 |
| 系统保护 | 关键系统进程、受保护目录与重解析点路径默认跳过 |
| 网络 | 在线更新仅在主动检查或下载更新时通过 HTTPS 访问 GitHub Releases 与校验清单；本地模型状态查询只访问 `127.0.0.1`；不上传遥测 |

## 许可证与致谢

项目以 [Apache License 2.0](LICENSE) 开源，版权声明与第三方组件许可见 [NOTICE](NOTICE)。

设计思路参考了 [Argus](https://github.com/Ray-lea/Argus) 的进程树归组和监控界面组织方式；本项目为 Python / PySide6 独立实现，未复制或修改其代码。运行时依赖及其许可证见 [NOTICE](NOTICE)。
