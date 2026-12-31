<#
verify_setup_acceptance.ps1 - 安装器的端到端验收（不需要点鼠标）。

覆盖：
  1. 静默安装到临时目录（开始菜单 + 桌面快捷方式 + HKCU 卸载项）
  2. 可选 -PreviousSetup：先装旧版再升级到当前 Setup（版本 / exe 更新 / 配置保留）
  3. 同版本覆盖安装：exe 哈希不变
  4. 目标 exe 被占用时安装失败且保留旧文件（原子替换）
  5. 可选 -TestEnterprisePolicyDir：验证 --prepare-policy-dir 预建加固 ProgramData 策略目录（需管理员）
  6. 执行生成的卸载脚本：目录 / 快捷方式 / 注册表清除；默认保留用户配置与历史

安全前提：如果本机已经存在 RamC 的当前用户安装痕迹（注册表项或快捷方式），
脚本会拒绝运行，避免把真实安装的卸载入口删掉。

用法：
  powershell -File tools\verify_setup_acceptance.ps1
  powershell -File tools\verify_setup_acceptance.ps1 -Setup dist\RamC-0.68.0-Setup.exe -PreviousSetup dist\RamC-0.67.0-Setup.exe -NoPause
#>
param(
    [string]$Setup = "",
    [string]$PreviousSetup = "",
    [switch]$TestEnterprisePolicyDir,
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'

# 模块路径自愈：在 IDE / conda / 沙箱等环境里启动时，PSModulePath 可能被指到
# PowerShell 7 的模块目录；Windows PowerShell 5.1 命中那些目录会加载失败，表现为
# 「Get-FileHash 无法识别」。把系统模块目录提到最前面并显式导入 Utility。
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
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RamC'
$startLnk = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\RamC.lnk'
$desktopLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'RamC.lnk'

function Test-Interactive {
    return -not $NoPause -and $Host.Name -eq 'ConsoleHost'
}

function Fail([string]$message) {
    Write-Host ""
    Write-Host "FAIL：$message" -ForegroundColor Red
    exit 1
}

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Setup([string]$installDir, [string]$logPath, [switch]$Desktop, [string[]]$Extra = @()) {
    $args = @('--silent', '--dir', "`"$installDir`"", '--log', "`"$logPath`"") + $Extra
    if ($Desktop) { $args += '--desktop' }
    $proc = Start-Process -FilePath $Setup -ArgumentList $args -Wait -PassThru
    return $proc.ExitCode
}

function Read-Log([string]$path) {
    if (Test-Path -LiteralPath $path) { return (Get-Content -LiteralPath $path -Raw -Encoding UTF8).Trim() }
    return '(无日志)'
}

function Get-PathDiag([string]$path) {
    $parts = @()
    $cur = $path
    while ($cur) {
        $item = Get-Item -LiteralPath $cur -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) { $parts += "$cur=<missing>" }
        else { $parts += "$cur [$($item.Attributes)]" }
        $parent = Split-Path -Parent $cur
        if (-not $parent -or $parent -eq $cur) { break }
        $cur = $parent
    }
    return ($parts -join ' <- ')
}

function Get-AppVersion([string]$exePath) {
    $text = & $exePath --version 2>&1 | Out-String
    if ($text -match 'RamC\s+(beta[0-9]+(?:\.[0-9]+)+)') { return $Matches[1] }
    if ($text -match 'RamC\s+([0-9]+(?:\.[0-9]+)+)') { return $Matches[1] }
    return $text.Trim()
}

function Get-ExpectedSetupVersion([string]$setupPath) {
    $name = [IO.Path]::GetFileName($setupPath)
    if ($name -match 'RamC-(beta[0-9]+(?:\.[0-9]+)+)-Setup\.exe$') { return $Matches[1] }
    if ($name -match 'RamC-([0-9]+(?:\.[0-9]+)+)-Setup\.exe$') { return $Matches[1] }
    return ""
}

function Assert-PolicyDirSecure([string]$dir) {
    $acl = Get-Acl -LiteralPath $dir
    $owner = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    if (@('S-1-5-18', 'S-1-5-32-544') -notcontains $owner) {
        throw "策略目录属主不是 Administrators/SYSTEM：$owner"
    }
    $trustedWrite = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
    $writeBits = 2 -bor 4 -bor 16 -bor 64 -bor 256 -bor 65536 -bor 262144 -bor 524288 -bor 33554432 -bor 268435456 -bor 1073741824
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow) { continue }
        $sid = ""
        try { $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }
        catch { $sid = $rule.IdentityReference.Value }
        if ($trustedWrite -contains $sid) { continue }
        if ((([int]$rule.FileSystemRights) -band $writeBits) -ne 0) {
            throw "策略目录 ACL 仍允许非管理员主体写入（$sid）"
        }
    }
}

