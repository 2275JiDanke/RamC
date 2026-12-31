#Requires -Version 5.1
<#
.SYNOPSIS
部署、移除或校验 RamC 企业策略（policy.json），可选安装组策略 ADMX/ADML 模板。

.DESCRIPTION
机器级策略文件默认放在 Known Folder CommonApplicationData\RamC\policy.json，
优先级高于用户 config.json，应用内与命令行无法覆盖受管键。写入需要管理员权限。

安全模型（AP133）：
- 目标根目录只从 Known Folder 读取，不信任 %ProgramData% / %WINDIR% 环境变量；
- 源文件一次性读入内存，校验、签名核对与落盘都使用同一份内存字节；
- 源路径与目标路径逐级拒绝重解析点，目标目录/文件校验管理员属主与 ACL；
- 写入采用管理员目录内的临时文件 + 原子替换，失败时清理临时文件；
- 配置了机器信任表时，策略必须携带有效签名且公钥在信任表内；部署信任表时
  也会先核对已有/本次部署的策略，避免把自己锁在策略之外。

.PARAMETER Source
要部署的策略 JSON 路径（可由 RamC --export-policy-template 导出后编辑）。

.PARAMETER Remove
删除已部署的机器级策略文件，不改注册表 GPO 值。

.PARAMETER Validate
只校验 -Source（或当前机器级策略）文件结构与签名，不写入。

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

$MaxPolicyBytes = 262144
$MutableWriteBits = 2 -bor 4 -bor 16 -bor 64 -bor 256 -bor 65536 -bor 262144 -bor 524288 -bor 33554432 -bor 268435456 -bor 1073741824
$TrustedWriteSids = @(
    'S-1-5-18',
    'S-1-5-32-544',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
)

function Get-CommonApplicationDataDir {
    $dir = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
    if (-not $dir) { throw "无法获取 Known Folder CommonApplicationData" }
    return [IO.Path]::GetFullPath($dir)
}

function Get-WindowsDir {
    $dir = [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
    if (-not $dir) { throw "无法获取 Known Folder Windows" }
    return [IO.Path]::GetFullPath($dir)
}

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

function Assert-NoReparseChain([string]$Path, [string]$Label) {
    if (-not $Path) { throw "缺少路径：$Label" }
    $full = [IO.Path]::GetFullPath($Path)
    $root = [IO.Path]::GetPathRoot($full)
    if (-not $root) { throw "$Label 不是绝对本地路径：$Path" }
    $current = $root
    $relative = $full.Substring($root.Length)
    foreach ($part in ($relative -split '[\\/]' | Where-Object { $_ })) {
        $current = Join-Path $current $part
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($null -eq $item) { continue }
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "$Label 路径包含符号链接 / 重解析点，已拒绝：$current"
        }
    }
}

function Get-PathOwnerSid([string]$Path) {
    try {
        $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
    } catch {
        throw "无法读取路径 ACL：$Path（$($_.Exception.Message)）"
    }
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

function Assert-SafeExistingPath([string]$Path, [string]$Label, [switch]$Directory) {
    Assert-NoReparseChain $Path $Label
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $false }
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "$Label 是符号链接 / 重解析点，已拒绝：$Path"
    }
    if ($Directory -and -not $item.PSIsContainer) {
        throw "$Label 路径不是目录：$Path"
    }
    if (-not $Directory -and $item.PSIsContainer) {
        throw "$Label 路径不是普通文件：$Path"
    }
    Assert-TrustedOwner $Path
    if ($Directory) {
        Assert-NoUserWriteAcl $Path
    } else {
        Assert-NoUserWriteAcl $Path
    }
    return $true
}

