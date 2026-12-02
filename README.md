# Ticket Progress

A GNOME Shell extension and an MCP server. Claude Code uses the MCP server to show the
progress of a do-ticket run in the GNOME top panel.

- A ring in the panel has one segment for each of the 10 do-ticket steps.
  Green = done, blue = in progress, amber = waiting for you, red = stopped or failed.
  The icon in the ring shows what Claude does now.
- The panel text shows the ticket ID and `8/10`, or `needs approval`, or `stopped`.
- Click it to see the steps, the review loop and CI loop counters, the acceptance
  criteria, the Jira and MR links, and the last activity.
- You get a desktop notification when Claude waits for your approval (plan, hand over),
  when Claude stops and needs you, and when Claude hands over the ticket.

| In progress | Waiting for you | Stopped | Handed over |
| --- | --- | --- | --- |
| ![In progress](docs/screenshots/in-progress.png) | ![Waiting](docs/screenshots/waiting.png) | ![Stopped](docs/screenshots/stopped.png) | ![Handed over](docs/screenshots/handed-over.png) |

## Icons

Each step has its own icon. The icon color shows the step status.

![Icon set](docs/screenshots/icons.png)

- The panel shows the icon of the step that runs now, in the middle of the ring
  (for example the chip during the hardware test).
- The running step has a spinner. A running pipeline pulses.
- When Claude waits for you or stops, the panel icon pulses. It stops after you open the popup.
- The icons are in `icon-data.js` as small SVG drawings (24x24, 2 px line). The extension
  makes them in the status color when it runs. They do not depend on the icon theme.

## How it works

```
Claude Code ──stdio MCP──▶ ticket_progress_mcp.py ──writes──▶ ~/.local/state/ticket-progress/<ID>.json
                                                                        │ file monitor
                                                                        ▼
                                                           GNOME Shell extension (panel + popup)
```

- The MCP server writes one JSON file for each ticket. It writes a temp file and
  renames it, so the extension never reads half a file. A lock file stops two Claude
  sessions from writing the same ticket at the same time.
- The extension watches the folder and shows the files. It does not talk to Claude.
  So the extension can restart, and the Claude session can end, with no data loss.
- The MCP server uses only the Python standard library. There is nothing to install with pip.

## Install

```bash
./install.sh
```

The script:

1. Copies the extension to `~/.local/share/gnome-shell/extensions/ticket-progress@alonlot.github.io`
   and compiles its settings schema.
2. Copies the MCP server to `~/.local/share/ticket-progress/ticket_progress_mcp.py`.
3. Registers the server with Claude Code (user scope):
   `claude mcp add --scope user ticket-progress -- python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py`

Then:

1. Log out and log in again. GNOME on Wayland loads a new extension only at login.
   Then run `gnome-extensions enable ticket-progress@alonlot.github.io`.
2. See a demo ticket: `python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py demo`.
   Remove it with the "Remove from panel" button.
3. **Add the text in [docs/do-ticket-progress.md](docs/do-ticket-progress.md) to your
   do-ticket skill.** Without it, Claude does not know when to call the tools.
4. Add `"mcp__ticket-progress"` to `permissions.allow` in `.claude/settings.json`.
   Without it, Claude asks for permission on each tool call.

Remove: `./uninstall.sh`.

## MCP tools

| Tool | Use in the do-ticket flow |
| --- | --- |
| `ticket_start` | Start to show a ticket. Set the title, Jira link and branch. `reset` starts over. |
| `ticket_step` | Set step 1 to 10 to `active`, `done`, `failed`, or `waiting` (only the human gates 3 and 10). Going back to an earlier step sets the later steps to pending again. |
| `ticket_criteria` | The acceptance criteria and their status (`open`, `done`, `partial`, `missing`) with file:line. |
| `ticket_review_round` | The verifier counts of one review round, and the blocking findings that stay open. |
| `ticket_ci` | The draft MR link, the pipeline status, the CI fix pushes and the flaky jobs. |
| `ticket_needs_human` | Claude stopped and needs you. Red banner and a notification. |
| `ticket_log` | One line in the activity list. |
| `ticket_finish` | The ticket is handed over. Summary of what was done and what was not done. |
| `ticket_get` | Read the saved state (or a list of all tickets). Use it to continue after a restart. |

### Limits that the server enforces

The server also enforces the stop rules of the do-ticket flow. This gives a second
layer after the prompt:

- **Review loop: 3 rounds.** If round 3 ends with a blocking finding, the ticket becomes
  "stopped" and the tool tells Claude to STOP and report. Round 4 is refused.
- **CI: 3 fix pushes.** If the pipeline fails after 3 fix pushes, the ticket becomes
  "stopped". A fourth fix push is refused.
- Review rounds must come in order. Round 1 starts a new pass (for example after a CI fix
  that goes back through review).

This is not a hard block. Claude can ignore a tool result. The hook and CODEOWNERS in the
flow document stay the real guards.

## Settings

Open them with `gnome-extensions prefs ticket-progress@alonlot.github.io`.

- **Notifications**: on or off.
- **Hide when there is no ticket**: hides the panel button.
- **State folder**: default `$XDG_STATE_HOME/ticket-progress` (`~/.local/state/ticket-progress`).
  If you change it, give the MCP server the same folder with
  `claude mcp add ... -e TICKET_PROGRESS_DIR=<folder> -- python3 ...`.

## Tests

```bash
python3 -m unittest discover -s mcp -v
```

The tests start the server as a subprocess and send it MCP messages over stdio. They also
check the tools, the loop limits and the ticket ID check (no path traversal).

## Known limits

- The panel only shows progress. You approve the plan and the hand over in the Claude chat,
  not in the panel.
- "Remove from panel" deletes the state file. If Claude is still working on that ticket,
  its next tool call fails with "Call ticket_start first". Remove only finished tickets.
- `metadata.json` lists GNOME Shell 45 to 48, the same as the Elen 2.0 extension.
  The extension was tested on GNOME Shell 46 only.
- The step names are the 10 steps of the do-ticket draft. To change them, edit
  `DO_TICKET_STEPS` in `mcp/ticket_progress_mcp.py`. The extension shows any step list.
