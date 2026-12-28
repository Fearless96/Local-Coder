# Installs Local Coder for the current Windows user. No administrator rights needed for the app
# itself; Windows may ask permission for Python and Ollama. Run again to update.
param([string]$Target = "$env:LOCALAPPDATA\LocalCoder", [switch]$Uninstall,
      [string]$Parts = 'ask')            # the setup program passes the chosen parts, such as "tune studio model"
$ErrorActionPreference = 'Stop'
$setup = $Parts -ne 'ask'
$script:problems = 0
trap {
    Write-Host "`nSomething went wrong: $_" -ForegroundColor Red
    if ($setup) { Read-Host 'Press Enter to close' | Out-Null }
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
function Problem($text) { Write-Host $text -ForegroundColor Yellow; $script:problems++ }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Find-Python {
    # 3.13 first: Blender's package for realistic pictures needs exactly that version.
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($version in '-3.13', '-3') {
            $found = try { & py $version -c 'import sys; print(sys.executable if sys.version_info >= (3, 9) else "")' 2>$null } catch { $null }
            if ($LASTEXITCODE -eq 0 -and $found) { return [string]$found }
        }
    }
    $own = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
    if (Test-Path $own) { return $own }
    return $null
}
function Install-Program($id, $name) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Please install $name yourself first, then run this again. (winget is missing on this PC.)"
    }
    Write-Host "Installing $name ..."
    & winget install --id $id --exact --accept-package-agreements --accept-source-agreements | Out-Host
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

$python = Find-Python
if (-not $python) {
    Install-Program 'Python.Python.3.13' 'Python'
    $python = Find-Python
    if (-not $python) { throw 'Python was installed but not found. Restart the PC and run this again.' }
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Install-Program 'Ollama.Ollama' 'Ollama'
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        Problem 'Ollama was not found after installing. Get it from https://ollama.com/download'
    }
}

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

if (Want 'tune' 'Set Ollama to use less graphics memory? (recommended)') { 
    Write-Host 'Setting Ollama to use less graphics memory ...'
    & $python $coder --tune | Out-Host
}
if (Want 'studio' 'Install the 3D studio for STL models, physics and landscapes? (about 1.5 GB)') {
    & $python $coder --install-studio | Out-Host
    if ($LASTEXITCODE) { Problem 'The 3D studio did not install. You can try again later under Settings.' }
}
$model = [string](& $python $coder --suggest-model)
if ($model -and (Get-Command ollama -ErrorAction SilentlyContinue)) {
    if (Want 'model' "Download the AI model that suits this PC, ${model}?") {
        Write-Host "Downloading the AI model $model. This is large and can take a while ..."
        & ollama pull $model | Out-Host
        if ($LASTEXITCODE) { Problem "The download failed. Try later with: ollama pull $model" }
    }
}
Write-Host ''
Write-Host 'Done. Start Local Coder from the Start menu or your desktop.'
Write-Host "Your projects go in $projects"
if ($setup -and $script:problems) { Read-Host 'Almost everything worked; see the yellow text. Press Enter to close' | Out-Null }
exit 0
