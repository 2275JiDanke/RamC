# RamC beta0.1.0 发布说明

发布日期：2026-12-31

这是 RamC 首个 beta0.1 里程碑版本（AP189），面向 Windows 10 / 11 (x64)。在 beta0.0.23 完成 8 套配色主题、配色画廊与草稿实时预览之后，本版本完成四语（简体中文 / 繁体中文 / English / 日本語）真实 GUI 全量审计与最后一轮 UI 缺陷修复，并将版本正式从 `beta0.0.n` 升级至 `beta0.1.0`。配置结构保持 v14，不新增网络上传、提权或进程终止路径，旧配置、规则、历史与 MCP 数据继续兼容。

## 本次更新

- **欢迎向导场景按钮自适应换行**：第 4 步场景选择按钮在英 / 日长译文下不再被裁切；新增 `_WrapTextButton` 按 `TextWordWrap` 居中换行并按宽度动态计算最小高度，保留勾选状态、`setText` 与语言切换刷新能力。
- **规则对话框占位符完整显示**：最小宽度由 440 提升至 600，通配符占位符改为 `*mcp-server*`；同步缩短英 / 日安装路径、父进程、发布者、排除关键字与受保护子进程占位符，四语下不再截断。
- **忽略名单对话框**：类别下拉框由固定 104 px 改为最小宽度 104 + `AdjustToContents`；列表条目改为按类别本地化拼接，`Path · …` / `パス · …` 随语言正确显示。
- **启动项页表头列宽自适应**：英文 `Command / Location` 表头不再被裁切；初始化与 `retranslate_dynamic` 时按当前字体重新计算列宽并增加表头余量。
- **日文设置规则页**：规则表表头余量 28 → 40，表头不再贴边；优先级标签与上移 / 下移 / 撤销排序移入独立折行容器，不再把右侧窄列挤成多行堆叠。
- **日文磁盘清理页**：标题译文改为 `ディスククリーンアップ`，恢复单行完整显示。
- **帮助卡片英文长词**：按最长单词宽度在字号序列中自适应选择标题字号并调整卡片内边距，避免 `Understandi/ng` 一类单词内部断行。
- **自绘空态四语补齐**：历史代价图空态改为「还没有带代价数据的记录」，清理结果回读曲线空态改为「暂无回读曲线」，并新增 `app/core/i18n_catalog_ui_aw.py` 补齐四语条目。
- **英文磁盘警告本地化**：英文磁盘清理页不再混入中文 Windows `OSError`（拒绝访问 / 系统找不到指定的文件 / 正在使用 / 语法不正确 / 名称太长）；非 zh-CN 下统一按四语短语替换。
- **版本收口**：`APP_VERSION` 升至 `beta0.1.0`，并同步安装器版本、`pyproject.toml`、`version_info.txt`、中英文 README、企业部署 / 威胁模型文档、SBOM / 漏洞报告与 Scoop / winget 分发清单。

## 验证结果

- 新增 `tests/test_beta010_locale_ui.py` 6 项回归：欢迎场景按钮换行、规则对话框四语占位符、忽略名单条目与下拉宽度、启动项表头、磁盘警告本地化、自绘空态翻译，全部通过。
- 真实 Windows GUI 四语全页面审计（控制台 / 记录 / 启动项 / 磁盘清理 / 设置 / 帮助 / 欢迎向导 / 规则与忽略名单对话框）：zh-CN 0、zh-TW 0、ja 0；en 仅 2 条 CJK 命中，均为注册表展示路径中的真实中文目录名「临时文件」，不是漏翻。修复后同时人工查看了 en / ja / zh-CN 设置规则页、en / ja 规则对话框、en / ja 忽略名单、en 磁盘页、en / ja 欢迎向导第 4 步、en 启动项页、en / ja 帮助页与 en 历史页截图。
- `tools/i18n_audit.py` 通过（0 issue）；`tools/preflight.py --fast` 7 步全部通过；全量 pytest `2214 passed, 6 skipped`（1 warning，约 13 分 22 秒）；`tools/release_all.ps1` 全部 13 步通过并生成 `release/vbeta0.1.0/` 四包与 `SHA256SUMS.txt`，同步生成 Scoop 与 winget 分发清单。

## 兼容性

- 配置结构版本保持 14，不新增配置键；既有主色、主题配色、界面风格、规则、守护目标、全局压制、清理历史、MCP 集成、在线更新与磁盘清理链路保持兼容。
- 便携版与单文件版继续只跳转 GitHub 发布页手动更新；安装版应用内更新仍按现有签名清单 / SHA-256 校验链路工作。

## 文档

- 四语审计：`docs/I18N_AUDIT.md`
- 安装与分发：`docs/DISTRIBUTION.md`
- 隐私与本地数据边界：`docs/PRIVACY.md`
- 威胁模型与残余风险：`docs/THREAT-MODEL.md`
- 安全基线与依赖校验：`docs/SECURITY_BASELINE.md`
- 软件物料清单：`docs/SBOM.md` 与 `docs/SBOM.json`
- 漏洞扫描记录：`docs/VULNERABILITY_REPORT.md`
- 企业部署：`docs/ENTERPRISE_DEPLOYMENT.md`
- 变更记录：`CHANGELOG.md`

## 命令行与校验示例

```powershell
python main.py --version
python main.py --check-update --channel beta
Get-AuthenticodeSignature .\RamC-beta0.1.0.exe | Format-List Status
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
```

发布包仍为 `NotSigned`；`--check-update` 只检查更新，不会在后台静默下载或安装。详细隐私与本地数据说明见 `docs/PRIVACY.md`，变更记录见 `CHANGELOG.md`，软件物料见 `docs/SBOM.md`。

## 已知限制

- 发布包当前仍为 `NotSigned`，且本次没有真实离线发布私钥，因此 Release 未附带签名 `update-manifest.json`；客户端会如实显示未签名 / 仅 SHA-256 状态。
- 英文界面中若注册表或安装路径本身含中文目录名，路径会按原始数据显示，这是数据而非漏翻。
- 版本已升级至 `beta0.1.0`，后续修复在 beta0.1.x 范围内继续迭代；是否升级稳定版由用户深度自用后决定。
