# Tries the setup program on a real Windows, with a tiny AI model, and checks that no window shows. Normally the
# bot then talks to a stand-in for the model, to get fixed answers. With -Real it uses the built-in engine,
# on a machine without Python.
param([string]$Setup, [switch]$Real)
$ErrorActionPreference = 'Stop'
$app = "$env:LOCALAPPDATA\LocalCoder"
trap {
    $log = Get-Content "$app\setup-log.txt" -Tail 40 -ErrorAction SilentlyContinue
    Write-Host "::error::$("$_`n$($log -join "`n")".Replace('%', '%25').Replace("`r", '').Replace("`n", '%0A'))"
    exit 1
}
function Check($what, $ok) { if (-not $ok) { throw "FAILED: $what" }; Write-Host "ok: $what" }
Add-Type @"
using System; using System.Runtime.InteropServices;
public struct Box { public int L, T, R, B; }
public static class Win { [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Box b); }
"@
function Windows {
    # Some installers have a window of 0 by 0 pixels to receive messages; nobody can see that.
    Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object {
        $box = New-Object Box
        [void][Win]::GetWindowRect($_.MainWindowHandle, [ref]$box)
        $name = "$($_.ProcessName) '$($_.MainWindowTitle)' $($box.R - $box.L)x$($box.B - $box.T)"
        if ($box.R -gt $box.L -and $box.B -gt $box.T) { $name } else { $script:tiny += @($name) }
    }
}

$work = Join-Path $env:RUNNER_TEMP 'try'
New-Item $work -ItemType Directory -Force | Out-Null
$env:LOCAL_CODER_MODEL = 'qwen2.5:0.5b'
$runtime = "$HOME\.local-coder\runtime"
if ($Real) {
    # Hide the Python that this test machine has, to try a computer without it.
    Get-Command py -All -ErrorAction SilentlyContinue | ForEach-Object { Rename-Item $_.Source 'py-hidden.exe' }
    Check 'Ollama is not here yet' (-not (Get-Command ollama -ErrorAction SilentlyContinue))
} else {
    Set-Content "$work\ollama.cmd" '@exit 0' -Encoding ascii
    $env:Path = "$work;$env:Path"
    @'
import sys, time
sys.path.insert(0, "tests")
import test_coder as t
start = t.ThreadingHTTPServer.__init__
t.ThreadingHTTPServer.__init__ = lambda self, address, handler: start(self, ("127.0.0.1", 11434), handler)
server = t.FakeOllama()
server.script += [t.call("make_3d_model", name="cube", code="result = box(10, 10, 10)"), {"content": "Made it."}]
time.sleep(1200)
'@ | Set-Content "$work\server.py" -Encoding ascii
    Start-Process python "`"$work\server.py`"" -WorkingDirectory (Get-Location) -WindowStyle Hidden
    # An older version that is still running must not stay in use after the setup.
    Invoke-WebRequest 'https://codeload.github.com/Fearless96/Local-Coder/zip/refs/tags/v1.4.1' -OutFile "$work\old.zip" -UseBasicParsing
    Expand-Archive "$work\old.zip" "$work\old"
    New-Item $app -ItemType Directory -Force | Out-Null
    Copy-Item "$work\old\*\*" $app -Recurse
    $python = (Get-Command python).Source
    $old = Start-Process $python "`"$app\coder.py`" `"$work`" --no-browser" -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 40; $i++) { Start-Sleep 1; try { $was = Invoke-RestMethod 'http://127.0.0.1:8765/api/state' -Headers @{ 'X-Local-Coder' = '1' }; break } catch { } }
    Check 'version 1.4.1 is running before the setup' ($was.version -eq '1.4.1')
}

# Can this machine see windows at all? Then none may appear during the installation.
$test = Start-Process notepad -PassThru; Start-Sleep 3
$canSee = [bool](Windows | Where-Object { $_ -match 'notepad' })
Stop-Process -Name notepad -Force -ErrorAction SilentlyContinue; Start-Sleep 1
$before = @(Windows); $seen = @()
$run = Start-Process $Setup '/S' -PassThru
$end = (Get-Date).AddMinutes(25)
while (-not $run.HasExited) {
    if ((Get-Date) -gt $end) { throw 'The setup program did not finish.' }
    $seen += Windows | Where-Object { $_ -notin $before }
    Start-Sleep -Milliseconds 300
}
for ($i = 0; $i -lt 20; $i++) { $seen += Windows | Where-Object { $_ -notin $before }; Start-Sleep -Milliseconds 300 }
Write-Host "::notice::Can see windows: $canSee. Without size: $(($tiny | Sort-Object -Unique) -join '; ')"
Write-Host "Windows seen: $(($seen | Sort-Object -Unique) -join '; ')"
Get-Content "$app\setup-log.txt"
Check 'setup finished without errors' ($run.ExitCode -eq 0)
Check "nothing missing" (-not (Test-Path "$app\setup-problem.txt"))
if ($canSee) { Check "no windows: $(($seen | Sort-Object -Unique) -join '; ')" (-not $seen) }
else { Write-Host '::warning::This machine cannot see windows, so that was not checked.' }

if ($old) { Check 'the older version was turned off' ($old.HasExited) }

$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Local Coder.lnk'
$entry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalCoder'
Check 'program files' (Test-Path "$app\coder.py")
Check 'Start menu shortcut' (Test-Path $menu)
Check 'listed in Windows Settings' (Test-Path $entry)
Check 'private Python' (Test-Path "$runtime\python\python.exe")
Check 'private AI engine' (Test-Path "$runtime\engine\ollama.exe")
$listed = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | ForEach-Object { $_.DisplayName }
Check "no other programs installed: $($listed -join '; ')" (-not ($listed -match 'Ollama|Python 3'))
Check '3D studio' (Test-Path "$HOME\.local-coder\studio\ready")
Check 'Blender for pictures' (Test-Path "$HOME\.local-coder\studio\bpy")
Check 'AI model' ([bool](Get-ChildItem "$HOME\.local-coder\models\blobs" -ErrorAction SilentlyContinue | Where-Object { $_.Length -gt 100MB }))

