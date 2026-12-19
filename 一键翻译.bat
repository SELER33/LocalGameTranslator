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

set "ARG1=%~1"
if "%ARG1%"=="" goto :autopick
if "%ARG1:~0,1%"=="-" goto :pass_flags

set "FILE=%ARG1%"
if not exist "%FILE%" (
  echo [ERR] File not found: %FILE%
  goto :end
)
shift
echo ============================================================
echo  LocalGameTranslator (HY-MT1.5 / llama.cpp)
echo  Input : %FILE%
echo  Output: %OUTDIR%
echo ============================================================
echo.
"%PY%" -m 30_src.translator --input "%FILE%" %1 %2 %3 %4 %5 %6 %7 %8
set "RC=%ERRORLEVEL%"
goto :report

:autopick
for /f "delims=" %%F in ('dir /b /o-d "%INPDIR%\*.json" 2^>nul') do (
  set "FILE=%INPDIR%\%%F"
  goto :run_auto
)
echo [ERR] No .json file found in %INPDIR%
goto :end

:run_auto
echo ============================================================
echo  LocalGameTranslator (HY-MT1.5 / llama.cpp)
echo  Input : %FILE%
echo  Output: %OUTDIR%
echo ============================================================
echo.
"%PY%" -m 30_src.translator --input "%FILE%"
set "RC=%ERRORLEVEL%"
goto :report

:pass_flags
"%PY%" -m 30_src.translator %*
set "RC=%ERRORLEVEL%"

:report
echo.
if "%RC%"=="0" (
  echo [OK] Done. Check "%OUTDIR%".
) else (
  echo [FAIL] Exit code %RC%. Check "%ROOT%60_logs".
)

:end
if not defined NOPAUSE pause
