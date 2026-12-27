# PrintFlow Express — Start Remote Designated Print Station Agent
param(
    [Parameter(Mandatory = $true)]
    [string]$Server,
    [string]$Name = $env:COMPUTERNAME,
    [string]$Printer = "",
    [string]$Key = "",
    [double]$Interval = 2.0
)

Set-Location $PSScriptRoot
$argsList = @("-u", "print_agent.py", "--server", $Server, "--name", $Name, "--interval", "$Interval")
if ($Printer) { $argsList += @("--printer", $Printer) }
if ($Key) { $argsList += @("--key", $Key) }

Write-Host "Starting Print Station Agent '$Name' -> $Server" -ForegroundColor Cyan
python @argsList
