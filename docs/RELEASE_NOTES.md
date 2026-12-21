# RamC beta0.0.1 发布说明

发布日期：2026-12-21

这是 RamC 的首个公开测试发行版，面向 Windows 10 / 11，供个人与团队在本机识别、监控并回收 AI Agent 的冗余内存。

## 重点内容

- 首个 Apache-2.0 开源版本，附完整 README、CONTRIBUTING、CODE_OF_CONDUCT、SECURITY 与 CHANGELOG。
- 清理 / 监控 / 历史 / 周报 / 规则包 / 磁盘清理 / 启动项 / 四语界面 / CLI 等核心功能一并开放。
- 发布包状态为 `NotSigned`，无 Authenticode 证书；请核对 `SHA256SUMS.txt` 并留意 SmartScreen 提示。
- **新增在线更新**：安装版可在「设置 → 运行 → 维护 → 软件更新」中从 GitHub Releases 检查、下载、校验并安装更新；便携版与单文件版只跳转项目发布页手动下载。
- **新增社区与反馈入口**：设置页提供 GitHub 项目主页、问题反馈、QQ 群 / Telegram 群与打赏跳转；QQ 群（`121280571`）与 Telegram 群（`https://t.me/RamC_11223`）链接及二维码已写入项目并在 README「反馈与社区」展示。
- **新增首次启动欢迎弹窗**：可选择「仅关闭这次弹窗」或「以后不再弹出」。
- 更新检查同时保留 `--check-update` 本地更新源验证能力；本地源继续使用签名清单与显式确认的暂存 / 应用 / 回滚流程。
- 发布前已通过自动化测试、静态检查与四语审计；具体以仓库当前测试结果为准。

## 文档

- 隐私与本地数据边界：`docs/PRIVACY.md`
- 威胁模型与残余风险：`docs/THREAT-MODEL.md`
- 安全基线与依赖校验：`docs/SECURITY_BASELINE.md`
- 软件物料清单：`docs/SBOM.md` 与 `docs/SBOM.json`
- 企业部署：`docs/ENTERPRISE_DEPLOYMENT.md`
- 变更记录：`CHANGELOG.md`

## 已知限制

- 未提供代码签名证书，Windows 可能提示未知发布者。
- GitHub 仓库地址已配置为 `2275JiDanke/RamC`，默认反馈 QQ 群为 `121280571`，Telegram 群为 `https://t.me/RamC_11223`，群二维码位于 `docs/assets/`；打赏二维码尚未补充，README 中「打赏支持」区块暂为占位。
- 在线更新只面向安装版；便携版与单文件版需要在发布页手动下载新版本。
- 未在真实域控 / Intune 环境完成验收，未提供 winget / Scoop 官方仓库提交。
- 依赖漏洞扫描具有时点性，详见 `docs/VULNERABILITY_REPORT.md`。