# RamC 安装脚本（免管理员）
#
# 为什么不用「单文件 exe 直接丢给用户」：onefile 每次启动都要把 Qt 解压到 %TEMP%，
# 冷启动实测比目录版慢约 1 秒（0.4.3 实测：onefile 1.2-1.4 s，目录版 0.18-0.28 s）。
# 安装版把目录版放到 %LOCALAPPDATA%\Programs，从固定路径启动，既快又不会每次留下临时目录。
#
# 用法（在解压出来的目录里）：
#   powershell -ExecutionPolicy Bypass -File install.ps1
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Payload "D:\下载\RamC" -Target "D:\Apps\RamC"
#
# 参数：
#   -Payload     目录版载荷（包含 RamC.exe 与 _internal\），默认 ..\dist\RamC
#   -Target      安装目录，默认 %LOCALAPPDATA%\Programs\RamC
#   -ShortcutDir 快捷方式目录，默认「开始菜单\程序」；传空串则不建快捷方式
#   -NoDesktop   不创建桌面快捷方式

[CmdletBinding()]
param(
    [string]$Payload = (Join-Path $PSScriptRoot '..\dist\RamC'),
    [string]$Target  = (Join-Path $env:LOCALAPPDATA 'Programs\RamC'),
    [string]$ShortcutDir = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    [switch]$NoDesktop
)

$ErrorActionPreference = 'Stop'
$appName = 'RamC'
$exeName = 'RamC.exe'

function Resolve-FullPath([string]$path) {
    $full = [System.IO.Path]::GetFullPath($path)
    if (-not (Test-Path -LiteralPath $full)) { return $null }
    return $full
}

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

