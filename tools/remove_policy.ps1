#Requires -Version 5.1
# 兼容入口：移除机器级 RamC 企业策略（等价于 deploy_policy.ps1 -Remove）。
param([switch]$WhatIf)
if ($WhatIf) {
    Write-Host "将删除：$env:ProgramData\RamC\policy.json（需管理员）"
    exit 0
}
& (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'deploy_policy.ps1') -Remove
exit $LASTEXITCODE