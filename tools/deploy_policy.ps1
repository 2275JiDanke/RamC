#Requires -Version 5.1
<#
.SYNOPSIS
部署、移除或校验 RamC 企业策略（policy.json），可选安装组策略 ADMX/ADML 模板。

.DESCRIPTION
机器级策略文件默认放在 %ProgramData%\RamC\policy.json，优先级高于用户 config.json，
应用内与命令行无法覆盖受管键。写入 ProgramData 需要管理员权限。

.PARAMETER Source
要部署的策略 JSON 路径（可由 RamC --export-policy-template 导出后编辑）。

.PARAMETER Remove
删除已部署的 ProgramData 策略文件，不改注册表 GPO 值。

.PARAMETER Validate
只校验 -Source（或当前 ProgramData 策略）文件结构，不写入。

.PARAMETER TrustKey
同时部署管理员公钥信任表（由 `policy_sign.py trust-key --store policy_trust.json` 生成）。
单用 -TrustKey 时只部署信任表，不要求 -Source。

.PARAMETER InstallAdmx
同时把 installer\admx 下的 ADMX/ADML 复制到本机 PolicyDefinitions（需要管理员）。

.EXAMPLE
.\tools\deploy_policy.ps1 -Source .\installer\policy.example.json
.\tools\deploy_policy.ps1 -Validate -Source .\installer\policy.example.json
.\tools\deploy_policy.ps1 -TrustKey .\policy_trust.json
.\tools\deploy_policy.ps1 -Source .\policy.signed.json -TrustKey .\policy_trust.json
.\tools\deploy_policy.ps1 -Remove
.\tools\deploy_policy.ps1 -InstallAdmx
#>
[CmdletBinding()]
param(
    [string]$Source = "",
    [string]$TrustKey = "",
    [switch]$Remove,
    [switch]$Validate,
    [switch]$InstallAdmx
)

$ErrorActionPreference = 'Stop'
# 无论宿主控制台是 UTF-8 还是 GBK，都输出 UTF-8 供上层工具解析
try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }
$AppFolder = 'RamC'
$TargetDir = Join-Path $env:ProgramData $AppFolder
$Target = Join-Path $TargetDir 'policy.json'
$TrustTarget = Join-Path $TargetDir 'policy_trust.json'

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-Admin([string]$why) {
    if (-not (Test-Admin)) {
        Write-Error "需要管理员权限：$why。请用「以管理员身份运行」的 PowerShell 重新执行。"
        exit 5
    }
}

function Test-IsReparsePoint([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $false }
    return (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Get-PathOwnerSid([string]$Path) {
    $acl = Get-Acl -LiteralPath $Path
    try {
        $sid = $acl.GetOwner([System.Security.Principal.SecurityIdentifier])
        if ($null -ne $sid) { return $sid.Value }
    } catch { }
    try {
        $nt = New-Object System.Security.Principal.NTAccount($acl.Owner)
        return $nt.Translate([System.Security.Principal.SecurityIdentifier]).Value
    } catch {
        throw "无法解析路径属主（$($acl.Owner)）：$Path"
    }
}

function Assert-TrustedOwner([string]$Path) {
    $owner = Get-PathOwnerSid $Path
    $trusted = @('S-1-5-18', 'S-1-5-32-544')
    if ($trusted -notcontains $owner) {
        throw "路径属主不是 Administrators/SYSTEM（$owner），疑似被其他用户预创建，已拒绝：$Path"
    }
}

function Resolve-TrustedSysTool([string]$Name) {
    # 只从 System32 解析，不按 PATH / 当前目录查找，避免被同名程序替换
    $sysDir = [Environment]::SystemDirectory
    if (-not $sysDir) { throw "无法获取 Windows 系统目录" }
    $candidate = Join-Path $sysDir $Name
    $item = Get-Item -LiteralPath $candidate -Force -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.PSIsContainer) {
        throw "受信系统工具不存在：$candidate"
    }
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "受信系统工具是重解析点，已拒绝：$candidate"
    }
    return $candidate
}

