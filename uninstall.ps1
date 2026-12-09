# Remove Ticket Progress on Windows (server, hook, the Flow app, shortcuts). The ticket state in
# %LOCALAPPDATA%\ticket-progress\state and your flows in %APPDATA%\ticket-progress stay.
$ErrorActionPreference = "Continue"
$Dest = Join-Path $env:LOCALAPPDATA "ticket-progress"
$Mcp = Join-Path $Dest "ticket_progress_mcp.py"

Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match "ticket_progress_tray\.py|ticket_progress_mcp\.py.* api" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

if (Test-Path $Mcp) {
    $py = if (Get-Command py -ErrorAction SilentlyContinue) { @("py", "-3") } else { @("python") }
    & $py[0] @($py | Select-Object -Skip 1) $Mcp remove-hook
}
if (Get-Command claude -ErrorAction SilentlyContinue) { & claude mcp remove --scope user ticket-progress 2>$null | Out-Null }
foreach ($path in @(
        (Join-Path ([Environment]::GetFolderPath("Programs")) "Flow.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Startup")) "Flow.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Programs")) "Ticket Progress.lnk"),
        (Join-Path ([Environment]::GetFolderPath("Startup")) "Ticket Progress.lnk"))) {
    Remove-Item -Force -ErrorAction SilentlyContinue $path
}
Remove-Item -Force -ErrorAction SilentlyContinue $Mcp, (Join-Path $Dest "default-flows.json")
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $Dest "tray")
Write-Host "Ticket Progress is removed. The tickets ($Dest\state) and the flows ($env:APPDATA\ticket-progress) stay."
