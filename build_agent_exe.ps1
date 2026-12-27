# Build & Sign PrintFlowAgent.exe (Standalone Windows 10/11 64-bit USB Print Agent)
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\build_agent_exe.ps1
#
# To sign with a commercial CA certificate (DigiCert/Sectigo/SSL.com) instead of
# the local self-signed test certificate, place your certificate at .\codesign.pfx
# and set $env:CODESIGN_PASSWORD before running this script.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$OutDir = Join-Path $Root "Share_Agent"
$WorkDir = Join-Path $Root "build_agent"
if (Test-Path $OutDir) { Remove-Item $OutDir -Recurse -Force }
if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

Write-Host "==> Building PrintFlowAgent.exe with PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --console `
  --name "PrintFlowAgent" `
  --distpath $OutDir `
  --workpath $WorkDir `
  --specpath $WorkDir `
  --exclude-module matplotlib `
  --exclude-module numpy `
  --exclude-module scipy `
  --exclude-module pandas `
  --exclude-module tkinter `
  --exclude-module IPython `
  --exclude-module pytest `
  --exclude-module PySide6 `
  --exclude-module PIL `
  "print_agent.py"

$ExePath = Join-Path $OutDir "PrintFlowAgent.exe"
if (-not (Test-Path $ExePath)) {
  throw "Build failed: $ExePath was not created."
}

# Copy qt_print.py if needed as companion helper and sample agent_config.json
$SampleCfg = @'
{
  "server": "https://your-app.vercel.app",
  "admin_id": "your_admin_username",
  "printer": "",
  "name": "Counter-1-PC",
  "key": "",
  "interval": 5.0,
  "check_interval": 60.0,
  "self_delete": true
}
'@
Set-Content -Path (Join-Path $OutDir "agent_config.json") -Value $SampleCfg -Encoding UTF8

$Bat = @'
@echo off
title PrintFlow Express - USB Print Agent
cd /d "%~dp0"
PrintFlowAgent.exe
pause
'@
Set-Content -Path (Join-Path $OutDir "Start_Agent.bat") -Value $Bat -Encoding ASCII

# Code-sign the EXE
$PfxPath = Join-Path $Root "codesign.pfx"
if (Test-Path $PfxPath) {
  Write-Host "==> Signing with commercial certificate ($PfxPath)..." -ForegroundColor Green
  $pw = if ($env:CODESIGN_PASSWORD) { ConvertTo-SecureString $env:CODESIGN_PASSWORD -AsPlainText -Force } else { Read-Host "Enter PFX password" -AsSecureString }
  $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($PfxPath, $pw)
} else {
  Write-Host "==> No codesign.pfx found. Creating local self-signed dev certificate..." -ForegroundColor Yellow
  $cert = New-SelfSignedCertificate `
    -Type CodeSigningCert `
    -Subject "CN=PrintFlow Express Local Dev" `
    -CertStoreLocation "Cert:\CurrentUser\My" `
    -NotAfter (Get-Date).AddYears(2)
  $CerOut = Join-Path $OutDir "PrintFlow_DevCert.cer"
  Export-Certificate -Cert $cert -FilePath $CerOut | Out-Null
  Write-Host "    Exported public cert: $CerOut" -ForegroundColor DarkGray
  Write-Host "    NOTE: Self-signed certs are trusted only on PCs that install the .cer." -ForegroundColor Yellow
  Write-Host "    For zero SmartScreen warnings on customer PCs, supply a CA-issued codesign.pfx." -ForegroundColor Yellow
}

$sig = Set-AuthenticodeSignature -FilePath $ExePath -Certificate $cert -HashAlgorithm SHA256
Write-Host "==> Signature status: $($sig.Status) ($($sig.StatusMessage))" -ForegroundColor Cyan

$SizeMB = [Math]::Round((Get-Item $ExePath).Length / 1MB, 2)
Write-Host ""
Write-Host "DONE! Built & signed: $ExePath ($SizeMB MB)" -ForegroundColor Green
