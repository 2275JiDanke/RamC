<#
setup_dev_env.ps1 - 为源码运行 / 开发创建 .venv 并安装 RamC 依赖

用法（在仓库根目录或任意位置）：
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -PythonExe "C:\Path\python.exe"
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -Dev
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -CheckOnly

默认安装运行依赖；-Dev 同时安装 pytest / pytest-qt / ruff / mypy / types-psutil / pyinstaller。
Python 3.13 x64 使用带 SHA-256 哈希锁定的 requirements.lock；
Python 3.11 / 3.12 使用 requirements.txt（或 -Dev 时的 requirements-dev.txt）。
#>
[CmdletBinding()]
param(
    [string]$PythonExe = "",
    [switch]$Dev,
    [switch]$CheckOnly,
    [string]$VenvDir = ".venv"
)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$root = Split-Path $PSScriptRoot -Parent

function Resolve-PythonSpec([string]$Spec) {
    if (-not $Spec) { return $null }
    if (Test-Path -LiteralPath $Spec) { return (Resolve-Path -LiteralPath $Spec).Path }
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

function Find-Python {
    if ($PythonExe -ne "") {
        $resolved = Resolve-PythonSpec $PythonExe
        if (-not $resolved) { throw "指定的 Python 不存在或不在 PATH：$PythonExe" }
        return $resolved
    }
    $candidates = @('python', 'python3')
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
        if (Test-Path -LiteralPath $candidate) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    foreach ($name in $candidates) {
        $resolved = Resolve-PythonSpec $name
        if ($resolved) { return $resolved }
    }
    throw "找不到 Python。请先安装 64 位 Python 3.11+（推荐 3.13）：https://www.python.org/downloads/windows/ ，安装时勾选 Add python.exe to PATH，或用 -PythonExe 指定解释器路径。"
}

$run = Find-Python
$infoLines = & $run -c 'import sys, struct; print(sys.version_info.major, sys.version_info.minor, struct.calcsize(chr(80))*8, sys.version.split()[0])'
if ($LASTEXITCODE -ne 0 -or -not $infoLines) { throw "无法读取 Python 版本：$run" }
$info = ($infoLines -join ' ').Trim()
$parts = $info -split '\s+'
if ($parts.Count -lt 4) { throw "无法解析 Python 版本输出：$info" }
$majorMinor = "{0}.{1}" -f $parts[0], $parts[1]
$bits = [int]$parts[2]
$fullVersion = $parts[3]
$versionParts = $majorMinor.Split('.')
$versionTuple = [version]("{0}.{1}" -f $versionParts[0], $versionParts[1])

if ($versionTuple -lt [version]"3.11") {
    throw "Python 版本过低：$fullVersion。RamC 需要 Python 3.11+（推荐 3.13 x64）。"
}
if ($bits -ne 64) {
    throw "检测到 $bits 位 Python：$fullVersion。请安装 64 位 Python 3.11+（推荐 3.13 x64）。"
}

$venvRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($root, $VenvDir))
$venvPython = Join-Path $venvRoot 'Scripts\python.exe'
$useLock = ($versionTuple -eq [version]"3.13")
if ($useLock) {
    $requirements = 'requirements.lock'
} elseif ($Dev) {
    $requirements = 'requirements-dev.txt'
} else {
    $requirements = 'requirements.txt'
}
$requirementsPath = Join-Path $root $requirements
if (-not (Test-Path -LiteralPath $requirementsPath)) {
    throw "缺少依赖清单：$requirementsPath"
}

Write-Host ("使用的 Python：{0}（{1}，{2} 位）" -f $run, $fullVersion, $bits)
Write-Host ("虚拟环境：{0}" -f $venvRoot)
Write-Host ("依赖清单：{0}" -f $requirements)

if ($CheckOnly) {
    Write-Host "CheckOnly：仅检查环境与安装计划，不创建虚拟环境、不安装依赖。"
    if ($useLock) {
        Write-Host "安装命令：<venv>\Scripts\python.exe -m pip install --require-hashes -r requirements.lock"
    } else {
        Write-Host ("安装命令：<venv>\Scripts\python.exe -m pip install -r {0}" -f $requirements)
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "创建虚拟环境 ..."
    & $run -m venv $venvRoot
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        throw "创建虚拟环境失败，退出码 $LASTEXITCODE"
    }
} else {
    Write-Host "复用已有虚拟环境。"
}

if ($useLock) {
    & $venvPython -m pip install --require-hashes -r $requirementsPath
} else {
    & $venvPython -m pip install -r $requirementsPath
}
if ($LASTEXITCODE -ne 0) { throw "安装依赖失败，退出码 $LASTEXITCODE" }

& $venvPython -c "import sys, PySide6, psutil, PIL, win32api; print('环境就绪：Python', sys.version.split()[0], '| PySide6', PySide6.__version__, '| psutil', psutil.__version__)"
if ($LASTEXITCODE -ne 0) { throw "依赖安装后导入校验失败" }

Write-Host ""
Write-Host "依赖安装完成。运行程序："
Write-Host ("  {0} `"{1}`"" -f $venvPython, (Join-Path $root 'main.py'))
Write-Host "或使用 start.bat（会自动优先使用 .venv）。"
exit 0
