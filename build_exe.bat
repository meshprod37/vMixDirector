@echo off
setlocal enabledelayedexpansion
title Building VMixDirector.exe

echo =========================================================
echo       vMix Automation Studio - Windows Build
echo =========================================================

:: Check if Python is installed
python --version >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Python is not found in PATH!
    echo Please install Python 3.10+ from python.org and check "Add Python to PATH".
    pause
    exit /b 1
)

echo [1/3] Installing and verifying dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Failed to install requirements!
    pause
    exit /b %ERRORLEVEL%
)

echo.
echo [2/3] Compiling standalone executable with PyInstaller...
python -m PyInstaller --noconfirm --onefile --windowed --name "VMixDirector" --paths . --paths src src\main.py
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] PyInstaller compilation failed!
    pause
    exit /b %ERRORLEVEL%
)

echo.
echo [3/3] Cleaning up temporary build artifacts...
if exist "build" (
    echo Removing temporary build folder...
    rmdir /s /q "build"
)
if exist "VMixDirector.spec" (
    echo Removing build spec file...
    del /f /q "VMixDirector.spec"
)

echo.
echo =========================================================
echo [SUCCESS] Build completed successfully!
echo Executable: dist\VMixDirector.exe
echo You can now copy and distribute dist\VMixDirector.exe.
echo =========================================================
echo.
pause

