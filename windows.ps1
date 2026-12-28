# Operates program windows through Windows UI Automation. Called by programs.py.
# The request arrives as JSON in an environment variable, so no text is ever run as code.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$req = $env:LOCAL_CODER_REQUEST | ConvertFrom-Json

function Fail($message) { Write-Output "Error: $message"; exit 1 }

if ($req.action -eq 'open') {
    $name = [string]$req.window
    $app = Get-StartApps | Where-Object { $_.Name.ToLower().Contains($name.ToLower()) } |
        Sort-Object { $_.Name.Length } | Select-Object -First 1
    if ($app) { Start-Process "shell:AppsFolder\$($app.AppID)"; Write-Output "Opened $($app.Name)."; exit 0 }
    Fail "No program called '$name' in the Start menu."
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
$scope = [System.Windows.Automation.TreeScope]
$everything = [System.Windows.Automation.Condition]::TrueCondition
$root = [System.Windows.Automation.AutomationElement]::RootElement
$windows = @($root.FindAll($scope::Children, $everything) | Where-Object { $_.Current.Name })

if ($req.action -eq 'windows') { $windows | ForEach-Object { $_.Current.Name }; exit 0 }

$title = ([string]$req.window).ToLower()
if (-not $title) { Fail 'Say which window.' }
$window = $windows | Where-Object { $_.Current.Name.ToLower().Contains($title) } | Select-Object -First 1
if (-not $window) { Fail "No open window with '$($req.window)' in its title." }

function Kind($e) { $e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '' }
function Pattern($e, $pattern) {
    $found = $null
    if ($e.TryGetCurrentPattern($pattern, [ref]$found)) { return $found }
    return $null
}

if ($req.action -eq 'keys') {
    $window.SetFocus()
    Start-Sleep -Milliseconds 200
    [System.Windows.Forms.SendKeys]::SendWait([string]$req.text)
    Write-Output 'Keys sent.'; exit 0
}

$parts = $window.FindAll($scope::Descendants, $everything)
if ($req.action -eq 'read') {
    $shown = 0
    foreach ($e in $parts) {
        $name = $e.Current.Name
        $value = ''
        if (-not $e.Current.IsPassword) {
            $v = Pattern $e ([System.Windows.Automation.ValuePattern]::Pattern)
            if ($v) { $value = [string]$v.Current.Value }
        }
        if (-not $name -and -not $value) { continue }
        if ($value.Length -gt 300) { $value = $value.Substring(0, 300) + '...' }
        Write-Output ("{0}: {1}{2}" -f (Kind $e), $name, $(if ($value) { " = $value" } else { '' }))
        $shown++
        if ($shown -ge 200) { Write-Output '... more not shown'; break }
    }
    exit 0
}

$target = ([string]$req.target).ToLower()
if (-not $target) { Fail 'Say which button or field.' }
$hit = $parts | Where-Object { $_.Current.Name.ToLower() -eq $target } | Select-Object -First 1
if (-not $hit) { $hit = $parts | Where-Object { $_.Current.Name.ToLower().Contains($target) } | Select-Object -First 1 }
if (-not $hit) { Fail "Nothing called '$($req.target)' in that window. Use read to see what there is." }

if ($req.action -eq 'type') {
    $v = Pattern $hit ([System.Windows.Automation.ValuePattern]::Pattern)
    if (-not $v -or $v.Current.IsReadOnly) { Fail 'That cannot be typed in. Click it, then use keys.' }
    $v.SetValue([string]$req.text)
    Write-Output "Filled in $($hit.Current.Name)."; exit 0
}
if ($req.action -eq 'click') {
    $p = Pattern $hit ([System.Windows.Automation.InvokePattern]::Pattern)
    if ($p) { $p.Invoke() }
    elseif ($p = Pattern $hit ([System.Windows.Automation.TogglePattern]::Pattern)) { $p.Toggle() }
    elseif ($p = Pattern $hit ([System.Windows.Automation.SelectionItemPattern]::Pattern)) { $p.Select() }
    elseif ($p = Pattern $hit ([System.Windows.Automation.ExpandCollapsePattern]::Pattern)) { $p.Expand() }
    else { $hit.SetFocus() }
    Write-Output "Clicked $($hit.Current.Name)."; exit 0
}
Fail 'action must be windows, read, click, type or keys.'
