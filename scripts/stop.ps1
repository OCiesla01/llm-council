# LLM Council - stop the servers.
#
# Stops the processes listening on 8001 (backend) and 5173 (UI) that belong to
# this repo. Other programs using those ports are left alone.
#
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stop.ps1

$ErrorActionPreference = 'Stop'

$RepoRoot = (Split-Path -Parent $PSScriptRoot).ToLowerInvariant()
$Ports = @(8001, 5173)

function Test-OursCommandLine([string]$CommandLine) {
    if (-not $CommandLine) { return $false }
    $cl = $CommandLine.ToLowerInvariant()
    return $cl.Contains($RepoRoot) -or $cl.Contains('backend.main') -or $cl.Contains('vite')
}

$listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $Ports -contains $_.LocalPort }

$pids = $listeners | Select-Object -ExpandProperty OwningProcess -Unique
if (-not $pids) {
    Write-Output 'Nothing is listening on 8001 or 5173.'
    exit 0
}

foreach ($procId in $pids) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
    if (-not $proc) { continue }
    $ports = ($listeners | Where-Object { $_.OwningProcess -eq $procId } |
        Select-Object -ExpandProperty LocalPort -Unique) -join ','
    if (Test-OursCommandLine $proc.CommandLine) {
        & taskkill.exe /T /F /PID $procId 2>&1 | Out-Null
        Write-Output "Stopped $($proc.Name) (PID $procId, port $ports)."
    } else {
        Write-Output "Left alone: $($proc.Name) (PID $procId, port $ports) is not part of Agora."
    }
}
