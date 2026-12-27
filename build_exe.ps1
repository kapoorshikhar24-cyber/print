# PrintFlow Express — Build Standalone Windows EXE (No Python Required on Target PC)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== PrintFlow Express EXE Builder ===" -ForegroundColor Cyan

# Ensure PyInstaller is installed
python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing PyInstaller..." -ForegroundColor Yellow
    python -m pip install pyinstaller
}

# Clean previous build artifacts
foreach ($p in @("build", "dist\PrintFlowExpress")) {
    if (Test-Path $p) {
        Remove-Item -Recurse -Force $p
    }
}

Write-Host "Building standalone bundle (this may take 1-3 minutes)..." -ForegroundColor Yellow

python -m PyInstaller `
    --noconfirm `
    --onedir `
    --console `
    --name "PrintFlowExpress" `
    --add-data "templates;templates" `
    --add-data "static;static" `
    --hidden-import "qt_print" `
    --hidden-import "config" `
    --hidden-import "routes.extended_routes" `
    --hidden-import "services.pricing_service" `
    --hidden-import "services.pdf_service" `
    --hidden-import "services.printer_service" `
    --hidden-import "services.cleanup_service" `
    --hidden-import "win32print" `
    --hidden-import "win32api" `
    --hidden-import "pypdf" `
    --hidden-import "PIL" `
    --hidden-import "qrcode" `
    --hidden-import "dotenv" `
    --hidden-import "PySide6.QtCore" `
    --hidden-import "PySide6.QtGui" `
    --hidden-import "PySide6.QtPdf" `
    --hidden-import "PySide6.QtPrintSupport" `
    --hidden-import "PySide6.QtWidgets" `
    --exclude-module "matplotlib" `
    --exclude-module "numpy" `
    --exclude-module "scipy" `
    --exclude-module "pandas" `
    --exclude-module "tkinter" `
    --exclude-module "IPython" `
    --exclude-module "pytest" `
    app.py

if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
}

# Copy optional helper files into the dist folder
$outDir = "dist\PrintFlowExpress"
if (Test-Path ".env.example") { Copy-Item ".env.example" "$outDir\.env.example" -Force }
if (Test-Path "README.html")  { Copy-Item "README.html"  "$outDir\README.html"  -Force }

foreach ($sub in @("uploads", "printed_output", "temp", "logs", "backups")) {
    New-Item -ItemType Directory -Path "$outDir\$sub" -Force | Out-Null
}

# Create a double-click launcher that stays open if an error occurs
@"
@echo off
cd /d "%~dp0"
title PrintFlow Express
PrintFlowExpress.exe
pause
"@ | Set-Content -Path "$outDir\Start_PrintFlow.bat" -Encoding ASCII

Write-Host "`nBuild complete!" -ForegroundColor Green
Write-Host "Copy the entire folder '$outDir' to any Windows 10/11 PC (no Python needed)." -ForegroundColor Cyan
Write-Host "Run: $outDir\PrintFlowExpress.exe" -ForegroundColor Cyan
