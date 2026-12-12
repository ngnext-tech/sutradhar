@echo off
rem Copyright 2026 NG-NeXT Tech Private Limited
rem SPDX-License-Identifier: AGPL-3.0-or-later

rem The ledger command for agents. The runner puts this folder on PATH. It uses, in order: the Python
rem named by NG_NEXT_SUTRADHAR_PYTHON, the repository's own .venv, then python on PATH.
setlocal
set "PY=%NG_NEXT_SUTRADHAR_PYTHON%"
if "%PY%"=="" if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if "%PY%"=="" set "PY=python"
rem Only absolute entries are carried over: an empty or relative one (".") is the current folder, even under -P.
rem An entry is absolute when its full form is itself. Delayed expansion only here, so a "!" in the arguments survives.
set "KEEP="
setlocal EnableDelayedExpansion
if defined PYTHONPATH for %%p in ("!PYTHONPATH:;=" "!") do if not "%%~p"=="" if /i "%%~fp"=="%%~p" set "KEEP=!KEEP!;%%~p"
endlocal & set "KEEP=%KEEP%"
set "PYTHONPATH=%~dp0..%KEEP%"
"%PY%" -P -m sutradhar_agent.cli %*
