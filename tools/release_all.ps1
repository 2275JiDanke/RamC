<#
release_all.ps1 - 一条命令跑完整发布链（本地与 CI 共用）

为什么要有这个脚本：
  发布原先靠照 README 手敲六条命令，顺序、跳过与失败定位全靠人记。
  CI 里再抄一遍就会漂移：本地能出包、CI 出不来，或者反过来。
  这里把「检查 → 构建 → 验收 → 归档」写成单一真源，本地和
  GitHub Actions 调同一个入口，验收口径不会各说各话。

用法（在仓库根目录）：
  powershell -File tools\release_all.ps1
  powershell -File tools\release_all.ps1 -SkipTests
  powershell -File tools\release_all.ps1 -PythonExe python
  powershell -File tools\release_all.ps1 -SkipAcceptance   # 环境不允许装程序时

退出码：0 = 全部通过；非 0 = 失败步骤的序号（便于 CI 直接定位）。
#>
[CmdletBinding()]
param(
    [string]$PythonExe = "",
    [switch]$SkipTests,
    [switch]$SkipAcceptance,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# 英文 Windows / CI 管道默认 cp1252，子进程 Python 打印中文会 UnicodeEncodeError；
# 发布链里所有 Python 工具统一 UTF-8，本地与 CI 表现一致。
$previousPythonUtf8 = $env:PYTHONUTF8
$env:PYTHONUTF8 = '1'

# 模块路径自愈：从 IDE / conda / 沙箱启动时，PSModulePath 可能把 PowerShell 7 的模块目录
# 排在前面；Windows PowerShell 5.1 命中那些目录会加载失败，第 9 步的验收脚本就会报
# 「Get-FileHash 无法识别」。这里先把系统模块目录提到最前，再继续干活。
$systemModules = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'
if (Test-Path -LiteralPath $systemModules) {
    $rest = @($env:PSModulePath -split ';' | Where-Object { $_ -and $_ -ne $systemModules })
    $env:PSModulePath = (@($systemModules) + $rest) -join ';'
    if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
        Import-Module (Join-Path $systemModules 'Microsoft.PowerShell.Utility') -Force -ErrorAction SilentlyContinue
    }
}

$root = Split-Path $PSScriptRoot -Parent
$script:stepNo = 0
# 环境自检 / 版本资源 / 单文件 / 目录版 / 安装器 / 归档 = 6 步，
# 加上 ruff + mypy(app) + mypy(tools) + mypy(installer) + pytest 五项检查、
# 安装器验收一项，全量 12 步。
$script:total = 6
if (-not $SkipTests) { $script:total += 5 }
if (-not $SkipAcceptance) { $script:total += 1 }
$script:timings = @()

function Write-Head([string]$text, [string]$color = 'Cyan') {
    Write-Host ""
    Write-Host $text -ForegroundColor $color
}

function Get-PythonExe {
    if ($PythonExe -ne "") {
        if (-not (Test-Path -LiteralPath $PythonExe)) {
            throw "指定的 Python 不存在：$PythonExe"
        }
        return (Resolve-Path -LiteralPath $PythonExe).Path
    }
    # 先认项目一贯使用的解释器：本机 PATH 上可能还有别的 python（例如
    # 沙箱自带、没装 PySide6），按 PATH 优先会挑错人。
    foreach ($candidate in @('python', 'C:\Python313\python.exe')) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $cmd) {
        throw "找不到 python：请用 -PythonExe 指定解释器路径"
    }
    return $cmd.Source
}

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Action
    )
    $script:stepNo++
    $no = $script:stepNo
    Write-Host ""
    Write-Host ("[{0}/{1}] {2}" -f $no, $script:total, $Name) -ForegroundColor Cyan
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        & $Action
        if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) {
            throw "退出码 $LASTEXITCODE"
        }
    }
    catch {
        $watch.Stop()
        Write-Host ""
        Write-Host ("FAIL：第 {0} 步「{1}」失败 - {2}" -f $no, $Name, $_.Exception.Message) -ForegroundColor Red
        Write-Host "已完成的步骤：" -ForegroundColor Yellow
        foreach ($row in $script:timings) {
            Write-Host ("  - {0}  {1:N1}s" -f $row.Step, $row.Seconds)
        }
        exit $no
    }
    $watch.Stop()
    $script:timings += [pscustomobject]@{ Step = $Name; Seconds = [math]::Round($watch.Elapsed.TotalSeconds, 1) }
    Write-Host ("     OK  {0:N1}s" -f $watch.Elapsed.TotalSeconds) -ForegroundColor Green
}

