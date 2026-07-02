@echo off
title AI Desktop Agent
echo ==================================================
echo   AI Desktop Agent - Starting...
echo ==================================================
echo.

:: Cek venv
if not exist "venv\Scripts\python.exe" (
    echo [ERROR] venv tidak ditemukan!
    echo Jalankan: python -m venv venv
    echo Lalu: venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

:: Cek .env
if not exist ".env" (
    echo [ERROR] File .env tidak ditemukan!
    pause
    exit /b 1
)

echo [1/2] Menjalankan Backend Server di port 8000...
start "AI Agent - Backend" cmd /k "venv\Scripts\activate && venv\Scripts\uvicorn.exe backend.server:app --reload --port 8000"

:: Tunggu backend startup
timeout /t 3 /nobreak > nul

echo [2/2] Menjalankan Desktop App...
venv\Scripts\python.exe main.py

echo.
echo Desktop App ditutup.
pause