function Resolve-TrustedSysTool([string]$Name) {
    # 只从 System32 解析，不按 PATH / 当前目录查找，避免被同名程序替换
    $sysDir = [Environment]::SystemDirectory
    if (-not $sysDir) { throw "无法获取 Windows 系统目录" }
    Assert-NoReparseChain $sysDir "系统目录"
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
    try {
        $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
    } catch {
        throw "无法读取路径 ACL：$Path（$($_.Exception.Message)）"
    }
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow) { continue }
        $sid = ""
        try {
            $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            $sid = $rule.IdentityReference.Value
        }
        if ($TrustedWriteSids -contains $sid) { continue }
        if ((([int]$rule.FileSystemRights) -band $MutableWriteBits) -ne 0) {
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

function Read-PlainBytes([string]$Path, [string]$Label, [int]$MaxBytes) {
    $full = [IO.Path]::GetFullPath($Path)
    Assert-NoReparseChain $full $Label
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        throw "$Label 不存在：$full"
    }
    $item = Get-Item -LiteralPath $full -Force -ErrorAction Stop
    if ($item.PSIsContainer -or (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)) {
        throw "$Label 不是普通文件或其链接：$full"
    }
    if ($item.Length -gt $MaxBytes) {
        throw "$Label 超过 $($MaxBytes / 1024) KB 上限，已拒绝：$full"
    }
    $stream = [IO.File]::Open($full, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $buffer = New-Object byte[] ([int]($MaxBytes + 1))
        $total = 0
        while ($true) {
            $n = $stream.Read($buffer, $total, $MaxBytes + 1 - $total)
            if ($n -le 0) { break }
            $total += $n
            if ($total -gt $MaxBytes) { throw "$Label 超过 $($MaxBytes / 1024) KB 上限，已拒绝：$full" }
        }
        $out = New-Object byte[] $total
        if ($total -gt 0) { [Array]::Copy($buffer, $out, $total) }
        return ,$out
    } finally {
        $stream.Dispose()
    }
}

function ConvertFrom-Utf8Bytes([byte[]]$Bytes, [string]$Label) {
    try {
        $encoding = New-Object System.Text.UTF8Encoding($false, $true)
        return $encoding.GetString($Bytes)
    } catch {
        throw "$Label 不是合法 UTF-8：$($_.Exception.Message)"
    }
}

