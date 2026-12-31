# RamC 软件物料清单（SBOM）

- 应用版本：beta0.1.0
- 清单格式：CycloneDX 1.5
- 数据来源：`requirements.lock`（Python 组件名称、版本、wheel SHA-256） + 本地构建目录二进制（名称、版本、来源路径、SHA-256）
- 生成方式：本地离线、确定性排序
- 二进制清单范围：`none`
- 漏洞扫描状态：未执行本次漏洞库查询（未提供本地报告），不声明“0 漏洞”

## Python 组件（29）

| 组件 | 版本 | 类别 | SHA-256（wheel） |
|---|---|---|---|
| altgraph | 0.17.5 | build | f3a22400bce1b0c701683820ac4f3b159cd301acab067c51c653e06961600597 |
| ast_serialize | 0.13.1 | dev | ddf7cbc9c8abf70102c4a088efe154bb86bfb825b0a10e556d2b15972cf99bd7 |
| cffi | 2.1.1 | dev | 1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d |
| colorama | 0.4.6 | runtime | 4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6 |
| cryptography | 50.0.2 | dev | 7afa5a6602a9f29af1f3a2965f831bae7c9d5d597b7cbb716d41ab3b7d89879c |
| iniconfig | 2.3.1 | dev | 9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7 |
| librt | 0.17.0 | dev | 0025ba147ad6b9fce960fd1cdbd6874fc2b6b2b423deeee16e1ed4319b490bde |
| mypy | 2.4.1 | dev | acdd82cb3a2eb10720e87706a128d75785d005a8c47e36a4973221524f41fc56 |
| mypy_extensions | 1.2.0 | other | 993e7a20aa5671eb41a7132cf555af30062da99729601601b9a8382b11cae768 |
| packaging | 26.4 | build | 81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2 |
| pathspec | 1.1.1 | dev | a00ce642f577bf7f473932318056212bc4f8bfdf53128c78bbd5af0b9b20b189 |
| pefile | 2024.8.26 | build | 76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f |
| pillow | 13.0.0 | dev | 9dda0788a9932776a75d8bcc020076edc308ce2508b51f6739a45e3158b3fc42 |
| pluggy | 1.7.0 | dev | 7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec |
| psutil | 7.2.2 | runtime | eb7e81434c8d223ec4a219b5fc1c47d0417b12be7ea866e24fb5ad6e84b3d988 |
| pycparser | 3.11 | dev | 51d5a8ba2be0bbe440b99d2112604c95bbbc3c2748a64260186c541e1729cd80 |
| Pygments | 2.21.0 | dev | 2363c69b61c4a97c838da3b130dcd6468f4848992b21a82f2a63ec34377137d9 |
| pyinstaller | 6.22.3 | build | 500bd58c7bf7e584a8435adccbd763a0b918d5c12b08d74ff50fd79b2915458b |
| pyinstaller-hooks-contrib | 2026.11 | build | 20709535dc4e30d19b1767097ce622f40e12c3112b88d084a1289d01f1183f1b |
| PySide6_Essentials | 6.12.1 | runtime | b5b31abbf2d5c64e8b756d81b198744ef62b0a3c47f0e33ca87523fdd369a9ea |
| pytest | 9.2.0 | dev | 07acdcf88ec174f907dc01af70bf52d49b014bbab03faeeade31c96b18c2e588 |
| pytest-qt | 4.5.0 | dev | ed21ea9b861247f7d18090a26bfbda8fb51d7a8a7b6f776157426ff2ccf26eff |
| pywin32 | 312 | runtime | c53e878d15a1c44788082bfe712a905433473aa38f86375b7cf8b45e3acbaaf9 |
| pywin32-ctypes | 0.2.3 | dev | 8a1513379d709975552d202d942d9837758905c8d01eb82b8bcc30918929e7b8 |
| ruff | 0.17.7 | dev | ce9915aa189ff1155a9c63b3fd65127735e7b1c7029cea164fed28e26088df3a |
| setuptools | 84.2.1 | build | ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2 |
| shiboken6 | 6.12.1 | runtime | 2f1946526681a6b18c5cb9bc3dd40c30d1eb1e074d5ae092ab05ecdd9b50b8ff |
| types-psutil | 7.2.2.20261206 | dev | fbcc8aae1e196d4c46d6f71d65af7a43b457be92fe51fb5360d72794c648c4e5 |
| typing_extensions | 4.16.0 | dev | 481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8 |

## 二进制组件（0）

未枚举二进制组件：未提供 --dist 且未找到 dist/RamC 或 dist/RamC.exe

## 二进制清单边界

- 范围：`none`。
- 未逐项列出：未提供 --dist 且未找到 dist/RamC 或 dist/RamC.exe。
- bootloader 条目为构建产出的 `RamC.exe`（PyInstaller bootloader + 应用入口），文件版本取应用版本，另在属性中记录 `ramc:bootloader-version`（取自锁定文件）。
- 无法可靠取得版本的二进制明确写 `unknown` 并附原因，不伪造版本号；同内容重复文件按 `(name, version, sha256)` 去重并记录重复路径。

## 类别说明

- runtime：Python 运行时直接依赖（打包进应用）。
- build：打包构建工具链。
- dev：测试 / 静态检查 / 类型检查工具。
- bootloader：PyInstaller bootloader / 应用 exe。
- python-runtime：Python 解释器 DLL、标准库压缩包与 pywin32 运行库。
- qt-runtime：PySide6 / shiboken6 的 Qt DLL 与平台插件。
- vc-runtime：VC++ 运行库（VCRUNTIME / MSVCP / ucrtbase）。
- system-runtime：OpenSSL、libffi、sqlite3 等随包系统库。

## 漏洞扫描边界

- 未执行本次漏洞库查询（未提供本地报告），不声明“0 漏洞”。
- 漏洞结论单独见同目录 `VULNERABILITY_REPORT.md`；`tools/release_sbom.py` 与生成过程不访问网络，不自动查询漏洞库。
- 若需更新结论，请先用 `pip-audit -f json` 离线导出报告，再运行 `python tools/release_sbom.py --vuln-report <报告.json>`。

机器可读版本见同目录 `SBOM.json`。
