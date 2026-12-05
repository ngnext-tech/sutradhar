# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install the laptop side of Sutradhar: a runner that only dials out. It keeps the working
# copy and outbox, ships this machine's transcripts, and pulls the nightly snapshots.
# Run from the repo root in PowerShell. No administrator rights needed. Safe to repeat.
#
#   .\deploy\install-laptop.ps1 -Snapshots D:\path\for\snapshots
#
# Before the first run: NG_NEXT_SUTRADHAR_DATA must be set for the user, and settings.json in that
# folder must hold "console_url". The runner's public key (printed below) must be registered
# on the server:  python -m sutradhar_db writer-add runner-laptop --kind script --pubkey HEX
# To remove:  Unregister-ScheduledTask -TaskName "Sutradhar runner" -Confirm:$false
param([Parameter(Mandatory)][string]$Snapshots, [string]$Name = "runner-laptop")
$ErrorActionPreference = "Stop"
$repo = (Get-Location).Path
if (-not (Test-Path "$repo\sutradhar_agent\runner.py")) { throw "run this from the Sutradhar repo root" }
if (-not [Environment]::GetEnvironmentVariable("NG_NEXT_SUTRADHAR_DATA", "User")) { throw "NG_NEXT_SUTRADHAR_DATA is not set for this user" }
if (-not (Test-Path "$repo\.venv\Scripts\pythonw.exe")) { python -m venv "$repo\.venv" }
& "$repo\.venv\Scripts\python.exe" -m pip install -q "cryptography>=41"
& "$repo\.venv\Scripts\python.exe" -m sutradhar_db key-new $Name
New-Item -ItemType Directory -Force $Snapshots | Out-Null
# Sessions started by hand on this machine also get the outbox, so `sut` works offline.
[Environment]::SetEnvironmentVariable("NG_NEXT_SUTRADHAR_OUTBOX", "1", "User")
$log = Join-Path $env:LOCALAPPDATA "sutradhar\runner.log"
$action = New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\pythonw.exe" -WorkingDirectory $repo `
  -Argument "-m sutradhar_agent.runner --name $Name --parallel 3 --working-copy --snapshots `"$Snapshots`" --log `"$log`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "Sutradhar runner" -Action $action -Trigger $trigger -Settings $settings `
  -Description "Sutradhar: laptop runner, working copy, outbox, snapshots. Dials out only." -Force | Out-Null
"Task registered. Start it now with:  Start-ScheduledTask -TaskName 'Sutradhar runner'"
"Log: $log"
