# Windows, SSH and Orca: design

Status: DRAFT. A human must approve this design before the work starts.
Branch: `windows-ssh-orca`. The work merges back into one codebase. There is no long-lived Windows copy.

## 1. Decisions from the grill

| Topic | Decision |
|---|---|
| Where Claude runs | Both. Natively on Windows, or on a Linux PC that T3 Code or Orca start through their built-in SSH remote. |
| Windows UI | A native tray app (Tauri). It shows a web UI that the server on each host serves. |
| Linux UI | Keep the GNOME panel and the GTK app as they are. The web UI is added beside them. |
| Transport | Each host runs a port service on 127.0.0.1 only. The tray reaches a Linux host through an SSH tunnel that it opens itself. |
| Service | Linux: a systemd user service. Windows: the tray starts the local service. |
| Agents per ticket | One driver and many helpers. Only the driver moves stages. Helpers work read-only in the driver worktree. |
| Driver lost | The ticket waits. A human picks the new driver in the UI. No automatic takeover. |
| Hosts in the tray | Many at the same time: the local Windows host and each SSH host. |
| Tests on Windows | Git Bash (`bash.exe` from Git for Windows). The same `.claude/test-command` works on both systems. |
| Milestone 1 | Server on Windows, port service and web UI, driver and helper roles, Tauri tray. |

## 2. The parts

```
Windows PC                                         Linux PC
+------------------------------+                    +----------------------------------+
| Tauri tray                   |   ssh -N -L        | ticket-progress serve            |
|  - host list, notifications  |==================> |  127.0.0.1:47120, token, SSE      |
|  - shows the host web UI     |                    |  serves the web UI                |
|                              |                    |                                  |
| local: ticket-progress serve |                    | T3 server / Orca remote (SSH)    |
|  127.0.0.1:47120             |                    |  -> claude -> MCP server (stdio) |
|                              |                    |            -> hook (py)          |
| T3 Code / Orca (local)       |                    | GNOME panel + GTK app (as now)   |
|  -> claude -> MCP + hook     |                    | state: ~/.local/state/...        |
| state: %LOCALAPPDATA%\...    |                    +----------------------------------+
+------------------------------+
```

The rule is this: the state, the MCP server, the hook and the port service are always on the same host as Claude. The tray never writes state files. It sends requests to the port service of that host, and the port service uses the same file lock as the MCP server.

## 3. The server on Windows

All changes are in `mcp/ticket_progress_mcp.py`. Linux behavior does not change.

- **Folders:**
  - State: `%LOCALAPPDATA%\ticket-progress\state`.
  - Config and flows: `%APPDATA%\ticket-progress`.
  - The environment overrides that work now continue to work.
- **File lock:** a wrapper `lock_file()`. It uses `fcntl.flock` on Linux and `msvcrt.locking` on Windows.
- **Test runs:**
  - The server finds `bash.exe` of Git for Windows from `git --exec-path`.
  - It never uses `C:\Windows\System32\bash.exe`. That file starts WSL, and the test would then run in a different system.
  - If Git Bash is not found, `ticket_run_tests` refuses and tells why.
  - On a timeout, the server stops the full process tree with `taskkill /T /F`. On Linux it continues to use `killpg`.
- **Hook command:**
  - Windows: `py -3 "<path>\ticket_progress_mcp.py" hook`. Quoting uses `subprocess.list2cmdline`, not `shlex`.
  - Linux: as now.
- **Paths:** the server compares git roots and file paths with `os.path.normcase` and forward slashes. Windows paths are case-insensitive.
- **Line endings:** locked tests use git blob hashes. These go through the git clean filter, so `core.autocrlf` does not change the result. A test confirms this.
- **Python:** 3.11 or later. The standard library only, as now.

## 4. Port service and web UI

New command: `ticket_progress_mcp.py serve [--port 47120]`.

- It uses `http.server.ThreadingHTTPServer` from the standard library.
- It listens on `127.0.0.1` only. It refuses to start on any other address.
- **Token:**
  - At the first start, the service writes a random token to `<state>/.serve-token`. Only the user can read this file.
  - Each `/api` request must send `Authorization: Bearer <token>`.
  - The service also checks the `Host` header and the `Origin` header. This stops a web page in your browser from sending requests to localhost (CSRF and DNS rebinding).
- **API:**
  - `GET /api/tickets`: a list with the ID, flow, active stage, open question, driver and helpers.
  - `GET /api/tickets/{id}`: the full ticket.
  - `GET /api/events`: a Server-Sent Events stream. It sends a ticket-changed event when a state file changes. The service checks the files every 500 ms (polling).
  - `POST /api/tickets/{id}/answer`: the answer to a question or a gate. It writes to the inbox with the same code as the GTK app.
  - `POST /api/tickets/{id}/driver`: a human picks the driver session.
  - `GET /`: the web UI (one HTML file with JS, served from `mcp/web/`).
- **Web UI in milestone 1:**
  - The ticket list and the stage progress.
  - The open question, with the answer form.
  - The gates: approve, or request changes.
  - The driver and the helpers, with "pick driver" when the driver is lost.
  - The flow editor and the marketplace are not in milestone 1. They stay in the GTK app on Linux.
- **Linux service:** `install.sh` adds `~/.config/systemd/user/ticket-progress.service` and enables it with `--now`.

## 5. Driver and helpers

Each ticket gets these fields:

