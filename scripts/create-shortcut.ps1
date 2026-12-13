# Agora - create "Agora.lnk" on the Desktop (overwrites an existing one).
#
# The shortcut runs scripts\launch.ps1 with Windows PowerShell, hidden.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\create-shortcut.ps1

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $PSScriptRoot 'launch.ps1'
$Icon = Join-Path $PSScriptRoot 'agora-v2.ico'
$PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

# GetFolderPath follows a OneDrive-redirected Desktop.
$Desktop = [Environment]::GetFolderPath('Desktop')
$LinkPath = Join-Path $Desktop 'Agora.lnk'

if (-not (Test-Path $Icon)) {
    & (Join-Path $PSScriptRoot 'make-icon.ps1')
}

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($LinkPath)
$link.TargetPath = $PowerShellExe
$link.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $Launcher + '"'
$link.WorkingDirectory = $RepoRoot
$link.IconLocation = "$Icon,0"
$link.Description = 'Agora'
$link.WindowStyle = 7  # minimized, so the console barely flashes before it hides
$link.Save()
[void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell)

Write-Output "Created $LinkPath"
