@echo off
setlocal
cd /d "%~dp0" || exit /b 1

echo Stopping existing TorBox Media Hub server on port 15051 (if running)...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$pids = Get-NetTCPConnection -LocalPort 15051 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique; " ^
  "if (-not $pids) { $pids = netstat -ano | Select-String ':15051\s+.*LISTENING\s+(\d+)' | ForEach-Object { $_.Matches[0].Groups[1].Value } | Select-Object -Unique }; " ^
  "foreach ($p in $pids) { if ($p -and $p -ne '0') { Write-Host ('Stopping PID ' + $p + '...'); Stop-Process -Id ([int]$p) -Force -ErrorAction SilentlyContinue } }; " ^
  "Start-Sleep -Milliseconds 800"

call "%~dp0Start-Cinematic-5051.cmd"
