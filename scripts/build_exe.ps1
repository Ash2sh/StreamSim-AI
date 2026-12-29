$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) {
    throw "PyInstaller not found at $PyInstaller"
}

Write-Host "Building StreamSim-AI (--onedir)..."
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
    main.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

$DistDir = Join-Path $Root "dist\StreamSim-AI"

# Post-build verification: ensure ZERO test or benchmark files leaked into dist
$Leaked = Get-ChildItem -Path $DistDir -Recurse -Include "test_*.py","bench_perf.py" -ErrorAction SilentlyContinue
if ($Leaked) {
    throw "Build hygiene failure: test/benchmark files found in dist: $($Leaked.FullName -join ', ')"
}
$LeakedTestsDir = Get-ChildItem -Path $DistDir -Recurse -Directory -Filter "tests" -ErrorAction SilentlyContinue
if ($LeakedTestsDir) {
    throw "Build hygiene failure: tests/ directory found in dist: $($LeakedTestsDir.FullName -join ', ')"
}

Write-Host "Build succeeded: $DistDir\StreamSim-AI.exe"
