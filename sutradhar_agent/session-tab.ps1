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
try { claude @a }
finally {
    # If the CLI is ended from outside it cannot put the terminal back. Left as it was, the
    # tab keeps reporting mouse movement and focus changes, which print as rows of characters
    # at the prompt. Turn off: mouse reporting, focus reporting, bracketed paste, the
    # alternate screen; show the cursor.
    $e = [char]27
    [Console]::Write("$e[?1000l$e[?1002l$e[?1003l$e[?1006l$e[?1015l$e[?1004l$e[?2004l$e[?1049l$e[?25h")
}
