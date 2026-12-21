#Requires -Version 5.1
<#
.SYNOPSIS
构建 RamC 的 Intune Win32 应用包（.intunewin）与部署清单。

.DESCRIPTION
把 Setup.exe（可选附带企业策略 policy.json 与管理员公钥信任表 policy_trust.json）
整理成 Intune 可上传的目录，并调用微软 IntuneWinAppUtil.exe 生成 .intunewin。
生成的 install.cmd 以机器级静默方式安装到 Program Files，并预建加固
%ProgramData%\RamC；uninstall.cmd 调用随安装生成的卸载脚本。
没有 IntuneWinAppUtil.exe 时可用 -DryRun 仅生成目录与 intune-deployment.json。

.PARAMETER Setup
Setup.exe 路径；默认取 dist 下最新的 *-Setup.exe。

.PARAMETER OutputDir
输出目录；默认 dist\intune。

.PARAMETER IntuneTool
IntuneWinAppUtil.exe 路径；也可通过环境变量 INTUNEWINAPPUTIL 或 PATH / 常见位置提供。

.PARAMETER Policy
可选，随包附带的企业策略 JSON（需符合 ramc/policy）。

.PARAMETER PolicyTrust
可选，随包附带的管理员公钥信任表 JSON（ramc/policy-trust）。

.PARAMETER Version
可选，应用版本；默认从 Setup 文件名或文件版本读取。

.PARAMETER DryRun
只校验并生成 staging 目录、install.cmd / uninstall.cmd 与清单，不调用 IntuneWinAppUtil。

.EXAMPLE
.\tools\build_intunewin.ps1 -Setup .\dist\RamC-0.68.0-Setup.exe -DryRun
.EXAMPLE
.\tools\build_intunewin.ps1 -Setup .\dist\RamC-0.68.0-Setup.exe -Policy .\policy.json -PolicyTrust .\policy_trust.json
#>
[CmdletBinding()]
param(
    [string]$Setup = "",
    [string]$OutputDir = "",
    [string]$IntuneTool = "",
    [string]$Policy = "",
    [string]$PolicyTrust = "",
    [string]$Version = "",
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }
$systemModules = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules'
if (Test-Path -LiteralPath $systemModules) {
    $rest = @($env:PSModulePath -split ';' | Where-Object { $_ -and $_ -ne $systemModules })
    $env:PSModulePath = (@($systemModules) + $rest) -join ';'
    if (-not (Get-Command Get-FileHash -ErrorAction SilentlyContinue)) {
        Import-Module (Join-Path $systemModules 'Microsoft.PowerShell.Utility') -Force -ErrorAction SilentlyContinue
    }
}

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($Path, $Text, $encoding)
}

function Resolve-FilePathStrict([string]$Path, [string]$Label) {
    if (-not $Path) { throw "缺少 $Label" }
    $full = [IO.Path]::GetFullPath($Path)
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { throw "$Label 不存在：$full" }
    $item = Get-Item -LiteralPath $full -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "$Label 不能是符号链接 / 重解析点：$full"
    }
    return $full
}

function Get-SetupVersion([string]$Path) {
    $name = [IO.Path]::GetFileName($Path)
    if ($name -match 'RamC-([0-9]+(?:\.[0-9]+)+)-Setup\.exe$') { return $Matches[1] }
    try {
        $info = (Get-Item -LiteralPath $Path -Force).VersionInfo
        $text = ($info.ProductVersion + '').Trim()
        if ($text -match '([0-9]+(?:\.[0-9]+)+)') { return $Matches[1] }
    } catch { }
    throw "无法从文件名或文件版本推断版本号，请用 -Version 指定：$name"
}

