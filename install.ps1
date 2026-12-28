# Installs Local Coder for the current Windows user. No administrator rights needed for the app; it also installs Python and Ollama, which runs the AI model, if they are missing. Run again to update.
param([string]$Target = "$env:LOCALAPPDATA\LocalCoder", [switch]$Uninstall,
      [string]$Parts = 'ask')            # the setup program passes the chosen parts, such as "tune studio model"
$ErrorActionPreference = 'Stop'
$setup = $Parts -ne 'ask'
$script:problems = 0
trap {
    Write-Host "`nSomething went wrong: $_" -ForegroundColor Red
    if ($setup) { Tell "$_" }
    exit 1
}
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Local Coder.lnk'
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Local Coder.lnk'
$coder = Join-Path $Target 'coder.py'
$entry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalCoder'
$settings = Join-Path $HOME '.local-coder'

function Ask($question) { (Read-Host "$question [Y/n]") -notmatch '^\s*n' }
function Want($part, $question) {
    if ($setup) { return ($Parts -split '\s+') -contains $part }
    Ask $question
}
function Tell($text) { Set-Content (Join-Path $Target 'setup-problem.txt') ($text -replace '\s+', ' ') -Encoding ascii }
function Problem($text) { Write-Host $text -ForegroundColor Yellow; $script:problems++; if ($setup) { Tell $text } }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Find-Python {
    # 3.13 first: Blender's package for realistic pictures needs exactly that version.
    if (Get-Command py -ErrorAction SilentlyContinue) {
        # No double quotes in the Python code: Windows PowerShell drops them.
        foreach ($version in '-3.13', '-3') {
            $found = try { & py $version -c 'import sys; print(sys.executable * (sys.version_info >= (3, 9)))' 2>$null } catch { $null }
            if ($LASTEXITCODE -eq 0 -and $found) { return [string]$found }
        }
    }
    $own = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
    if (Test-Path $own) { return $own }
    return $null
}
function Install-Program($id, $name, $shown = $name, $options = @()) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Please install $name yourself first, then run this again. (winget is missing on this PC.)"
    }
    Write-Host "Installing $shown. This can take a few minutes ..."
    $out = & winget install --id $id --exact --source winget --silent --disable-interactivity --accept-package-agreements --accept-source-agreements @options
    if ($LASTEXITCODE) { Write-Host (($out | Select-Object -Last 4) -join "`n") }
    Refresh-Path
}
function New-Shortcut($path, $python, $folder) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
    $link.TargetPath = $python
    $link.Arguments = "`"$coder`" `"$folder`" --window"
    $link.WorkingDirectory = $folder
    $link.WindowStyle = 7                     # the text window starts minimised
    $link.Description = 'Your own AI coding agent'
    $link.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
    $link.Save()
}

if ($Uninstall) {
    if (-not (Test-Path $coder)) { throw "Local Coder is not in $Target." }
    if (-not (Ask 'Remove Local Coder?')) { exit 0 }
    Remove-Item $startMenu, $desktop -ErrorAction SilentlyContinue
    if ((Test-Path $settings) -and -not (Ask 'Keep your settings, backups, plug-ins and the 3D studio?')) {
        Remove-Item $settings -Recurse -Force
    }
    Remove-Item $entry -Recurse -ErrorAction SilentlyContinue
    Set-Location $HOME
    Remove-Item $Target -Recurse -Force
    Write-Host 'Removed. Your projects, Ollama and Python are still there; remove those in Windows Settings if you like.'
    exit 0
}

