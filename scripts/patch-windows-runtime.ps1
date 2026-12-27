param([Parameter(Mandatory)][string]$SitePackages)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Source = "$PSScriptRoot\windows-runtime-patches"
Copy-Item "$Source\openskydive_tls.py" "$Root\$SitePackages\openskydive_tls.py" -Force
# Setup can replace one wheel and reuse the other.
foreach ($Package in @("aiohttp", "openjiuwen")) {
  $Patch = "$Source\$Package.patch"
  git -C $Root apply --directory=$SitePackages --quiet --reverse --check $Patch
  if ($LASTEXITCODE) {
    git -C $Root apply --directory=$SitePackages $Patch
    if ($LASTEXITCODE) { throw "Cannot apply the Windows certificate patch to $Package." }
  }
}
