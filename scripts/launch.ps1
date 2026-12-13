# LLM Council - desktop launcher.
#
# Builds the frontend when needed, starts the backend (127.0.0.1:8001) and the
# built UI (vite preview on localhost:5173) hidden, opens Microsoft Edge in app
# mode with its own profile, and stops the servers it started once that window
# is closed. If the app is already running it only opens a window.
#
# Run from anywhere: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\launch.ps1

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Frontend = Join-Path $RepoRoot 'frontend'
$LogDir = Join-Path $RepoRoot 'data\logs'
$BackendLog = Join-Path $LogDir 'backend.log'
$FrontendLog = Join-Path $LogDir 'frontend.log'
$LauncherLog = Join-Path $LogDir 'launcher.log'
$ProfileDir = Join-Path $RepoRoot 'data\app-profile'

$BackendUrl = 'http://127.0.0.1:8001/api/settings'
# Must be localhost (not 127.0.0.1): the backend's CORS allows only http://localhost:5173.
$UiUrl = 'http://localhost:5173'
$StartTimeoutSec = 45
$UvFallback = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.exe'

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Log([string]$Text) {
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $Text
    Add-Content -Path $LauncherLog -Value $line -Encoding UTF8
}

function Show-Message([string]$Text, [string]$Icon = 'Information') {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($Text, 'Agora', 'OK', $Icon)
}

function Test-Url([string]$Url) {
    # Direct request without the system proxy; any HTTP status counts as "responds".
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Proxy = $null
        $req.Timeout = 2000
        $req.ReadWriteTimeout = 2000
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) { $_.Exception.Response.Close(); return $true }
        return $false
    } catch {
        return $false
    }
}

function Find-Uv {
    $cmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    if (Test-Path $UvFallback) { return $UvFallback }
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Find-Npm {
    $cmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidate = Join-Path $env:ProgramFiles 'nodejs\npm.cmd'
    if (Test-Path $candidate) { return $candidate }
    return $null
}

function Find-Edge {
    $candidates = @()
    if (${env:ProgramFiles(x86)}) {
        $candidates += Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
    }
    $candidates += Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe'
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    foreach ($hive in 'HKLM:', 'HKCU:') {
        $key = "$hive\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
        try {
            $path = (Get-ItemProperty -Path $key -ErrorAction Stop).'(default)'
            if ($path -and (Test-Path $path)) { return $path }
        } catch { }
    }
    return $null
}

function Rotate-Log([string]$Path) {
    if (Test-Path $Path) { Move-Item -Force -Path $Path -Destination "$Path.1" }
}

function Start-Hidden([string]$CommandLine, [string]$WorkDir, [string]$Log) {
    # cmd.exe does the redirection so stdout and stderr share one log file.
    # The returned process is cmd.exe; taskkill /T stops it with its children.
    Rotate-Log $Log
    $arg = '/d /s /c "' + $CommandLine + ' > "' + $Log + '" 2>&1"'
    $p = Start-Process -FilePath $env:ComSpec -ArgumentList $arg -WorkingDirectory $WorkDir `
        -WindowStyle Hidden -PassThru
    $null = $p.Handle  # keeps the handle so ExitCode is available later (PowerShell 5.1)
    return $p
}

function Stop-Tree($Proc) {
    if ($null -eq $Proc) { return }
    & taskkill.exe /T /F /PID $Proc.Id 2>&1 | Out-Null
}

function Test-FrontendStale {
    $distIndex = Join-Path $Frontend 'dist\index.html'
    if (-not (Test-Path $distIndex)) { return $true }
    $built = (Get-Item $distIndex).LastWriteTimeUtc
    $inputs = @()
    foreach ($dir in 'src', 'public') {
        $p = Join-Path $Frontend $dir
        if (Test-Path $p) { $inputs += Get-ChildItem -Path $p -Recurse -File }
    }
    foreach ($pattern in 'index.html', 'package.json', 'vite.config.*') {
        $inputs += Get-ChildItem -Path $Frontend -Filter $pattern -File -ErrorAction SilentlyContinue
    }
    foreach ($f in $inputs) {
        if ($f.LastWriteTimeUtc -gt $built) { return $true }
    }
    return $false
}

function Invoke-Npm([string]$Npm, [string]$NpmArgs) {
    # Runs hidden and waits; output goes to the frontend log.
    $p = Start-Hidden ('"' + $Npm + '" ' + $NpmArgs) $Frontend (Join-Path $LogDir 'build.log')
    $p.WaitForExit()
    return $p.ExitCode
}

function Get-ProfileEdgeCount {
    $needle = $ProfileDir.ToLowerInvariant()
    $procs = Get-CimInstance Win32_Process -Filter "Name = 'msedge.exe'" -ErrorAction SilentlyContinue
    $n = 0
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine.ToLowerInvariant().Contains($needle)) { $n++ }
    }
    return $n
}

function Open-Window {
    # Returns $true when the Edge app window was opened, $false for the browser fallback.
    $edge = Find-Edge
    if ($edge) {
        New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null
        $edgeArgs = @(
            "--app=$UiUrl",
            "--user-data-dir=`"$ProfileDir`"",
            '--no-first-run',
            '--window-size=1280,860'
        )
        Start-Process -FilePath $edge -ArgumentList $edgeArgs | Out-Null
        return $true
    }
    Start-Process $UiUrl | Out-Null
    return $false
}

