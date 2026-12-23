@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%~dp020_env\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
if "%~1"=="" (
  start "" "%PY%" app_entry.py
  exit /b 0
)
set "FIRST=%~1"
if "%FIRST:~0,1%"=="-" (
  "%PY%" -m 30_src.translator %*
  goto :done
)
if exist "%~1\*" (
  "%PY%" -m 30_src.patcher --game-dir "%~1"
  goto :done
)
if /i "%~x1"==".json" (
  "%PY%" -m 30_src.translator --input "%~1"
  goto :done
)
"%PY%" app_entry.py %*
:done
if not defined NOPAUSE pause