function Test-PolicyBytes([byte[]]$Bytes, [string]$PathForMessage) {
    $raw = ConvertFrom-Utf8Bytes $Bytes "策略文件"
    if ($raw.Length -gt $MaxPolicyBytes) {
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
    if (-not (($doc.version -is [int]) -or ($doc.version -is [long])) -or $doc.version -ne 1) {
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
    Write-Host "策略文件结构校验通过：$PathForMessage（组织：$($doc.organization)；生效项 $count 个）"
    return $doc
}

function Test-TrustBytes([byte[]]$Bytes, [string]$PathForMessage) {
    $raw = ConvertFrom-Utf8Bytes $Bytes "策略信任表"
    if ($raw.Length -gt $MaxPolicyBytes) {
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
    Write-Host "策略信任表结构校验通过：$PathForMessage（公钥 $($doc.keys.Count) 个）"
    return $doc
}

function Get-HexToBytes([string]$Hex) {
    $text = ($Hex + '').Trim()
    if (-not $text -or $text -notmatch '^[0-9a-fA-F]+$' -or ($text.Length % 2) -ne 0) {
        throw "RSA 公钥参数不是合法十六进制"
    }
    $out = New-Object byte[] ($text.Length / 2)
    for ($i = 0; $i -lt $out.Length; $i++) {
        $out[$i] = [Convert]::ToByte($text.Substring($i * 2, 2), 16)
    }
    return ,$out
}

function ConvertTo-PyJsonValue($Value, [System.Text.StringBuilder]$Builder) {
    if ($null -eq $Value) { [void]$Builder.Append('null'); return }
    if ($Value -is [bool]) { [void]$Builder.Append($(if ($Value) { 'true' } else { 'false' })); return }
    if ($Value -is [string]) {
        [void]$Builder.Append('"')
        foreach ($ch in $Value.ToCharArray()) {
            $code = [int]$ch
            switch ($ch) {
                '"' { [void]$Builder.Append('\"') }
                '\' { [void]$Builder.Append('\\') }
                "`b" { [void]$Builder.Append('\b') }
                "`f" { [void]$Builder.Append('\f') }
                "`n" { [void]$Builder.Append('\n') }
                "`r" { [void]$Builder.Append('\r') }
                "`t" { [void]$Builder.Append('\t') }
                default {
                    if ($code -lt 32) { [void]$Builder.Append(('\u{0:x4}' -f $code)) }
                    else { [void]$Builder.Append($ch) }
                }
            }
        }
        [void]$Builder.Append('"')
        return
    }
    if ($Value -is [int] -or $Value -is [long] -or $Value -is [int16] -or $Value -is [byte]) {
        [void]$Builder.Append(([string]([long]$Value))); return
    }
    if ($Value -is [double] -or $Value -is [single] -or $Value -is [decimal]) {
        [void]$Builder.Append(([double]$Value).ToString('R', [Globalization.CultureInfo]::InvariantCulture)); return
    }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        [void]$Builder.Append('{')
        $names = @($Value.PSObject.Properties | ForEach-Object { $_.Name } | Sort-Object -CaseSensitive)
        $first = $true
        foreach ($name in $names) {
            if (-not $first) { [void]$Builder.Append(',') }
            $first = $false
            ConvertTo-PyJsonValue $name $Builder
            [void]$Builder.Append(':')
            ConvertTo-PyJsonValue $Value.PSObject.Properties[$name].Value $Builder
        }
        [void]$Builder.Append('}')
        return
    }
    if ($Value -is [System.Collections.IEnumerable]) {
        [void]$Builder.Append('[')
        $first = $true
        foreach ($item in $Value) {
            if (-not $first) { [void]$Builder.Append(',') }
            $first = $false
            ConvertTo-PyJsonValue $item $Builder
        }
        [void]$Builder.Append(']')
        return
    }
    throw "无法规范化 JSON 值类型：$($Value.GetType().FullName)"
}

function Get-PolicyKeyInfo($SigKey) {
    if ($null -eq $SigKey -or $SigKey -isnot [System.Management.Automation.PSCustomObject]) {
        throw "signature.public_key 必须是对象"
    }
    $nText = (($SigKey.n + '') -replace '^0+', '').ToLowerInvariant()
    $eText = (($SigKey.e + '') -replace '^0+', '').ToLowerInvariant()
    if (-not $nText -or -not $eText -or $nText.Length -gt 2048 -or $eText.Length -gt 16) {
        throw "signature.public_key 的 n/e 长度不合法"
    }
    if ($nText -notmatch '^[0-9a-f]+$' -or $eText -notmatch '^[0-9a-f]+$') {
        throw "signature.public_key 的 n/e 必须是十六进制"
    }
    $bytes = [Text.Encoding]::ASCII.GetBytes("${nText}:${eText}")
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($bytes)
        $keyId = (($hash | ForEach-Object { $_.ToString('x2') }) -join '').Substring(0, 16)
    } finally { $sha.Dispose() }
    return [pscustomobject]@{ KeyId = $keyId; N = $nText; E = $eText }
}

function Test-RsaSignature([byte[]]$Message, [byte[]]$Signature, [string]$NHex, [string]$EHex) {
    $nHexPadded = if ($NHex.Length % 2 -eq 1) { '0' + $NHex } else { $NHex }
    $eHexPadded = if ($EHex.Length % 2 -eq 1) { '0' + $EHex } else { $EHex }
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
    try {
        $rsa.PersistKeyInCsp = $false
        $params = New-Object System.Security.Cryptography.RSAParameters
        $params.Modulus = Get-HexToBytes $nHexPadded
        $params.Exponent = Get-HexToBytes $eHexPadded
        $rsa.ImportParameters($params)
        return $rsa.VerifyData(
            $Message,
            $Signature,
            [Security.Cryptography.HashAlgorithmName]::SHA256,
            [Security.Cryptography.RSASignaturePadding]::Pkcs1
        )
    } catch {
        return $false
    } finally {
        $rsa.Dispose()
    }
}

function Get-TrustKeyIds($TrustDoc) {
    $ids = @()
    if ($null -eq $TrustDoc) { return $ids }
    foreach ($entry in @($TrustDoc.keys)) {
        if ($null -eq $entry -or $entry -isnot [System.Management.Automation.PSCustomObject]) {
            throw "信任表 keys 条目必须是对象"
        }
        $rawKey = if ($entry.PSObject.Properties['public_key'] -and $null -ne $entry.public_key) { $entry.public_key } else { $entry }
        $info = Get-PolicyKeyInfo $rawKey
        if ($entry.PSObject.Properties['key_id'] -and $entry.key_id) {
            if ([string]$entry.key_id -cne $info.KeyId) {
                throw "信任表条目的 key_id 与公钥指纹不一致：$($entry.key_id)"
            }
        }
        $ids += $info.KeyId
    }
    return $ids
}

function Assert-PolicyMatchesTrust($PolicyDoc, $TrustDoc) {
    $trustIds = @(Get-TrustKeyIds $TrustDoc)
    $hasSig = $PolicyDoc.PSObject.Properties['signature'] -and $null -ne $PolicyDoc.signature
    if ($trustIds.Count -gt 0) {
        if (-not $hasSig) {
            throw "机器信任表已配置，但策略文件未签名；已拒绝部署"
        }
        if ([string]$PolicyDoc.signature.algorithm -cne 'RSA-SHA256') {
            throw "不支持的策略签名算法：$($PolicyDoc.signature.algorithm)"
        }
        $info = Get-PolicyKeyInfo $PolicyDoc.signature.public_key
        if ([string]$PolicyDoc.signature.key_id -cne $info.KeyId) {
            throw "signature.key_id 与公钥指纹不一致"
        }
        if ($trustIds -notcontains $info.KeyId) {
            throw "策略签名公钥不在机器信任表中（key_id=$($info.KeyId)）；已拒绝部署"
        }
        $sigBytes = $null
        try {
            $sigBytes = [Convert]::FromBase64String([string]$PolicyDoc.signature.value)
        } catch {
            throw "策略签名不是合法 base64"
        }
        # 规范化字节：剔除 signature，键按 Ordinal 排序，紧凑 UTF-8
        $sb = New-Object System.Text.StringBuilder
        [void]$sb.Append('{')
        $names = @($PolicyDoc.PSObject.Properties | Where-Object { $_.Name -cne 'signature' } | ForEach-Object { $_.Name } | Sort-Object -CaseSensitive)
        $first = $true
        foreach ($name in $names) {
            if (-not $first) { [void]$sb.Append(',') }
            $first = $false
            ConvertTo-PyJsonValue $name $sb
            [void]$sb.Append(':')
            ConvertTo-PyJsonValue $PolicyDoc.PSObject.Properties[$name].Value $sb
        }
        [void]$sb.Append('}')
        $canonical = [Text.UTF8Encoding]::new($false).GetBytes($sb.ToString())
        if (-not (Test-RsaSignature $canonical $sigBytes $info.N $info.E)) {
            throw "策略 RSA 签名校验失败（策略可能被篡改或私钥不匹配）"
        }
        Write-Host "策略签名有效且匹配机器信任表（key_id=$($info.KeyId)）"
        return
    }
    if ($hasSig) {
        throw "策略带有签名，但机器信任表不存在或为空；RamC 会拒绝该策略，已停止部署（请同时用 -TrustKey 部署信任表）"
    }
    Write-Host "注意：当前未配置机器信任表，策略未签名（兼容模式）。"
}

function Get-FileSha256([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return (($sha.ComputeHash($Bytes) | ForEach-Object { $_.ToString('x2') }) -join '')
    } finally { $sha.Dispose() }
}

function Prepare-PolicyDir([string]$Dir) {
    Assert-NoReparseChain $Dir "策略目录"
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
        # 父目录也必须是受信目录
        Assert-TrustedOwner (Split-Path -Parent $Dir)
        New-Item -ItemType Directory -Path $Dir -ErrorAction Stop | Out-Null
        Set-AdminOwner $Dir
    }
    Assert-SafeExistingPath $Dir "策略目录" -Directory | Out-Null
    Set-AdminOnlyAcl $Dir $true
}

