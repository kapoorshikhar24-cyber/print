# Build PrintFlowPrint.exe using the built-in Windows .NET Framework 4.8 C# compiler (csc.exe).
# Produces a tiny (~20-40 KB) native Windows executable with zero third-party dependencies.
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $ScriptDir "PrintFlowPrint.cs"
$OutExe = Join-Path $ScriptDir "PrintFlowPrint.exe"
$ShareExe = Join-Path (Split-Path -Parent $ScriptDir) "Share_Agent\PrintFlowPrint.exe"

$Csc = Get-ChildItem "C:\Windows\Microsoft.NET\Framework64\v4.*\csc.exe" -ErrorAction SilentlyContinue | Select-Object -Last 1
if (-not $Csc) {
    throw "Could not find Windows csc.exe (.NET Framework 4.x)."
}

$FwDir = Split-Path -Parent $Csc.FullName
$FacadeDir = Get-ChildItem "C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.*\Facades" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
$WinMd = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\UnionMetadata\*\Windows.winmd" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
$FoundContract = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\References\*\Windows.Foundation.FoundationContract\*\Windows.Foundation.FoundationContract.winmd" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1
$UnivContract = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\References\*\Windows.Foundation.UniversalApiContract\*\Windows.Foundation.UniversalApiContract.winmd" -ErrorAction SilentlyContinue | Sort-Object FullName | Select-Object -Last 1

$Refs = @(
    (Join-Path $FwDir "System.dll"),
    (Join-Path $FwDir "System.Core.dll"),
    (Join-Path $FwDir "System.Drawing.dll"),
    (Join-Path $FwDir "System.Runtime.WindowsRuntime.dll")
)

if ($FacadeDir) {
    $Refs += (Join-Path $FacadeDir.FullName "System.Runtime.dll")
    $Refs += (Join-Path $FacadeDir.FullName "System.Runtime.InteropServices.WindowsRuntime.dll")
}

if ($FoundContract -and $UnivContract) {
    $Refs += $FoundContract.FullName
    $Refs += $UnivContract.FullName
} elseif ($WinMd) {
    $Refs += $WinMd.FullName
} else {
    $Refs += "C:\Windows\System32\WinMetadata\Windows.Data.winmd"
    $Refs += "C:\Windows\System32\WinMetadata\Windows.Foundation.winmd"
    $Refs += "C:\Windows\System32\WinMetadata\Windows.Storage.winmd"
}

$ArgsList = @("/nologo", "/target:exe", "/optimize+", "/platform:anycpu", "/out:$OutExe")
foreach ($r in $Refs) {
    if (Test-Path $r) {
        $ArgsList += "/r:$r"
    }
}
$ArgsList += $Src

Write-Host "Compiling PrintFlowPrint.exe using $($Csc.FullName)..."
& $Csc.FullName @ArgsList
if ($LASTEXITCODE -ne 0) {
    throw "Compilation failed with exit code $LASTEXITCODE"
}

$Info = Get-Item $OutExe
Write-Host ("SUCCESS: {0} ({1:N1} KB)" -f $Info.FullName, ($Info.Length / 1KB))

$ShareDir = Split-Path -Parent $ShareExe
if (Test-Path $ShareDir) {
    Copy-Item -Path $OutExe -Destination $ShareExe -Force
    Write-Host "Copied to: $ShareExe"
}
