# Copyright 2026 NG-NeXT Tech Private Limited. SPDX-License-Identifier: AGPL-3.0-or-later
#
# deploy\switch-wait.ps1: the wait of a Windows switch for the runner it will restart (0.9.89). It asks the runner to
# take no new job (quiet.json in the state folder) and waits until the runner says it runs nothing but the job that
# started the switch (running.json, written by sutradhar_agent/runner.py every ten seconds and whenever it changes).
# switch-laptop.ps1 copies this text into the one-shot task's script when the switch is registered, so a checkout that
# moves cannot change what runs; the tests run this file by itself (tests/test_switch.py).
#
#   switch-wait.ps1 -State FOLDER [-Except JOB] [-Wait SECONDS] [-Every SECONDS] [-Reads N]
#
# Run by itself it leaves its request standing when it ends (the switch that carries it takes the request back, however
# the switch ends); the runner counts a request for nothing once its time, -Wait plus five minutes, is over.
#
# It ends in one of three ways: "idle after N s" (go on); "not waited for" (go on: no runner answers, so there is
# nothing to wait for); or it throws (jobs still run after -Wait seconds: nothing may be changed).
#
# How it counts (a review of 0.9.89): time is counted in reads that this script made, -Every seconds apart, never from
# the clock since it started. A machine that slept during the wait made no reads while it slept, so its sleep is not
# taken for the runner's silence, nor for time the jobs were given. The runner counts as silent only after -Reads
# reads in a row found nothing newer than a minute (12 reads, five seconds apart: one minute awake); one stale or
# failed read ends nothing. The request is written whole (a temporary name, then a rename) and written again every
# twelve reads, so it does not run out while a machine sleeps through part of the wait.
param([Parameter(Mandatory)][string]$State, [string]$Except = "", [int]$Wait = 1800, [int]$Every = 5, [int]$Reads = 12)
$ErrorActionPreference = 'Stop'
$quiet = Join-Path $State 'quiet.json'
$running = Join-Path $State 'running.json'
$now = { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
$ask = {
  $tmp = "$quiet.$PID.tmp"
  [System.IO.File]::WriteAllText($tmp, (@{ until = (& $now) + $Wait + 300 } | ConvertTo-Json -Compress))
  # (the runner may be reading the old file in this instant: tried again a few times before it counts as a failure)
  for ($try = 1; ; $try++) {
    try {
      if (Test-Path -LiteralPath $quiet) { [System.IO.File]::Replace($tmp, $quiet, $null) } else { [System.IO.File]::Move($tmp, $quiet) }
      break
    } catch { if ($try -ge 5) { throw }; Start-Sleep -Milliseconds 200 }
  }
}
& $ask
$made = 0      # reads made so far: the time this wait was awake is $made * $Every
$mute = 0      # reads in a row that found no fresh word of the runner
$deaf = 0      # reads in a row in which the runner said what it runs, but not that it takes no new job
while ($true) {
  $waited = $made * $Every
  $r = $null
  try { $r = Get-Content -Raw -LiteralPath $running | ConvertFrom-Json } catch { }
  if (-not $r -or ((& $now) - [long]$r.at) -gt 60) {
    $deaf = 0; $mute++
    if ($mute -ge $Reads) { "the runner has said nothing in $mute reads, $($mute * $Every) s (older than 0.9.89, or not running): not waited for"; break }
  } elseif ($r.quiet) {
    $mute = 0; $deaf = 0
    $others = @($r.jobs | Where-Object { $_ -ne $Except })
    if ($others.Count -eq 0) { "idle after $waited s"; break }
    if ($waited -ge $Wait) { throw "$($others.Count) job(s) still running after $Wait s; nothing was changed; start it again when the machine is idle" }
  } else {
    $mute = 0; $deaf++
    if ($deaf -ge $Reads) { "the runner says what it runs but has not answered the request to take no new job in $deaf reads, $($deaf * $Every) s: not waited for"; break }
  }
  Start-Sleep -Seconds $Every
  $made++
  if (($made % 12) -eq 0) { & $ask }
}
