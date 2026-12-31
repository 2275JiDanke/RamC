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
$systemRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
$trustedPowerShell = Join-Path $systemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$script:stepNo = 0
# 固定步骤：环境自检 / 版本资源 / 单文件 / 目录版 / 安装器 / 归档 /
# 分发清单 / 信任中心截图 / 发布可信度 / 清洁检查 = 10 步；
# 加上 preflight + pytest 两项检查、安装器验收一项。
$script:total = 10
if (-not $SkipTests) { $script:total += 2 }
if (-not $SkipAcceptance) { $script:total += 1 }
$script:timings = @()

function Write-Head([string]$text, [string]$color = 'Cyan') {
    Write-Host ""
    Write-Host $text -ForegroundColor $color
}

function Resolve-PythonSpec([string]$Spec) {
    if (-not $Spec) { return $null }
    if (Test-Path -LiteralPath $Spec) { return (Resolve-Path -LiteralPath $Spec).Path }
    # 允许 -PythonExe python 这类命令名（例如 setup-python 注入 PATH 的
    # C:\hostedtoolcache\...\python.exe），不能只按字面路径判断。
    $command = Get-Command $Spec -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $command) {
        $command = Get-Command $Spec -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if ($command) {
        $candidate = $null
        if ($command.PSObject.Properties['Path'] -and $command.Path) { $candidate = $command.Path }
        elseif ($command.PSObject.Properties['Source'] -and $command.Source) { $candidate = $command.Source }
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
        if ($command.CommandType -eq 'Alias' -and $command.Definition -and $command.Definition -ne $Spec) {
            $viaAlias = Resolve-PythonSpec $command.Definition
            if ($viaAlias) { return $viaAlias }
        }
    }
    return $null
}

function Get-PythonExe {
    if ($PythonExe -ne "") {
        $resolved = Resolve-PythonSpec $PythonExe
        if (-not $resolved) {
            throw "指定的 Python 不存在或不在 PATH：$PythonExe"
        }
        return $resolved
    }
    # 已激活虚拟环境时优先用当前环境，避免误选系统里另一个 Python。
    if ($env:VIRTUAL_ENV) {
        $venvPython = Join-Path $env:VIRTUAL_ENV 'Scripts\python.exe'
        if (Test-Path -LiteralPath $venvPython) {
            return (Resolve-Path -LiteralPath $venvPython).Path
        }
    }
    # 再认项目一贯使用的解释器：本机 PATH 上可能还有别的 python（例如
    # 沙箱自带、没装 PySide6），按 PATH 优先会挑错人。
    $known = @(
        'C:\Python313\python.exe',
        'C:\Python312\python.exe',
        'C:\Python311\python.exe'
    )
    if ($env:LOCALAPPDATA) {
        $known += (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe')
        $known += (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
        $known += (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe')
    }
    foreach ($candidate in $known) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    # 其他电脑或 CI（setup-python）通常只把 python 放进 PATH，最后回退到 PATH。
    $fromPath = Resolve-PythonSpec 'python'
    if ($fromPath) { return $fromPath }
    throw "找不到 python：请安装 Python 3.11+ 并加入 PATH，或激活虚拟环境，或用 -PythonExe 指定解释器路径"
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
    $version = (& $py -c "from app.core.constants import APP_VERSION; print(APP_VERSION)").Trim()
    if (-not $version) { throw "无法读取 APP_VERSION" }
    $releaseDir = Join-Path $root ("release\v" + $version)
    Write-Head "RamC 发布链" 'White'
    Write-Host ("仓库：{0}" -f $root)
    Write-Host ("Python：{0}" -f $py)
    Write-Host ("版本：{0}" -f $version)

    Invoke-Step "环境自检" {
        if (-not (Test-Path -LiteralPath (Join-Path $root 'main.py'))) { throw "不在仓库根：$root" }
        if (-not (Test-Path -LiteralPath (Join-Path $root 'RamC.spec'))) { throw "缺少 RamC.spec" }
        & $py -c "import sys, PySide6, psutil; print('Python', sys.version.split()[0], '| PySide6', PySide6.__version__, '| psutil', psutil.__version__)"
    }

    if (-not $SkipTests) {
        Invoke-Step "统一预检 preflight --fast" { & $py tools\preflight.py --fast }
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
            & $trustedPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'tools\verify_setup_acceptance.ps1') -NoPause
        }
    }

    Invoke-Step "归档四包 + 校验" {
        $releaseArgs = @('tools\make_release.py')
        if ($Force) { $releaseArgs += '--force' }
        & $py @releaseArgs
    }
    Invoke-Step "生成并校验分发清单" {
        & $py tools\make_distribution.py --version $version --release-dir $releaseDir
        & $py tools\verify_distribution.py --version $version --release-dir $releaseDir
    }
    Invoke-Step "信任中心截图走查" {
        $previous = $env:QT_QPA_PLATFORM
        $env:QT_QPA_PLATFORM = 'offscreen'
        try {
            & $py tools\trust_center_snapshot.py --out (Join-Path $root 'build\trust_center_snapshot.png')
        }
        finally {
            $env:QT_QPA_PLATFORM = $previous
        }
    }
    Invoke-Step "发布可信度检查" {
        & $py tools\verify_release_trust.py --release-dir $releaseDir --version $version --snapshot (Join-Path $root 'build\trust_center_snapshot.png')
    }
    Invoke-Step "发布清洁检查" {
        & $py tools\check_release_clean.py --release-dir $releaseDir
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