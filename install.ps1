# Install SuperAgent as a standalone command on Windows.
#
# Usage (PowerShell):
#   irm https://ai-nikolai.github.io/install.ps1 | iex
param(
  [string]$Version = $env:SUPERAGENT_VERSION,
  [string]$InstallDir = $(if ($env:SUPERAGENT_INSTALL_DIR) { $env:SUPERAGENT_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "Programs\SuperAgent" })
)

$ErrorActionPreference = "Stop"
$repo = "ai-nikolai/SuperAgent"
$asset = "superagent-windows-x64.exe"
if ($Version) {
  $cleanVersion = $Version.TrimStart("v")
  $url = "https://github.com/$repo/releases/download/v$cleanVersion/$asset"
} else {
  $url = "https://github.com/$repo/releases/latest/download/$asset"
}

Write-Host "Downloading SuperAgent (windows/x64)..."
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$target = Join-Path $InstallDir "superagent.exe"
$temp = Join-Path $InstallDir (".superagent-download-" + [guid]::NewGuid().ToString("N") + ".exe")
try {
  Invoke-WebRequest -Uri $url -OutFile $temp -UseBasicParsing
  Move-Item -Force -Path $temp -Destination $target
} finally {
  if (Test-Path $temp) { Remove-Item -Force $temp -ErrorAction SilentlyContinue }
}

& $target --version
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not (($userPath -split ";") -contains $InstallDir)) {
  [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $InstallDir).TrimStart(";"), "User")
  Write-Host "Added $InstallDir to your user PATH (open a new terminal to use 'superagent')."
}
Write-Host "Installed $target"
Write-Host "Run 'superagent' to start."
