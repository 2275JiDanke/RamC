# 企业部署指南

RamC 支持面向组织环境的静默安装、机器级策略与 Intune / `.intunewin` 打包。

## 安装

- 用户级静默安装：`RamC-beta0.1.0-Setup.exe --silent --dir <目录> --log <日志>`
- 机器级安装（需要管理员）：`RamC-beta0.1.0-Setup.exe --silent --machine --prepare-policy-dir`
- 分发包可附带 `install.cmd` 与 `uninstall.cmd`，安装脚本会调用安装器，并在需要时传入 `--machine --prepare-policy-dir`、`--policy "%~dp0policy.json"` 与 `--policy-trust "%~dp0policy_trust.json"`。
- 卸载使用安装目录下的 `uninstall.cmd`，默认保留用户配置与历史。

## 策略与信任

- 机器级策略位于受保护的系统目录，仅 SYSTEM / Administrators 可写。
- 可用 `tools/deploy_policy.ps1 -Validate -Source <policy.json>` 预校验策略，再用 `-InstallAdmx` 部署 ADMX / ADML 模板。
- 信任公钥表由管理员预置，普通用户只读；校验失败或读取被拒绝时失败关闭。

## Intune / .intunewin

使用 `tools\build_intunewin.ps1 -Setup <Setup.exe>` 生成 staging 目录、清单与安装 / 卸载脚本，再交给 Microsoft Win32 Content Prep Tool 生成 `.intunewin`。安装检测可读取卸载注册表项的 `DisplayVersion`。

> 当前公测版尚未在真实域控与 Intune 环境完成端到端验收；正式大规模部署前请在测试租户中验证策略下发、升级与卸载流程。