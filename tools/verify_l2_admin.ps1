<#
verify_l2_admin.ps1 - 用一次真实的 UAC 提权，验证 L2 系统缓存清理确实生效。

为什么单独写脚本：
  L2 走 NtSetSystemInformation，必须有管理员令牌。程序内部无法「静默提权」，
  只能由用户在 UAC 弹窗里点「是」。与其在 GUI 里猜，不如把这一步做成可复现的脚本：
  提权后真的跑一次 --trim --layer l2 --apply --json，并检查 system_actions。

用法：
  双击 tools\verify_l2_admin.cmd          # 自动请求提权，结束后窗口停住
  powershell -File tools\verify_l2_admin.ps1 -NoPause
  powershell -File tools\verify_l2_admin.ps1 -NoPause -Elevate   # 已提权时可直接跑
#>
param(
    [switch]$Elevate,
    [switch]$NoPause,
    [string]$Python = "python",
    [int]$SampleMs = 0
)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-Interactive {
    return -not $NoPause -and $Host.Name -eq 'ConsoleHost' -and $env:RAMC_NO_PAUSE -ne '1'
}

function Stop-WithMessage([string]$message, [int]$code = 1) {
    Write-Host ""
    Write-Host $message -ForegroundColor Red
    exit $code
}

Write-Host "RamC - L2 管理员验证" -ForegroundColor Cyan
Write-Host "仓库：$root"

if (-not (Test-Admin)) {
    if ($Elevate) {
        Write-Host "当前不是管理员，正在请求 UAC 提权……" -ForegroundColor Yellow
        $argList = @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', ('"{0}"' -f $PSCommandPath),
            '-Python', ('"{0}"' -f $Python),
            '-SampleMs', $SampleMs
        )
        $systemRoot = [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
        $trustedPowerShell = Join-Path $systemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        Start-Process -FilePath $trustedPowerShell -Verb RunAs -WorkingDirectory $root -ArgumentList $argList
        exit 0
    }
    Stop-WithMessage "当前不是管理员。请用 tools\verify_l2_admin.cmd 启动，或在 UAC 里允许提权。" 2
}

Write-Host "已获得管理员权限。" -ForegroundColor Green
if (-not (Test-Path -LiteralPath $Python)) {
    Stop-WithMessage "找不到 Python：$Python（可用 -Python 指定）" 2
}

$tempJson = Join-Path $env:TEMP ("ramc_l2_{0}.json" -f (Get-Date -Format 'yyyyMMdd_HHmmss'))
$resultCode = 1
Push-Location $root
try {
    $stderrPath = [IO.Path]::ChangeExtension($tempJson, '.err.txt')
    Write-Host "执行：main.py --trim --layer l2 --apply --json --sample-ms $SampleMs"
    # 不能让 PowerShell 解一次码：它默认按控制台代码页读子进程输出，中文会变乱码。
    # 直接把 stdout 重定向到文件，再按 UTF-8 读，JSON 才保持原样。
    $proc = Start-Process -FilePath $Python `
        -ArgumentList @('main.py', '--trim', '--layer', 'l2', '--apply', '--json', '--sample-ms', $SampleMs) `
        -WorkingDirectory $root -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $tempJson -RedirectStandardError $stderrPath
    $exit = $proc.ExitCode
    $raw = if (Test-Path -LiteralPath $tempJson) { Get-Content -LiteralPath $tempJson -Raw -Encoding UTF8 } else { '' }
    $errText = if (Test-Path -LiteralPath $stderrPath) { Get-Content -LiteralPath $stderrPath -Raw -Encoding UTF8 } else { '' }
    if ($null -eq $errText) { $errText = '' }
    if (-not [string]::IsNullOrWhiteSpace($errText)) { Write-Host "stderr：$($errText.Trim())" -ForegroundColor Yellow }
    Write-Host "原始输出：$tempJson"

    try {
        $data = $raw | ConvertFrom-Json
    } catch {
        Stop-WithMessage "输出不是合法 JSON，无法判定。原始输出见 $tempJson`n$raw" 1
    }

    $actions = @($data.system_actions)
    $cache = [double]$data.cache_freed_mb
    $freed = [double]$data.freed_mb
    Write-Host ""
    Write-Host ("applied={0}  success={1}  freed={2} MB  cache_freed={3} MB" -f $data.applied, $data.success, $freed, $cache)
    Write-Host ("system_actions: {0}" -f ($(if ($actions.Count) { $actions -join ' / ' } else { '(空)' })))
    if ($data.errors -and @($data.errors).Count) {
        Write-Host ("errors: {0}" -f (@($data.errors) -join ' / ')) -ForegroundColor Yellow
    }

    if (-not $data.applied) {
        Stop-WithMessage "FAIL：清理没有真正执行（applied=false）。" 1
    }
    if (-not $data.success) {
        Stop-WithMessage "FAIL：cleanup 返回 success=false，见上面的 errors。" 1
    }
    if ($actions.Count -eq 0) {
        Stop-WithMessage "FAIL：system_actions 为空，L2 没有实际动作（可能被权限或系统策略拦下）。" 1
    }

    Write-Host ""
    Write-Host "PASS：L2 在管理员权限下产生了系统缓存动作。" -ForegroundColor Green
    if ($exit -ne 0) {
        Write-Host ("注意：进程退出码为 {0}，但 JSON 显示 success=true，请结合 errors 判断。" -f $exit) -ForegroundColor Yellow
        $resultCode = 1
    } else {
        $resultCode = 0
    }
} finally {
    Pop-Location
    if (Test-Interactive) { Read-Host "按回车关闭" | Out-Null }
}
exit $resultCode
