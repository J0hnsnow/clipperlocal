param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$Rebuild
)

# ClipStudio launcher. Run from the project folder:  .\start.ps1
# Only binds to 127.0.0.1. Nothing is uploaded and the source video is read-only.

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$projectRoot = $PSScriptRoot

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Find-CommandName([string[]]$Names) {
    foreach ($n in $Names) {
        $c = Get-Command $n -ErrorAction SilentlyContinue
        if ($c) { return $c }
    }
    return $null
}

# Runs a native command quietly and returns its exit code + combined output.
# Windows PowerShell 5.1 turns redirected native stderr into terminating errors
# when $ErrorActionPreference is 'Stop', so it is relaxed just for this call.
function Invoke-Quiet([scriptblock]$Block) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $text = (& $Block 2>&1 | Out-String).Trim()
        return @{ ExitCode = $LASTEXITCODE; Output = $text }
    } finally {
        $ErrorActionPreference = $old
    }
}

# ---------------------------------------------------------------------------
# 1. Python
# ---------------------------------------------------------------------------
$pyCmd = Find-CommandName @('python', 'py')
if (-not $pyCmd) {
    Fail "Python 3.10 or newer was not found on PATH. Install Python from https://www.python.org/ and try again."
}
$python = $pyCmd.Source
if ($pyCmd.CommandType -eq 'Application' -or $pyCmd.CommandType -eq 'ExternalScript') { $python = $pyCmd.Path }

$ver = Invoke-Quiet { & $python -c "import sys; print(sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 10) else 1)" }
if ($ver.ExitCode -ne 0) {
    Fail "Python 3.10 or newer is required (found: '$($ver.Output)'). Install a newer Python and try again."
}

# ---------------------------------------------------------------------------
# 2. FFmpeg / FFprobe
# ---------------------------------------------------------------------------
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Fail "FFmpeg was not found on PATH. Install FFmpeg and make sure ffmpeg.exe is available on PATH."
}
if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    Fail "FFprobe was not found on PATH. Install FFmpeg (it includes ffprobe.exe) and make sure it is on PATH."
}

# ---------------------------------------------------------------------------
# 3. Python dependencies
# ---------------------------------------------------------------------------
$deps = Invoke-Quiet { & $python -c "import fastapi, uvicorn, faster_whisper, numpy" }
if ($deps.ExitCode -ne 0) {
    Write-Host "Installing missing Python packages (fastapi, uvicorn, faster-whisper, numpy)..." -ForegroundColor Yellow
    & $python -m pip install -r (Join-Path $projectRoot 'backend\requirements.txt')
    if ($LASTEXITCODE -ne 0) {
        Fail "Could not install Python dependencies. Run manually: $python -m pip install -r backend\requirements.txt"
    }
    $deps = Invoke-Quiet { & $python -c "import fastapi, uvicorn, faster_whisper, numpy" }
    if ($deps.ExitCode -ne 0) {
        Fail "Python dependencies are still missing after installation: $($deps.Output)"
    }
}

# ---------------------------------------------------------------------------
# 4. Frontend build (only when missing or stale)
# ---------------------------------------------------------------------------
$frontend = Join-Path $projectRoot 'frontend'
$distIndex = Join-Path $frontend 'dist\index.html'
$needsBuild = $Rebuild.IsPresent -or (-not (Test-Path -LiteralPath $distIndex))

if (-not $needsBuild) {
    $distTime = (Get-Item -LiteralPath $distIndex).LastWriteTimeUtc
    $inputs = @()
    foreach ($name in @('index.html', 'package.json', 'vite.config.js')) {
        $f = Join-Path $frontend $name
        if (Test-Path -LiteralPath $f) { $inputs += (Get-Item -LiteralPath $f) }
    }
    $srcDir = Join-Path $frontend 'src'
    if (Test-Path -LiteralPath $srcDir) {
        $inputs += Get-ChildItem -LiteralPath $srcDir -Recurse -File
    }
    foreach ($f in $inputs) {
        if ($f.LastWriteTimeUtc -gt $distTime) { $needsBuild = $true; break }
    }
}

if ($needsBuild) {
    $npmCmd = Find-CommandName @('npm.cmd', 'npm')
    if (-not $npmCmd) {
        Fail "Node.js / npm was not found on PATH. Node.js 18+ is needed once to build the web interface."
    }
    $npm = $npmCmd.Path
    Push-Location -LiteralPath $frontend
    try {
        if (-not (Test-Path -LiteralPath (Join-Path $frontend 'node_modules'))) {
            Write-Host "Installing frontend dependencies (npm install)..." -ForegroundColor Yellow
            & $npm install --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { Fail "npm install failed. Run 'npm install' inside the frontend folder to see details." }
        }
        Write-Host "Building the web interface (npm run build)..." -ForegroundColor Yellow
        & $npm run build
        if ($LASTEXITCODE -ne 0) { Fail "Frontend build failed. Run 'npm run build' inside the frontend folder to see details." }
    } finally {
        Pop-Location
    }
    if (-not (Test-Path -LiteralPath $distIndex)) {
        Fail "Frontend build did not produce frontend\dist\index.html."
    }
}

# ---------------------------------------------------------------------------
# 5. Port check
# ---------------------------------------------------------------------------
$listener = $null
try {
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
} catch {
    $listener = $null
}
if ($listener) {
    Fail "Port $Port is already in use. Close the other application or use another port: .\start.ps1 -Port $($Port + 1)"
}

# ---------------------------------------------------------------------------
# 6. Start the local server
# ---------------------------------------------------------------------------
$env:CLIPSTUDIO_PORT = "$Port"
$url = "http://127.0.0.1:$Port/"

$workspace = $env:CLIPSTUDIO_DATA_ROOT
if (-not $workspace) { $workspace = Split-Path -Parent $projectRoot }

Write-Host ""
Write-Host "ClipStudio is starting" -ForegroundColor Cyan
Write-Host "  URL       : $url"
Write-Host "  Workspace : $workspace"
Write-Host "              (generated: clips\, transcripts\, logs\)"
Write-Host "  Server    : 127.0.0.1 only - not reachable from other machines"
Write-Host "  Stop      : press Ctrl+C in this window"
Write-Host ""

$browserJob = $null
if (-not $NoBrowser) {
    $browserJob = Start-Job -ScriptBlock {
        param($u)
        Start-Sleep -Seconds 2
        Start-Process $u
    } -ArgumentList $url
}

$exitCode = 0
try {
    & $python -m uvicorn backend.app:app --host 127.0.0.1 --port $Port
    $exitCode = $LASTEXITCODE
} finally {
    if ($browserJob) {
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
}
exit $exitCode
