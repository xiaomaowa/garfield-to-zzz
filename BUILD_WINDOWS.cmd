@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Garfield to ZZZ - Windows Build

set "APP_VERSION=1.4.9"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "BUILD_STAMP=%%i"
set "LOG=build-log-%BUILD_STAMP%.txt"
echo Garfield to ZZZ %APP_VERSION% build started %DATE% %TIME% > "%LOG%"

echo ============================================
echo  Garfield to ZZZ %APP_VERSION% one-click build
echo  Steps: venv, install deps, run tests, package
echo  Build log: %LOG%
echo ============================================
echo.

rem ---------- 1. Find Python ----------
set "PY_CMD="
py -3.12 --version >nul 2>nul && set "PY_CMD=py -3.12"
if not defined PY_CMD py -3 --version >nul 2>nul && set "PY_CMD=py -3"
if not defined PY_CMD python --version >nul 2>nul && set "PY_CMD=python"
if defined PY_CMD goto python_ok
echo [ERROR] Python not found. Install Python 3.12 and tick Add Python to PATH:
echo         https://www.python.org/downloads/windows/
echo [ERROR] Python not found >> "%LOG%"
pause
exit /b 1
:python_ok
echo Using Python: %PY_CMD%
%PY_CMD% --version
%PY_CMD% --version >> "%LOG%" 2>&1

rem ---------- 2. Virtual environment ----------
if exist ".venv\Scripts\python.exe" goto venv_ok
echo Creating virtual environment .venv ...
%PY_CMD% -m venv .venv >> "%LOG%" 2>&1
if not errorlevel 1 goto venv_ok
echo [ERROR] Failed to create virtual environment. See %LOG%
pause
exit /b 1
:venv_ok
set "VPY=.venv\Scripts\python.exe"

rem ---------- 3. Install dependencies ----------
echo Installing dependencies. First run needs internet and may take minutes.
"%VPY%" -m pip install --upgrade pip >> "%LOG%" 2>&1
"%VPY%" -m pip install -r requirements.txt pyinstaller >> "%LOG%" 2>&1
if not errorlevel 1 goto deps_ok
echo [ERROR] Dependency install failed. Check network and retry. See %LOG%
powershell -NoProfile -Command "Get-Content '%LOG%' -Tail 30"
pause
exit /b 1
:deps_ok

rem ---------- 4. Run core tests ----------
echo Running core tests with fake SMTP. No real mail will be sent.
"%VPY%" -m unittest discover -s tests >> "%LOG%" 2>&1
if not errorlevel 1 goto tests_ok
echo [ERROR] Tests failed. Packaging stopped. See %LOG%
powershell -NoProfile -Command "Get-Content '%LOG%' -Tail 40"
pause
exit /b 1
:tests_ok
echo Tests passed.

rem ---------- 5. PyInstaller portable build ----------
echo Packaging portable app into dist\GarfieldToZZZ ...
"%VPY%" -m PyInstaller --noconfirm --clean resume_mail_assistant.spec >> "%LOG%" 2>&1
if not errorlevel 1 goto pack_ok
echo [ERROR] PyInstaller failed. See %LOG%
powershell -NoProfile -Command "Get-Content '%LOG%' -Tail 40"
pause
exit /b 1
:pack_ok
if exist "dist\GarfieldToZZZ\GarfieldToZZZ.exe" goto exe_ok
echo [ERROR] Build finished but dist\GarfieldToZZZ\GarfieldToZZZ.exe not found.
pause
exit /b 1
:exe_ok
echo Portable app ready: %CD%\dist\GarfieldToZZZ\GarfieldToZZZ.exe

rem ---------- 6. Dependency list and checksums ----------
if not exist dist mkdir dist
"%VPY%" -m pip freeze > "dist\requirements-freeze.txt"
echo Dependency list: dist\requirements-freeze.txt
echo. >> "%LOG%"
echo ===== pip freeze ===== >> "%LOG%"
type "dist\requirements-freeze.txt" >> "%LOG%"
echo Garfield to ZZZ %APP_VERSION% SHA256 %DATE% %TIME% > "dist\SHA256SUMS.txt"
certutil -hashfile "dist\GarfieldToZZZ\GarfieldToZZZ.exe" SHA256 >> "dist\SHA256SUMS.txt"
type "dist\SHA256SUMS.txt" >> "%LOG%"

rem ---------- 7. Inno Setup installer, optional ----------
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
where ISCC >nul 2>nul && set "ISCC=ISCC"
if defined ISCC goto inno_build
echo.
echo [NOTE] Inno Setup not found. Portable app only:
echo        dist\GarfieldToZZZ\GarfieldToZZZ.exe
echo        Double-click to run. Copy the whole folder to another PC if needed.
echo        For an installer, install free Inno Setup 6 and run this script again:
echo        https://jrsoftware.org/isdl.php
goto done
:inno_build
echo Building installer with Inno Setup ...
"%ISCC%" installer.iss >> "%LOG%" 2>&1
if not errorlevel 1 goto inno_ok
echo [WARNING] Installer build failed, but portable app is ready: dist\GarfieldToZZZ
echo [WARNING] Installer build failed >> "%LOG%"
powershell -NoProfile -Command "Get-Content '%LOG%' -Tail 40"
goto done
:inno_ok
echo Installer ready: %CD%\dist\GarfieldToZZZ-Setup-%APP_VERSION%.exe
certutil -hashfile "dist\GarfieldToZZZ-Setup-%APP_VERSION%.exe" SHA256 >> "dist\SHA256SUMS.txt"

:done
echo.
echo Build complete. Version %APP_VERSION%. Log %LOG%. Checksums dist\SHA256SUMS.txt
echo Build complete. Version %APP_VERSION% >> "%LOG%"
pause
endlocal
