# Launch a throwaway headless Chrome and capture the GUI v6 screenshot set.
#
# Chrome exits immediately when it is started from a process inside a job
# object (agent harnesses, some IDEs), so the browser has to be owned by a
# normal PowerShell session; shots.py only attaches over DevTools.
#
# Usage (PowerShell):
#   python app.py                                   # in another terminal
#   powershell -File scripts/shots.ps1               # all scenes -> tmp/shots
#   powershell -File scripts/shots.ps1 -Only discover -Width 1440
#   powershell -File scripts/shots.ps1 -Out tmp/shots -Full

param(
    [int]$DebugPort = 9334,
    [string]$BaseUrl = "http://127.0.0.1:5050",
    [string]$Out = "tmp/shots",
    [string[]]$Only = @(),
    [string[]]$Width = @(),
    [switch]$Full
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

$profile = Join-Path $env:TEMP ("tbh-shots-" + [guid]::NewGuid().ToString("n"))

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
    "--window-size=1440,1600",
    "$BaseUrl/#home"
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

    # Accept -Only discover,state and -Width 1440,390 inside one argument, both
    # from PowerShell and through `powershell.exe -File` (which joins arrays).
    $onlyNames = @()
    foreach ($entry in $Only) { $onlyNames += ($entry -split ',') | ForEach-Object { $_.Trim() } }
    $widths = @()
    foreach ($entry in $Width) {
        foreach ($part in ($entry -split '[, ]')) {
            if ($part.Trim()) { $widths += [int]$part.Trim() }
        }
    }

    $pyArgs = @("scripts/shots.py", "--debug-port", "$port", "--base-url", $BaseUrl, "--out", $Out)
    foreach ($name in $onlyNames) { if ($name) { $pyArgs += @("--only", $name) } }
    foreach ($width in $widths) { $pyArgs += @("--width", "$width") }
    if ($Full) { $pyArgs += "--full" }
    Write-Host ("capturing: only[{0}] widths[{1}]" -f ($onlyNames -join ','), ($widths -join ','))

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