# --- Startup (one launcher at a time; a second click waits, then opens a window) ---

$mutex = New-Object System.Threading.Mutex($false, 'Local\LLMCouncilLauncher')
try {
    [void]$mutex.WaitOne(120000)
} catch [System.Threading.AbandonedMutexException] { }

$backendProc = $null
$uiProc = $null
$released = $false
try {
    $backendUp = Test-Url $BackendUrl
    $uiUp = Test-Url $UiUrl

    if ($backendUp -and $uiUp) {
        Write-Log 'App already running; opening a window.'
        $mutex.ReleaseMutex(); $released = $true
        [void](Open-Window)
        exit 0
    }

    if (-not $uiUp) {
        $npm = Find-Npm
        if (-not $npm) {
            Show-Message "npm.cmd was not found. Install Node.js and try again." 'Error'
            exit 1
        }
        if (-not (Test-Path (Join-Path $Frontend 'node_modules'))) {
            Write-Log 'node_modules missing; running npm ci.'
            if ((Invoke-Npm $npm 'ci') -ne 0) {
                Show-Message "npm ci failed. See:`n$(Join-Path $LogDir 'build.log')" 'Error'
                exit 1
            }
        }
        if (Test-FrontendStale) {
            Write-Log 'Building the frontend.'
            if ((Invoke-Npm $npm 'run build') -ne 0) {
                Show-Message "Frontend build failed. See:`n$(Join-Path $LogDir 'build.log')" 'Error'
                exit 1
            }
        }
    }

    if (-not $backendUp) {
        $uv = Find-Uv
        if (-not $uv) {
            Show-Message "uv was not found. Install uv and try again." 'Error'
            exit 1
        }
        $env:PYTHONUNBUFFERED = '1'
        $env:PYTHONIOENCODING = 'utf-8'
        Write-Log "Starting backend with $uv."
        $backendProc = Start-Hidden ('"' + $uv + '" run python -m backend.main') $RepoRoot $BackendLog
    }

    if (-not $uiUp) {
        Write-Log 'Starting UI (vite preview).'
        $uiProc = Start-Hidden ('"' + $npm + '" run preview -- --port 5173 --strictPort --host localhost') `
            $Frontend $FrontendLog
    }

    $deadline = (Get-Date).AddSeconds($StartTimeoutSec)
    while ($true) {
        if (-not $backendUp) { $backendUp = Test-Url $BackendUrl }
        if (-not $uiUp) { $uiUp = Test-Url $UiUrl }
        if ($backendUp -and $uiUp) { break }
        if ((Get-Date) -gt $deadline) { break }
        Start-Sleep -Milliseconds 500
    }

    if (-not ($backendUp -and $uiUp)) {
        Write-Log "Start timeout (backend=$backendUp, ui=$uiUp)."
        Stop-Tree $backendProc
        Stop-Tree $uiProc
        Show-Message ("Agora did not start within $StartTimeoutSec s.`n`n" +
            "Backend log:`n$BackendLog`n`nUI log:`n$FrontendLog") 'Error'
        exit 1
    }
} finally {
    if (-not $released) { $mutex.ReleaseMutex(); $released = $true }
}

# --- Window ---

Write-Log 'Servers ready; opening the window.'
$inEdge = Open-Window
$startedSomething = ($null -ne $backendProc) -or ($null -ne $uiProc)

if (-not $inEdge) {
    if ($startedSomething) {
        Show-Message ("Microsoft Edge was not found, so Agora opened in your default browser.`n`n" +
            "The servers keep running after you close the tab. To stop them run:`n" +
            (Join-Path $PSScriptRoot 'stop.ps1'))
    }
    exit 0
}

if (-not $startedSomething) { exit 0 }

# --- Wait for the app window, then stop what this launcher started ---

# Edge may hand the window to an already running instance of the same profile,
# so wait on every msedge process using this profile, not on the one started.
$appeared = $false
$deadline = (Get-Date).AddSeconds(30)
while (-not $appeared -and (Get-Date) -lt $deadline) {
    if ((Get-ProfileEdgeCount) -gt 0) { $appeared = $true } else { Start-Sleep -Milliseconds 500 }
}
if ($appeared) {
    while ((Get-ProfileEdgeCount) -gt 0) { Start-Sleep -Seconds 2 }
    Write-Log 'App window closed; stopping servers.'
} else {
    Write-Log 'Edge app window was not detected; stopping servers.'
}

Stop-Tree $uiProc
Stop-Tree $backendProc
Write-Log 'Stopped.'
