# Open a visible Chrome window on TMH and let scripts/live.py drive it like a
# real user: clicks, hovers, scrolling and typing in real time.
#
# Chrome exits immediately when it is started from a process inside a job
# object (agent harnesses, some IDEs), so the browser is owned by this normal
# PowerShell session and live.py only attaches over DevTools.
#
# Usage (PowerShell):
#   python app.py                                  # terminal 1
#   powershell -File scripts/live.ps1              # tour, visible Chrome
#   powershell -File scripts/live.ps1 -Scenario discover -Pause 0.6
#   powershell -File scripts/live.ps1 -Scenario mobile -Width 390 -Height 844
#   powershell -File scripts/live.ps1 -Frames tmp/live -Report tmp/live.json
#   powershell -File scripts/live.ps1 -KeepOpen    # hand the window back to you
#
# Videos/18+ surfaces need the gate; the throwaway profile is pre-accepted by
# live.py unless -RespectGate is passed.

param(
    [int]$DebugPort = 9335,
    [string]$BaseUrl = "http://127.0.0.1:5050",
    [ValidateSet("tour", "discover", "finder", "selected", "roxxy", "mobile")]
    [string]$Scenario = "tour",
    [int]$Width = 1440,
    [int]$Height = 900,
    [double]$Pause = 1.0,
    [string]$Frames = "",
    [string]$Report = "",
    [switch]$Loop,
    [switch]$Headless,
    [switch]$KeepOpen,
    [switch]$RespectGate,
    [switch]$Strict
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

$profile = Join-Path $env:TEMP ("tbh-live-" + [guid]::NewGuid().ToString("n"))

# Use the requested port, or the next free one if it is already taken.
$port = $DebugPort
for ($i = 0; $i -lt 20; $i++) {
    $inUse = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if (-not $inUse) { break }
    $port++
}

$chromeArgs = @(
    "--disable-gpu",
    "--mute-audio",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-timer-throttling",
    "--remote-debugging-port=$port",
    "--user-data-dir=$profile",
    "--window-size=$Width,$($Height + 120)",
    "--window-position=80,60",
    "$BaseUrl/#home"
)
if ($Headless) { $chromeArgs = @("--headless=new") + $chromeArgs }

Write-Host "starting Chrome ($Scenario) on DevTools port $port"
if ($Headless) {
    Start-Process -FilePath $chrome -ArgumentList $chromeArgs -WindowStyle Hidden | Out-Null
} else {
    Start-Process -FilePath $chrome -ArgumentList $chromeArgs | Out-Null
}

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

    $pyArgs = @(
        "scripts/live.py",
        "--debug-port", "$port",
        "--base-url", $BaseUrl,
        "--scenario", $Scenario,
        "--width", "$Width",
        "--height", "$Height",
        "--pause", "$Pause"
    )
    if ($Frames) { $pyArgs += @("--frames", $Frames) }
    if ($Report) { $pyArgs += @("--report", $Report) }
    if ($Loop) { $pyArgs += "--loop" }
    if ($Headless) { $pyArgs += "--headless" }
    if ($KeepOpen) { $pyArgs += "--keep-open" }
    if ($RespectGate) { $pyArgs += "--respect-gate" }
    if ($Strict) { $pyArgs += "--strict" }

    Push-Location $repo
    try {
        & python @pyArgs
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
} finally {
    if (-not $KeepOpen) {
        Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" |
            Where-Object { $_.CommandLine -like "*$profile*" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Remove-Item $profile -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit $code
