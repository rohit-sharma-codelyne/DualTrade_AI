<#
.SYNOPSIS
  Installs one DualTrade MT5 worker as a Windows service (one service per MT5 account/terminal).

.EXAMPLE
  .\install_worker.ps1 -Name AccountA -Port 9101 -BindIp 10.0.0.5 -BackendIp 10.0.0.2 `
      -CertFile C:\dualtrade\certs\worker.pem -KeyFile C:\dualtrade\certs\worker.key

  Requires: Python 3.11+ (64-bit), NSSM (https://nssm.cc) on PATH, an MT5 terminal installed in its
  own folder per account (portable mode), run as Administrator.
#>
param(
  [Parameter(Mandatory)] [string]$Name,
  [Parameter(Mandatory)] [int]$Port,
  [Parameter(Mandatory)] [string]$BindIp,
  [Parameter(Mandatory)] [string]$BackendIp,
  [string]$CertFile = "",
  [string]$KeyFile = "",
  [string]$InstallDir = "C:\dualtrade\worker"
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path "$InstallDir\.venv")) {
  python -m venv "$InstallDir\.venv"
  & "$InstallDir\.venv\Scripts\pip.exe" install -r "$InstallDir\requirements.txt"
}

# Generate a per-worker secret; enter the same value in the web app (MT5 Accounts > Worker Secret)
$bytes = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$secret = [Convert]::ToBase64String($bytes)

$svc = "DualTradeWorker-$Name"
$py = "$InstallDir\.venv\Scripts\python.exe"
$svcArgs = "-m dualtrade_worker.server --host $BindIp --port $Port"
if ($CertFile -and $KeyFile) { $svcArgs += " --certfile `"$CertFile`" --keyfile `"$KeyFile`"" }

nssm install $svc $py $svcArgs
nssm set $svc AppDirectory $InstallDir
nssm set $svc AppEnvironmentExtra "DT_WORKER_SECRET=$secret"
nssm set $svc Start SERVICE_AUTO_START
nssm set $svc AppRestartDelay 3000
nssm set $svc AppStdout "$InstallDir\logs\$svc.log"
nssm set $svc AppStderr "$InstallDir\logs\$svc.err.log"
nssm set $svc AppRotateFiles 1
nssm set $svc AppRotateBytes 10485760
New-Item -ItemType Directory -Force -Path "$InstallDir\logs" | Out-Null

# Only the backend may reach this worker
New-NetFirewallRule -DisplayName "$svc inbound" -Direction Inbound -Protocol TCP -LocalPort $Port `
  -RemoteAddress $BackendIp -Action Allow | Out-Null

nssm start $svc
Write-Host "Service $svc started on ${BindIp}:$Port"
Write-Host "Worker secret (store in your password manager, enter it in DualTrade, then clear this window):"
Write-Host $secret