function Set-AdminOwner([string]$Path) {
    $icacls = Resolve-TrustedSysTool "icacls.exe"
    & $icacls $Path /setowner '*S-1-5-32-544' | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "设置路径属主为 Administrators 失败（icacls 退出码 $LASTEXITCODE）：$Path"
    }
    Assert-TrustedOwner $Path
}

function Assert-NoUserWriteAcl([string]$Path) {
    $acl = Get-Acl -LiteralPath $Path
    $trustedWrite = @(
        'S-1-5-18',
        'S-1-5-32-544',
        'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
    )
    # FILE_WRITE_DATA / APPEND_DATA / WRITE_EA / DELETE_CHILD / WRITE_ATTRIBUTES /
    # DELETE / WRITE_DAC / WRITE_OWNER / MAXIMUM_ALLOWED / GENERIC_ALL / GENERIC_WRITE
    $writeBits = 2 -bor 4 -bor 16 -bor 64 -bor 256 -bor 65536 -bor 262144 -bor 524288 -bor 33554432 -bor 268435456 -bor 1073741824
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow) { continue }
        $sid = ""
        try {
            $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            $sid = $rule.IdentityReference.Value
        }
        if ($trustedWrite -contains $sid) { continue }
        if ((([int]$rule.FileSystemRights) -band $writeBits) -ne 0) {
            throw "路径 ACL 仍允许非管理员主体写入（$sid）：$Path"
        }
    }
}

function Set-AdminOnlyAcl([string]$Path, [bool]$IsDir) {
    $icacls = Resolve-TrustedSysTool "icacls.exe"
    if ($IsDir) {
        & $icacls $Path /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)R' | Out-Null
    } else {
        & $icacls $Path /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' '*S-1-5-32-545:R' | Out-Null
    }
    if ($LASTEXITCODE -ne 0) {
        throw "收紧 ACL 失败（icacls 退出码 $LASTEXITCODE）：$Path"
    }
    Assert-NoUserWriteAcl $Path
}

function Test-PolicyFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "策略文件不存在：$Path"
    }
    $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
    if ($raw.Length -gt 262144) {
        throw "策略文件超过 256 KB，RamC 会整份忽略"
    }
    try {
        $doc = $raw | ConvertFrom-Json
    } catch {
        throw "JSON 解析失败：$($_.Exception.Message)"
    }
    if ($null -eq $doc -or $doc -isnot [System.Management.Automation.PSCustomObject]) {
        throw "策略文件顶层必须是 JSON 对象"
    }
    if (-not ($doc.schema -is [string]) -or $doc.schema -cne 'ramc/policy') {
        throw "schema 必须为字符串 ramc/policy"
    }
    # PowerShell 的 -eq 会做强转：$true -eq 1、字符串 "1" 都能蒙混过关；
    # 这里按 JSON 值类型严格判断，避免脚本放行而应用整份拒绝。
    if (-not (($doc.version -is [int]) -or ($doc.version -is [long])) -or ($doc.version -ne 1)) {
        throw "version 必须为整数 1"
    }
    if ($null -eq $doc.settings) {
        throw "缺少 settings 对象"
    }
    if ($doc.settings -isnot [System.Management.Automation.PSCustomObject]) {
        throw "settings 必须是 JSON 对象"
    }
    if ($null -ne $doc.PSObject.Properties['revision']) {
        if (-not (($doc.revision -is [int]) -or ($doc.revision -is [long])) -or $doc.revision -lt 1) {
            throw "revision 必须是大于等于 1 的整数"
        }
    }
    if ($null -ne $doc.PSObject.Properties['signature']) {
        if ($null -eq $doc.signature -or $doc.signature -isnot [System.Management.Automation.PSCustomObject]) {
            throw "signature 必须是 JSON 对象"
        }
    }
   $count = @($doc.settings.PSObject.Properties).Count
    Write-Host "策略文件结构校验通过：$Path（组织：$($doc.organization)；生效项 $count 个）"
    return $doc
}

