@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "ROOT=%~dp0"
set "STAGE=%ROOT%_deploy_stage_nodb"
set "OUTZIP=%ROOT%zashpal_ops_deploy_nodb.zip"

echo ===============================================
echo Building Zashpal Ops deploy package (NO DB)
echo ===============================================
echo.

if exist "%STAGE%" (
    echo Cleaning old staging folder...
    rmdir /s /q "%STAGE%"
)
mkdir "%STAGE%"

echo Copying project files...
robocopy "%ROOT%" "%STAGE%" /E /NFL /NDL /NJH /NJS /NP ^
 /XD ".git" ".pytest_cache" "__pycache__" "venv" "archives" "backups" "logs" "uploads" ".codex" "mobile-wrapper\build" ^
 /XF ".env" "*.db" "*.db-shm" "*.db-wal" "deploy.zip" "deploy_no_db.zip" "zashpal_ops_deploy_nodb.zip"

set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 (
    echo ERROR: File copy failed. Robocopy exit code: %RC%
    rmdir /s /q "%STAGE%"
    exit /b 1
)

echo Ensuring starter env template exists...
if not exist "%STAGE%\.env" (
    if exist "%STAGE%\.env.example" (
        copy /Y "%STAGE%\.env.example" "%STAGE%\.env" >nul
    )
)

if exist "%OUTZIP%" del /f /q "%OUTZIP%"

echo Creating zip package...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%OUTZIP%' -CompressionLevel Optimal -Force"
if errorlevel 1 (
    echo ERROR: Zip creation failed.
    rmdir /s /q "%STAGE%"
    exit /b 1
)

echo Cleaning staging folder...
rmdir /s /q "%STAGE%"

echo.
echo DONE: %OUTZIP%
echo Deploy on other system:
echo   1^) Extract zip
echo   2^) Edit .env
echo   3^) Run start.bat
echo.
pause
