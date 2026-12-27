# PrintFlow Express — Build 32-Bit (x86) Windows 10 EXE (No Python Required on Target PC)
# Requires 32-bit Python 3.12 (install side-by-side from python.org -> "Windows installer (32-bit)")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== PrintFlow Express 32-Bit (x86) Builder ===" -ForegroundColor Cyan

# Locate 32-bit Python via py launcher
$py32 = $null
foreach ($tag in @("-3.12-32", "-3.11-32", "-3.10-32", "-3-32")) {
    try {
        $out = & py $tag -c "import struct; print(struct.calcsize('P')*8)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out.Trim() -eq "32") {
            $py32 = $tag
            break
        }
    } catch {}
}

if (-not $py32) {
    Write-Host ""
    Write-Host "32-bit Python was NOT found on this PC." -ForegroundColor Red
    Write-Host "Install Python 3.12 (32-bit) from https://www.python.org/downloads/windows/" -ForegroundColor Yellow
    Write-Host "Choose 'Windows installer (32-bit)', then re-run .\build_exe_32bit.ps1" -ForegroundColor Yellow
    exit 1
}

Write-Host "Using 32-bit Python: py $py32" -ForegroundColor Green

# Create isolated 32-bit build venv
if (-not (Test-Path ".venv32")) {
    & py $py32 -m venv .venv32
}

$vpy = ".venv32\Scripts\python.exe"
& $vpy -m pip install --upgrade pip
& $vpy -m pip install flask qrcode[pil] Pillow pypdf python-dotenv pywin32 pyinstaller

# Clean previous 32-bit artifacts
foreach ($p in @("build32", "dist\PrintFlowExpress_x86")) {
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}

Write-Host "Building 32-bit standalone bundle..." -ForegroundColor Yellow
& $vpy -m PyInstaller `
    --noconfirm `
    --onedir `
    --console `
    --workpath "build32" `
    --name "PrintFlowExpress_x86" `
    --add-data "templates;templates" `
    --add-data "static;static" `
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
    --exclude-module "PySide6" `
    --exclude-module "shiboken6" `
    --exclude-module "matplotlib" `
    --exclude-module "numpy" `
    --exclude-module "scipy" `
    --exclude-module "pandas" `
    --exclude-module "tkinter" `
    --exclude-module "IPython" `
    --exclude-module "pytest" `
    app.py

if ($LASTEXITCODE -ne 0) {
    Write-Error "32-bit PyInstaller build failed."
}

$outDir = "dist\PrintFlowExpress_x86"
if (Test-Path ".env.example") { Copy-Item ".env.example" "$outDir\.env.example" -Force }
if (Test-Path "README.html")  { Copy-Item "README.html"  "$outDir\README.html"  -Force }
foreach ($sub in @("uploads", "printed_output", "temp", "logs", "backups")) {
    New-Item -ItemType Directory -Path "$outDir\$sub" -Force | Out-Null
}

@"
@echo off
cd /d "%~dp0"
title PrintFlow Express (32-bit)
PrintFlowExpress_x86.exe
pause
"@ | Set-Content -Path "$outDir\Start_PrintFlow.bat" -Encoding ASCII

New-Item -ItemType Directory -Path "Share_Windows10" -Force | Out-Null
$zipPath = "Share_Windows10\PrintFlowExpress_Win10_32bit.zip"
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
Compress-Archive -Path "$outDir\*" -DestinationPath $zipPath -CompressionLevel Optimal

$sz = (Get-Item $zipPath).Length / 1MB
Write-Host ("`nDONE! Created {0} ({1:N2} MB)" -f $zipPath, $sz) -ForegroundColor Green
Write-Host "Send that ZIP over WhatsApp to the 32-bit Windows 10 laptop, extract, and double-click Start_PrintFlow.bat." -ForegroundColor Cyan
Write-Host "Tip: Install SumatraPDF (32-bit) on that laptop for silent paper printing." -ForegroundColor Yellow
