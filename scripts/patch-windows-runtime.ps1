param([Parameter(Mandatory)][string]$SitePackages)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Patch = "$PSScriptRoot\windows-runtime-patches\aiohttp.patch"
# A second setup can reuse the wheel that the first setup patched.
git -C $Root apply --directory=$SitePackages --quiet --reverse --check $Patch
if ($LASTEXITCODE) {
  git -C $Root apply --directory=$SitePackages $Patch
  if ($LASTEXITCODE) { throw "Cannot apply the Windows certificate patch to aiohttp." }
}
