<#
.SYNOPSIS
Start RedContact API locally.

.DESCRIPTION
- Resolves python executable (.venv/venv/system)
- Initializes database schema
- Starts uvicorn on selected host/port

.EXAMPLE
.\scripts\start_redcontact_api.ps1

.EXAMPLE
.\scripts\start_redcontact_api.ps1 -Port 8011
#>

[CmdletBinding()]
param(
    [string]$Host = "127.0.0.1",
    [int]$Port = 8010
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

function Resolve-Python {
    if (Test-Path ".venv\Scripts\python.exe") { return ".venv\Scripts\python.exe" }
    if (Test-Path "venv\Scripts\python.exe") { return "venv\Scripts\python.exe" }
    return "python"
}

$pythonExe = Resolve-Python
Write-Host "Python:" $pythonExe
Write-Host "Repo:" $repoRoot

Write-Host "Initializing DB..."
& $pythonExe "scripts\init_db.py"
if ($LASTEXITCODE -ne 0) {
    throw "init_db.py failed with exit code $LASTEXITCODE"
}

Write-Host "Starting API on http://$Host`:$Port ..."
& $pythonExe -m uvicorn app.main:app --host $Host --port $Port

