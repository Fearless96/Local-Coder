# Installs Local Coder for the current Windows user, with its own private Python and AI engine. No administrator rights needed. Run again to update.
param([string]$Target = "$env:LOCALAPPDATA\LocalCoder", [switch]$Uninstall,
      [string]$Parts = 'ask')            # the setup program passes the chosen parts, such as "studio model"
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
$runtime = Join-Path $settings 'runtime'
$python = Join-Path $runtime 'python\python.exe'
$ProgressPreference = 'SilentlyContinue'       # its progress bar makes downloads very slow
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072

function Ask($question) { (Read-Host "$question [Y/n]") -notmatch '^\s*n' }
function Want($part, $question) {
    if ($setup) { return ($Parts -split '\s+') -contains $part }
    Ask $question
}
function Tell($text) { Set-Content (Join-Path $Target 'setup-problem.txt') ($text -replace '\s+', ' ') -Encoding ascii }
function Problem($text) { Write-Host $text -ForegroundColor Yellow; $script:problems++; if ($setup) { Tell $text } }
function Get-Python {
    # A complete Python for Local Coder alone: only files in its own folder, nothing installed in Windows.
    # The version and checksum are fixed. 3.13, as Blender's package for realistic pictures needs exactly that.
    if (Test-Path $python) { return }
    Write-Host 'Getting the private Python ...'
    $file = Join-Path $env:TEMP 'local-coder-python.zip'
    for ($try = 1; ; $try++) {
        try {
            Invoke-WebRequest 'https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg' -OutFile $file -UseBasicParsing
            break
        } catch { if ($try -ge 4) { throw "Python could not be downloaded. Check the internet connection and run this again. ($_)" }; Start-Sleep 5 }
    }
    if ((Get-FileHash $file -Algorithm SHA256).Hash -ne 'DCE409744B088F94C6E37BA41F8100C384C27E029E843237364C602D30D475E5') {
        Remove-Item $file; throw 'The download of Python was damaged. Run this again.'
    }
    $folder = Split-Path $python; $new = "$folder-new"
    if (Test-Path $new) { Remove-Item $new -Recurse -Force }
    Expand-Archive $file $new
    if (Test-Path $folder) { Remove-Item $folder -Recurse -Force }
    Move-Item (Join-Path $new 'tools') $folder
    Remove-Item $new -Recurse -Force; Remove-Item $file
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
function Stop-Engine {
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($runtime, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep 1
}

if ($Uninstall) {
    if (-not (Test-Path $coder)) { throw "Local Coder is not in $Target." }
    if (-not (Ask 'Remove Local Coder?')) { exit 0 }
    Remove-Item $startMenu, $desktop -ErrorAction SilentlyContinue
    Stop-Running
    Stop-Engine
    if (Test-Path $runtime) { Remove-Item $runtime -Recurse -Force }
    if ((Test-Path $settings) -and -not (Ask 'Keep your settings, backups, plug-ins, AI models and the 3D studio?')) {
        Remove-Item $settings -Recurse -Force
    }
    Remove-Item $entry -Recurse -ErrorAction SilentlyContinue
    Set-Location $HOME
    Remove-Item $Target -Recurse -Force
    Write-Host 'Removed. Your projects are still there.'
    exit 0
}

if ($setup) {
    Remove-Item (Join-Path $Target 'setup-problem.txt') -ErrorAction SilentlyContinue
    Start-Transcript (Join-Path $Target 'setup-log.txt') -Force | Out-Null
}
Get-Python
Stop-Running
Write-Host "Copying Local Coder to $Target ..."
New-Item $Target -ItemType Directory -Force | Out-Null
$source = [IO.Path]::GetFullPath($PSScriptRoot)
if ($source -ne [IO.Path]::GetFullPath($Target)) { Copy-Item (Join-Path $source '*') $Target -Recurse -Force }

# A 3D studio from an earlier version goes along to the private Python.
$studio = Join-Path $settings 'studio'
$made = Join-Path $studio 'pyvenv.cfg'
if ((Test-Path $made) -and (Select-String $made -Pattern '^version\s*=\s*3\.13\.' -Quiet) -and -not (Select-String $made -Pattern (Split-Path $python) -SimpleMatch -Quiet)) {
    & $python -m venv --upgrade $studio | Out-Host
}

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

Write-Host 'Getting the built-in AI engine (1.8 GB) ...'
& $python $coder --install-engine | Out-Host
if ($LASTEXITCODE) { throw 'The AI engine could not be installed. Check the internet connection and disk space, and run this again; it goes on where it stopped.' }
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
