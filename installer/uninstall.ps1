# RamC 卸载脚本（免管理员）
#
# 默认只删程序文件与快捷方式，保留 %APPDATA%\RamC 里的配置和
# %LOCALAPPDATA%\RamC 里的清理历史 —— 重装后还能看到以前的记录。
# 要连配置一起删，加 -PurgeData。
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1 -PurgeData

[CmdletBinding()]
param(
    [string]$Target = (Join-Path $env:LOCALAPPDATA 'Programs\RamC'),
    [switch]$PurgeData
)

$ErrorActionPreference = 'Stop'
$appName = 'RamC'
$exeName = 'RamC.exe'

function Test-ReparseTree([string]$path) {
    $probe = $path
    while ($probe) {
        $item = Get-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
        if ($item -and (([int]$item.Attributes -band [int][IO.FileAttributes]::ReparsePoint) -ne 0)) { return $true }
        $parent = Split-Path -Parent $probe
        if (-not $parent -or ($parent -eq $probe)) { break }
        $probe = $parent
    }
    return $false
}

function Remove-SafeTree([string]$dir) {
    if (-not (Test-Path -LiteralPath $dir)) { return }
    $item = Get-Item -LiteralPath $dir -Force
    if (([int]$item.Attributes -band [int][IO.FileAttributes]::ReparsePoint) -ne 0) {
        if ($item.PSIsContainer) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) }
        return
    }
    foreach ($child in @(Get-ChildItem -LiteralPath $dir -Force)) {
        $childAttrs = [int]$child.Attributes
        if (($childAttrs -band [int][IO.FileAttributes]::ReparsePoint) -ne 0) {
            if ($child.PSIsContainer) { [IO.Directory]::Delete($child.FullName, $false) } else { [IO.File]::Delete($child.FullName) }
        } elseif ($child.PSIsContainer) {
            Remove-SafeTree $child.FullName
        } else {
            try { $child.Attributes = [IO.FileAttributes]::Normal } catch {}
            [IO.File]::Delete($child.FullName)
        }
    }
    $item = Get-Item -LiteralPath $dir -Force
    try { $item.Attributes = [IO.FileAttributes]::Directory } catch {}
    if ($item.PSIsContainer) { [IO.Directory]::Delete($dir, $false) } else { [IO.File]::Delete($dir) }
}

function Test-UnderGuard([string]$child, [string]$guard) {
    if (-not $child -or -not $guard) { return $false }
    $c = [System.IO.Path]::GetFullPath($child).TrimEnd('\')
    $g = [System.IO.Path]::GetFullPath($guard).TrimEnd('\')
    return ($c -ieq $g) -or $c.StartsWith($g + '\', [StringComparison]::OrdinalIgnoreCase)
}

# 目标目录保护：只允许卸载明确的 RamC 安装目录，拒绝根目录 / 用户目录 / 无关目录
if (-not $Target -or $Target -match '^[\\/]{2,}') { throw "拒绝卸载非本地磁盘路径：$Target" }
$Target = [System.IO.Path]::GetFullPath($Target).TrimEnd('\')
if ($Target -notmatch '^[A-Za-z]:\\') { throw "拒绝卸载非本地磁盘路径：$Target" }
$root = [System.IO.Path]::GetPathRoot($Target).TrimEnd('\')
if (-not $Target -or $Target -ieq $root) { throw "拒绝卸载磁盘根目录：$Target" }
if ((Split-Path -Leaf $Target) -ine $appName) { throw "拒绝卸载：目标最后一级不是 RamC：$Target" }
foreach ($guardPath in @(
    $env:USERPROFILE, $env:LOCALAPPDATA, $env:APPDATA,
    [Environment]::GetFolderPath('UserProfile'),
    [Environment]::GetFolderPath('Desktop'),
    [Environment]::GetFolderPath('LocalApplicationData')
)) {
    if ($guardPath -and $Target -ieq [System.IO.Path]::GetFullPath($guardPath).TrimEnd('\')) {
        throw "拒绝卸载受保护目录：$Target"
    }
}
foreach ($sysPath in @($env:SystemRoot, $env:ProgramFiles, [Environment]::GetFolderPath('ProgramFilesX86'), $env:ProgramData)) {
    if ($sysPath -and (Test-UnderGuard $Target $sysPath)) {
        throw "拒绝卸载系统目录：$Target"
    }
}
if (Test-ReparseTree $Target) { throw "拒绝卸载：安装目录或其上级目录是符号链接 / 重解析点：$Target" }
if (-not (Test-Path -LiteralPath $Target)) {
    Write-Host "目录不存在，跳过删除：$Target"
} elseif (-not ((Test-Path -LiteralPath (Join-Path $Target $exeName)) -and
                (Test-Path -LiteralPath (Join-Path $Target 'uninstall.ps1')))) {
    throw "目标目录不是 RamC 安装目录（缺少 $exeName / uninstall.ps1）：$Target"
}

# 先结束「安装目录里的」实例，否则 exe 被占用删不掉。
# 只按可执行文件完整路径精确匹配：别把路径前缀相同的兄弟目录（如
# `C:\Apps\RamC Portable\`）或用户另开的便携版一起关掉。
$exePath = Join-Path $Target $exeName
Get-Process -Name 'RamC' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and ($_.Path -ieq $exePath) } |
    ForEach-Object { $_.Kill() }
Start-Sleep -Milliseconds 400

$shortcuts = @(
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$appName.lnk"),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) "$appName.lnk")
)
foreach ($lnk in $shortcuts) {
    if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force }
}

foreach ($uninstallKey in @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC',
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC'
)) {
    if (Test-Path -LiteralPath $uninstallKey) { Remove-Item -LiteralPath $uninstallKey -Recurse -Force }
}

if (Test-Path -LiteralPath $Target) {
    Remove-SafeTree $Target
}

if ($PurgeData) {
    foreach ($dir in @(
        (Join-Path $env:APPDATA 'RamC'),
        (Join-Path $env:LOCALAPPDATA 'RamC')
    )) {
        if ((Test-Path -LiteralPath $dir) -and -not (Test-ReparseTree $dir)) {
            Remove-SafeTree $dir
        }
    }
    Write-Host "已删除程序、快捷方式与配置/历史。"
} else {
    Write-Host "已删除程序与快捷方式；配置与清理历史保留（加 -PurgeData 可一并删除）。"
}
