# Updates the last Windows release to a new build the way an app updates itself (the installer with /P /R /UPDATE),
# and checks that every file is the new build's, a saved key is still there and the app starts again.
# Usage: qa\update\windows.ps1 <last release setup.exe> <new build setup.exe>. It installs and removes the app: CI only.
param([Parameter(Mandatory)][string]$Old, [Parameter(Mandatory)][string]$New)
$ErrorActionPreference = "Stop"
$app = "$env:LOCALAPPDATA\openSkydive"
$credential = "openskydive-update-check"

function Install([string]$setup, [string]$arguments) {
  $clock = [Diagnostics.Stopwatch]::StartNew()
  $process = Start-Process (Resolve-Path $setup) -ArgumentList $arguments -PassThru
  if (-not $process.WaitForExit(300000)) { $process.Kill(); throw "FAILED: $setup $arguments was still open after 300 s" }
  if ($process.ExitCode) { throw "FAILED: $setup $arguments ended with $($process.ExitCode)" }
  Write-Host "$(Split-Path -Leaf $setup) $arguments took $([int]$clock.Elapsed.TotalSeconds) s"
}
function Get-Files {
  $files = @{}
  Get-ChildItem $app -Recurse -File | Where-Object Name -ne "uninstall.exe" | ForEach-Object {
    $files[$_.FullName.Substring($app.Length + 1)] = (Get-FileHash $_.FullName -Algorithm SHA256).Hash
  }
  $files
}

Install $New "/S"
$expected = Get-Files
# _?= keeps the uninstaller in its folder, so that it can be waited for; it then cannot remove its own file.
Install "$app\uninstall.exe" "/S _?=$app"
if (Test-Path "$app\openskydive.exe") { throw "FAILED: the uninstaller left the app" }
Remove-Item "$app\uninstall.exe"

Install $Old "/S"
cmdkey /generic:$credential /user:KEY /pass:not-a-key | Out-Null
Install $New "/P /R /UPDATE"

$deadline = (Get-Date).AddSeconds(30)
do { Start-Sleep 1; $running = Get-Process openskydive -ErrorAction SilentlyContinue } until ($running -or (Get-Date) -gt $deadline)
if (-not $running) { throw "FAILED: the app did not start again after the update" }
$running | Stop-Process -Force

$found = Get-Files
$wrong = @($expected.Keys | Where-Object { $found[$_] -ne $expected[$_] })
$left = @($found.Keys | Where-Object { -not $expected.ContainsKey($_) })
Write-Host "$($expected.Count) files expected, $($wrong.Count) wrong or missing, $($left.Count) left over from the last release"
# The runtime's old files stay: a person may have added packages to it (installer-hooks.nsh).
$old = @($left | Where-Object { $_ -notlike "bridge\runtime\*" })
if ($old) { throw "FAILED: left over from the last release: $(($old | Select-Object -First 10) -join ', ')" }
if ($wrong) { throw "FAILED: not the new build's: $(($wrong | Select-Object -First 10) -join ', ')" }
if (-not ((cmdkey /list) -match $credential)) { throw "FAILED: the saved key is gone" }
cmdkey /delete:$credential | Out-Null
Write-Host "The update replaced every file, left no old one outside the runtime, kept the saved key and started the app."
