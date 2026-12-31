# RamC beta0.1.0 发布说明

发布日期：2026-12-31

支持系统：Windows 10 22H2 及以上 / Windows 11（x64）

`beta0.1.0` 是 RamC 首个 beta0.1 版本。上一公开版本是 `beta0.0.1`，两者之间加入了通用大内存应用管理、性能守护、全局压制、五步首启向导、本地 MCP Server、主题系统和完整四语界面等功能。已有配置、规则、清理记录和 MCP 设置可以继续使用。

## 相对 beta0.0.1 的主要变化

### 受管应用与清理规则

- 从只面向 AI Agent 扩展为通用的受管应用模型，内置规则从少量 Agent 档案扩展到 125 条，覆盖 AI 助手、IDE、工程计算、设计创作、浏览器、办公通讯、游戏、网盘和容器虚拟化。
- 新增「发现本机大内存应用」，可以扫描本机安装的软件并批量添加规则。
- 支持按进程名、命令行、安装路径、发布者、父进程、子进程树和通配符匹配；支持自定义规则、规则优先级、分类筛选、导入导出和规则包校验。
- 配置结构升级到 v14，旧版本配置会在首次启动时自动迁移。

### 性能守护与全局压制

- 原「游戏模式」升级为性能守护：可以把任意受管应用设为守护目标，包括游戏、本地 Agent、MATLAB、IDE 等。
- 守护目标运行时，自动限制并回收其他应用的工作集。
- 新增全局压制模式：除守护目标外的所有进程共享单应用和总内存预算，超过预算时按滞回、冷却和限流执行回收。
- 支持守护目标搜索、分类、排序、一键守护当前前台窗口，以及负载感知暂停、工作 / 游戏时段避让和低配 / 省电模式。
- 所有回收只针对工作集，不结束进程、不注入 DLL。

### 界面与首次启动

- 首次启动改为五步向导：界面语言、外观、常驻与启动、使用场景与安全预设、首个动作；每一步都可以跳过或自动选择。
- 新增「简约」和「经典微光」两种界面风格，以及墨白、霓虹紫、蔷薇粉、珊瑚橙、琥珀金、青柠绿、薄荷绿、极光青 8 套配色主题。
- 完整支持简体中文、繁體中文、English、日本語，运行期可以切换。
- 设置页支持模糊搜索、暂存 / 应用 / 回滚和分类浏览；修复了多语言界面中的文字截断、表头溢出、空态漏翻和系统错误信息混入中文等问题。

### Agent 集成与信任中心

- 新增本地 stdio MCP Server：`RamC --mcp` 或 `python -m app.mcp_server`，提供 5 个只读工具和 2 个受控写工具（安全 L1 后台整理、设置守护目标）。
- MCP 入口默认关闭，写工具需要在设置中二次授权；不监听端口、不联网，所有调用写入本地 `mcp_audit.jsonl`。
- 新增「关于与信任」页面，展示版本、构建类型、Authenticode 签名状态、更新来源、信任公钥、策略来源和数据目录。
- 安装版支持在设置中检查 GitHub Releases 更新，下载后校验 SHA-256；发布页附带 `update-manifest.json` 时还会校验 RSA 签名。
- 新增 winget / Scoop 分发清单与发布可信度检查。

### 其他改进

- 新增清理结果解释、24 小时限时跳过、诊断包导出前预览和脱敏标记。
- 新增周报 / 月报、趋势记录和 CSV / Markdown / HTML 导出。
- 新增磁盘缓存清理（白名单目录、默认移入回收站）和启动项影响评估与可恢复禁用。
- 新增本地模型服务状态查询，只访问 `127.0.0.1` 上的 Ollama / LM Studio / ComfyUI。
- 完成多轮安全审计整改、文件读写与提权边界加固、后台线程与配置边界修复，以及启动、切页和规则表渲染性能优化。

## beta0.1.0 本版修复

