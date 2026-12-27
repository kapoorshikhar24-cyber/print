# PrintFlow Express — Windows Installation Script
$ErrorActionPreference = "Stop"

Write-Host "=== PrintFlow Express Installer ===" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python is not installed or not in PATH. Install Python 3.10+ first."
}

Write-Host "Installing Python dependencies..." -ForegroundColor Yellow
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

Write-Host "Installing optional Windows silent printing packages (PySide6, pywin32)..." -ForegroundColor Yellow
python -m pip install PySide6 pywin32

if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example (edit PRINTFLOW_SECRET before production use)." -ForegroundColor Green
}

foreach ($dir in @("uploads", "printed_output", "temp", "logs", "backups")) {
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
}

Write-Host "`nInstallation complete! Start the server with: .\start_server.ps1" -ForegroundColor Green
