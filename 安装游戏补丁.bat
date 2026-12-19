@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "ROOT=%~dp0"
set "PY=%ROOT%20_env\venv\Scripts\python.exe"

if not exist "%PY%" (
  echo [ERR] Python not found: %PY%
  goto :end
)

set "GAMEDIR=%~1"
if not "%GAMEDIR%"=="" goto :run_install

echo ============================================================
echo  Game Patch Installer (Ren'Py / NW.js / RPG Maker MV & MZ)
echo  Uses the newest translated .json in 50_output\
echo ============================================================
echo.
set /p "GAMEDIR=Drag or paste game folder here (Enter = export patch to 50_output): "
if "%GAMEDIR%"=="" goto :run_export
set "GAMEDIR=%GAMEDIR:"=%"

:run_install
echo.
echo [INFO] Target game dir: %GAMEDIR%
"%PY%" -m 30_src.patcher --game-dir "%GAMEDIR%"
set "RC=%ERRORLEVEL%"
goto :done

:run_export
echo.
echo [INFO] Exporting portable Ren'Py & NW.js patches into 50_output\ ...
"%PY%" -m 30_src.patcher --engine all
set "RC=%ERRORLEVEL%"

:done
echo.
if "%RC%"=="0" (
  echo [OK] Patch operation finished.
) else (
  echo [FAIL] Exit code %RC%.
)

:end
if not defined NOPAUSE pause