function Publish-AdminBytes([string]$Dir, [string]$TargetPath, [byte[]]$Bytes, [string]$Label) {
    Assert-SafeExistingPath $Dir "目标目录" -Directory | Out-Null
    $existing = Get-Item -LiteralPath $TargetPath -Force -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        Assert-SafeExistingPath $TargetPath $Label | Out-Null
    }
    $leaf = Split-Path -Leaf $TargetPath
    $temp = Join-Path $Dir ($leaf + ".tmp." + [Guid]::NewGuid().ToString('N'))
    $backup = Join-Path $Dir ($leaf + ".bak." + [Guid]::NewGuid().ToString('N'))
    $published = $false
    try {
        $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $stream.Write($Bytes, 0, $Bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        Set-AdminOwner $temp
        Set-AdminOnlyAcl $temp $false
        if (Test-Path -LiteralPath $TargetPath) {
            [IO.File]::Replace($temp, $TargetPath, $backup, $true)
            $published = $true
            if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue }
        } else {
            [IO.File]::Move($temp, $TargetPath)
            $published = $true
        }
        Assert-SafeExistingPath $TargetPath $Label | Out-Null
        $check = Read-PlainBytes $TargetPath $Label $MaxPolicyBytes
        if ((Get-FileSha256 $check) -ne (Get-FileSha256 $Bytes)) {
            throw "$Label 落盘后哈希复核失败：$TargetPath"
        }
    } finally {
        if (Test-Path -LiteralPath $temp) {
            Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
        }
        if (Test-Path -LiteralPath $backup) {
            Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
        }
    }
}

