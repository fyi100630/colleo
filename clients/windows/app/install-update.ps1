# Written by Colleo for its own updates: waits until the app has ended, installs the verified MSI, opens the app again.
param([int] $App, [string] $Msi, [string] $Sha256, [string] $Colleo)
$ErrorActionPreference = 'Stop'
if ($App -gt 0) { Wait-Process -Id $App -Timeout 60 -ErrorAction SilentlyContinue }
# Held open for reading only until Windows' installer is done, so nobody can put another file in its place.
$file = [IO.File]::Open($Msi, 'Open', 'Read', 'Read')
try {
  $sha = [Security.Cryptography.SHA256]::Create()
  $is = [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-', '')
  $installer = Join-Path $env:SystemRoot 'System32\msiexec.exe'
  # Changed since it was verified: nothing is installed. Windows asks for an administrator; "No" leaves all as it was.
  if ($is -eq $Sha256) { try { Start-Process -FilePath $installer -ArgumentList "/i `"$Msi`" /passive /norestart" -Verb RunAs -Wait } catch { } }
} finally {
  $file.Dispose()
}
Remove-Item -LiteralPath $Msi -Force -ErrorAction SilentlyContinue
if ($Colleo) { Start-Process -FilePath $Colleo }
