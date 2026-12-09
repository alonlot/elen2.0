# Windows, SSH and Orca: design

Status: BUILT on branch `windows-ssh-orca` (see section 8 for what is tested). The work merges back
into one codebase. There is no long-lived Windows copy.

## 1. Decisions

| Topic | Decision |
|---|---|
| Where Claude runs | Both. Natively on Windows, or on a Linux PC that T3 Code or Orca start through their built-in SSH remote. |
| Windows UI | A native tray app named **Flow** (Qt, PySide6). Not a web page. |
| Linux UI | Keep the GNOME panel and the GTK app as they are. The Qt app also runs on Linux. |
| Transport | Each host runs a JSON API service on 127.0.0.1 only. The app reaches a Linux host through an SSH tunnel that it opens itself. |
| Service | Linux: a systemd user service (`ticket-progress-api`). Windows: the app starts the local service. |
| Agents per ticket | No change. Subagents are part of one Claude session, and the hook already treats them as one agent. (A driver and helper design was dropped: it was for separate sessions, which is not the use case.) |
| Hosts in the app | Many at the same time: this PC and each SSH host. |
| Tests on Windows | Git Bash (`bash.exe` from Git for Windows). The same `.claude/test-command` works on both systems. |

## 2. The parts

```
Windows PC                                         Linux PC
+------------------------------+                    +----------------------------------+
| Flow app (Qt)                |   ssh -N -L        | ticket_progress_mcp.py api       |
|  - tray icon, count, toasts  |==================> |  127.0.0.1:47120, token, events  |
|  - tickets of all hosts      |                    |                                  |
|  - answers, gates, messages  |                    | T3 server / Orca remote (SSH)    |
|                              |                    |  -> claude -> MCP server (stdio) |
| local: ticket_progress_mcp   |                    |            -> hook               |
|   api on 127.0.0.1:47120     |                    | GNOME panel + GTK app (as now)   |
| T3 Code / Orca (local)       |                    | state: ~/.local/state/...        |
|  -> claude -> MCP + hook     |                    +----------------------------------+
| state: %LOCALAPPDATA%\...    |
+------------------------------+
```

The rule: the state, the MCP server, the hook and the API service are always on the same host as
Claude. The app never writes state files. It sends requests to the API service of that host, and
the API service writes the same inbox files as the GTK app.

## 3. The server on Windows (`mcp/ticket_progress_mcp.py`)

- **Folders:** state in `%LOCALAPPDATA%\ticket-progress\state`, config and flows in
  `%APPDATA%\ticket-progress`. The environment overrides work as before.
- **File lock:** `file_lock()` uses `fcntl.flock` on Linux and `msvcrt.locking` on Windows.
- **Rename:** `replace_file()` tries `os.replace` again for 1 s on Windows, where a reader that
  has the file open makes it fail for a short time.
- **Test runs:** `find_bash()` finds Git Bash from `git --exec-path`, the git on PATH, or the
  normal install folders. It never uses `System32\bash.exe` (WSL). `TICKET_PROGRESS_BASH` or
  `CLAUDE_CODE_GIT_BASH_PATH` override it. On a timeout, a Job Object stops all the processes
  of the test (taskkill /T did not find the Git Bash children). Linux: `killpg`, as before.
- **Hook command:** on Windows, the full path of Python and of the script, with forward slashes
  and double quotes. `is_our_hook()` finds the old and new forms.
- **stdio:** UTF-8 and LF for the MCP messages and the hook on all systems.

## 4. API service

`ticket_progress_mcp.py api [--port 47120]` (default port from `TICKET_PROGRESS_PORT`).

- `ThreadingHTTPServer` from the standard library, on `127.0.0.1` only.
- **Token:** `<state>/.api-token`, made at the first use, mode 0600. Each request needs
  `Authorization: Bearer <token>`. `ticket_progress_mcp.py token` prints it.
- **Refused:** a request with an `Origin` header (any browser page), a `Host` that is not
  127.0.0.1, localhost or ::1 (DNS rebinding), CORS preflight, a body over 64 KB, a body that is
  not JSON. There is no HTML page.
- **API:** `GET /api/info`, `GET /api/tickets`, `GET /api/tickets/{id}`, `GET /api/events`
  (Server-Sent Events: "changed" when a ticket or inbox file changes, polled every 0.5 s),
  `POST /api/tickets/{id}/answer`, `POST /api/tickets/{id}/message`.

## 5. The Flow app (`tray/`)

- `tray_core.py`: hosts file, SSH commands, API client, notification rules. No Qt.
- `tray_ui.py`: theme (light and dark, follows the system), ticket cards, stage timeline,
  question and gate card, message, test runs, log.
- `ticket_progress_tray.py`: tray icon with a count, notifications, one thread per host,
  hosts dialog, one instance only.
- **Hosts file:** `%APPDATA%\ticket-progress\hosts.json` (Linux: `~/.config/ticket-progress/hosts.json`).
  Fields: `name`, `kind` (`local` or `ssh`), `port`, and for SSH `target`, `python`, `mcp`.
- **SSH host:** the app reads the token with `ssh -o BatchMode=yes -- <target> <python> <mcp> token`,
  then runs `ssh -N -L 127.0.0.1:<free port>:127.0.0.1:<port> -- <target>`. If the tunnel stops,
  it connects again after 1 s, then up to 30 s. `--` before the target stops option injection.
- **Local host:** if no service answers on the port, the app starts `api` as a child process.
- **Install:** `install.ps1` (pip PySide6-Essentials, Start menu and login shortcuts with
  pythonw). CI also builds a one-file `Flow.exe` with PyInstaller.

## 6. Linux install

`install.sh --server-only`: the MCP server, the hook and the API service, no GNOME parts.
`install.sh` (full) also adds the API service. `--no-api` leaves it out.

## 7. Tests

- `mcp/test_ticket_progress_mcp.py`: 72 tests. New: the file lock, Git Bash, the hook command,
  UTF-8 in the hook, the test timeout stops the children, the Windows folders and rename
  (Windows only), the API (token, Host, Origin, no page, answers, messages, body rules, events).
- `tray/test_tray.py`: hosts file, SSH commands, notification rules, the API client against the
  real service, and the real Qt window (offscreen): a question is shown, a choice is clicked, the
  answer reaches the agent, and an unreachable host shows an error.
- CI on `ubuntu-latest` and `windows-latest`: both test files, `install.ps1` with the hook
  command run through Git Bash, `uninstall.ps1`, and the `.exe` build.
- Manual: the app against a real SSH server (localhost:2222): connect, kill the tunnel,
  reconnect, answer a question that reaches the other host.

## 8. Not tested, and the risks

- A Windows desktop with a real tray icon and real notifications (CI has no desktop).
- T3 Code and Orca SSH remotes. T3 Code SSH launch needs Node.js on the Linux PC. The hook must
  be installed on the Linux PC.
- Orca SSH worktrees: third-party pages say Orca supports them; not confirmed in the official docs.
- The hook fails open, as before.
- Two UIs (GTK on Linux, Qt on all systems) must be kept the same. The Qt app runs on Linux too,
  so it can replace the GTK app later.
- The unsigned `.exe` shows a SmartScreen warning.

## 9. Open questions

1. The flow editor and the marketplace are only in the GTK app. Move them to the Qt app?
2. Port per user on a shared Linux PC: each user sets `TICKET_PROGRESS_PORT` and the port of
   the host in the app.
