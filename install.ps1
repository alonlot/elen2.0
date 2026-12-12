# Install Flow on Windows for the current user: the MCP server, the gate hook and the
# native tray app Flow. Run in PowerShell from the repository folder:
#     powershell -ExecutionPolicy Bypass -File .\install.ps1
# Options:
#     -NoHook      do not add the gate hook to %USERPROFILE%\.claude\settings.json
#     -NoApp       do not install the tray app (only the server and the hook)
#     -NoStartup   do not start the tray app when you log in
param([switch]$NoHook, [switch]$NoApp, [switch]$NoStartup)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "ticket-progress"
$Mcp = Join-Path $Dest "ticket_progress_mcp.py"
$TrayDir = Join-Path $Dest "tray"

function Say($text) { Write-Host "> $text" -ForegroundColor Cyan }

# ---- Python 3.11 or later ----
$Python = $null
foreach ($cand in @(@("py", "-3"), @("python"), @("python3"))) {
    $exe = $cand[0]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $rest = @($cand | Select-Object -Skip 1)
    try {
        $out = & $exe @rest -c "import sys; print(sys.executable); print(sys.version_info >= (3, 11))" 2>$null
    } catch { continue }
    if ($LASTEXITCODE -eq 0 -and $out.Count -ge 2 -and $out[1] -eq "True" -and $out[0] -notmatch "WindowsApps") {
        $Python = $out[0].Trim()
        break
    }
}
if (-not $Python) {
    throw "Python 3.11 or later is needed. Install it from python.org (not the Microsoft Store stub), then run this again."
}
Say "Python: $Python"

# ---- Git for Windows (Git Bash runs the test command) ----
$bash = @(
    (Join-Path $env:ProgramFiles "Git\bin\bash.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Git\bin\bash.exe")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $bash) {
    Write-Warning "Git for Windows was not found. ticket_run_tests needs Git Bash. Install Git for Windows, or set TICKET_PROGRESS_BASH to its bash.exe."
} else {
    Say "Git Bash: $bash"
}

# ---- server ----
Say "MCP server in $Mcp"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
Copy-Item -Force (Join-Path $Repo "mcp\ticket_progress_mcp.py") $Mcp
Copy-Item -Force (Join-Path $Repo "mcp\default-flows.json") (Join-Path $Dest "default-flows.json")
Copy-Item -Force (Join-Path $Repo "mcp\flow_market.py") (Join-Path $Dest "flow_market.py")

if (Get-Command claude -ErrorAction SilentlyContinue) {
    Say "Registering the MCP server with Claude Code (user scope)"
    foreach ($old in 'ticket-progress', 'flow') { & claude mcp remove --scope user $old 2>$null | Out-Null }
    & claude mcp add --scope user flow -- "$Python" "$Mcp"
} else {
    Say "Claude Code (claude) not found. Register the MCP server later with:"
    Write-Host "    claude mcp add --scope user flow -- `"$Python`" `"$Mcp`""
}

Say "Default flows: adding the stages and flows that you do not have"
& $Python $Mcp add-defaults
if ($LASTEXITCODE -ne 0) { throw "add-defaults failed" }

if (-not $NoHook) {
    Say "Gate hook in Claude Code settings (remove: .\uninstall.ps1)"
    & $Python $Mcp install-hook
    if ($LASTEXITCODE -ne 0) { throw "install-hook failed" }
}

# ---- tray app ----
if (-not $NoApp) {
    Say "Tray app in $TrayDir (needs PySide6)"
    New-Item -ItemType Directory -Force -Path $TrayDir | Out-Null
    foreach ($f in @("ticket_progress_tray.py", "tray_core.py", "tray_ui.py", "flows_ui.py")) {
        Copy-Item -Force (Join-Path $Repo "tray\$f") (Join-Path $TrayDir $f)
    }
    & $Python -m pip install --user --upgrade --quiet "PySide6-Essentials>=6.6"
    if ($LASTEXITCODE -ne 0) { throw "pip install PySide6-Essentials failed" }

    $Pythonw = Join-Path (Split-Path -Parent $Python) "pythonw.exe"
    if (-not (Test-Path $Pythonw)) { $Pythonw = $Python }
    $Script = Join-Path $TrayDir "ticket_progress_tray.py"
    $shell = New-Object -ComObject WScript.Shell
    # The app was named "Flow" before: remove the old shortcuts.
    foreach ($old in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Startup"))) {
        Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $old "Flow.lnk")
    }
    $links = @(Join-Path ([Environment]::GetFolderPath("Programs")) "Flow.lnk")
    if (-not $NoStartup) { $links += Join-Path ([Environment]::GetFolderPath("Startup")) "Flow.lnk" }
    foreach ($path in $links) {
        $lnk = $shell.CreateShortcut($path)
        $lnk.TargetPath = $Pythonw
        $lnk.Arguments = "`"$Script`" --show"
        $lnk.WorkingDirectory = $TrayDir
        $lnk.Description = "Flow: tickets, questions and gates of your Claude Code agents"
        $lnk.Save()
        Say "Shortcut: $path"
    }
}

Write-Host @"

Flow is installed (the app is named Flow).

Next steps:
 1. Start "Flow" from the Start menu. It starts the API service of this PC by itself.
 2. A Linux PC over SSH (T3 Code or Orca run Claude there):
    - On the Linux PC, in this repository:   ./install.sh --server-only
    - On Windows, SSH must work without a password:  ssh user@linux-pc echo ok
      (put your key in the ssh-agent service: Start-Service ssh-agent; ssh-add)
    - In the app: Hosts > Add > the SSH target, for example user@linux-pc
 3. Copy the skills to your repository:
    Copy-Item -Recurse "$Repo\skills\do-flow" <your repo>\.claude\skills\
 4. The test command of a repository: one line in <repo>\.claude\test-command. It runs in Git Bash.
"@
