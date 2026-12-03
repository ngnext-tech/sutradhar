# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Runs inside the new Windows Terminal tab that the runner opened. Reads the session's
# record, sets its environment and starts the official CLI. The tab stays open as a
# PowerShell prompt when the CLI ends.
param([Parameter(Mandatory)][string]$Dir)
$s = Get-Content -LiteralPath (Join-Path $Dir 'session.json') -Raw | ConvertFrom-Json
# CLAUDE*: a marker inherited from a parent session turns transcript saving off.
Remove-Item Env:CLAUDE*, Env:ANTHROPIC_*, Env:OPENAI_* -ErrorAction Ignore
foreach ($k in $s.unset) { Remove-Item "Env:$k" -ErrorAction Ignore }
foreach ($p in $s.env.PSObject.Properties) { Set-Item "Env:$($p.Name)" ([string]$p.Value) }
$a = @($s.argv | ForEach-Object { [string]$_ })
claude @a
