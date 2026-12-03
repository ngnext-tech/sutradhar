@echo off
rem Copyright 2026 NG-NeXT Tech Private Limited
rem SPDX-License-Identifier: AGPL-3.0-or-later

rem The ledger command for agents. The runner puts this folder on PATH.
if "%NG_NEXT_SUTRADHAR_PYTHON%"=="" (python -m sutradhar_agent.cli %*) else ("%NG_NEXT_SUTRADHAR_PYTHON%" -m sutradhar_agent.cli %*)