```json
"driver": {"session": "<id>", "since": "<time>"},
"sessions": {"<id>": {"role": "driver|helper", "last_seen": "<time>", "ended": false}}
```

- **The first session** that calls a ticket tool on a ticket with no driver becomes the driver.
- **Each later session** on the ticket becomes a helper.
- **The hook enforces the roles.** The MCP tools do not get the session ID, but the hook does.
  - A helper cannot use these tools: `ticket_step`, `ticket_lock_tests`, `ticket_run_tests`, `ticket_finish`, `ticket_ci`, `ticket_review_round`, `ticket_criteria`.
  - A helper can use: `ticket_get`, `ticket_messages`, `ticket_log`, and the new `ticket_report`.
  - A helper cannot use Edit, Write, NotebookEdit or Bash (see open question 1).
- **New tool `ticket_report`:** a helper sends a finding to the driver. The driver sees it in `ticket_get`, and the UI shows it.
- **Session state:**
  - The hook updates `last_seen` at each event.
  - A new `SessionEnd` hook sets `ended`.
  - When the driver ended, or the hook did not see the driver for 30 minutes, the UI shows "Driver lost".
- **Takeover:** only a human, with `POST /driver` from the UI. The old driver becomes a helper if it comes back.
- **Orca:** helpers are extra terminals in the same Orca worktree. A helper joins with `ticket_get` on the ticket ID. Each other Orca worktree is a different ticket.

## 6. Tauri tray (Windows)

The new folder is `tray/`. It contains `src-tauri/` (Rust) and `ui/` (the host list page).

- **Hosts file:** `%APPDATA%\ticket-progress\hosts.json`. It holds a list with these fields: `name`, `kind` (`local` or `ssh`), `ssh_target`, and `remote_port`.
- **Local host:** the tray starts `py -3 ticket_progress_mcp.py serve` as a hidden child process. When the tray closes, it stops that process.
- **SSH host:**
  - The tray runs `ssh.exe -N -L <free local port>:127.0.0.1:47120 -o BatchMode=yes -o ServerAliveInterval=15 -o ExitOnForwardFailure=yes <target>`.
  - It reads the token one time with `ssh <target> python3 <mcp> token`.
  - If the tunnel stops, the tray connects again, with a backoff of 1 s to 30 s.
  - It needs SSH keys in the Windows ssh-agent. Password prompts are not supported.
- **Notifications:**
  - The Rust part listens to `/api/events` of each host.
  - It shows a Windows notification when a question or a gate opens, or when the driver is lost.
  - The tray icon shows the number of items that wait for you.
- **Window:**
  - The window shows one list with the tickets of all hosts. Each ticket shows its host name.
  - A click on a ticket opens the web UI of that host. The token goes in the URL fragment, so the browser does not send it in logs or in the Referer header.
- **Build:**
  - A GitHub Actions job on `windows-latest` builds the `.msi` with `tauri-action`.
  - The installer is not signed. Windows SmartScreen will show a warning.

## 7. Tests

- The 59 Python tests continue to run on Linux.
- New tests:
  - The lock wrapper.
  - Finding Git Bash (with a mock).
  - The hook command quoting.
  - The serve API, including the token, Host and Origin checks and SSE.
  - The driver and helper rules in the hook.
  - Driver takeover.
- **New CI:** `.github/workflows/ci.yml`.
  - Job `python-linux`: the Python tests.
  - Job `python-windows`: the same tests on `windows-latest` with Git Bash. This is the only real check of the Windows port.
  - Job `tray-windows`: builds the tray.
- **The web UI:** a Playwright test in this container against `serve` on Linux.

## 8. What I cannot test, and the risks

- **The tray:** I cannot run it in this Linux container. CI builds it, but only you can test the tray, the notifications and the SSH tunnel on your PC.
- **T3 Code SSH launch:** it starts a T3 server on Linux, and that server starts Claude. It needs Node.js on the Linux PC. The hooks then come from `~/.claude/settings.json` on Linux, so the hook must be installed on Linux, not on Windows.
- **Orca SSH worktrees:** third-party pages say Orca supports them. I did not confirm this in the official Orca docs.
- **The hook fails open, as now.** If Python is missing or crashes, the hook does not stop the agent. The roles of driver and helper have the same limit.
- **Keep both UIs:** each UI feature for tickets must be built two times, in the GTK app and in the web UI. I advise you to replace the GTK app with the web UI after milestone 1.

## 9. Open questions

1. **Bash for helpers.** The hook cannot know if a Bash command changes files. Milestone 1 denies Bash for helpers. Then a helper reviewer cannot run `git diff` or a build. The alternative is to allow Bash and trust the lock check of the server. That check finds changes to locked tests, but not changes to other files.
2. **The port.** 47120 is the default. Two Linux users on the same PC need different ports. Each user can set the port in the config.
3. **The flow editor and the marketplace on Windows.** They are not in milestone 1. Without them, a Windows-only user cannot edit flows except as files.

## 10. Work order

1. The server on Windows, with the Windows CI job. Nothing else can work before this.
2. Driver and helpers in the hook and the state, with `ticket_report`.
3. `serve`: the API, the token, SSE, and the systemd unit.
4. The web UI.
5. The Tauri tray and its CI build.
6. Docs: README, the Windows install (`install.ps1`), and the SSH setup.

The YAML of this design is in `docs/design/windows-ssh-orca.yaml`.
