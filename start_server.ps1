# PrintFlow Express — Start Server (with auto-restart on crash)
param(
    [int]$Port = 5000,
    [switch]$NoRestart
)

$env:PORT = "$Port"
Set-Location $PSScriptRoot

Write-Host "Starting PrintFlow Express on port $Port..." -ForegroundColor Cyan

do {
    python -u app.py
    $code = $LASTEXITCODE
    if ($NoRestart -or $code -eq 0) {
        break
    }
    Write-Host "Server exited with code $code. Restarting in 3 seconds... (Press Ctrl+C to stop)" -ForegroundColor Yellow
    Start-Sleep -Seconds 3
} while ($true)
