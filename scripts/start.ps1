# Start Paper2Product on Windows (API + web UI on one port) and open the browser.
# Usage: .\scripts\start.ps1 [-Port 8000]
param([int]$Port = 8000)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = Join-Path $root ".venv\Scripts\python.exe" }
if (-not (Test-Path $python)) { throw "No virtual environment found. See README Quickstart." }
& $python (Join-Path $root "run.py") --port $Port
