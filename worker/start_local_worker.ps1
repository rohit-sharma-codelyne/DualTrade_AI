<#
.SYNOPSIS
  Start one DualTrade MT5 worker in the foreground for local development.

.EXAMPLE
  .\start_local_worker.ps1 -Port 9101 -Secret "LOCAL_DEV_SECRET_EXNESS_CHANGE_ME_32"

.EXAMPLE
  # Protocol test without a real MT5 terminal:
  .\start_local_worker.ps1 -Port 9101 -Secret "LOCAL_DEV_SECRET_EXNESS_CHANGE_ME_32" -DevFake
#>
param(
  [Parameter(Mandatory)] [int]$Port,
  [Parameter(Mandatory)] [string]$Secret,
  [string]$HostAddress = "127.0.0.1",
  [switch]$DevFake
)

$ErrorActionPreference = "Stop"
if ($Secret.Length -lt 24) {
  throw "Secret must be at least 24 characters (same value you enter in DualTrade MT5 Accounts)."
}

$env:DT_WORKER_SECRET = $Secret
$fakeArgs = @()
if ($DevFake) {
  $fakeArgs = @("--dev-fake")
  Write-Host "DEV FAKE MT5 mode — not for real broker trading."
}
Write-Host "Starting DualTrade worker on http://${HostAddress}:${Port}"
Write-Host "Health: http://${HostAddress}:${Port}/healthz"
Write-Host "Enter this secret in the DualTrade account form Worker Secret field."
python -m dualtrade_worker.server --host $HostAddress --port $Port @fakeArgs
