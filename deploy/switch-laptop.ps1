# Copyright 2026 NG-NeXT Tech Private Limited. SPDX-License-Identifier: AGPL-3.0-or-later
#
# deploy\switch-laptop.ps1: move a Windows machine's checkout to another commit and restart its runner and standby,
# even when a job of that runner is the one that starts it (0.9.88). The work is handed to a one-shot scheduled task
# that runs on its own a minute later, so stopping the runner's task cannot stop the switch; this script returns at
# once and the job that started it can end.
#
#   switch-laptop.ps1 -Commit SHA -Source BUNDLE_OR_REMOTE [-Ref main] [-Ticket T-0001] [-Except JOB] [-Wait SECONDS] [-Repo PATH]
#
# The one-shot task: asks the runner to take no new job and waits until the jobs it runs have ended (0.9.89; -Except: the
# job that started the switch, not counted; -Wait: at most this long, default 1800 seconds, then nothing is changed);
# fast-forwards the checkout (it must be clean) to the commit, refusing anything else; leaves a note
# for the runner, which writes to the ticket what it came back on; stops and starts the tasks "Sutradhar runner" and
# "Sutradhar standby" (the standby only if it is registered); removes itself. Its log is in the state folder.
# The runner says what it runs in running.json in the state folder and takes no job while quiet.json stands there
# (sutradhar_agent/runner.py). A runner older than 0.9.89 says nothing: after half a minute the switch goes on without
# waiting, as before, and a job running then is stopped with the runner and put back to run again.
param([Parameter(Mandatory)][string]$Commit, [Parameter(Mandatory)][string]$Source, [string]$Ref = "main",
      [string]$Ticket = "", [string]$Except = "", [ValidateRange(0, 86400)][int]$Wait = 1800,
      [string]$Repo = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = "Stop"
if ($Commit -notmatch '^[0-9a-f]{7,40}$') { throw "Commit must be a commit in hex" }
if ($Ticket -and $Ticket -notmatch '^T-\d{4,}$') { throw "Ticket must look like T-0001" }
if ($Except -and $Except -notmatch '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') { throw "Except must be a job id (a UUID)" }
# the folder the runner reads its note from: NG_NEXT_SUTRADHAR_STATE if set, as the runner reads it
$state = if ($env:NG_NEXT_SUTRADHAR_STATE) { $env:NG_NEXT_SUTRADHAR_STATE } else { Join-Path $env:LOCALAPPDATA "sutradhar" }
New-Item -ItemType Directory -Force $state | Out-Null
$short = $Commit.Substring(0, [Math]::Min(12, $Commit.Length))
$log = Join-Path $state "switch-$short.log"
$work = Join-Path $state "switch-$short.ps1"
$q = { param($s) "'" + ($s -replace "'", "''") + "'" }
@"
`$ErrorActionPreference = 'Stop'
`$failed = `$false
Start-Transcript -Path $(& $q $log) -Append | Out-Null
try {
  if (-not (Get-ScheduledTask -TaskName 'Sutradhar runner' -ErrorAction SilentlyContinue)) { throw 'the task Sutradhar runner is not registered on this machine; nothing done' }
  Set-Location $(& $q $Repo)
  if (git status --porcelain) { throw 'the checkout has changes; nothing done' }
  `$before = (git rev-parse HEAD).Trim()
  # the runner is asked to take no new job, and the jobs it runs are waited for, before anything is changed
  `$quiet = Join-Path $(& $q $state) 'quiet.json'
  `$running = Join-Path $(& $q $state) 'running.json'
  `$now = { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
  `$start = & `$now
  @{ until = `$start + $Wait + 300 } | ConvertTo-Json -Compress | Set-Content -Encoding utf8 `$quiet
  while (`$true) {
    `$r = `$null
    try { `$r = Get-Content -Raw `$running | ConvertFrom-Json } catch { }
    `$waited = (& `$now) - `$start
    if (-not `$r -or ((& `$now) - [long]`$r.at) -gt 60) {
      if (`$waited -ge 30) { 'the runner does not say what it runs (older than 0.9.89, or not running): not waited for'; break }
    } elseif (`$r.quiet) {
      `$others = @(`$r.jobs | Where-Object { `$_ -ne $(& $q $Except) })
      if (`$others.Count -eq 0) { "idle after `$waited s"; break }
      if (`$waited -ge $Wait) { throw "`$(`$others.Count) job(s) still running after $Wait s; nothing was changed; start it again when the machine is idle" }
    } elseif (`$waited -ge 60) { 'the runner has not answered the request to take no new job: not waited for'; break }
    Start-Sleep -Seconds 5
  }
  git fetch -q $(& $q $Source) $(& $q $Ref)
  if (`$LASTEXITCODE -ne 0) { throw 'the fetch from the source failed; nothing changed' }
  git merge-base --is-ancestor $(& $q $Commit) FETCH_HEAD
  if (`$LASTEXITCODE -ne 0) { throw 'the commit is not in what the source gave; nothing changed' }
  git merge-base --is-ancestor HEAD $(& $q $Commit)
  if (`$LASTEXITCODE -ne 0) { throw 'the commit is not a fast-forward of the checkout; nothing changed' }
  git merge -q --ff-only $(& $q $Commit)
  if (`$LASTEXITCODE -ne 0) { throw 'the fast-forward failed; nothing changed' }
  if (-not (git rev-parse HEAD).Trim().StartsWith($(& $q $Commit))) { git reset -q --keep `$before; throw 'not at the commit; moved back' }
  if ($(& $q $Ticket)) {
    @{ ticket = $(& $q $Ticket); commit = (git rev-parse HEAD).Trim(); before = `$before; log = $(& $q $log);
       at = (Get-Date).ToUniversalTime().ToString('s') + 'Z' } | ConvertTo-Json -Compress |
      Set-Content -Encoding utf8 (Join-Path $(& $q $state) 'switched.json')
  }
  foreach (`$t in 'Sutradhar runner', 'Sutradhar standby') {
    if (Get-ScheduledTask -TaskName `$t -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName `$t; Start-ScheduledTask -TaskName `$t; "restarted `$t" }
  }
  "switched to `$((git rev-parse HEAD).Trim())"
} catch {
  "STOPPED: `$_"; `$failed = `$true
  if ($(& $q $Ticket)) {     # the runner, at its next start, tells the ticket the switch did not happen
    @{ ticket = $(& $q $Ticket); stopped = "`$_"; log = $(& $q $log) } | ConvertTo-Json -Compress |
      Set-Content -Encoding utf8 (Join-Path $(& $q $state) 'switched.json')
  }
} finally {
  # the request to take no new job goes with the switch, however it ended
  Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $(& $q $state) 'quiet.json')
  Unregister-ScheduledTask -TaskName 'Sutradhar switch $short' -Confirm:`$false -ErrorAction SilentlyContinue
  Stop-Transcript | Out-Null
}
if (`$failed) { exit 1 }
"@ | Set-Content -Encoding utf8 $work
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$work`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1)
Register-ScheduledTask -TaskName "Sutradhar switch $short" -Action $action -Trigger $trigger -Force | Out-Null
"switch to $short registered as the one-shot task 'Sutradhar switch $short', running in about a minute; log: $log"
