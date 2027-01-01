$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) {
    throw "PyInstaller not found at $PyInstaller"
}

$DistDir = Join-Path $Root "dist\StreamSim-AI"
$BackupDir = $null
if (Test-Path $DistDir) {
    $UserJsons = Get-ChildItem -Path $DistDir -File -Filter "*.json" -ErrorAction SilentlyContinue
    if ($UserJsons) {
        $BackupDir = Join-Path $env:TEMP ("StreamSim-AI-userjson-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
        foreach ($f in $UserJsons) {
            Copy-Item -Path $f.FullName -Destination (Join-Path $BackupDir $f.Name) -Force
        }
        Write-Host "Backed up $($UserJsons.Count) user JSON file(s) from $DistDir"
    }
}

Write-Host "Building StreamSim-AI (--onedir)..."
try {
    & $PyInstaller `
        --onedir `
        --noconfirm `
        --clean `
        --windowed `
        --name "StreamSim-AI" `
        --add-data "overlay\web;overlay\web" `
        --add-data "data\usernames.csv;data" `
        --collect-data webview `
        --hidden-import webview.platforms.edgechromium `
        --hidden-import clr_loader `
        --hidden-import pythonnet `
        --hidden-import uvicorn.logging `
        --hidden-import uvicorn.loops.auto `
        --hidden-import uvicorn.protocols.http.auto `
        --hidden-import uvicorn.protocols.websockets.auto `
        --hidden-import uvicorn.lifespan.on `
        --hidden-import pystray._win32 `
        --hidden-import pynput.keyboard._win32 `
        --hidden-import edge_tts `
        --hidden-import sounddevice `
        --hidden-import faster_whisper `
        --collect-data faster_whisper `
        --collect-binaries ctranslate2 `
        --collect-binaries onnxruntime `
        --exclude-module pytest `
        --exclude-module _pytest `
        --exclude-module tests `
        --exclude-module torch `
        --exclude-module transformers `
        --exclude-module scipy `
        --exclude-module matplotlib `
        --exclude-module tkinter `
        --exclude-module _tkinter `
        --exclude-module unittest `
        --exclude-module pydoc `
        --exclude-module doctest `
        --exclude-module lib2to3 `
        --exclude-module pdb `
        --exclude-module bdb `
        --exclude-module xmlrpc `
        --exclude-module turtle `
        --exclude-module idlelib `
        --exclude-module turtledemo `
        --exclude-module setuptools `
        --exclude-module pkg_resources `
        --exclude-module sqlite3 `
        --exclude-module numpy.f2py `
        --exclude-module numpy.testing `
        main.py

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE"
    }
} finally {
    if ($BackupDir -and (Test-Path $BackupDir)) {
        New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
        Copy-Item -Path (Join-Path $BackupDir "*.json") -Destination $DistDir -Force -ErrorAction SilentlyContinue
        Remove-Item -Path $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "Restored preserved user JSON file(s) into $DistDir"
    }
}

# Post-build verification: ensure ZERO test or benchmark files leaked into dist
$Leaked = Get-ChildItem -Path $DistDir -Recurse -Include "test_*.py","bench_perf.py" -ErrorAction SilentlyContinue
if ($Leaked) {
    throw "Build hygiene failure: test/benchmark files found in dist: $($Leaked.FullName -join ', ')"
}
$LeakedTestsDir = Get-ChildItem -Path $DistDir -Recurse -Directory -Filter "tests" -ErrorAction SilentlyContinue
if ($LeakedTestsDir) {
    throw "Build hygiene failure: tests/ directory found in dist: $($LeakedTestsDir.FullName -join ', ')"
}
foreach ($asset in @("dashboard.html", "dashboard.css", "dashboard.js")) {
    $FoundAsset = Get-ChildItem -Path $DistDir -Recurse -File -Filter $asset -ErrorAction SilentlyContinue
    if (-not $FoundAsset) {
        throw "Build asset failure: $asset not found in $DistDir"
    }
}

Write-Host "Build succeeded: $DistDir\StreamSim-AI.exe"
