param(
    [Parameter(Mandatory = $true)][string]$Path,
    [string]$Pfx = "",
    [string]$Thumbprint = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [switch]$VerifyOnly
)
# sign_release.ps1 - 对发布 exe / 安装器做 Authenticode 代码签名（阶段 C5）
# 需要本机已安装 Windows SDK signtool.exe，以及发布者自己的代码签名证书（PFX 或证书存储里的指纹）。
# 本仓库不包含任何证书或密码；没有证书时脚本会明确退出并提示，不会伪造签名。
# 安全说明：PFX 密码只在交互提示中以 SecureString 读取，临时导入当前用户证书存储后
# 用 /sha1 指纹调用 signtool，结束后立即移除临时证书；密码与 PFX 路径不会进入 signtool 命令行。
$ErrorActionPreference = "Stop"

function Test-PlainFile([string]$Candidate) {
    $item = Get-Item -LiteralPath $Candidate -Force -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.PSIsContainer) { return $false }
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { return $false }
    return $true
}

function Resolve-SignTool {
    # 只从固定的 Windows Kits 安装目录解析，绝不按 PATH / 当前目录查找 signtool.exe
    $roots = @()
    if ($env:ProgramFiles -and $env:ProgramFiles.Trim()) {
        $roots += (Join-Path $env:ProgramFiles "Windows Kits\10\bin")
    }
    if (${env:ProgramFiles(x86)} -and ${env:ProgramFiles(x86)}.Trim()) {
        $roots += (Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin")
    }
    foreach ($root in $roots) {
        $rootItem = Get-Item -LiteralPath $root -Force -ErrorAction SilentlyContinue
        if ($null -eq $rootItem -or -not $rootItem.PSIsContainer) { continue }
        if (($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
        $versions = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^10\.0\.\d+\.0$' } |
            Sort-Object Name -Descending
        foreach ($ver in $versions) {
            if (($ver.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
            $x64Dir = Join-Path $ver.FullName "x64"
            $dirItem = Get-Item -LiteralPath $x64Dir -Force -ErrorAction SilentlyContinue
            if ($null -eq $dirItem -or -not $dirItem.PSIsContainer) { continue }
            if (($dirItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
            $candidate = Join-Path $x64Dir "signtool.exe"
            if (Test-PlainFile $candidate) { return $candidate }
        }
    }
    return $null
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$Label) {
    Write-Host "== $Label"
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        Write-Host "失败：$Label 退出码 $LASTEXITCODE"
        exit $LASTEXITCODE
    }
}

$target = (Resolve-Path -LiteralPath $Path -ErrorAction SilentlyContinue)
if (-not $target) {
    Write-Host "参数错误：找不到要签名的文件 $Path"
    exit 1
}
$targetPath = $target.Path
$signtool = Resolve-SignTool
if (-not $signtool) {
    Write-Host "未找到 signtool.exe：请安装 Windows SDK（含 Signing Tools）后再签名。"
    exit 2
}
Write-Host "signtool：$signtool"
if ($VerifyOnly) {
    Invoke-Checked $signtool @("verify", "/pa", "/v", $targetPath) "验证 Authenticode 签名"
    exit 0
}
if (-not $Pfx -and -not $Thumbprint) {
    Write-Host "缺少签名证书：请提供 -Pfx 证书文件（运行时交互输入密码）或 -Thumbprint 证书指纹。"
    Write-Host "说明：项目不内置证书；未签名构建仍是可用构建，但不会被标记为已签名发布。"
    exit 2
}
$importedCert = $null
if ($Pfx) {
    if (-not (Test-Path -LiteralPath $Pfx)) {
        Write-Host "参数错误：找不到 PFX 文件 $Pfx"
        exit 1
    }
    $securePassword = Read-Host -Prompt "请输入 PFX 密码（输入不回显）" -AsSecureString
    try {
        $importedCert = Import-PfxCertificate -FilePath $Pfx -CertStoreLocation "Cert:\CurrentUser\My" -Password $securePassword -ErrorAction Stop
    } catch {
        Write-Host "导入 PFX 失败：$($_.Exception.Message)"
        exit 1
    }
    $effectiveThumbprint = $importedCert.Thumbprint
    if (-not $effectiveThumbprint) {
        Write-Host "导入 PFX 失败：没有得到证书指纹"
        exit 1
    }
    $signArgs = @("sign", "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256", "/sha1", $effectiveThumbprint, $targetPath)
} else {
    $signArgs = @("sign", "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256", "/sha1", $Thumbprint, $targetPath)
}
try {
    Invoke-Checked $signtool $signArgs "签名 $targetPath"
    Invoke-Checked $signtool @("verify", "/pa", "/v", $targetPath) "验证 Authenticode 签名"
} finally {
    if ($importedCert) {
        try {
            Remove-Item -LiteralPath ("Cert:\CurrentUser\My\" + $importedCert.Thumbprint) -Force -ErrorAction Stop
        } catch {
            Write-Host "警告：临时导入的签名证书未能自动移除，请手动从当前用户个人证书存储中删除 $($importedCert.Thumbprint)。"
        }
    }
}
Write-Host "已签名并通过验证：$targetPath"
exit 0