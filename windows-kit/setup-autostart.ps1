$ErrorActionPreference = 'Stop'

$kit = $PSScriptRoot
$pythonw = Join-Path $kit 'python\pythonw.exe'
$daemon = Join-Path $kit 'deck.py'
$gui = Join-Path $kit 'deck_gui.py'
$icon = Join-Path $kit 'deckd.ico'

if (-not (Test-Path $pythonw)) { throw "missing $pythonw" }
if (-not (Test-Path $daemon)) { throw "missing $daemon" }

# Startup entry: a small VBS that starts the daemon hidden at logon.
$startup = [Environment]::GetFolderPath('Startup')
$vbsPath = Join-Path $startup 'deckd-autostart.vbs'
$vbs = @(
  "' deckd autostart - starts the deckd daemon hidden at logon."
  'Set sh = CreateObject("WScript.Shell")'
  ('sh.CurrentDirectory = "' + $kit + '"')
  ('sh.Run """' + $pythonw + '"" ""' + $daemon + '""", 0, False')
) -join "`r`n"
Set-Content -Path $vbsPath -Value $vbs -Encoding Unicode

# Start Menu shortcut for the GUI app manager.
$ws = New-Object -ComObject WScript.Shell
$lnkPath = Join-Path ([Environment]::GetFolderPath('Programs')) 'deckd.lnk'
$lnk = $ws.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = '"' + $gui + '"'
$lnk.WorkingDirectory = $kit
$lnk.Description = 'deckd stream deck manager'
if (Test-Path $icon) { $lnk.IconLocation = $icon }
$lnk.Save()

Write-Host ''
Write-Host 'Autostart installed:' $vbsPath
Write-Host 'Start Menu shortcut:' $lnkPath
Write-Host ''