if (-not $Setup) {
    $candidate = Get-ChildItem -LiteralPath (Join-Path $root 'dist') -Filter '*-Setup.exe' |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $candidate) { Fail "dist 下找不到 *-Setup.exe，请先运行 tools\build_setup.py" }
    $Setup = $candidate.FullName
}
$Setup = (Resolve-Path -LiteralPath $Setup).Path
if ($PreviousSetup) {
    $PreviousSetup = (Resolve-Path -LiteralPath $PreviousSetup).Path
    if ($PreviousSetup -ieq $Setup) { Fail "-PreviousSetup 不能与 -Setup 相同" }
}
$expectedVersion = Get-ExpectedSetupVersion $Setup

Write-Host "RamC 安装器验收" -ForegroundColor Cyan
Write-Host "安装器：$Setup"
if ($PreviousSetup) { Write-Host "旧版本安装器：$PreviousSetup" }

if ((Test-Path $key) -or (Test-Path $startLnk) -or (Test-Path $desktopLnk)) {
    Fail "检测到本机已有安装痕迹（注册表项或快捷方式）。请先卸载真实安装，或手动确认后再跑。"
}

$sandbox = Join-Path $env:TEMP ("ramc_accept_{0}" -f (Get-Date -Format 'HHmmss'))
$installDir = Join-Path $sandbox 'RamC'
$log = Join-Path $sandbox 'setup.log'
$crashLog = Join-Path $env:LOCALAPPDATA 'RamC\setup-crash.log'
$crashLogExisted = Test-Path -LiteralPath $crashLog
New-Item -ItemType Directory -Path $sandbox -Force | Out-Null
$locked = $null
$exitCode = 1
$policyDir = Join-Path $env:ProgramData 'RamC'
$policyDirCreated = $false
$probePath = Join-Path $env:LOCALAPPDATA 'RamC\acceptance_probe.txt'
$probeDirExisted = Test-Path -LiteralPath (Split-Path -Parent $probePath)
$probeExisted = Test-Path -LiteralPath $probePath
$probeBytes = $null
if ($probeExisted) { $probeBytes = [IO.File]::ReadAllBytes($probePath) }

