# Builds dist\MetaMusic\MetaMusic.exe. Use -Out to build elsewhere while the app is running.
param([string]$Out = "dist")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE) { throw "Installing Python packages failed" }

Push-Location frontend
try {
    if (-not (Test-Path node_modules)) { npm ci; if ($LASTEXITCODE) { throw "npm ci failed" } }
    npm run build
    if ($LASTEXITCODE) { throw "Interface build failed" }
} finally { Pop-Location }

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name MetaMusic --distpath $Out `
    --icon metamusic\assets\icon.ico `
    --add-data "frontend\dist;frontend\dist" `
    --add-data "metamusic\assets;metamusic\assets" `
    --collect-submodules uvicorn `
    --collect-data ytmusicapi `
    --hidden-import pystray._win32 `
    --exclude-module tkinter --exclude-module pytest `
    --log-level WARN run.py
if ($LASTEXITCODE) { throw "Packaging failed" }
Write-Output "Built $Out\MetaMusic\MetaMusic.exe"