function Test-PolicyJson([string]$Path, [string]$ExpectedSchema) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Length -gt 262144) { throw "文件超过 256 KB：$Path" }
    $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
    try { $doc = $raw | ConvertFrom-Json } catch { throw "JSON 解析失败：$Path：$($_.Exception.Message)" }
    if ($null -eq $doc -or $doc -isnot [System.Management.Automation.PSCustomObject]) {
        throw "顶层必须是 JSON 对象：$Path"
    }
    if (-not ($doc.schema -is [string]) -or $doc.schema -cne $ExpectedSchema) {
        throw "schema 必须为 $ExpectedSchema：$Path"
    }
    return $doc
}

$root = Split-Path -Parent $PSScriptRoot
if (-not $Setup) {
    $candidate = Get-ChildItem -LiteralPath (Join-Path $root 'dist') -Filter '*-Setup.exe' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $candidate) { throw "dist 下找不到 *-Setup.exe，请先运行 tools\build_setup.py" }
    $Setup = $candidate.FullName
}
$Setup = Resolve-FilePathStrict $Setup 'Setup.exe'
if (-not $Version) { $Version = Get-SetupVersion $Setup }
if ($Version -notmatch '^[0-9]+(?:\.[0-9]+)+$') { throw "版本号格式不合法：$Version" }
if (-not $OutputDir) { $OutputDir = Join-Path $root 'dist\intune' }
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

$policyDoc = $null
$trustDoc = $null
if ($Policy) {
    $Policy = Resolve-FilePathStrict $Policy '策略文件'
    $policyDoc = Test-PolicyJson $Policy 'ramc/policy'
}
if ($PolicyTrust) {
    $PolicyTrust = Resolve-FilePathStrict $PolicyTrust '策略信任表'
    $trustDoc = Test-PolicyJson $PolicyTrust 'ramc/policy-trust'
}

