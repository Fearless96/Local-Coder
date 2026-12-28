# Tries the setup program on a real Windows, with a stand-in for Ollama (no AI model is downloaded).
param([string]$Setup)
$ErrorActionPreference = 'Stop'
function Check($what, $ok) { if (-not $ok) { throw "FAILED: $what" }; Write-Host "ok: $what" }

$fake = Join-Path $env:RUNNER_TEMP 'fake'
New-Item $fake -ItemType Directory -Force | Out-Null
Set-Content "$fake\ollama.cmd" "@echo ollama %*>>`"$fake\log.txt`"" -Encoding ascii
$env:Path = "$fake;$env:Path"
@'
import sys
sys.path.insert(0, "tests")
import test_coder, time
server = test_coder.FakeOllama()
server.script += [test_coder.call("make_3d_model", name="cube", code="result = box(10, 10, 10)"), {"content": "Made it."}]
open(sys.argv[1], "w").write(str(server.server_port))
time.sleep(600)
'@ | Set-Content "$fake\server.py" -Encoding ascii

$run = Start-Process $Setup '/S' -PassThru
if (-not $run.WaitForExit(900000)) { throw 'The setup program did not finish.' }
Check 'setup finished without errors' ($run.ExitCode -eq 0)
$app = "$env:LOCALAPPDATA\LocalCoder"
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Local Coder.lnk'
$entry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalCoder'
Check 'program files' (Test-Path "$app\coder.py")
Check 'Start menu shortcut' (Test-Path $menu)
Check 'listed in Windows Settings' (Test-Path $entry)
Check 'model download was started' ((Get-Content "$fake\log.txt" -Raw) -match 'ollama pull \S+:\S+')
Check '3D studio' (Test-Path "$HOME\.local-coder\studio\ready")
Check 'Blender for pictures' (Test-Path "$HOME\.local-coder\studio\bpy")
Check 'Ollama setting' ([Environment]::GetEnvironmentVariable('OLLAMA_FLASH_ATTENTION', 'User') -eq '1')

Start-Process python "`"$fake\server.py`" `"$fake\port`"" -WorkingDirectory (Get-Location) -WindowStyle Hidden
for ($i = 0; $i -lt 40 -and -not (Test-Path "$fake\port"); $i++) { Start-Sleep -Milliseconds 500 }
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($menu)
$bot = Start-Process $link.TargetPath "$($link.Arguments) --no-browser --ollama http://127.0.0.1:$(Get-Content "$fake\port")" -WorkingDirectory $link.WorkingDirectory -PassThru
$headers = @{ 'X-Local-Coder' = '1' }; $url = 'http://127.0.0.1:8765'; $state = $null
for ($i = 0; $i -lt 40 -and -not $state; $i++) {
    Start-Sleep 1
    try { $state = Invoke-RestMethod "$url/api/state" -Headers $headers } catch { }
}
Check 'starts from the shortcut' ($null -ne $state)
Check 'version' ($state.version -eq (Get-Content VERSION -Raw).Trim())
Check 'load meter' ($null -ne (Invoke-RestMethod "$url/api/usage" -Headers $headers).cpu)

function Post($path, $body) { Invoke-RestMethod "$url$path" -Method Post -Headers $headers -Body ($body | ConvertTo-Json -Compress) -ContentType 'application/json' }
Post '/api/chat' @{ prompt = 'make a cube' } | Out-Null
$code = "import json,urllib.request as u`nh={'X-Local-Coder':'1'}`nfor l in u.urlopen(u.Request('$url/api/events?after=0&run=',headers=h),timeout=60):`n e=json.loads(l)`n if e['type']=='approve':`n  u.urlopen(u.Request('$url/api/approve',json.dumps({'id':e['id'],'yes':True}).encode(),h))`n if e['type']=='tool': print(e); break"
Set-Content "$fake\client.py" $code -Encoding ascii
python "$fake\client.py"
Check 'made an STL file' (Test-Path (Join-Path $link.WorkingDirectory 'models\cube.stl'))

Post '/api/off' @{} | Out-Null
Check 'turns off' ($bot.WaitForExit(20000))
Start-Process "$app\uninstall.exe" '/S' -Wait
for ($i = 0; $i -lt 30 -and (Test-Path "$app\coder.py"); $i++) { Start-Sleep 1 }
Start-Sleep 2
Check 'removed' (-not (Test-Path $app) -and -not (Test-Path $menu) -and -not (Test-Path $entry))
Check 'settings and projects kept' ((Test-Path "$HOME\.local-coder") -and (Test-Path $link.WorkingDirectory))