function Read-ExistingMachinePolicy([string]$Path, [string]$Label) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $null }
    Assert-SafeExistingPath $Path $Label | Out-Null
    return Read-PlainBytes $Path $Label $MaxPolicyBytes
}

$programData = Get-CommonApplicationDataDir
$AppFolder = 'RamC'
$TargetDir = Join-Path $programData $AppFolder
$Target = Join-Path $TargetDir 'policy.json'
$TrustTarget = Join-Path $TargetDir 'policy_trust.json'

if ($Remove) {
    Assert-Admin "删除 $Target"
    Assert-NoReparseChain $TargetDir "策略目录"
    $dirItem = Get-Item -LiteralPath $TargetDir -Force -ErrorAction SilentlyContinue
    if ($null -ne $dirItem) {
        Assert-SafeExistingPath $TargetDir "策略目录" -Directory | Out-Null
    }
    $targetItem = Get-Item -LiteralPath $Target -Force -ErrorAction SilentlyContinue
    if ($null -ne $targetItem) {
        Assert-SafeExistingPath $Target "策略文件" | Out-Null
        Remove-Item -LiteralPath $Target -Force
        Write-Host "已移除企业策略：$Target"
    } else {
        Write-Host "未发现已部署的企业策略：$Target"
    }
    exit 0
}

if ($InstallAdmx) {
    $windowsDir = Get-WindowsDir
    $policyDefs = Join-Path $windowsDir 'PolicyDefinitions'
    Assert-Admin "安装 ADMX/ADML 到 $policyDefs"
    Assert-SafeExistingPath $policyDefs "PolicyDefinitions" -Directory | Out-Null
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
    $repoRoot = Split-Path -Parent $scriptDir
    $admxRoot = Join-Path $repoRoot 'installer\admx'
    Assert-NoReparseChain $admxRoot "ADMX 源目录"
    $MaxAdmxBytes = 4 * 1024 * 1024
    $admxBytes = Read-PlainBytes (Join-Path $admxRoot 'RamC.admx') "ADMX 源文件" $MaxAdmxBytes
    Publish-AdminBytes $policyDefs (Join-Path $policyDefs 'RamC.admx') $admxBytes "ADMX 模板"
    foreach ($lang in @('zh-CN', 'en-US')) {
        $srcAdml = Join-Path $admxRoot "$lang\RamC.adml"
        if (Test-Path -LiteralPath $srcAdml -PathType Leaf) {
            $admlBytes = Read-PlainBytes $srcAdml "ADML 源文件" $MaxAdmxBytes
            $dstDir = Join-Path $policyDefs $lang
            if (-not (Test-Path -LiteralPath $dstDir)) {
                Assert-TrustedOwner $policyDefs
                New-Item -ItemType Directory -Path $dstDir -ErrorAction Stop | Out-Null
                Set-AdminOwner $dstDir
            }
            Assert-SafeExistingPath $dstDir "ADML 目标目录" -Directory | Out-Null
            Set-AdminOnlyAcl $dstDir $true
            Publish-AdminBytes $dstDir (Join-Path $dstDir 'RamC.adml') $admlBytes "ADML 模板"
        }
    }
    Write-Host "已安装组策略模板到 $policyDefs（打开 gpedit.msc → 计算机配置 → 管理模板 → RamC）"
    exit 0
}

