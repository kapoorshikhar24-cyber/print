# PrintFlow Express — Stop Running Server on Port 5000
param(
    [int]$Port = 5000
)

$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $conns) {
    Write-Host "No server listening on port $Port." -ForegroundColor Yellow
    exit 0
}

$pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
foreach ($procId in $pids) {
    try {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        Write-Host "Stopped PID $procId (port $Port)." -ForegroundColor Green
    } catch {
        Write-Host "Could not stop PID ${procId}: $_" -ForegroundColor Red
    }
}
