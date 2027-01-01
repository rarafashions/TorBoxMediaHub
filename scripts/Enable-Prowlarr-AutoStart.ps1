[CmdletBinding(SupportsShouldProcess = $true)]
param()

$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $WhatIfPreference -and -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script from PowerShell as Administrator.'
}

$service = Get-Service -Name 'Prowlarr' -ErrorAction SilentlyContinue
if ($null -eq $service) {
    throw 'The Prowlarr Windows service was not found. Install the service before running this script.'
}

if ($PSCmdlet.ShouldProcess('Prowlarr service', 'Set startup type to Automatic')) {
    Set-Service -Name $service.Name -StartupType Automatic
}

if ($service.Status -ne 'Running' -and $PSCmdlet.ShouldProcess('Prowlarr service', 'Start')) {
    Start-Service -Name $service.Name
    $service.WaitForStatus([System.ServiceProcess.ServiceControllerStatus]::Running, [TimeSpan]::FromSeconds(30))
}

if (-not $WhatIfPreference) {
    $service.Refresh()
    $details = Get-CimInstance Win32_Service -Filter "Name = 'Prowlarr'"
    Write-Host "Prowlarr service: $($service.Status); startup: $($details.StartMode)."
}
