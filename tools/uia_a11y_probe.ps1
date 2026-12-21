param(
    [string]$PythonPath = "python",
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [int]$WaitSeconds = 7
)
# AP92: launch the real RamC app with an isolated data dir and inspect
# the live Windows UI Automation tree for unnamed keyboard-focusable controls.
# ASCII-only on purpose: Windows PowerShell 5.1 compatibility without BOM issues.

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$main = Join-Path $ProjectRoot "main.py"
if (-not (Test-Path -LiteralPath $main)) { throw "main.py not found under $ProjectRoot" }
$data = Join-Path $env:TEMP ("res_a11y_uia_" + [guid]::NewGuid().ToString("N"))
$proc = Start-Process -FilePath $PythonPath -ArgumentList @($main, "--data-dir", $data) -PassThru
try {
    Start-Sleep -Seconds $WaitSeconds
    if ($proc.HasExited) { throw "RamC exited early with code $($proc.ExitCode)" }
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $proc.Id
    )
    $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
    if ($wins.Count -eq 0) { throw "No top-level window found for pid $($proc.Id)" }

    $target = $null
    $top = @()
    foreach ($w in $wins) {
        try {
            $r = $w.Current.BoundingRectangle
            $area = [double]$r.Width * [double]$r.Height
            $top += [pscustomobject]@{
                name = [string]$w.Current.Name
                class = [string]$w.Current.ClassName
                area = [math]::Round($area, 0)
            }
            if ($null -eq $target -or $area -gt $target.area) {
                $target = [pscustomobject]@{ element = $w; area = $area }
            }
        } catch {}
    }
    if ($null -eq $target) { throw "No readable top-level window found" }
    $win = $target.element

    $all = $win.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition
    )
    $focusable = 0; $namedFocus = 0; $unnamed = @()
    $buttons = 0; $namedButtons = 0; $types = @{}
    foreach ($el in $all) {
        try {
            $ct = [string]$el.Current.ControlType.ProgrammaticName
            $types[$ct] = 1 + [int]($types[$ct])
            $name = [string]$el.Current.Name
            $isFocus = [bool]$el.Current.IsKeyboardFocusable
            if ($isFocus) {
                $focusable++
                if ([string]::IsNullOrWhiteSpace($name)) { $unnamed += $ct } else { $namedFocus++ }
            }
            if ($ct -eq "ControlType.Button") {
                $buttons++
                if (-not [string]::IsNullOrWhiteSpace($name)) { $namedButtons++ }
            }
        } catch {}
    }

    [pscustomobject]@{
        schema = "ramc/uia-a11y-probe"
        version = 1
        top_windows = $top
        main_window = [string]$win.Current.Name
        descendants = $all.Count
        focusable = $focusable
        named_focusable = $namedFocus
        unnamed_focusable = $unnamed.Count
        unnamed_types = $unnamed
        buttons = $buttons
        named_buttons = $namedButtons
        control_types = $types
        passed = ($unnamed.Count -eq 0)
    } | ConvertTo-Json -Depth 5
    if ($unnamed.Count -gt 0) { exit 1 }
}
finally {
    if ($null -ne $proc -and -not $proc.HasExited) {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 300
    Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue
}