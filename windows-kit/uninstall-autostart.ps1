$ErrorActionPreference = 'Continue'

$startup = [Environment]::GetFolderPath('Startup')
$vbsPath = Join-Path $startup 'deckd-autostart.vbs'
$lnkPath = Join-Path ([Environment]::GetFolderPath('Programs')) 'deckd.lnk'

foreach ($path in @($vbsPath, $lnkPath)) {
  if (Test-Path $path) {
    Remove-Item $path -Force
    Write-Host 'removed' $path
  }
}

Write-Host ''
Write-Host 'Autostart removed. Program files and config.yaml were not touched.'
Write-Host ''
