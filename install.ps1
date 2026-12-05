<#
.SYNOPSIS
  Antigravity Studio one-command launcher for Windows 10/11 (PC + Phone/Tablet LAN ready).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -Lan
#>
param(
  [switch]$Lan,
  [int]$Port = 4099,
  [int]$PanelPort = 8787
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$WebDir = Join-Path $RootDir "apps\antigravity-web"
$PanelDir = Join-Path $RootDir "apps\xiaoguo-panel"
$VenvDir = if ($env:AGY_VENV_DIR) { $env:AGY_VENV_DIR } else { Join-Path $RootDir ".venv" }
$StateDir = if ($env:AGY_STATE_DIR) { $env:AGY_STATE_DIR } else { Join-Path $HOME ".antigravity-web" }

# Load optional .env
$EnvFile = Join-Path $RootDir ".env"
if (Test-Path $EnvFile) {
  Get-Content $EnvFile | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
      $kv = $line.Split("=", 2)
      $k = $kv[0].Trim()
      $v = $kv[1].Trim().Trim('"').Trim("'")
      if ($k -and -not [Environment]::GetEnvironmentVariable($k)) {
        [Environment]::SetEnvironmentVariable($k, $v, "Process")
      }
    }
  }
}

$PythonBin = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonBin) { $PythonBin = Get-Command py -ErrorAction SilentlyContinue }
if (-not $PythonBin) {
  Write-Error "Python 3.10+ not found. Please install Python from https://www.python.org/downloads/ and re-run."
  exit 1
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
  Write-Host "[install] Creating Python virtualenv at $VenvDir ..."
  & $PythonBin.Source -m venv $VenvDir
}

Write-Host "[install] Installing Python dependencies ..."
& $VenvPy -m pip install -q -r (Join-Path $WebDir "requirements.txt")

New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
$BindAddr = if ($Lan) { "0.0.0.0" } elseif ($env:AGY_BIND) { $env:AGY_BIND } else { "127.0.0.1" }
$env:AGY_BIND = $BindAddr
$env:PORT = "$Port"
$env:AGY_STATE_DIR = $StateDir

Write-Host "[install] Starting Antigravity Web Studio ($BindAddr`:$Port) ..."
$WebLog = Join-Path $StateDir "web.log"
$WebErr = Join-Path $StateDir "web.err.log"
Start-Process -FilePath $VenvPy -ArgumentList (Join-Path $WebDir "server.py") -WorkingDirectory $WebDir -WindowStyle Hidden -RedirectStandardOutput $WebLog -RedirectStandardError $WebErr

$NodeBin = Get-Command node -ErrorAction SilentlyContinue
if ($NodeBin) {
  Write-Host "[install] Starting Xiaoguo TPS Panel (127.0.0.1:$PanelPort) ..."
  $PanelLog = Join-Path $StateDir "xiaoguo-panel.log"
  $PanelErr = Join-Path $StateDir "xiaoguo-panel.err.log"
  Start-Process -FilePath $NodeBin.Source -ArgumentList @((Join-Path $PanelDir "bin\xiaoguo-panel.mjs"), "serve", "--host", "127.0.0.1", "--port", "$PanelPort") -WorkingDirectory $PanelDir -WindowStyle Hidden -RedirectStandardOutput $PanelLog -RedirectStandardError $PanelErr
} else {
  Write-Host "[install] Skipping Xiaoguo TPS Panel (Node.js >= 22.5 not found)."
}

Start-Sleep -Seconds 2
$TokenPath = Join-Path $StateDir "token.txt"
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " Antigravity Studio is running!" -ForegroundColor Green
Write-Host " PC Browser    : http://127.0.0.1:$Port"
if ($BindAddr -eq "0.0.0.0") {
  $LanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } |
    Select-Object -First 1 -ExpandProperty IPAddress)
  if ($LanIp) {
    Write-Host " Phone/Tablet  : http://${LanIp}:$Port  (same Wi-Fi)" -ForegroundColor Yellow
  }
}
if ($NodeBin) {
  Write-Host " TPS Panel     : http://127.0.0.1:$PanelPort"
}
if (Test-Path $TokenPath) {
  $Tok = (Get-Content $TokenPath -Raw).Trim()
  Write-Host " Access Token  : $Tok"
} else {
  Write-Host " Access Token  : $TokenPath"
}
Write-Host "============================================================" -ForegroundColor Cyan
