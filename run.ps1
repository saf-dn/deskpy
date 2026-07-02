# run.ps1 — Jalankan Backend + Desktop App sekaligus
# Cara pakai: klik kanan → "Run with PowerShell"
# atau dari terminal: .\run.ps1

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  AI Desktop Agent — Starting..." -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

# Cek apakah venv ada
if (-not (Test-Path ".\venv\Scripts\python.exe")) {
    Write-Host "[ERROR] venv tidak ditemukan! Jalankan dulu:" -ForegroundColor Red
    Write-Host "  python -m venv venv" -ForegroundColor Yellow
    Write-Host "  .\venv\Scripts\pip install -r requirements.txt" -ForegroundColor Yellow
    pause
    exit 1
}

# Cek apakah .env ada
if (-not (Test-Path ".\.env")) {
    Write-Host "[ERROR] File .env tidak ditemukan! Copy dari .env.example" -ForegroundColor Red
    pause
    exit 1
}

Write-Host ""
Write-Host "[1/2] Menjalankan Backend Server di port 8000..." -ForegroundColor Green
# Jalankan uvicorn di background window terpisah
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$PWD'; .\venv\Scripts\uvicorn.exe backend.server:app --reload --port 8000" -WindowStyle Normal

# Tunggu 2 detik agar server sempat startup
Start-Sleep -Seconds 2

Write-Host "[2/2] Menjalankan Desktop App..." -ForegroundColor Green
# Jalankan GUI di terminal ini
.\venv\Scripts\python.exe main.py

Write-Host ""
Write-Host "Desktop App ditutup. Backend server masih berjalan di window lain." -ForegroundColor Yellow
