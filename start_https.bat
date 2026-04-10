@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%~dp0"
set "APP_PORT=5650"
set "PYEXE=%ROOT%venv\Scripts\python.exe"
set "SSLDIR=%ROOT%dev_ssl"

echo ==========================================
echo ZASHPAL Ops - HTTPS (local / LAN)
echo ==========================================
echo.

echo [Step 1/5] Port %APP_PORT% check...
netstat -ano 2>nul | findstr ":%APP_PORT%" | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo [WARNING] Port %APP_PORT% pe pehle se koi LISTEN kar raha hai.
    echo           Pehle start.bat / uvicorn band karein.
    echo.
)

echo [Step 2/5] Virtual environment...
if not exist venv (
    echo          venv nahi mila - bana rahe hain...
    py -3 -m venv venv 2>nul
    if errorlevel 1 python -m venv venv
    if errorlevel 1 (
        echo ERROR: venv ban nahi paya. Windows par "py" launcher ya python.org se Python install karein ^(Add to PATH^).
        goto :end_pause
    )
)

if not exist "%PYEXE%" (
    echo ERROR: %PYEXE% nahi mila.
    goto :end_pause
)

REM Agar base Python uninstall / move ho gaya ho to purana venv chalta nahi ^(Python314 path error^).
"%PYEXE%" -c "pass" >nul 2>&1
if errorlevel 1 (
    echo.
    echo [FIX] venv purane Python path par tha ^(executable missing^). Naya venv bana rahe hain...
    rmdir /s /q "%ROOT%venv" 2>nul
    py -3 -m venv venv 2>nul
    if errorlevel 1 python -m venv venv
    if not exist "%PYEXE%" (
        echo ERROR: naya venv ban nahi paya. CMD mein try karein:
        echo   py -3 -m venv "%ROOT%venv"
        goto :end_pause
    )
    "%PYEXE%" -c "pass" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: venv ab bhi theek nahi. Python reinstall karein.
        goto :end_pause
    )
    echo          naya venv OK.
    echo.
)

echo [Step 3/5] Python packages ^(agar zarurat ho to network lag sakta hai^)...
"%PYEXE%" -c "import uvicorn" 2>nul
if errorlevel 1 (
    echo          uvicorn missing - pip install chal raha hai ^(max ~2 min, timeout 120s^)...
    "%PYEXE%" -m pip install --timeout 120 --retries 3 -r "%ROOT%requirements.txt"
    if errorlevel 1 (
        echo.
        echo ERROR: pip install fail ^(internet / firewall / proxy^).
        echo Manual: "%PYEXE%" -m pip install -r "%ROOT%requirements.txt"
        goto :end_pause
    )
    echo          pip OK.
) else (
    echo          uvicorn already installed - pip skip.
)

echo [Step 4/5] LAN IPv4 ^(certificate ke liye^)...
set "LANIP="
REM NOTE: goto inside for^(...^) breaks cmd.exe - use first matching IP only.
for /f "tokens=2 delims=:" %%a in ('ipconfig 2^>nul ^| findstr /i "IPv4"') do (
    if "!LANIP!"=="" (
        set "CAND=%%a"
        set "CAND=!CAND: =!"
        if not "!CAND!"=="" (
            if not "!CAND:~0,4!"=="127." if not "!CAND:~0,4!"=="169." (
                set "LANIP=!CAND!"
            )
        )
    )
)
if "!LANIP!"=="" set "LANIP=127.0.0.1"
echo          Detected LAN IP: !LANIP!

if not exist "%SSLDIR%\cert.pem" (
    echo [Step 5/5] SSL certificate bana rahe hain...
    "%PYEXE%" "%ROOT%scripts\generate_dev_ssl.py" !LANIP!
    if errorlevel 1 (
        echo.
        echo Certificate fail. Try manually:
        echo   "%PYEXE%" "%ROOT%scripts\generate_dev_ssl.py" AAPKA_IPV4
        goto :end_pause
    )
    echo          dev_ssl\cert.pem ready.
) else (
    echo [Step 5/5] Purana cert use: dev_ssl\cert.pem
    echo          SSL problem ho to: dev_ssl folder delete karein, phir yeh bat dubara chalayein.
)

echo.
echo  Browser ^(https only^):
echo     Same PC:     https://127.0.0.1:%APP_PORT%/
echo     Phone/LAN:   https://!LANIP!:%APP_PORT%/
echo  Self-signed: Advanced - Proceed ^(unsafe^) ek baar allow karein.
echo  Phone + LAN: Chrome menu se "Add to Home screen" use karein agar Install na dikhe.
echo.
echo Starting uvicorn HTTPS...
echo.

"%PYEXE%" -m uvicorn main:app --host 0.0.0.0 --port %APP_PORT% --ssl-keyfile="%SSLDIR%\key.pem" --ssl-certfile="%SSLDIR%\cert.pem"
set "UVERR=!ERRORLEVEL!"

echo.
if not "!UVERR!"=="0" (
    echo Server exit / error ^(code !UVERR!^).
    echo - uvicorn: "%PYEXE%" -m pip install uvicorn
    echo - SSL files: "%SSLDIR%\cert.pem" and key.pem
    echo - Port %APP_PORT% busy: dusra server band karein
)

:end_pause
echo.
pause