Push-Location -LiteralPath $root
try {
    $py = Get-PythonExe
    Write-Head "RamC 发布链" 'White'
    Write-Host ("仓库：{0}" -f $root)
    Write-Host ("Python：{0}" -f $py)

    Invoke-Step "环境自检" {
        if (-not (Test-Path -LiteralPath (Join-Path $root 'main.py'))) { throw "不在仓库根：$root" }
        if (-not (Test-Path -LiteralPath (Join-Path $root 'RamC.spec'))) { throw "缺少 RamC.spec" }
        & $py -c "import sys, PySide6, psutil; print('Python', sys.version.split()[0], '| PySide6', PySide6.__version__, '| psutil', psutil.__version__)"
    }

    if (-not $SkipTests) {
        Invoke-Step "静态检查 ruff" { & $py -m ruff check . }
        Invoke-Step "类型检查 mypy app" { & $py -m mypy app }
        # 工具脚本和入口也纳入：v0.29.0 起 tools/ 与 main.py 已清零，
        # 不查就会在下次改打包脚本时悄悄退回去（QBuffer/QImage 这类 PySide 重载最容易踩）。
        Invoke-Step "类型检查 mypy tools" { & $py -m mypy tools main.py }
        Invoke-Step "类型检查 mypy installer" { & $py -m mypy installer\setup_app.py }
        Invoke-Step "全量测试 pytest" {
            $previous = $env:QT_QPA_PLATFORM
            $env:QT_QPA_PLATFORM = 'offscreen'
            try {
                & $py -m pytest -q
            }
            finally {
                $env:QT_QPA_PLATFORM = $previous
            }
        }
    }

    Invoke-Step "生成版本资源" { & $py tools\version_info.py }
    Invoke-Step "打包单文件 exe" { & $py -m PyInstaller --noconfirm --clean RamC.spec }
    Invoke-Step "目录版 + 便携 zip" { & $py tools\build_installer.py --build }
    Invoke-Step "打包安装器" { & $py tools\build_setup.py }

    if (-not $SkipAcceptance) {
        Invoke-Step "安装器四段验收" {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'tools\verify_setup_acceptance.ps1') -NoPause
        }
    }

    Invoke-Step "归档四包 + 校验" {
        $releaseArgs = @('tools\make_release.py')
        if ($Force) { $releaseArgs += '--force' }
        & $py @releaseArgs
    }

    # 汇总：把归档目录里的清单原样打出来，CI 日志里能直接看到字节数与哈希
    Write-Head "归档结果" 'White'
    $releaseRoot = Join-Path $root 'release'
    $latest = Get-ChildItem -LiteralPath $releaseRoot -Directory |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($null -ne $latest) {
        Write-Host ("目录：{0}" -f $latest.FullName)
        foreach ($file in (Get-ChildItem -LiteralPath $latest.FullName -File | Sort-Object Name)) {
            Write-Host ("  {0}  {1:N0} B" -f $file.Name, $file.Length)
        }
        $sums = Join-Path $latest.FullName 'SHA256SUMS.txt'
        if (Test-Path -LiteralPath $sums) {
            Write-Host ""
            Get-Content -LiteralPath $sums | ForEach-Object { Write-Host ("  {0}" -f $_) }
        }
    }

    Write-Head "PASS：发布链全部通过" 'Green'
    foreach ($row in $script:timings) {
        Write-Host ("  {0,-16} {1,7:N1}s" -f $row.Step, $row.Seconds)
    }
    exit 0
}
finally {
    $env:PYTHONUTF8 = $previousPythonUtf8
    Pop-Location
}