function Test-TrustFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "策略信任表不存在：$Path"
    }
    $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
    if ($raw.Length -gt 262144) {
        throw "策略信任表超过 256 KB，RamC 会拒绝"
    }
    try {
        $doc = $raw | ConvertFrom-Json
    } catch {
        throw "策略信任表 JSON 解析失败：$($_.Exception.Message)"
    }
    if ($null -eq $doc -or $doc -isnot [System.Management.Automation.PSCustomObject]) {
        throw "策略信任表顶层必须是 JSON 对象"
    }
    if (-not ($doc.schema -is [string]) -or $doc.schema -cne 'ramc/policy-trust') {
        throw "信任表 schema 必须为 ramc/policy-trust"
    }
    if (-not (($doc.version -is [int]) -or ($doc.version -is [long])) -or $doc.version -ne 1) {
        throw "信任表 version 必须为整数 1"
    }
    if ($null -eq $doc.keys -or $doc.keys -isnot [System.Array] -or $doc.keys.Count -lt 1) {
        throw "信任表 keys 必须是非空数组"
    }
    Write-Host "策略信任表结构校验通过：$Path（公钥 $($doc.keys.Count) 个）"
    return $doc
}

if ($Remove) {
    Assert-Admin "删除 $Target"
    if (Test-Path -LiteralPath $Target) {
        Remove-Item -LiteralPath $Target -Force
        Write-Host "已移除企业策略：$Target"
    } else {
        Write-Host "未发现已部署的企业策略：$Target"
    }
    exit 0
}

if ($InstallAdmx) {
    Assert-Admin "安装 ADMX/ADML 到 $env:WINDIR\PolicyDefinitions"
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
    $repoRoot = Split-Path -Parent $scriptDir
    $admxRoot = Join-Path $repoRoot 'installer\admx'
    $srcAdmx = Join-Path $admxRoot 'RamC.admx'
    if (-not (Test-Path -LiteralPath $srcAdmx)) {
        Write-Error "找不到 ADMX 源文件：$srcAdmx"
        exit 2
    }
    $policyDefs = Join-Path $env:WINDIR 'PolicyDefinitions'
    Copy-Item -LiteralPath $srcAdmx -Destination (Join-Path $policyDefs 'RamC.admx') -Force
    foreach ($lang in @('zh-CN', 'en-US')) {
        $srcAdml = Join-Path $admxRoot "$lang\RamC.adml"
        if (Test-Path -LiteralPath $srcAdml) {
            $dstDir = Join-Path $policyDefs $lang
            if (-not (Test-Path -LiteralPath $dstDir)) {
                New-Item -ItemType Directory -Path $dstDir | Out-Null
            }
            Copy-Item -LiteralPath $srcAdml -Destination (Join-Path $dstDir 'RamC.adml') -Force
        }
    }
    Write-Host "已安装组策略模板到 $policyDefs（打开 gpedit.msc → 计算机配置 → 管理模板 → RamC）"
    exit 0
}

if ($Validate) {
    $path = if ($Source) { $Source } else { $Target }
    try {
        [void](Test-PolicyFile $path)
    } catch {
        Write-Error $_.Exception.Message
        exit 4
    }
    exit 0
}

if (-not $Source -and -not $TrustKey) {
    Write-Error "请用 -Source 指定要部署的策略文件，或用 -TrustKey 部署信任表，或使用 -Remove / -Validate / -InstallAdmx"
    exit 2
}
if ($Source) {
    Assert-Admin "写入 $Target"
}
if ($TrustKey) {
    Assert-Admin "写入 $TrustTarget"
}
$doc = $null
if ($Source) {
    try {
        $doc = Test-PolicyFile $Source
    } catch {
        Write-Error $_.Exception.Message
        exit 4
    }
}
$trustDoc = $null
if ($TrustKey) {
    try {
        $trustDoc = Test-TrustFile $TrustKey
    } catch {
        Write-Error $_.Exception.Message
        exit 4
    }
}

