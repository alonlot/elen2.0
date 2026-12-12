# Build the Windows installer dist\Flow-Setup-<version>.exe. Run from any folder:
#     powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 [-Version 1.0.0]
# Needs Python 3.11+ with "PySide6-Essentials>=6.6" and pyinstaller, and Inno Setup 6 (ISCC.exe).
# The result has no need for Python: Flow.exe is the tray app, server\flow-server.exe is the MCP
# server, the gate hook and the API service.
param([string]$Version = "")

$ErrorActionPreference = "Stop"
$Repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $Repo
if (-not $Version) { $Version = (Get-Content (Join-Path $Repo "VERSION") -Raw).Trim() }
$Ico = Join-Path $PSScriptRoot "flow.ico"
$Work = Join-Path $Repo "build\pyinstaller"

# The tray app. It has the server modules inside (the Flows and Marketplace tabs).
pyinstaller --noconfirm --clean --windowed --name Flow --icon $Ico `
    --distpath "$Repo\dist" --workpath $Work --specpath $Work `
    --paths "$Repo\tray" --paths "$Repo\mcp" `
    --hidden-import flows_ui --hidden-import flow_market --hidden-import ticket_progress_mcp `
    --add-data "$Repo\mcp\default-flows.json;." `
    "$Repo\tray\ticket_progress_tray.py"
if ($LASTEXITCODE -ne 0) { throw "pyinstaller Flow failed" }

# The server: a console program (Claude Code talks to it on stdin and stdout).
pyinstaller --noconfirm --clean --console --name flow-server --icon $Ico `
    --distpath "$Repo\dist" --workpath $Work --specpath $Work `
    --add-data "$Repo\mcp\default-flows.json;." `
    "$Repo\mcp\ticket_progress_mcp.py"
if ($LASTEXITCODE -ne 0) { throw "pyinstaller flow-server failed" }

$Iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) { $Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $Iscc)) { throw "Inno Setup 6 is not installed (choco install innosetup)" }
& $Iscc "/DAppVersion=$Version" "/DRepo=$Repo" (Join-Path $PSScriptRoot "flow.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
Write-Host "dist\Flow-Setup-$Version.exe"