$link = (New-Object -ComObject WScript.Shell).CreateShortcut($menu)
Check 'the shortcut uses the private Python' ($link.TargetPath -like "$runtime\python\*")
$more = if ($Real) { '' } else { ' --ollama http://127.0.0.1:11434' }
$bot = Start-Process $link.TargetPath "$($link.Arguments) --no-browser$more" -WorkingDirectory $link.WorkingDirectory -PassThru
$headers = @{ 'X-Local-Coder' = '1' }; $url = 'http://127.0.0.1:8765'; $state = $null
for ($i = 0; $i -lt 60 -and -not $state; $i++) {
    Start-Sleep 1
    try { $state = Invoke-RestMethod "$url/api/state" -Headers $headers } catch { }
}
Check 'starts from the shortcut' ($null -ne $state)
Check 'version' ($state.version -eq (Get-Content VERSION -Raw).Trim())
foreach ($name in 'auto_run', 'auto_edit', 'think', 'online', 'auto_update') {
    foreach ($value in $true, $false) {
        $now = Invoke-RestMethod "$url/api/settings" -Method Post -Headers $headers -Body (@{ $name = $value } | ConvertTo-Json)
        Check "setting $name = $value" ($now.$name -eq $value)
    }
}
$answer = (Invoke-RestMethod "$url/api/update" -Method Post -Headers $headers -Body '{}' -TimeoutSec 240).text
Check "looks for updates on GitHub: $answer" ($answer -match 'newest version|downloaded and tested')
$place = Invoke-RestMethod "$url/api/folders" -Headers $headers
Check 'folder chooser' ($place.path -eq $HOME -and $place.places -contains 'C:\')
Check 'load meter' ($null -ne (Invoke-RestMethod "$url/api/usage" -Headers $headers).cpu)

@'
import json, sys, urllib.request as u
url, prompt, until = sys.argv[1:]
def call(path, body=None):
    return u.urlopen(u.Request(url + path, body and json.dumps(body).encode(), {"X-Local-Coder": "1"}), timeout=240)
call("/api/chat", {"prompt": prompt})
for line in call("/api/events?after=0&run="):
    e = json.loads(line)
    if e["type"] in ("approve", "tool", "text_done", "error"): print(ascii(e)[:600], flush=True)
    if e["type"] == "approve": call("/api/approve", {"id": e["id"], "yes": True})
    if e["type"] == "error": sys.exit(1)
    if e["type"] == until: break
'@ | Set-Content "$work\client.py" -Encoding ascii
if ($Real) {
    Check "built-in engine in use: $($state.engine.own)" ($state.engine.own -and $state.model -eq 'qwen2.5:0.5b')
    $python = $link.TargetPath
    & $python "$work\client.py" $url 'Say hello in one short sentence. Use no tools.' text_done
    Check 'the AI answers' ($LASTEXITCODE -eq 0)
} else {
    python "$work\client.py" $url 'make a cube' tool
    Check 'made an STL file' (Test-Path (Join-Path $link.WorkingDirectory 'models\cube.stl'))
}
Invoke-RestMethod "$url/api/off" -Method Post -Headers $headers -Body '{}' | Out-Null
Check 'turns off' ($bot.WaitForExit(30000))

# Starting again, right after turning off, after the program was killed, and after the text window was closed.
$env:LOCAL_CODER_QUIET = '1'
function Start-Again($what) {
    $script:bot = Start-Process $link.TargetPath "$($link.Arguments) --no-browser$more" -WorkingDirectory $link.WorkingDirectory -PassThru
    $s = $null
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep 1
        try { $s = Invoke-RestMethod 'http://127.0.0.1:8765/api/state' -Headers @{ 'X-Local-Coder' = '1' } -TimeoutSec 5; break } catch { }
    }
    Start-Sleep 4
    Check "starts again $what, after $i s" ($s -and -not $s.error -and $s.model -and -not $script:bot.HasExited)
}
Start-Again 'after turning off'
Invoke-RestMethod 'http://127.0.0.1:8765/api/off' -Method Post -Headers @{ 'X-Local-Coder' = '1' } -Body '{}' | Out-Null
Start-Again 'without waiting for the old one'
Stop-Process -Id $bot.Id -Force
Start-Again 'after it was killed'
Invoke-RestMethod 'http://127.0.0.1:8765/api/off' -Method Post -Headers @{ 'X-Local-Coder' = '1' } -Body '{}' | Out-Null
Check 'turns off again' ($bot.WaitForExit(30000))
Start-Sleep 3
$left = @(Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($runtime, 'OrdinalIgnoreCase') } | ForEach-Object { $_.ProcessName })
Check "nothing keeps running: $left" (-not $left)
Start-Process "$app\uninstall.exe" '/S' -Wait
for ($i = 0; $i -lt 30 -and (Test-Path "$app\coder.py"); $i++) { Start-Sleep 1 }
Start-Sleep 2
Check 'removed' (-not (Test-Path $app) -and -not (Test-Path $menu) -and -not (Test-Path $entry))
Check 'engine and Python removed' (-not (Test-Path $runtime))
Check 'settings and projects kept' ((Test-Path "$HOME\.local-coder") -and (Test-Path $link.WorkingDirectory))
