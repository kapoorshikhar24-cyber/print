# Register PrintFlowAgent.exe (or print_agent.py) to auto-start when Windows logs in.
# Solves agent downtime after Windows Update restarts.
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\install_agent_startup.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "PrintFlowAgent.lnk"

$AgentExe = Join-Path $Root "Share_Agent\PrintFlowAgent.exe"
$AgentScript = Join-Path $Root "print_agent.py"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)

if (Test-Path $AgentExe) {
    $Shortcut.TargetPath = $AgentExe
    $Shortcut.WorkingDirectory = Split-Path -Parent $AgentExe
    Write-Host "Registered EXE auto-start: $AgentExe" -ForegroundColor Green
} elseif (Test-Path $AgentScript) {
    $Python = (Get-Command python.exe).Source
    $Shortcut.TargetPath = $Python
    $Shortcut.Arguments = "`"$AgentScript`""
    $Shortcut.WorkingDirectory = $Root
    Write-Host "Registered Python script auto-start: $AgentScript" -ForegroundColor Green
} else {
    throw "Neither Share_Agent\PrintFlowAgent.exe nor print_agent.py was found."
}

$Shortcut.Description = "PrintFlow Express Remote USB Print Agent"
$Shortcut.Save()
Write-Host "Shortcut created: $ShortcutPath" -ForegroundColor Cyan
Write-Host "The print agent will now start automatically whenever Windows signs in." -ForegroundColor Cyan
