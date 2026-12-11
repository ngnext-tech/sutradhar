# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install the standby console on the laptop: the owner's answer page for when the
# server cannot be reached. It listens on 127.0.0.1 only. Run from the repo root in
# PowerShell, after install-laptop.ps1. No administrator rights needed. Safe to repeat.
#
#   .\deploy\install-standby.ps1
#
# Before the first run, deploy\cf_access_setup.py (with --block access_standby) must have made
# the standby's own name; this script is given the two files it wrote:
#   -TunnelToken FILE   moved to %USERPROFILE%\.config\sutradhar\standby-tunnel-token
#   -AccessSettings FILE      its "access_standby" block is merged into settings.json in the data folder
# The owner then opens the standby's public name and signs in. There is no password.
# To remove:  Unregister-ScheduledTask -TaskName "Sutradhar standby" -Confirm:$false
param([int]$Port = 8747, [string]$TunnelToken = "", [string]$AccessSettings = "")
$ErrorActionPreference = "Stop"
$repo = (Get-Location).Path
if (-not (Test-Path "$repo\sutradhar_console\standby.py")) { throw "run this from the Sutradhar repo root" }
if (-not (Test-Path "$repo\.venv\Scripts\pythonw.exe")) { throw "run deploy\install-laptop.ps1 first" }
if (-not [Environment]::GetEnvironmentVariable("NG_NEXT_SUTRADHAR_DATA", "User")) { throw "NG_NEXT_SUTRADHAR_DATA is not set for this user" }
& "$repo\.venv\Scripts\python.exe" -m pip install -q "cryptography>=41" "fastapi>=0.115" "uvicorn>=0.30" "jinja2>=3.1" "python-multipart>=0.0.9"
$data = [Environment]::GetEnvironmentVariable("NG_NEXT_SUTRADHAR_DATA", "User")
$conf = Join-Path $env:USERPROFILE ".config\sutradhar"
$bin = Join-Path $env:LOCALAPPDATA "sutradhar\bin"
New-Item -ItemType Directory -Force $conf, $bin | Out-Null
# The tunnel program, for this user only, from its maker's release page.
if (-not (Test-Path "$bin\cloudflared.exe")) {
  Invoke-WebRequest -UseBasicParsing "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile "$bin\cloudflared.exe.part"
  $sig = Get-AuthenticodeSignature "$bin\cloudflared.exe.part"
  if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Cloudflare") { Remove-Item "$bin\cloudflared.exe.part"; throw "the downloaded tunnel program is not signed by Cloudflare" }
  Move-Item "$bin\cloudflared.exe.part" "$bin\cloudflared.exe"
}
if ($TunnelToken -and (Test-Path $TunnelToken)) { Move-Item -Force $TunnelToken "$conf\standby-tunnel-token" }
if ($AccessSettings) {
  & "$repo\.venv\Scripts\python.exe" -c "import json,sys`ntry:`n d=json.load(open(sys.argv[1],encoding='utf-8')); n=json.load(open(sys.argv[2],encoding='utf-8'))['access_standby']`nexcept (OSError,ValueError,KeyError,TypeError) as e:`n sys.exit(f'{sys.argv[1]} or {sys.argv[2]} cannot be read as it is ({e}): fix it first; nothing was written')`nd['access_standby']=n; open(sys.argv[1],'w',encoding='utf-8').write(json.dumps(d,indent=1))" "$data\settings.json" $AccessSettings
  if ($LASTEXITCODE) { exit 1 }
}
$log = Join-Path $env:LOCALAPPDATA "sutradhar\standby.log"
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\pythonw.exe" -WorkingDirectory $repo `
  -Argument "-m sutradhar_console.standby --port $Port --log `"$log`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "Sutradhar standby" -Action $action -Trigger $trigger -Settings $settings `
  -Description "Sutradhar: standby console on 127.0.0.1 only, reached through its own outbound tunnel, for when the server cannot be reached." -Force | Out-Null
"Task registered. Start it now with:  Start-ScheduledTask -TaskName 'Sutradhar standby'"
"Log: $log"