function Assert-SafeTarget([string]$path, [string[]]$forbidden) {
    if (-not $path -or $path -match '^[\\/]{2,}') { throw "拒绝非本地磁盘绝对路径：$path" }
    $full = [System.IO.Path]::GetFullPath($path).TrimEnd('\')
    if ($full -notmatch '^[A-Za-z]:\\') { throw "拒绝非本地磁盘绝对路径：$path" }
    $root = [System.IO.Path]::GetPathRoot($full).TrimEnd('\')
    if (-not $full -or $full -ieq $root) { throw "拒绝操作磁盘根目录：$path" }
    if ((Split-Path -Leaf $full) -ine 'RamC') { throw "安装目录最后一级必须是 RamC：$full" }
    $protected = @(
        $env:USERPROFILE, $env:LOCALAPPDATA, $env:APPDATA,
        [Environment]::GetFolderPath('UserProfile'),
        [Environment]::GetFolderPath('Desktop'),
        [Environment]::GetFolderPath('LocalApplicationData')
    )
    foreach ($item in $protected) {
        if ($item) {
            $guard = [System.IO.Path]::GetFullPath($item).TrimEnd('\')
            if ($full -ieq $guard) { throw "拒绝把受保护目录当作安装目录：$full" }
        }
    }
    foreach ($sys in @($env:SystemRoot, $env:ProgramFiles, [Environment]::GetFolderPath('ProgramFilesX86'), $env:ProgramData)) {
        if ($sys) {
            $sysGuard = [System.IO.Path]::GetFullPath($sys).TrimEnd('\')
            if (($full -ieq $sysGuard) -or $full.StartsWith($sysGuard + '\', [StringComparison]::OrdinalIgnoreCase)) {
                throw "拒绝安装到系统目录：$full"
            }
        }
    }
    foreach ($item in $forbidden) {
        if ($item) {
            $guard = [System.IO.Path]::GetFullPath($item).TrimEnd('\')
            if ($full -ieq $guard) { throw "安装目录不能是脚本 / 载荷所在目录：$full" }
        }
    }
    if (Test-ReparseTree $full) { throw "拒绝安装到符号链接 / 重解析点目录：$full" }
    if (Test-Path -LiteralPath $full) {
        if (-not (Test-Path -LiteralPath $full -PathType Container)) { throw "安装目标已存在但不是目录：$full" }
        $existing = @(Get-ChildItem -LiteralPath $full -Force -ErrorAction SilentlyContinue)
        $hasExe = Test-Path -LiteralPath (Join-Path $full $exeName)
        $hasUninstall = Test-Path -LiteralPath (Join-Path $full 'uninstall.ps1')
        if (($existing.Count -gt 0) -and -not ($hasExe -and $hasUninstall)) {
            throw "目标目录已存在但不是 RamC 安装目录（缺少 $exeName / uninstall.ps1）：$full"
        }
    }
    return $full
}

$payloadPath = Resolve-FullPath $Payload
if (-not $payloadPath) { throw "找不到载荷目录：$Payload（先跑 python tools\build_installer.py --build）" }
$payloadExe = Join-Path $payloadPath $exeName
if (-not (Test-Path -LiteralPath $payloadExe)) { throw "载荷里没有 $exeName：$payloadPath" }

$Target = Assert-SafeTarget $Target @($PSScriptRoot, $payloadPath)

# 已经装过就先把旧目录删掉：目录版是「覆盖式」安装，残留的旧 DLL 会让 Qt 加载错版本
Write-Host "安装到：$Target"
if (Test-Path -LiteralPath $Target) {
    Remove-SafeTree $Target
}
New-Item -ItemType Directory -Path $Target -Force | Out-Null
Copy-Item -Path (Join-Path $payloadPath '*') -Destination $Target -Recurse -Force

$installedExe = Join-Path $Target $exeName
if (-not (Test-Path -LiteralPath $installedExe)) { throw "复制后仍找不到 $installedExe" }

function New-AppShortcut([string]$path, [string]$description) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = $installedExe
    $shortcut.WorkingDirectory = $Target
    $shortcut.IconLocation = "$installedExe,0"
    $shortcut.Description = $description
    $shortcut.Save()
}

# 开始菜单 / 桌面快捷方式（都写用户目录，不需要管理员）
if ($ShortcutDir -and -not (Test-Path -LiteralPath $ShortcutDir)) {
    New-Item -ItemType Directory -Path $ShortcutDir -Force | Out-Null
}
if ($ShortcutDir) {
    $lnk = Join-Path $ShortcutDir "$appName.lnk"
    New-AppShortcut $lnk "监控并清理 AI Agent 的内存占用"
    Write-Host "开始菜单：$lnk"
}
if (-not $NoDesktop) {
    $desktop = [Environment]::GetFolderPath('Desktop')
    $lnk = Join-Path $desktop "$appName.lnk"
    New-AppShortcut $lnk "监控并清理 AI Agent 的内存占用"
    Write-Host "桌面：$lnk"
}

# 卸载入口：只写 HKCU，控制面板「应用」里能看到，不需要管理员
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC'
$legacyKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC'
if (Test-Path -LiteralPath $legacyKey) { Remove-Item -LiteralPath $legacyKey -Recurse -Force }
New-Item -Path $uninstallKey -Force | Out-Null
$version = (Get-Item -LiteralPath $installedExe).VersionInfo.ProductVersion
$size = [int]((Get-ChildItem -LiteralPath $Target -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
$uninstallCmd = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $Target 'uninstall.ps1')`" -Target `"$Target`""
Set-ItemProperty -Path $uninstallKey -Name DisplayName -Value $appName
Set-ItemProperty -Path $uninstallKey -Name DisplayVersion -Value $version
Set-ItemProperty -Path $uninstallKey -Name DisplayIcon -Value "$installedExe,0"
Set-ItemProperty -Path $uninstallKey -Name InstallLocation -Value $Target
Set-ItemProperty -Path $uninstallKey -Name Publisher -Value 'RamC'
Set-ItemProperty -Path $uninstallKey -Name EstimatedSize -Value $size -Type DWord
Set-ItemProperty -Path $uninstallKey -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $uninstallKey -Name NoRepair -Value 1 -Type DWord
Set-ItemProperty -Path $uninstallKey -Name UninstallString -Value $uninstallCmd

# 把卸载脚本一起放进安装目录，卸载时不需要原来的安装包
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'uninstall.ps1') -Destination $Target -Force

Write-Host ""
Write-Host "完成。启动：$installedExe"
Write-Host "卸载：$uninstallCmd"