function Prepare-PolicyDir([string]$Dir) {
    $existing = Get-Item -LiteralPath $Dir -Force -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        if (($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "策略目录是符号链接 / 重解析点，已拒绝：$Dir"
        }
        if (-not $existing.PSIsContainer) {
            throw "策略目录路径不是目录：$Dir"
        }
        # 已存在的目录可能被普通用户预创建：属主不受信任直接中止，绝不接管
        Assert-TrustedOwner $Dir
    } else {
        New-Item -ItemType Directory -Path $Dir -ErrorAction Stop | Out-Null
        Set-AdminOwner $Dir
    }
    if (Test-IsReparsePoint $Dir) {
        throw "策略目录是符号链接 / 重解析点，已拒绝：$Dir"
    }
    Assert-TrustedOwner $Dir
    Set-AdminOnlyAcl $Dir $true
}

Prepare-PolicyDir $TargetDir
if ($TrustKey) {
    $trustTemp = Join-Path $TargetDir ("policy_trust.json.tmp." + [Guid]::NewGuid().ToString('N'))
    $trustMoved = $false
    try {
        Copy-Item -LiteralPath (Resolve-Path -LiteralPath $TrustKey) -Destination $trustTemp -Force
        Set-AdminOwner $trustTemp
        Set-AdminOnlyAcl $trustTemp $false
        $existingTrust = Get-Item -LiteralPath $TrustTarget -Force -ErrorAction SilentlyContinue
        if ($null -ne $existingTrust) {
            if (($existingTrust.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "已有信任表是符号链接 / 重解析点，已拒绝：$TrustTarget"
            }
            if ($existingTrust.PSIsContainer) {
                throw "已有信任表路径不是普通文件：$TrustTarget"
            }
            Assert-TrustedOwner $TrustTarget
        }
        Move-Item -LiteralPath $trustTemp -Destination $TrustTarget -Force
        $trustMoved = $true
        if (Test-IsReparsePoint $TrustTarget) {
            throw "策略信任表是符号链接 / 重解析点，已拒绝：$TrustTarget"
        }
        Assert-TrustedOwner $TrustTarget
        Assert-NoUserWriteAcl $TrustTarget
    } finally {
        if (-not $trustMoved -and (Test-Path -LiteralPath $trustTemp)) {
            Remove-Item -LiteralPath $trustTemp -Force -ErrorAction SilentlyContinue
        }
    }
    Write-Host "策略管理员公钥信任表已部署：$TrustTarget（公钥 $(@($trustDoc.keys).Count) 个）"
}
if (-not $Source) {
    exit 0
}
$temp = Join-Path $TargetDir ("policy.json.tmp." + [Guid]::NewGuid().ToString('N'))
$moved = $false
try {
    Copy-Item -LiteralPath (Resolve-Path -LiteralPath $Source) -Destination $temp -Force
    Set-AdminOwner $temp
    Set-AdminOnlyAcl $temp $false
    $existingTarget = Get-Item -LiteralPath $Target -Force -ErrorAction SilentlyContinue
    if ($null -ne $existingTarget) {
        if (($existingTarget.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "已有策略文件是符号链接 / 重解析点，已拒绝：$Target"
        }
        if ($existingTarget.PSIsContainer) {
            throw "已有策略路径不是普通文件：$Target"
        }
        Assert-TrustedOwner $Target
    }
    Move-Item -LiteralPath $temp -Destination $Target -Force
    $moved = $true
    if (Test-IsReparsePoint $Target) {
        throw "策略文件是符号链接 / 重解析点，已拒绝：$Target"
    }
    Assert-TrustedOwner $Target
    Assert-NoUserWriteAcl $Target
} finally {
    if (-not $moved -and (Test-Path -LiteralPath $temp)) {
        Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "企业策略已部署：$Target（组织：$($doc.organization)；版本：$($doc.revision)；生效项 $(@($doc.settings.PSObject.Properties).Count) 个）"
Write-Host "重启 RamC 后生效；可用 RamC --policy-status 查看，用 --policy-report 导出合规结论。"
exit 0