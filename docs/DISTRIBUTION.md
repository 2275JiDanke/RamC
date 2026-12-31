# 分发与安装说明（winget / Scoop / 手动安装）

RamC 的正式下载入口是 GitHub Releases：

<https://github.com/2275JiDanke/RamC/releases>

本文件说明各分发方式的安装、升级、卸载，以及 winget / Scoop 清单的校验和提交流程。英文版说明见 [docs/en/INSTALL.md](en/INSTALL.md)。

## 1. 发布产物

每个版本发布以下文件：

| 文件 | 用途 | 更新方式 |
| --- | --- | --- |
| `RamC-<版本>.exe` | 单文件版，双击运行 | 手动下载新版本 |
| `RamC-<版本>-portable.zip` | 便携目录版，解压后运行 `RamC/RamC.exe` | 手动替换文件 |
| `RamC-<版本>-Setup.zip` | 安装版压缩包，内含 `Setup.exe` | 安装版支持软件内更新 |
| `RamC-<版本>-source.zip` | 对应版本源码 | 不适用 |
| `SHA256SUMS.txt` | 全部产物的 SHA-256 与字节数 | 每次下载后核对 |
| `update-manifest.json`（可选） | 离线私钥签名的更新清单（RSA-PKCS1v15-SHA256） | 随 Release 一并上传，客户端自动验签 |

> **签名状态**：公测版本未购买 Authenticode 证书，状态为 `NotSigned`。软件内「设置 → 运行 → 维护 → 关于与信任」会显示 Windows 实际检测结果，不会把未签名显示为已签名。请始终从官方 Release 下载并核对 `SHA256SUMS.txt`。

## 2. 手动安装 / 升级 / 卸载

### 安装

- **安装版（推荐）**：解压 `RamC-<版本>-Setup.zip`，运行 `RamC-<版本>-Setup.exe`，选择目录与快捷方式，完成后从开始菜单启动。
- **便携版**：解压 `RamC-<版本>-portable.zip` 到可写目录，运行 `RamC\RamC.exe`。需要把数据放在程序旁边时使用 `--data-dir <目录>` 或环境变量 `RAMC_DATA_DIR`。
- **单文件版**：直接运行 `RamC-<版本>.exe`。
- **静默安装**：

```powershell
# 当前用户安装
.\RamC-<版本>-Setup.exe --silent --dir "D:\Tools\RamC" --log "D:\Tools\RamC-install.log"

# 机器级安装（管理员终端）
.\RamC-<版本>-Setup.exe --silent --machine --dir "C:\Program Files\RamC" --prepare-policy-dir --log "C:\ProgramData\RamC-install.log"
```

`--no-shortcuts` 可跳过创建菜单与桌面快捷方式；`--machine` 需要管理员权限；`--prepare-policy-dir` 预建受保护的企业策略目录。

### 升级

- **安装版**：在「设置 → 运行 → 维护 → 软件更新」点击检查在线更新；下载后先核对 `SHA256SUMS.txt`，若发布页附带 `update-manifest.json` 还会验证 RSA 签名与本机信任公钥，通过后才在用户确认后退出并静默安装。管理员实例不允许在线更新，请用普通权限运行或使用本地签名更新通道。
- **便携版 / 单文件版**：只跳转 Release 页面手动下载；保留原数据目录即可保留设置。
- **静默升级**：先退出所有 RamC 实例，再用新 Setup.exe 携带原来的 `--silent` 与 `--dir` / `--machine` 参数执行。
- **数据兼容**：配置与历史数据自动迁移；跨较大版本升级前建议备份 `%APPDATA%\RamC`、`%LOCALAPPDATA%\RamC`（或自定义 `--data-dir`）。

### 卸载

- **安装版**：Windows「设置 → 应用 → 已安装的应用」中选择 RamC 卸载，或运行安装目录内的卸载程序。需要彻底清除个人数据时，手动删除 `%APPDATA%\RamC` 与 `%LOCALAPPDATA%\RamC`；机器级部署管理员可在确认无其他用户需要后删除 `%ProgramData%\RamC`。
- **便携版 / 单文件版**：从托盘退出 RamC，删除解压目录或单文件 exe；如使用独立数据目录，一并删除该目录即可。

## 3. winget / Scoop 分发材料

仓库 `packaging/` 中保存当前版本的清单：

- `packaging/winget/manifests/r/RamC/RamC/<版本>/`：`RamC.RamC.yaml`（version）、`RamC.RamC.installer.yaml`（portable 安装器、URL、SHA256）、`RamC.RamC.locale.zh-CN.yaml`（描述与许可）；
- `packaging/scoop/ramc.json`：Scoop manifest（version、url、hash、bin、shortcuts、checkver、autoupdate）。

### 生成与校验

归档发布目录后执行：

```powershell
python tools\make_distribution.py --version <版本> --release-dir release\v<版本>
python tools\verify_distribution.py --version <版本> --release-dir release\v<版本>
```

校验脚本检查：清单存在且字段完整、版本号一致、URL 指向官方 Release、winget / Scoop 哈希与 `SHA256SUMS.txt` 及实际 exe 一致、`InstallerType: portable` 与 `Commands: ramc` / `bin` / `shortcuts` 正确、且清单内不含开发路径或私钥材料。发布门禁会把未通过视为失败。

### 提交到上游

1. **winget**：使用微软官方 [winget-pkgs](https://github.com/microsoft/winget-pkgs) 仓库提交 PR，或运行 `wingetcreate submit --path packaging\winget\manifests\r\RamC\RamC\<版本>`。上游会执行 schema 校验、URL 可访问性检查与人工审核；合并前用户可能还搜不到 `RamC.RamC`。
2. **Scoop**：清单采用标准 `ramc.json` 格式，可提交到自建 bucket 或向社区 bucket 提 PR；是否收录与更新节奏由对应 bucket 维护者决定。
3. **外部依赖**：winget 官方仓库审核、Scoop bucket 收录与后续自动更新属于外部流程，不是本仓库代码可以保证的部分；提交前请确认当前版本已发布且 `SHA256SUMS.txt` 可公开访问。命令示例（上游收录后生效）：

```powershell
winget install RamC.RamC
scoop install ramc
```

## 4. 发布前检查清单

- [ ] `release/v<版本>/` 内四包与 `SHA256SUMS.txt` 齐全，清洁检查 0 issue；
- [ ] 如使用离线签名密钥：`update-manifest.json` 与 `SHA256SUMS.txt` 一起上传，并在发布机验证通过；
- [ ] `packaging/` 清单已重新生成，`verify_distribution.py` 通过；
- [ ] `README.md` / `README.en.md` / `CHANGELOG.md` / `docs/RELEASE_NOTES.md` 版本与日期一致；
- [ ] 发布说明如实写明签名状态（`NotSigned` 或已签名）及已知限制。