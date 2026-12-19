@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "ROOT=%~dp0"
set "PY=%ROOT%20_env\venv\Scripts\python.exe"
set "INPDIR=%ROOT%00_input"
set "OUTDIR=%ROOT%50_output"

if not exist "%PY%" (
  echo [ERR] Python not found: %PY%
  goto :end
)

set "FILE=%~1"
if not "%FILE%"=="" goto :checkfile

for /f "delims=" %%F in ('dir /b /o-d "%INPDIR%\*.json" 2^>nul') do (
  set "FILE=%INPDIR%\%%F"
  goto :checkfile
)
echo [ERR] No .json file found in %INPDIR%
goto :end

:checkfile
if not exist "%FILE%" (
  echo [ERR] File not found: %FILE%
  goto :end
)

echo ============================================================
echo  Local Game Translator (HY-MT1.5 / llama.cpp CUDA)
echo  Input : %FILE%
echo  Output: %OUTDIR%
echo ============================================================
echo.

"%PY%" -m 30_src.translator --input "%FILE%" %2 %3 %4 %5
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo [OK] Done. Output saved in "%OUTDIR%".
) else (
  echo [FAIL] Exit code %RC%. Check "%ROOT%60_logs".
)

:end
if not defined NOPAUSE pause
