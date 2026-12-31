# RamC 应用档案包 v1

应用档案包（App Profile Pack）用于交换「应用识别条件 + 默认安全策略」。它不是规则包：不携带本机路径、用户名、密钥、用户配置或清理开关。

## 顶层结构

```json
{
  "schema": "ramc.app_profile_pack",
  "schema_version": 1,
  "name": "RamC 内置应用档案",
  "version": "1.0.0",
  "source": "builtin",
  "profiles": [],
  "integrity": {"algorithm": "sha256", "digest": "<hex>"}
}
```

- `integrity.digest` 对去掉 `integrity` 与 `signature` 后的规范化 JSON（`sort_keys=True`、紧凑分隔符、UTF-8）计算 SHA-256。
- 校验失败、含绝对路径/用户目录/疑似密钥字段、缺少匹配条件或 id 重复时整包拒绝。
- 当前不自动把档案包写入 `config.json`，由调用方预览后转换。

## 单个档案字段

| 字段 | 说明 |
| --- | --- |
| `id` | 1–64 位小写字母/数字/`._-`，包内唯一 |
| `name` / `vendor` | 展示名称与厂商 |
| `category` | `agent` / `ide` / `engineering` / `creative` / `browser` / `office` / `communication` / `gaming` / `media` / `devops` / `storage` / `other` |
| `process_names` | 精确进程名（不区分大小写） |
| `exe_keywords` | 安装路径关键字，禁止盘符绝对路径与用户目录 |
| `cmdline_keywords` / `cmdline_patterns` | 命令行关键字 / 通配符 |
| `parent_names` / `publishers` | 父进程名 / 发布者（CompanyName） |
| `signature_publishers` | 发布者/签名主体约束；声明后读取不到发布者即不命中（fail-closed），不替代 Authenticode |
| `protected_children` | 归组但始终不可清理的子进程名 |
| `include_children` | 是否继承子进程树，默认 `true` |
| `auto_trim_allowed` | 是否允许超限自动清理，默认 `false`（最小权限） |
| `suggested_scene` | `study` / `development` / `creative` / `simulation` / `gaming` 或空串 |
| `profile_version` | 当前为 `"1"` |
| `profile_source` | `builtin` / `community` / `custom` |

## 可选签名块（设计落盘，暂不强制）

```json
"signature": {
  "algorithm": "ed25519",
  "key_id": "ramc-profiles-2026",
  "signature": "<base64>"
}
```

- `algorithm` 预留 `ed25519` 与 `rsa-pss-sha256`；
- 加载器当前只校验签名块结构并标注 `present_unverified`，不声称已验证；
- 后续接入时复用更新清单/策略的离线公钥信任链，签名内容为 `files`/`profiles` 的完整性摘要，失败时整包拒绝。

## 生成与校验

```powershell
python tools\export_profile_pack.py --out build\RamC-app-profiles-v1.json
python -c "from pathlib import Path; from app.core import app_profile_pack as p; print(p.load_pack(Path('build/RamC-app-profiles-v1.json'))[2] or 'OK')"
```

实现见 `app/core/app_profile_pack.py`，内置档案数据见 `app/core/config/app_profile_data.py`。