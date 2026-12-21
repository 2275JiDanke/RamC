# 安全基线

## 依赖锁定

- 运行时与开发依赖通过 `requirements.lock` 固定版本并提供 `--hash=sha256` 校验。
- 安装依赖建议使用：

```powershell
python -m pip install --require-hashes -r requirements.lock
```

- 核心运行时依赖：PySide6-Essentials、psutil、Pillow、pywin32。

## 本地验证

```powershell
python -m ruff check .
python -m mypy app
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q
python tools\i18n_audit.py
python tools\static_guard.py
```

## 发布校验

- 发布归档由 `tools/make_release.py` 生成并自动复核 `SHA256SUMS.txt`。
- 单文件、便携版与安装版均可在发布后执行 `--version` / `--scan --json` 冒烟。
- 无证书时 `tools/sign_release.ps1` 保持明确失败，不生成伪造签名；发布说明会如实标注 `NotSigned`。

## 漏洞扫描

依赖漏洞查询具有时点性。建议在发布前使用隔离环境执行 `pip-audit -r requirements.lock` 并保存结果；未执行时必须注明“未执行本次漏洞库查询”，不得声明“0 漏洞”。