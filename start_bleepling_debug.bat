@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" set "PATH=%cd%\.venv\Scripts;%PATH%"
set "PYTHONPATH=%cd%\src;%PYTHONPATH%"

set "PYTHON_EXE="

if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
where py >nul 2>nul
if not errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=py -3"

where python >nul 2>nul
if not errorlevel 1 if not defined PYTHON_EXE set "PYTHON_EXE=python"

if not defined PYTHON_EXE (
    echo Python wurde nicht gefunden.
    echo Bitte installiere oder hinterlege eine passende Python-Umgebung fuer Bleepling.
    pause
    exit /b 1
)

echo Bleepling Debug-Start
echo Arbeitsordner: %cd%
echo PYTHONPATH: %PYTHONPATH%
echo.
%PYTHON_EXE% --version
echo.
%PYTHON_EXE% -m bleepling.app
if errorlevel 1 (
    echo.
    echo Start fehlgeschlagen.
    pause
    exit /b 1
)
echo.
echo Bleepling wurde beendet.
pause
endlocal