function Stop-Running {
    # Closing its window does not turn Local Coder off. An older one would stay in use after an update.
    try { Invoke-RestMethod 'http://127.0.0.1:8765/api/off' -Method Post -Headers @{ 'X-Local-Coder' = '1' } -Body '{}' -TimeoutSec 3 | Out-Null } catch { }
    for ($i = 0; $i -lt 20; $i++) {
        $old = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.Name -like 'py*' -and $_.CommandLine -and $_.CommandLine.ToLower().Contains($coder.ToLower()) })
        if (-not $old) { return }
        if ($i -eq 0) { Write-Host 'Turning off the Local Coder that is running ...' }
        if ($i -ge 10) { $old | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
        Start-Sleep -Milliseconds 500
    }
}

if ($setup) {
    Remove-Item (Join-Path $Target 'setup-problem.txt') -ErrorAction SilentlyContinue
    Start-Transcript (Join-Path $Target 'setup-log.txt') -Force | Out-Null
}
$python = Find-Python
if (-not $python) {
    Install-Program 'Python.Python.3.13' 'Python' 'Python' @('--override', '/quiet InstallAllUsers=0 Include_launcher=0 Include_test=0 Shortcuts=0')
    $python = Find-Python
    if (-not $python) { throw 'Python was installed but not found. Restart the PC and run this again.' }
}
Stop-Running
Write-Host "Copying Local Coder to $Target ..."
New-Item $Target -ItemType Directory -Force | Out-Null
$source = [IO.Path]::GetFullPath($PSScriptRoot)
if ($source -ne [IO.Path]::GetFullPath($Target)) { Copy-Item (Join-Path $source '*') $Target -Recurse -Force }

$projects = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Local Coder'
New-Item $projects -ItemType Directory -Force | Out-Null
New-Shortcut $startMenu $python $projects
New-Shortcut $desktop $python $projects
$remove = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $Target 'install.ps1')`" -Uninstall"
if (-not $setup) {                            # the setup program registers its own uninstaller
    New-Item $entry -Force | Out-Null
    foreach ($pair in @{ DisplayName = 'Local Coder'; Publisher = 'Local Coder'; InstallLocation = $Target; UninstallString = $remove }.GetEnumerator()) {
        Set-ItemProperty $entry $pair.Key $pair.Value
    }
}

if (Want 'tune' 'Set the AI engine to use less graphics memory? (recommended)') {
    Write-Host 'Setting the AI engine to use less graphics memory ...'
    & $python $coder --tune | Out-Null
    foreach ($name in [Environment]::GetEnvironmentVariables('User').Keys) {      # so that it starts with them
        if ($name -like 'OLLAMA_*') { Set-Item "env:$name" ([Environment]::GetEnvironmentVariable($name, 'User')) }
    }
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    # Ollama runs the AI model. This marker makes its app start in the background, without a window.
    $marker = Join-Path $env:LOCALAPPDATA 'Ollama'
    New-Item $marker -ItemType Directory -Force | Out-Null
    New-Item (Join-Path $marker 'upgraded') -ItemType File -Force | Out-Null
    Install-Program 'Ollama.Ollama' 'Ollama' 'the AI engine' @('--override', '/VERYSILENT /NORESTART /SUPPRESSMSGBOXES')
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        throw 'The AI engine could not be installed. Get Ollama from https://ollama.com/download, install it, and run this setup again.'
    }
}
if (Want 'studio' 'Install the 3D studio for STL models, physics and landscapes? (about 1.5 GB)') {
    & $python $coder --install-studio | Out-Host
    if ($LASTEXITCODE) { Problem 'The 3D studio did not install. You can try again later under Settings.' }
}
if (Want 'model' 'Download the AI model that suits this PC?') {
    Write-Host 'Downloading the AI model. This is large and can take a while ...'
    & $python $coder --pull-model | Out-Host
    if ($LASTEXITCODE) { Problem 'The AI model did not download completely. Run this setup again; it goes on where it stopped.' }
}
Write-Host ''
Write-Host 'Done. Start Local Coder from the Start menu or your desktop.'
Write-Host "Your projects go in $projects"
if ($setup) {
    Stop-Transcript | Out-Null
    if ($script:problems) { exit 2 }
}
exit 0
