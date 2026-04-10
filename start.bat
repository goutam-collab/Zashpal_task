@echo off
cd /d "%~dp0"
set "APP_PORT=5650"
set "PYEXE=%~dp0venv\Scripts\python.exe"

echo ==========================================
echo Starting ZASHPAL Arcade LLP Ops System
echo ==========================================

if not exist venv (
    echo Creating virtual environment...
    py -3 -m venv venv 2>nul
    if errorlevel 1 python -m venv venv
    if errorlevel 1 (
        echo ERROR: venv failed. Install Python ^(python.org^) or ensure py launcher works.
        pause
        exit /b 1
    )
)

if not exist "%PYEXE%" (
    echo ERROR: %PYEXE% not found. Run: py -3 -m venv venv
    pause
    exit /b 1
)

"%PYEXE%" -c "pass" >nul 2>&1
if errorlevel 1 (
    echo Broken venv ^(old Python path^) - recreating...
    rmdir /s /q "%~dp0venv" 2>nul
    py -3 -m venv venv 2>nul
    if errorlevel 1 python -m venv venv
    if not exist "%PYEXE%" (
        echo ERROR: Could not recreate venv.
        pause
        exit /b 1
    )
    "%PYEXE%" -c "pass" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: venv still broken.
        pause
        exit /b 1
    )
)

echo Installing requirements...
"%PYEXE%" -m pip install -r "%~dp0requirements.txt"

echo Starting FastAPI Server on port %APP_PORT% (LAN: 0.0.0.0)...
echo.

REM Use "python -m uvicorn" so copied/moved venvs work (uvicorn.exe may still point to old drive path).
"%PYEXE%" -m uvicorn main:app --reload --host 0.0.0.0 --port %APP_PORT%

pause
