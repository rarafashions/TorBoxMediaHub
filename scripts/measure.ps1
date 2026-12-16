# Launch a throwaway headless Chrome and run scripts/measure.py against it.
#
# Chrome on Windows refuses to stay alive when it is started from a process
# that lives inside a job object (agent harnesses and some IDEs do this): it
# tries to relaunch itself outside the job, fails, and exits. Starting Chrome
# from a normal PowerShell session avoids that, so this wrapper owns the
# browser and measure.py only attaches over DevTools.
#
# Usage (PowerShell):
#   python app.py                                   # in another terminal
#   powershell -File scripts/measure.ps1            # all four Discovery tabs
#   powershell -File scripts/measure.ps1 -Tab indo -Viewport 1440
#   powershell -File scripts/measure.ps1 -NoGate -Json report.json

param(
    [int]$DebugPort = 9333,
    [string]$BaseUrl = "http://127.0.0.1:5050",
    [string[]]$Tab = @(),
    [string[]]$Viewport = @(),
    [switch]$NoGate,
    [string]$Json
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot

$chromeCandidates = @(
    "C:\Program Files\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe")
)
$chrome = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $chrome) { throw "Google Chrome not found." }

try {
    Invoke-WebRequest "$BaseUrl/" -UseBasicParsing -TimeoutSec 5 | Out-Null
} catch {
    throw "No app on $BaseUrl. Start it first: python app.py"
}

$profile = Join-Path $env:TEMP ("tbh-measure-" + [guid]::NewGuid().ToString("n"))

# Use the requested port, or the next free one if it is already taken.
$port = $DebugPort
for ($i = 0; $i -lt 20; $i++) {
    $inUse = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if (-not $inUse) { break }
    $port++
}

$chromeArgs = @(
    "--headless=new",
    "--disable-gpu",
    "--mute-audio",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--remote-debugging-port=$port",
    "--user-data-dir=$profile",
    "--window-size=1440,1000",
    "$BaseUrl/#discover"
)

Write-Host "starting headless Chrome on port $port"
Start-Process -FilePath $chrome -ArgumentList $chromeArgs -WindowStyle Hidden | Out-Null

try {
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            Invoke-WebRequest "http://127.0.0.1:$port/json/version" -UseBasicParsing -TimeoutSec 1 | Out-Null
            $ready = $true
            break
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $ready) { throw "Chrome did not open DevTools on port $port." }

    # Accept both -Tab movies,adult / -Viewport 1440,860 from inside PowerShell
    # and through `powershell.exe -File`, which arrives as one comma-joined
    # string (and must not be cast straight to [int[]]: "1440,860" is 1440860).
    $tabNames = @()
    foreach ($entry in $Tab) { $tabNames += ($entry -split ',') | ForEach-Object { $_.Trim() } }
    $widths = @()
    foreach ($entry in $Viewport) {
        foreach ($part in ($entry -split '[, ]')) {
            if ($part.Trim()) { $widths += [int]$part.Trim() }
        }
    }

    $pyArgs = @("scripts/measure.py", "--debug-port", "$port", "--base-url", $BaseUrl)
    foreach ($name in $tabNames) { if ($name) { $pyArgs += @("--tab", $name) } }
    foreach ($width in $widths) { $pyArgs += @("--viewport", "$width") }
    if ($NoGate) { $pyArgs += "--no-gate" }
    if ($Json) { $pyArgs += @("--json", $Json) }
    Write-Host ("measuring: tabs[{0}] viewports[{1}]" -f ($tabNames -join ','), ($widths -join ','))

    Push-Location $repo
    try {
        & python @pyArgs
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
} finally {
    Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" |
        Where-Object { $_.CommandLine -like "*$profile*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Remove-Item $profile -Recurse -Force -ErrorAction SilentlyContinue
}

exit $code