try {
    Write-Host "`n[1/6] 静默安装（含快捷方式与卸载项）"
    $firstSetup = if ($PreviousSetup) { $PreviousSetup } else { $Setup }
    $savedSetup = $Setup
    $Setup = $firstSetup
    $code = Invoke-Setup $installDir $log -Desktop
    $Setup = $savedSetup
    if ($code -ne 0) {
        $logText = Read-Log $log
        if (-not $crashLogExisted -and (Test-Path -LiteralPath $crashLog)) {
            $crashText = (Get-Content -LiteralPath $crashLog -Raw -Encoding UTF8).Trim()
            $logText = "$logText；崩溃兜底日志：$crashText"
        }
        Fail "安装退出码 $code：$logText`n路径诊断：$(Get-PathDiag $installDir)"
    }
    $exe = Join-Path $installDir 'RamC.exe'
    if (-not (Test-Path -LiteralPath $exe)) { Fail "安装后找不到 $exe" }
    if (-not (Test-Path -LiteralPath $key)) { Fail "没有写入 HKCU 卸载项" }
    if (-not (Test-Path -LiteralPath $startLnk)) { Fail "没有创建开始菜单快捷方式" }
    if (-not (Test-Path -LiteralPath $desktopLnk)) { Fail "没有创建桌面快捷方式" }
    $props = Get-ItemProperty -LiteralPath $key
    if ($props.DisplayName -ne 'RamC') { Fail "卸载项 DisplayName 不对：$($props.DisplayName)" }
    if (-not $props.UninstallString) { Fail "卸载项缺少 UninstallString" }
    $version = Get-AppVersion $exe
    if ($version -notmatch '^(?:beta)?[0-9]') { Fail "装出的程序 --version 异常：$version" }
    Write-Host ("  版本：{0}" -f $version)
    Write-Host "  OK：exe / 快捷方式 / 注册表都在"

    if ($PreviousSetup) {
        $oldVersion = $version
        $oldHash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
        Write-Host "`n[2/6] 从 $oldVersion 静默升级到当前版本"
        $code = Invoke-Setup $installDir $log
        if ($code -ne 0) { Fail "升级退出码 $code：$(Read-Log $log)" }
        $newVersion = Get-AppVersion $exe
        if ($newVersion -eq $oldVersion) { Fail "升级后版本未变化：$newVersion" }
        if ($expectedVersion -and $newVersion -ne $expectedVersion) {
            Fail "升级后版本 $newVersion 与 Setup 版本 $expectedVersion 不一致"
        }
        $newHash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
        if ($newHash -eq $oldHash) { Fail "升级后 exe 哈希未变化，仍是旧版本文件" }
        $props = Get-ItemProperty -LiteralPath $key
        if ($props.DisplayVersion -ne $newVersion) {
            Fail "升级后卸载项 DisplayVersion=$($props.DisplayVersion)，应为 $newVersion"
        }
        if (-not (Test-Path -LiteralPath $startLnk)) { Fail "升级后开始菜单快捷方式丢失" }
        Write-Host "  OK：$oldVersion -> $newVersion，卸载项与快捷方式已更新"
    } else {
        Write-Host "`n[2/6] 未提供 -PreviousSetup，跳过旧版升级步骤"
    }

    Write-Host "`n[3/6] 同版本覆盖安装同一目录"
    $before = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    $code = Invoke-Setup $installDir $log
    if ($code -ne 0) { Fail "覆盖安装退出码 $code：$(Read-Log $log)" }
    $after = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    if ($before -ne $after) { Fail "覆盖安装后 exe 哈希变化，载荷不一致" }
    Write-Host "  OK：退出码 0，exe 哈希未变"

    Write-Host "`n[4/6] 目标 exe 被占用时安装应失败"
    $locked = [System.IO.File]::Open($exe, 'Open', 'Read', 'None')
    $code = Invoke-Setup $installDir $log
    $locked.Dispose()
    $locked = $null
    $message = Read-Log $log
    if ($code -eq 0) { Fail "文件被占用时安装仍然成功，原子替换没有生效" }
    if ($message -notmatch '正在运行') { Fail "失败信息没有说明「正在运行」：$message" }
    if (-not (Test-Path -LiteralPath $exe)) { Fail "失败后旧 exe 丢失" }
    $afterFail = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    if ($afterFail -ne $before) { Fail "失败后旧 exe 被改写" }
    if (Test-Path -LiteralPath (Join-Path $installDir 'RamC.exe.new')) { Fail "失败后残留 .new 临时文件" }
    Write-Host "  OK：退出码 $code，旧 exe 完好，提示可读"

    Write-Host "`n[5/6] 策略目录预建（--prepare-policy-dir）"
    if ($TestEnterprisePolicyDir) {
        if (-not (Test-Admin)) {
            Write-Host "  SKIP：当前不是管理员，无法实测 ProgramData 策略目录加固（已做单元桩校验）" -ForegroundColor Yellow
        } else {
            if (-not (Test-Path -LiteralPath $policyDir)) { $policyDirCreated = $true }
            $policyLog = Join-Path $sandbox 'policy_dir.log'
            $code = Invoke-Setup $installDir $policyLog -Extra @('--prepare-policy-dir', '--no-shortcuts', '--no-registry')
            if ($code -ne 0) { Fail "预建策略目录退出码 $code：$(Read-Log $policyLog)" }
            if (-not (Test-Path -LiteralPath $policyDir -PathType Container)) { Fail "策略目录未创建：$policyDir" }
            try { Assert-PolicyDirSecure $policyDir }
            catch { Fail $_.Exception.Message }
            Write-Host "  OK：$policyDir 存在，属主 Administrators/SYSTEM，普通用户无可写权限"
        }
    } else {
        Write-Host "  未指定 -TestEnterprisePolicyDir，跳过"
    }

    Write-Host "`n[6/6] 执行生成的卸载脚本"
    $probeDir = Split-Path -Parent $probePath
    if (-not (Test-Path -LiteralPath $probeDir)) { New-Item -ItemType Directory -Path $probeDir -Force | Out-Null }
    [IO.File]::WriteAllText($probePath, "acceptance-probe", (New-Object System.Text.UTF8Encoding($false)))
    & $trustedPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $installDir 'uninstall.ps1') | Out-Null
    $deadline = (Get-Date).AddSeconds(20)
    while ((Test-Path -LiteralPath $installDir) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    if (Test-Path -LiteralPath $installDir) { Fail "卸载后目录仍在：$installDir" }
    if (Test-Path -LiteralPath $key) { Fail "卸载后注册表项仍在" }
    if (Test-Path -LiteralPath $startLnk) { Fail "卸载后开始菜单快捷方式仍在" }
    if (Test-Path -LiteralPath $desktopLnk) { Fail "卸载后桌面快捷方式仍在" }
    if (Test-Path -LiteralPath (Join-Path $installDir 'RamC.exe.new')) { Fail "卸载后残留 .new 文件" }
    if (-not (Test-Path -LiteralPath $probePath)) { Fail "默认卸载错误删除了用户配置 / 探针文件" }
    Write-Host "  OK：目录 / 快捷方式 / 注册表全部清除；用户配置与历史按设计保留"

    Write-Host "`nPASS：安装器端到端验收通过。" -ForegroundColor Green
    $exitCode = 0
} finally {
    if ($locked) { $locked.Dispose() }
    if (Test-Path -LiteralPath (Join-Path $installDir 'uninstall.ps1')) {
        & $trustedPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $installDir 'uninstall.ps1') | Out-Null
    }
    if (Test-Path -LiteralPath $installDir) {
        Get-Process -Name 'RamC' -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -like "$installDir*" } | Stop-Process -Force
        Remove-Item -LiteralPath $installDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $key) { Remove-Item -LiteralPath $key -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $startLnk -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $desktopLnk -Force -ErrorAction SilentlyContinue
    if ($probeExisted) {
        if ($null -ne $probeBytes) { [IO.File]::WriteAllBytes($probePath, $probeBytes) }
    } elseif (Test-Path -LiteralPath $probePath) {
        Remove-Item -LiteralPath $probePath -Force -ErrorAction SilentlyContinue
    }
    if (-not $crashLogExisted -and (Test-Path -LiteralPath $crashLog)) {
        Remove-Item -LiteralPath $crashLog -Force -ErrorAction SilentlyContinue
        $crashDir = Split-Path -Parent $crashLog
        if ((Test-Path -LiteralPath $crashDir) -and -not (Get-ChildItem -LiteralPath $crashDir -Force -ErrorAction SilentlyContinue)) {
            Remove-Item -LiteralPath $crashDir -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not $probeDirExisted -and (Test-Path -LiteralPath (Split-Path -Parent $probePath))) {
        $probeParent = Split-Path -Parent $probePath
        if (-not (Get-ChildItem -LiteralPath $probeParent -Force -ErrorAction SilentlyContinue)) {
            Remove-Item -LiteralPath $probeParent -Force -ErrorAction SilentlyContinue
        }
    }
    if ($policyDirCreated -and (Test-Path -LiteralPath $policyDir)) {
        if (-not (Get-ChildItem -LiteralPath $policyDir -Force -ErrorAction SilentlyContinue)) {
            Remove-Item -LiteralPath $policyDir -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $sandbox -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Interactive) { Read-Host "按回车关闭" | Out-Null }
}
exit $exitCode