- 欢迎向导场景按钮在英文 / 日文长译文下自动换行，不再裁切。
- 规则对话框加宽并缩短英文 / 日文占位符，通配符示例改为 `*mcp-server*`。
- 忽略名单类别下拉框自适应宽度，列表条目按当前语言显示类别名称。
- 启动项页英文表头 `Command / Location` 按实际表头字体计算列宽。
- 修复日文设置规则页表头贴边、优先级操作区挤压右侧列，以及日文磁盘清理页标题折行。
- 帮助卡片英文长标题按最长单词自适应字号，不再在单词中间断行。
- 历史代价图和清理结果空态补齐四语翻译。
- 英文磁盘清理页中的 Windows 错误信息改为对应语言，不再出现中文系统提示。
- 修复 GitHub Actions Release 工作流在 `setup-python` 环境中调用发布脚本时找不到 `python` 的问题，发布脚本现支持显式传入解释器路径以及从激活虚拟环境、常见安装目录和 PATH 自动查找。
- 修复 GitHub Actions 管理员令牌环境下的测试兼容性问题，并让版本资源测试在干净 checkout（没有本地生成文件）上正常工作。
- 补充源码运行的依赖获取方式：新增 `requirements-dev.txt`、`tools/setup_dev_env.ps1` 一键环境脚本，`start.bat` 优先使用 `.venv`；中英文 README 与开发文档写明 Python 版本、依赖清单以及锁定清单的适用环境。

## 升级说明

可以从 `beta0.0.1` 或任意 `beta0.0.x` 直接升级，旧配置、规则、清理记录和 MCP 设置都会保留：

1. **安装版**：退出所有 RamC 实例，运行 `RamC-beta0.1.0-Setup.exe`，选择原安装目录覆盖安装。配置结构会自动迁移到 v14。
2. **便携版**：退出 RamC，解压 `RamC-beta0.1.0-portable.zip` 覆盖原程序目录，保留数据目录。
3. **单文件版**：退出 RamC 后替换旧的 exe 文件。
4. **自定义数据目录**：如果旧版使用 `--data-dir` 或 `RAMC_DATA_DIR`，新版本继续指向同一目录即可。
5. 升级前建议备份 `%APPDATA%\RamC` 和 `%LOCALAPPDATA%\RamC`（或自定义数据目录）。升级后不建议直接降级到旧版本，以免新配置字段丢失。

静默安装、卸载和包管理器说明见 [docs/DISTRIBUTION.md](DISTRIBUTION.md)。

## 发布包与校验

本版本发布以下文件：

- `RamC-beta0.1.0-Setup.zip`（内含 `RamC-beta0.1.0-Setup.exe`）
- `RamC-beta0.1.0-portable.zip`
- `RamC-beta0.1.0.exe`
- `RamC-beta0.1.0-source.zip`
- `SHA256SUMS.txt`

发布包当前为 `NotSigned`，没有 Authenticode 代码签名证书，也没有附带离线私钥签名的 `update-manifest.json`；客户端会如实显示未签名 / 仅 SHA-256 状态。

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
Get-Content .\SHA256SUMS.txt
python main.py --version
python main.py --check-update --channel beta
Get-AuthenticodeSignature .\RamC-beta0.1.0.exe | Format-List Status
```

## 验证与文档

- `tools/preflight.py --fast` 7 步通过；全量测试 `2214 passed, 6 skipped`；`tools/release_all.ps1` 发布链和安装器验收通过。
- 四语 i18n 审计 0 issue（`docs/I18N_AUDIT.md`）。
- 安装与分发：`docs/DISTRIBUTION.md`
- 隐私说明：`docs/PRIVACY.md`
- 安全与隐私（英文）：`docs/en/SECURITY_PRIVACY.md`
- 威胁模型：`docs/THREAT-MODEL.md`
- 安全基线：`docs/SECURITY_BASELINE.md`
- 软件物料清单：`SBOM`（`docs/SBOM.md`、`docs/SBOM.json`）
- 漏洞扫描记录：`docs/VULNERABILITY_REPORT.md`
- 企业部署：`docs/ENTERPRISE_DEPLOYMENT.md`
- 完整变更记录：`CHANGELOG.md`

## 已知限制

- 发布包为 `NotSigned`，Windows 可能显示“未知发布者”或 SmartScreen 提示。
- 本次发布没有附带签名更新清单；应用内在线更新只做 SHA-256 校验。
- 英文界面中如果注册表或安装路径本身包含中文目录名，路径会按原始数据显示。
- 便携版与单文件版需要手动下载新版本；应用内安装更新仅支持安装版。