if ($Validate) {
    $path = if ($Source) { $Source } else { $Target }
    try {
        $bytes = Read-PlainBytes $path "策略文件" $MaxPolicyBytes
        $doc = Test-PolicyBytes $bytes $path
        # 校验时只检查当前机器信任表或同目录显式信任表；不写入
        $trustDoc = $null
        if (Test-Path -LiteralPath $TrustTarget -PathType Leaf) {
            $trustBytes = Read-ExistingMachinePolicy $TrustTarget "策略信任表"
            $trustDoc = Test-TrustBytes $trustBytes $TrustTarget
        } elseif (-not $Source) {
            throw "策略信任表不存在：$TrustTarget"
        }
        if ($trustDoc) { Assert-PolicyMatchesTrust $doc $trustDoc }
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

# 源文件一次性读入内存；后续校验、签名核对、写盘都只用内存字节
$policyBytes = $null
$trustBytes = $null
$doc = $null
$trustDoc = $null
if ($Source) {
    try {
        $policyBytes = Read-PlainBytes $Source "策略文件" $MaxPolicyBytes
        $doc = Test-PolicyBytes $policyBytes $Source
    } catch {
        Write-Error $_.Exception.Message
        exit 4
    }
}
if ($TrustKey) {
    try {
        $trustBytes = Read-PlainBytes $TrustKey "策略信任表" $MaxPolicyBytes
        $trustDoc = Test-TrustBytes $trustBytes $TrustKey
    } catch {
        Write-Error $_.Exception.Message
        exit 4
    }
}

# 计算生效信任表（本次部署优先，否则读取现有机器信任表）
$effectiveTrust = $trustDoc
if (-not $effectiveTrust) {
    $trustItem = Get-Item -LiteralPath $TrustTarget -Force -ErrorAction SilentlyContinue
    if ($null -ne $trustItem) {
        try {
            $existingTrustBytes = Read-ExistingMachinePolicy $TrustTarget "现有策略信任表"
            $effectiveTrust = Test-TrustBytes $existingTrustBytes $TrustTarget
        } catch {
            Write-Error $_.Exception.Message
            exit 4
        }
    }
}
# 先做签名与信任表核对，再动任何文件
try {
    $policyForCheck = $doc
    if (-not $policyForCheck) {
        $existingPolicyBytes = Read-ExistingMachinePolicy $Target "现有策略文件"
        if ($null -ne $existingPolicyBytes) {
            $policyForCheck = Test-PolicyBytes $existingPolicyBytes $Target
        }
    }
    if ($null -ne $policyForCheck) {
        Assert-PolicyMatchesTrust $policyForCheck $effectiveTrust
    } elseif ($TrustKey) {
        throw "部署信任表前必须存在已签名策略，否则策略将无法通过验签"
    }
} catch {
    Write-Error $_.Exception.Message
    exit 4
}

Prepare-PolicyDir $TargetDir
if ($TrustKey) {
    Publish-AdminBytes $TargetDir $TrustTarget $trustBytes "策略信任表"
    Write-Host "策略管理员公钥信任表已部署：$TrustTarget（公钥 $(@($trustDoc.keys).Count) 个）"
}
if (-not $Source) {
    exit 0
}
Publish-AdminBytes $TargetDir $Target $policyBytes "策略文件"
Write-Host "企业策略已部署：$Target（组织：$($doc.organization)；版本：$($doc.revision)；生效项 $(@($doc.settings.PSObject.Properties).Count) 个）"
Write-Host "重启 RamC 后生效；可用 RamC --policy-status 查看，用 --policy-report 导出合规结论。"
exit 0