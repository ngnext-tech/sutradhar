@echo off
rem Copyright 2026 NG-NeXT Tech Private Limited
rem SPDX-License-Identifier: AGPL-3.0-or-later

rem The ledger command for agents. The runner puts this folder on PATH. It uses, in order: the Python
rem named by NG_NEXT_SUTRADHAR_PYTHON, the repository's own .venv, then python on PATH.
setlocal
set "PY=%NG_NEXT_SUTRADHAR_PYTHON%"
if "%PY%"=="" if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if "%PY%"=="" set "PY=python"
rem never an empty entry: Python reads one as the current folder, even under -P
if defined PYTHONPATH (set "PYTHONPATH=%~dp0..;%PYTHONPATH%") else (set "PYTHONPATH=%~dp0..")
"%PY%" -P -m sutradhar_agent.cli %*