$stageName = "RamC-$Version-Intune"
$stage = Join-Path $OutputDir $stageName
$outputPrefix = ([IO.Path]::GetFullPath($OutputDir)).TrimEnd('\') + '\'
if (-not ([IO.Path]::GetFullPath($stage)).StartsWith($outputPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw "staging 目录不在输出目录内，已拒绝：$stage"
}
if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
New-Item -ItemType Directory -Path $stage -Force | Out-Null

$setupName = "RamC-$Version-Setup.exe"
$stagedSetup = Join-Path $stage $setupName
Copy-Item -LiteralPath $Setup -Destination $stagedSetup -Force
$setupHash = (Get-FileHash -LiteralPath $stagedSetup -Algorithm SHA256).Hash.ToLowerInvariant()

$packageFiles = @('install.cmd', 'uninstall.cmd')
$policyArg = ''
$trustArg = ''
if ($Policy) {
    Copy-Item -LiteralPath $Policy -Destination (Join-Path $stage 'policy.json') -Force
    $policyArg = ' --policy "%~dp0policy.json"'
    $packageFiles += 'policy.json'
}
if ($PolicyTrust) {
    Copy-Item -LiteralPath $PolicyTrust -Destination (Join-Path $stage 'policy_trust.json') -Force
    $trustArg = ' --policy-trust "%~dp0policy_trust.json"'
    $packageFiles += 'policy_trust.json'
}

$installCmd = "@echo off`r`nsetlocal`r`n`"%~dp0$setupName`" --silent --machine --prepare-policy-dir$policyArg$trustArg --log `"%~dp0install.log`"`r`nexit /b %ERRORLEVEL%`r`n"
Write-Utf8NoBom (Join-Path $stage 'install.cmd') $installCmd

$uninstallCmd = @"
@echo off
setlocal
set "TARGET=%ProgramFiles%\RamC"
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%TARGET%\uninstall.ps1" exit /b 0
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%TARGET%\uninstall.ps1"
exit /b %ERRORLEVEL%
"@
Write-Utf8NoBom (Join-Path $stage 'uninstall.cmd') ($uninstallCmd -replace "`r?`n", "`r`n")

$manifest = [ordered]@{
    schema = 'ramc/intune-package'
    version = 1
    app_version = $Version
    generated_at = (Get-Date).ToString('o')
    setup_file = $setupName
    setup_sha256 = $setupHash
    package_files = $packageFiles
    install_command = 'install.cmd'
    uninstall_command = 'uninstall.cmd'
    install_behavior = 'system'
    detection = [ordered]@{
        file_exists = '%ProgramFiles%\RamC\RamC.exe'
        registry_key = 'HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC'
        registry_value = 'DisplayVersion'
        expected_version = $Version
    }
    requirements = [ordered]@{
        os = 'Windows 10 1809+ / Windows 11 x64'
        context = '管理员或 SYSTEM（机器级安装并预建 ProgramData 策略目录）'
    }
    policy_included = [bool]$Policy
    policy_trust_included = [bool]$PolicyTrust
    intunewin = $null
}

$manifestPath = Join-Path $OutputDir 'intune-deployment.json'
Write-Utf8NoBom $manifestPath ($manifest | ConvertTo-Json -Depth 6)

Write-Host "Intune staging 已生成：$stage"
Write-Host "  Setup：$setupName（SHA256 $setupHash）"
Write-Host "  install.cmd：机器级静默安装 + 预建加固 ProgramData 策略目录"
Write-Host "  uninstall.cmd：调用已安装目录的卸载脚本"
Write-Host "  清单：$manifestPath"
if ($DryRun) {
    Write-Host "DRY-RUN OK：未调用 IntuneWinAppUtil.exe；清单与包内文件已校验。" -ForegroundColor Green
    exit 0
}

if (-not $IntuneTool) {
    if ($env:INTUNEWINAPPUTIL) { $IntuneTool = $env:INTUNEWINAPPUTIL }
}
if (-not $IntuneTool) {
    $cmd = Get-Command 'IntuneWinAppUtil.exe' -ErrorAction SilentlyContinue
    if ($cmd) { $IntuneTool = $cmd.Source }
}
if (-not $IntuneTool) {
    foreach ($guess in @(
        (Join-Path $PSScriptRoot 'IntuneWinAppUtil.exe'),
        (Join-Path $env:USERPROFILE 'Downloads\IntuneWinAppUtil.exe')
    )) {
        if ($guess -and (Test-Path -LiteralPath $guess -PathType Leaf)) { $IntuneTool = $guess; break }
    }
}
if (-not $IntuneTool) {
    throw "找不到 IntuneWinAppUtil.exe。请从微软官方仓库下载 Microsoft-Win32-Content-Prep-Tool（https://github.com/microsoft/Microsoft-Win32-Content-Prep-Tool）后通过 -IntuneTool 指定；或先使用 -DryRun 检查包内容。"
}
$IntuneTool = Resolve-FilePathStrict $IntuneTool 'IntuneWinAppUtil.exe'
$intunewin = Join-Path $OutputDir ("RamC-$Version-Setup.intunewin")
if (Test-Path -LiteralPath $intunewin) { Remove-Item -LiteralPath $intunewin -Force }
& $IntuneTool -c $stage -s $setupName -o $OutputDir -q
if ($LASTEXITCODE -ne 0) { throw "IntuneWinAppUtil.exe 失败（退出码 $LASTEXITCODE）" }
if (-not (Test-Path -LiteralPath $intunewin -PathType Leaf)) {
    throw "IntuneWinAppUtil.exe 未生成预期文件：$intunewin"
}
$intuneHash = (Get-FileHash -LiteralPath $intunewin -Algorithm SHA256).Hash.ToLowerInvariant()
$manifest.intunewin = [ordered]@{
    file = [IO.Path]::GetFileName($intunewin)
    size = (Get-Item -LiteralPath $intunewin -Length).Length
    sha256 = $intuneHash
}
Write-Utf8NoBom $manifestPath ($manifest | ConvertTo-Json -Depth 6)
Write-Utf8NoBom (Join-Path $OutputDir 'SHA256SUMS.txt') ("$intuneHash  $([IO.Path]::GetFileName($intunewin))`r`n")
Write-Host "已生成 Intune 包：$intunewin（SHA256 $intuneHash）" -ForegroundColor Green
exit 0
