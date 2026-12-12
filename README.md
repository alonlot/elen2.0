# Flow

A GNOME Shell extension, a desktop app and an MCP server. Claude Code uses the MCP server to
show the progress of a do-flow run in the GNOME top panel and in the app. On **Windows**, a
native tray app named **Flow** shows the tickets of your PC and of Linux PCs that you use over SSH (with T3
Code or Orca). See [Windows, SSH and Orca](#windows-ssh-and-orca). When T3 Code runs
the Claude session, the ticket is linked to its T3 Code thread: one click opens that thread.

The stages of the work come from **flow profiles** that you make in the app. Each profile is
a flow: stages in an order. A stage can use a skill (for example grill-me or a Jira ticket
skill) that tells Claude how to do it. `/do-flow small-change PROJ-123` uses the
profile that you name, and `/do-flow PROJ-123` uses the default profile.

- A ring in the panel has one segment for each stage of the ticket's profile.
  Green = done, blue = in progress, amber = waiting for you, red = stopped or failed.
  The icon in the ring shows what Claude does now.
- The panel text shows the ticket ID and `8/10` (stage 8 of 10), or `needs approval`, or `stopped`.
- Click it to see the stages, the review loop and CI loop counters, the acceptance
  criteria, the Jira and MR links, and the last activity.
- You get a desktop notification when Claude waits for your approval (plan, hand over),
  when Claude stops and needs you, and when Claude hands over the ticket.

| In progress | Waiting for you | Stopped | Handed over |
| --- | --- | --- | --- |
| ![In progress](docs/screenshots/in-progress.png) | ![Waiting](docs/screenshots/waiting.png) | ![Stopped](docs/screenshots/stopped.png) | ![Handed over](docs/screenshots/handed-over.png) |

## Flow profiles

![Flow profiles](docs/screenshots/flows.png)

Open the flow editor with `flow --flows`, the "Flows" button in the app, or Ctrl+L.

- **Profiles.** Each profile is one flow. Add, duplicate and delete profiles with the menu.
  The star shows the **default profile**: the profile that do-flow uses when you do not
  name one. The "Use it in Claude" row has the command to copy.
- **Stages.** Each stage has a name, an icon, a short description, a skill, instructions and
  a "human gate" switch (Claude stops and waits for your approval).
- **Order.** Drag a stage by its handle to change the order. The row menu also has
  "Move up", "Move down" and "Move to top".
- **Stage from a skill.** "Add stage", then "From skill". The app finds your skills:
  `~/.claude/skills`, the `.claude/skills` folder of each project that has a ticket, the
  plugin skills, and the folders that you add. It fills in the name, the description, the
  SKILL.md path and an icon. You can change all of them.
- **Library.** A stage is saved once in the library. Many profiles can use it. A change to
  a stage changes it in all profiles that use it. "Stages" in the sidebar shows the library.

| Drag to reorder | Stage from a skill | Choose a skill |
| --- | --- | --- |
| ![Drag](docs/screenshots/flows-drag.png) | ![Stage](docs/screenshots/flows-stage.png) | ![Skills](docs/screenshots/flows-skills.png) |

### The default flows

| Profile | For | Stages |
| --- | --- | --- |
| `firmware` (default) | A feature or a change | requirements, Jira ticket, scope and risk, plan (gate), lock the test, implement, tests pass, cheap checks, review loop, final checks, draft MR and CI, hardware test, hand over (gate) |
| `bug-fix` | A bug report | reproduce, scope and risk, plan (gate), lock the test, implement, tests pass, cheap checks, review loop, draft MR and CI, hardware test, hand over (gate) |
| `high-risk` | Bootloader, linker, startup, ISR, RTOS, OTA, crypto | requirements, Jira ticket, scope and risk, grill the plan (gate), lock the test, test review (gate), implement, tests pass, cheap checks, mutation check, review loop, final checks, draft MR and CI, hardware test, hand over (gate) |
| `small-change` | A small change | requirements, plan (gate), implement, cheap checks, review loop, draft MR and CI, hand over (gate) |

The stages that are new in these flows:

- **Reproduce** (`bug-fix`): make the bug happen on demand, with evidence, before any fix.
- **Scope and risk** (skill `risk-tier`): the risk tier comes from path rules in
  `<repo>/.claude/risk-tiers`, with a script, not from the judgment of Claude. Start from
  `skills/risk-tier/risk-tiers.example`, and protect the file with CODEOWNERS. A high tier in
  another flow stops the ticket and tells you to use `high-risk`. Implement runs the script
  again on the real diff: a higher tier than planned stops the ticket.
- **Lock the test** (skill `lock-test`): failing tests for each acceptance criterion, before
  any product code. Claude shows that they fail for the correct reason, commits them alone
  and calls `ticket_lock_tests`. After the lock, the server refuses to pass a stage if a
  locked test file changed (it compares git hashes, so a change with Bash is also found),
  and the hook refuses Edit and Write on them. To change a locked test, Claude must go back
  to the lock stage, and you see it.
- **Tests pass** (`verify-tests`, after Implement): the server runs the test command
  itself (`ticket_run_tests`) and records the exit code, the output and a git tree hash of
  the code. The stage is done only after a passing run, with the same command as at the
  lock, on the code as it is now. A change to the code after the run needs a new run. The
  lock also needs a server run, one that fails. Thus "the tests fail first, then pass" is
  checked by the server, not taken from Claude's word.
  The command: put it in `<repo>/.claude/test-command` (one line) and protect that file
  with CODEOWNERS. Without the file, Claude gives the command, and the tool result tells
  Claude that you must check it. A timeout (default 900 s) stops all test processes.
- **Test review** (`high-risk`, gate): you approve the locked tests.
- **Grill the plan** (`high-risk`, gate, skill `grill-the-plan`): Claude writes the exact
  design to `docs/design/<TICKET-ID>.yaml` (files, each function with its signature, types,
  shared state, call flow of each scenario, task or ISR context, memory, tests), and
  `docs/design/<TICKET-ID>.md` that explains it to a reader who did not see the chat, with a
  Mermaid diagram for each scenario and the questions and answers of the review. Then you
  question Claude with the question card until you understand the design. A question that
  finds a gap changes the design. On request, Claude checks your understanding with 3
  questions. The format: `skills/grill-the-plan/design-format.md`.
- **Mutation check** (`high-risk`): the mutation score of the changed code (for example
  Mull, diff-scoped). The command and the threshold come from your CLAUDE.md.

You already have a flows folder? New default stages and flows do not replace your files.
`install.sh` runs `ticket_progress_mcp.py add-defaults`: it adds the stages and profiles that
you do not have, and lists the ones that are not the same as the new default. Your
versions stay. Compare and change them in the app.

### The flow files

The flows are files, one for each stage and each profile, in
`${XDG_CONFIG_HOME:-~/.config}/ticket-progress/flows/`:

```text
flows/
  settings.json            {"default_profile": "firmware", "skill_dirs": []}
  stages/plan.md           front matter (name, icon, description, skill, gate) + the instructions
  profiles/firmware.md     front matter (name, description, stages: list of stage IDs) + notes
```

The app, the MCP server, an agent and a text editor all use the same files. The app sees a
change on disk at once and shows the problems of a file that it cannot read in a banner. When
the app saves, it writes only the files that it changed, and it deletes only the stages and
profiles that you deleted in the app. A file that an agent made is not lost. The profile menu
has "Open the file" and "Open the flows folder". The format is in
[skills/create-flow/reference.md](skills/create-flow/reference.md).

Until the first change, the server and the app use `default-flows.json` (two profiles:
"Firmware ticket" with 10 stages and "Small change" with 7). If you have the old single file
`flows.json`, the first change copies it to the folder and renames it to `flows.json.migrated`.
Set `TICKET_PROGRESS_FLOWS_DIR` to use another folder.

### Let an agent make flows

The `create-flow` skill makes or changes stages and profiles with the MCP tools `flow_list`,
`stage_save`, `profile_save` and `flow_check`. It asks you about the kind of ticket, the
stages, the gates and the skills, reuses the library stages, writes the files and checks them.

```bash
cp -r skills/create-flow <your repo>/.claude/skills/      # or ~/.claude/skills/
```

Then in Claude Code: `/create-flow a flow for bootloader fixes with a bench test`. The
tools do not overwrite a stage or a profile unless the agent gives `replace: true`, and the
skill tells the agent to ask you first. They do not delete. Without the MCP server, an agent
can edit the files and run `python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py check`.

When a ticket starts, the server saves a copy of the profile's stages in the ticket. A
change in the app does not change a ticket that runs. To use the new stages, start the
ticket again with `reset`.

See [docs/do-flow.md](docs/do-flow.md) for the skill.

## Marketplace

![Marketplace](docs/screenshots/market.png)

The marketplace is a GitLab repository. The app shows what is in it, installs from it, and
publishes to it. There is no marketplace server. The "Marketplace" tab is in the Flow app
(Windows and Linux) and in the GTK app (`flow --market` or Ctrl+M).

The repository has these folders. You can also edit them by hand, with merge requests:

```text
README.md                  shown in the Marketplace tab
profiles/<id>.md           flows: the same front matter as the files in your flows folder
stages/<id>.md             stages
skills/<name>/SKILL.md     skills, with all their files
```

- **Settings:** the GitLab address (`https://gitlab.com` or your own server), the project
  (`group/name`), the branch (`master`) and an access token. Use a personal or project access
  token with the `api` scope, from a user with Developer access or more. The token is only
  for publish: to read a public project you do not need one. The settings are in
  `~/.config/ticket-progress/marketplace.json` (`%APPDATA%\ticket-progress\marketplace.json`
  on Windows), with file mode 0600. The app never shows the token again, and sends it only
  to the GitLab address (HTTPS; HTTP only for localhost). `FLOW_GITLAB_TOKEN` overrides the
  saved token.
- **Browse:** the app reads the whole branch in one download (`archive.tar.gz`). Each item
  shows NOT INSTALLED, INSTALLED or CHANGED HERE (your copy is not the same as the copy in
  the repository).
- **Install:** a flow becomes a profile, with its stages and their skills. A skill goes to
  `~/.claude/skills/<name>/`. If your copy is different, the app asks before it overwrites
  it. A skill that it overwrites is first copied to
  `~/.config/ticket-progress/marketplace-backups/`. An installed flow starts with its
  word: `/do-flow board-bring-up PROJ-123`.
- **Publish:** "Publish" in the Flows tab or "Publish ..." in the Marketplace tab. The app
  pushes one commit to a new branch `flow/publish-<type>-<id>-<time>`, opens a merge request
  to the branch, and merges it at once (the branch is then deleted). A flow takes its stages
  and their skills with it. A file that you removed from a local skill is removed in the
  repository too. If GitLab does not let the merge happen (protected branch, approvals,
  a pipeline that must pass), the merge request stays open and the app gives its link.
- The work is done by `mcp/flow_market.py`. The Qt app imports it; the GTK app runs it
  (`python3 flow_market.py list`, `install`, `publish`, `config`, `set-config`).

**Safety.** A skill or the instructions of a stage tell Claude what to do, with your
permissions. Install only from a repository that your team controls, and read the item
before you install it. Use GitLab branch protection and merge request approvals if you want
a review before a change gets to the branch: then publish opens the merge request and does
not merge it.

## Icons

Each stage has its own icon. You choose it in the stage editor. The icon color shows the stage status.

![Icon set](docs/screenshots/icons.png)

- The panel shows the icon of the stage that runs now, in the middle of the ring
  (for example the chip during the hardware test).
- The running stage has a spinner. A running pipeline pulses.
- When Claude waits for you or stops, the panel icon pulses. It stops after you open the popup.
- The icons are in `icon-data.js` as small SVG drawings (24x24, 2 px line). The extension
  makes them in the status color when it runs. They do not depend on the icon theme.

## The app

![App](docs/screenshots/app.png)

"Flow" in the app grid, or `flow --ticket <ID>` in a terminal. The
"Open in app" button in the panel popup opens it on that ticket.

- A list of all tickets, and the full progress of one ticket: the flow profile, the time of each stage,
  each review round (click to expand), CI, acceptance criteria and the full activity log.
- **Open in T3 Code** (top right, or Ctrl+T) opens the T3 Code thread that runs the ticket.
- It reads the same state files as the panel and updates live. Light and dark style.
- One instance: a second `flow --ticket X` shows ticket X in the open window.
- The flow editor: see [Flow profiles](#flow-profiles).
- GTK 4 and libadwaita with GJS, the same as GNOME apps. Ubuntu 24.04 has all of it.

## Link to the T3 Code thread

[T3 Code](https://github.com/pingdotgg/t3code) runs Claude Code in "threads". When T3 Code
runs the Claude session that does a ticket, the ticket is linked to that thread by itself.
You do not need to do anything.

How it works:

1. T3 Code starts Claude Code with `T3CODE_THREAD_ID=<thread>` in its environment. The MCP
   server is a child of that Claude process and reads the variable. If the variable is not
   there, the server reads it from a parent process (T3 Code does the same thing).
2. The server reads the environment ID from `${T3CODE_HOME:-~/.t3}/userdata/environment-id`
   and the web address from `server-runtime.json` in the same folder. It saves the IDs in
   the ticket state.
3. The panel and the app build the link from the IDs:
   - T3 Code desktop app installed: `t3code://threads/<environmentId>/<threadId>`.
     T3 Code opens that thread.
   - Else the web app: `http://127.0.0.1:3773/<environmentId>/<threadId>`. This works only
     in a browser that is already paired with the T3 Code server.

If a ticket continues in a new T3 Code thread, the link goes to the new thread. The old
thread IDs stay in the tooltip of the app button.

These facts come from the T3 Code source (commit `32a5288f`, Dec 2 2026), not from a
documented API. A T3 Code update can change them.

## How it works

```
T3 Code thread
  └─ Claude Code ──stdio MCP──▶ ticket_progress_mcp.py ──writes──▶ ~/.local/state/ticket-progress/<ID>.json
       (T3CODE_THREAD_ID)                                                   │ file monitor
                                                       ┌────────────────────┴───────────────────┐
                                                       ▼                                        ▼
                                          GNOME Shell extension (panel)            Flow app
                                                       └──── t3code://threads/<env>/<thread> ───┘
```

- The MCP server writes one JSON file for each ticket. It writes a temp file and
  renames it, so the extension never reads half a file. A lock file stops two Claude
  sessions from writing the same ticket at the same time.
- The extension watches the folder and shows the files. It does not talk to Claude.
  So the extension can restart, and the Claude session can end, with no data loss.
- The MCP server uses only the Python standard library. There is nothing to install with pip.

## Install

**From a package (Ubuntu 24.04 or Debian 13):** CI builds `flow_<version>_all.deb` (artifact
`flow-deb`), or build it with `packaging/build-deb.sh`.

```bash
sudo apt install ./flow_1.0.0_all.deb   # the app, the panel, the server and the skills, for all users
flow-setup                               # as your user: the default flows, "claude mcp add flow",
                                         # the gate hook, the API service, the panel
```

The files are in `/usr/share/flow`, the skills in `/usr/share/flow/skills`.
`flow-setup --no-hook`, `--no-claude` and `--no-api` skip a part. Before `sudo apt remove flow`,
each user runs `flow-setup --remove` (the package cannot change the settings of each user).
Your flows and tickets stay.

**From the repository:**

```bash
./install.sh
```

The script:

1. Copies the extension to `~/.local/share/gnome-shell/extensions/ticket-progress@alonlot.github.io`
   and compiles its settings schema.
2. Installs the app: `~/.local/share/ticket-progress/app`, the launcher
   `~/.local/bin/flow`, the app-grid entry and the icon.
3. Copies the MCP server to `~/.local/share/ticket-progress/ticket_progress_mcp.py`, with
   `default-flows.json` next to it.
4. Registers the server with Claude Code (user scope):
   `claude mcp add --scope user flow -- python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py`

Then:

1. Log out and log in again. GNOME on Wayland loads a new extension only at login.
   Then run `gnome-extensions enable ticket-progress@alonlot.github.io`.
2. See a demo ticket: `python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py demo`.
   Remove it with the "Remove from panel" button.
3. **Copy the do-flow skill to your repo:** `cp -r skills/do-flow <repo>/.claude/skills/`.
   Without it, Claude does not use the profiles or call the tools.
   See [docs/do-flow.md](docs/do-flow.md).
4. Add `"mcp__flow"` to `permissions.allow` in `.claude/settings.json`.
   Without it, Claude asks for permission on each tool call.

Remove: `./uninstall.sh`.

## Windows, SSH and Orca

![The Flow app](docs/screenshots/tray-gate.png)

Claude Code can run on Windows, or on a Linux PC that T3 Code or Orca start through their SSH
remote. In both cases, the MCP server, the gate hook and the ticket state are on the **same
computer as Claude**. The **Flow** app (a native tray app) on Windows shows the tickets of all your computers.

```
Windows PC                                 Linux PC
Flow app             ==ssh -L tunnel==>    ticket_progress_mcp.py api  (127.0.0.1:47120)
  local API service (127.0.0.1:47120)      T3 Code / Orca remote -> claude -> MCP + hook
  T3 Code / Orca -> claude -> MCP + hook   GNOME panel and app (as before)
```

**On Windows, the installer** (Git for Windows is needed for the test commands of the hook;
Python is not needed): run `Flow-Setup-<version>.exe` from the CI artifact
`Flow-windows-installer`, or build it with `packaging\windows\build.ps1` (PyInstaller and
Inno Setup 6). It installs for your user only, with no administrator rights, in
`%LOCALAPPDATA%\Programs\Flow`:

- `Flow.exe`, the app, with a Start menu entry and (optional) a login entry.
- `server\flow-server.exe`: the MCP server, the gate hook and the API service in one program.
  The installer runs `flow-server.exe setup`: the default flows, `claude mcp add --scope user
  flow -- ...\flow-server.exe` (if `claude` is on the PATH) and the gate hook.
- `skills\`: copy `do-flow` to `<your repo>\.claude\skills\`.

Remove it in Settings > Apps ("Flow"). The uninstaller stops the app and the server, removes
the MCP registration and the hook, and keeps your tickets and flows. The installer and the
programs are not signed, so Windows SmartScreen shows a warning. An update stops all
`flow-server.exe` processes, also the MCP servers of Claude Code sessions that run: start
these sessions again after the update.

**On Windows, from the repository** (Python 3.11+ from python.org, Git for Windows):

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

It installs the MCP server in `%LOCALAPPDATA%\ticket-progress`, registers it with Claude Code,
adds the gate hook, installs the Flow app (PySide6) and a Start menu and a login shortcut ("Flow").
Remove: `.\uninstall.ps1`. Use the installer or `install.ps1`, not both: both register the
MCP server "flow", and the last one wins.

**On each Linux PC that you use over SSH** (no GNOME needed):

```bash
./install.sh --server-only
```

It installs the MCP server and the hook, and the API service as the systemd user unit
`ticket-progress-api`. T3 Code and Orca start Claude on the Linux PC, so the hook must be in the
Linux `~/.claude/settings.json`, not on Windows.

**In the Flow app:** Hosts > Add > kind "Linux PC over SSH" > the SSH target (`user@linux-pc`
or an alias from `~/.ssh/config`). The app reads the token with `ssh <target> python3 <server> token`
and opens `ssh -N -L <free port>:127.0.0.1:47120 <target>`. SSH must work without a password
prompt: put your key in the Windows ssh-agent (`Start-Service ssh-agent; ssh-add`).

What Flow does:

- One list of the tickets of all hosts, with the stage and a progress bar.
- A notification and a red count on the tray icon when a question or a gate waits for you.
- See the open question or gate (read-only), the stages, the test runs of the server and the
  log. **Flow does not decide anything**: you answer and approve in T3 Code or Orca. The
  "Answer in T3 Code" button and a click on the notification open the T3 Code thread of the
  ticket (when the ticket has one). The API is read-only: it refuses POST.
- Light and dark mode (it follows Windows). Closing the window keeps the app in the tray.
- A host that does not answer shows the error, and the app connects again (1 s to 30 s).

**The API service** (`ticket_progress_mcp.py api`) is a JSON API, not a web page. It listens on
127.0.0.1 only. Each request needs the token (`ticket_progress_mcp.py token`, a file that only
you can read). Requests from a browser (an `Origin` header) or with another host name (DNS
rebinding) are refused. Over SSH, only your SSH login reaches it.

**On Windows, the server:**

- State: `%LOCALAPPDATA%\ticket-progress\state`. Flows: `%APPDATA%\ticket-progress\flows`.
- The test command (`.claude/test-command`) runs in Git Bash, the same as on Linux. The server
  never uses `C:\Windows\System32\bash.exe` (that starts WSL). Set `TICKET_PROGRESS_BASH` to
  use another bash.exe.
- On a test timeout, a Windows Job Object stops all the processes of the test.
- The hook command uses the full path of Python with forward slashes. It works in Git Bash,
  cmd and PowerShell.

**Orca:** Orca runs Claude Code in a terminal, so the MCP server and the hook work the same as
in a terminal. Each Orca worktree is a git root: the test runs and the locked tests use the
worktree of the ticket. Subagents (reviewers and others) are part of the same Claude session.
Two separate Claude sessions on one ticket can both move the stages; the strict order and the
file lock still apply.

## MCP tools

| Tool | Use in a flow |
| --- | --- |
| `flow_get` | The stages of a flow profile (or the default profile) in order, with the skill, the SKILL.md path, the instructions and the human gates. |
| `flow_list` | All profiles and library stages (which profiles use each stage), the icons, the installed skills and the problems in the flow files. |
| `stage_save` | Make or change a library stage (writes `stages/<id>.md`). Refuses an ID that exists without `replace`. Finds the SKILL.md from the skill name. |
| `profile_save` | Make or change a profile from stage IDs (writes `profiles/<id>.md`). Refuses unknown stages, and an ID that exists without `replace`. `make_default`. |
| `flow_check` | Problems (files that cannot be read, missing stages, missing SKILL.md files) and warnings (no human gate, unused stages, skills that are not installed). |
| `ticket_start` | Start to show a ticket with a flow profile. Set the title, Jira link and branch. `reset` starts over. Links the T3 Code thread (or give `t3_thread_id`). |
| `ticket_step` | Set a stage (by number or stage ID) to `active`, `done`, `failed`, or `waiting` (only on a human-gate stage). The stages go in order: a stage starts only when the stages before it are done. Going back to an earlier stage sets the later stages to pending again. |
| `ticket_criteria` | The acceptance criteria and their status (`open`, `done`, `partial`, `missing`) with file:line. |
| `ticket_review_round` | The verifier counts of one review round, and the blocking findings that stay open. |
| `ticket_ci` | The draft MR link, the pipeline status, the CI fix pushes and the flaky jobs. |
| `ticket_needs_human` | Claude stopped and needs you. Red banner and a notification. |
| `ticket_ask` | Records a question to you with choices and a recommended choice. Claude then asks it with AskUserQuestion in T3 Code or Orca. The apps only show it. |
| `ticket_wait_answer` | Read the answer to a question or to a human gate into the ticket (`wait_seconds` 0 by default). |
| `ticket_messages` | All the questions, answers and messages of a ticket. |
| `ticket_log` | One line in the activity list. |
| `ticket_run_tests` | The server runs the test command and records the result (exit code, output, code hash). The lock needs a failing run, "Tests pass" a passing run. |
| `ticket_lock_tests` | Lock the test files of the lock-test stage. Later stages cannot pass if one of them changed. |
| `ticket_finish` | The ticket is handed over. Summary of what was done and what was not done. |
| `ticket_get` | Read the saved state (or a list of all tickets). Use it to continue after a restart. |

### Questions and gates: you answer in T3 Code or Orca

You decide in the Claude Code session (T3 Code, Orca or a terminal), never in an app. The
apps (Flow, the GNOME app, the panel) only show that a question waits, and open the thread.

- `ticket_ask` records the question in the ticket. Then Claude asks the same question with
  the **AskUserQuestion** tool: the question UI of T3 Code or Orca, with the choices.
- A human gate (`ticket_step` with `waiting`) is a question too, with "Approve" and
  "Request changes". Claude asks it with AskUserQuestion.
- A `PostToolUse` hook on AskUserQuestion saves your choice (and your notes, or your own
  text) as the answer of the open question of that session's ticket. A reply in the chat
  (`UserPromptSubmit` hook) is also an answer.
- Claude cannot answer its own question: the `PreToolUse` hook refuses AskUserQuestion with
  answers filled in while a ticket of the session is open. A gate still needs your answer
  on the server, and while a question waits the hook refuses edits and commands.
- The panel and the apps show the question and an "Answer in T3 Code" button when the ticket
  has a T3 Code thread.

### The stages go in order

The server enforces the order of the flow profile:

- A stage starts (`active` or `waiting`) only when all the stages before it are `done`.
  To go to the next stage, Claude must set the current stage to `done`.
- Only the stage that is active (or waiting) can become `done` or `failed`. A failed stage
  must run again and become done before the next stage.
- Going back to an earlier stage is permitted (for example a CI fix goes back to the cheap
  checks). The later stages become pending and must run again.
- `ticket_finish` needs all stages done. If Claude cannot finish a stage, it must call
  `ticket_needs_human`.
- With the gate hook: Claude cannot edit files or run commands while no stage is active.
  Thus all work belongs to a stage.

The server cannot check that the work of a stage is really done. It checks only that
Claude said so, in the correct order.

### The gate hook: Claude must wait

`install.sh` adds a Claude Code hook to `~/.claude/settings.json` (`--no-hook` to skip it).
It works in the terminal and in T3 Code. Claude still runs where it runs now.

- While a question or a human gate waits for you, Claude Code refuses the tools that change
  things: Edit, Write, Bash, subagents and the tools of other MCP servers. Claude can still
  read files, search, and use the ticket tools. The refusal tells Claude to wait.
- A reply in the chat is also an answer: the hook saves it as the answer to the open
  question. Type `approve` (or the label of a choice) to select that choice. A message that
  starts with `/` is a command, not an answer.
- The server refuses to pass a gate without your answer: no `done` on a gate step and no
  later step before you approve, no new question while a gate waits, and no `reset`.
  "Request changes" with a text: Claude must do the changes and ask again.
- The hook knows the ticket of a Claude session from the ticket tool calls of that session.
  Other sessions are not affected.

What the hook cannot do:
- Claude can end its turn and say "done" in the chat. It cannot change files while it waits.
- Claude can skip the ticket tools completely. Then the hook does not know the ticket.
- Claude can mark a stage done when its work is not done. The order is enforced, the
  quality of the work is not.
- If the hook fails (for example a broken state file), it lets the tool call go on, so that
  a bug does not stop all your Claude sessions. The error goes to the hook log of Claude Code.
- T3 Code with its own Claude home reads only the project settings. Add the hook there:
  `python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py install-hook <repo>/.claude/settings.json`.
- Remove it: `python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py remove-hook`
  (or `./uninstall.sh`). The first change keeps a copy: `settings.json.before-ticket-progress`.

How it works: the app writes each answer or message as a file in the hidden folder
`<state dir>/.<ticket>.inbox/`. The MCP server reads the files under the ticket lock, puts
them in the ticket file and deletes them. The app never writes the ticket file.

### Limits that the server enforces

The server also enforces the stop rules of the review and CI loops. This gives a second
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
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tray -v   # the Flow app (needs PySide6)
```

CI (`.github/workflows/ci.yml`) runs the MCP and tray tests on Ubuntu and on Windows, runs
`install.ps1` and the hook command on Windows, builds the .deb (installs it, runs `flow-setup`,
starts the app, removes it) and builds the Windows installer (a silent install, the hook,
the MCP server, the app and its API server, a silent uninstall).

```bash
gjs -m app/tests/market-test.js                    # the GTK marketplace against a fake GitLab (the view too, with a display)
gjs -m app/tests/flows-test.js                     # the flow files: app and server read and write the same files
```

The MCP tests start the server as a subprocess and send it MCP messages over stdio. They also
check the tools, the flow profiles (default file, old flows.json, the migration to the
folder, bad files, unknown profile, the copy of the stages in the ticket), the front matter
reader and writer, the agent tools (`stage_save`, `profile_save`, `flow_check` and their
refusals), the loop limits, the ticket ID check (no path traversal)
and the T3 Code link (from the environment, from a parent process, dev builds, a new thread).

## Known limits

- The panel only shows progress. You approve the plan and the hand over in the Claude chat,
  not in the panel.
- "Remove from panel" deletes the state file. If Claude is still working on that ticket,
  its next tool call fails with "Call ticket_start first". Remove only finished tickets.
- `metadata.json` lists GNOME Shell 45 to 48, the same as the Elen 2.0 extension.
  The extension was tested on GNOME Shell 46 only.
- The T3 Code link was tested with T3 Code's own link parser and a test link handler, not
  with the T3 Code desktop app itself.
- The profile tells Claude what to do, but Claude does the work. If Claude skips a stage,
  the server does not stop it. Only the review and CI limits and the human gates are
  checked by the server.
- The flow editor was tested in a headless GNOME Shell 46 with a virtual pointer (click,
  drag and drop, dialogs). It was not tested on a real desktop with a real mouse.
- The marketplace was tested against a fake GitLab API on the same computer
  (`mcp/test_flow_market.py`), not against gitlab.com or a real GitLab server.
- A flow from the marketplace adds copies of its stages to your library. Two flows with the
  same stage give two stages.
- When the app and an agent change the **same** stage or profile at the same time, the last
  save wins. Changes to different files do not conflict.
- The front matter reader is a small part of YAML (see the reference). Anchors and nested
  objects are not supported.
- The Flow app was tested with the real Qt widgets in an offscreen screen on Linux and on the
  Windows CI runner, and with a real SSH tunnel to a local SSH server (connect, a killed tunnel,
  reconnect, an answer that reaches the other host). It was not tested on a Windows desktop
  with a real tray and real notifications, or with T3 Code or Orca SSH remotes.
- The Flows tab of the Flow app edits the profiles (name, stages, order, default) on the
  computer where it runs. To edit the content of a stage, use the GTK app or the files.
- The flows folder is for one user. Flows in a project folder (for example
  `<repo>/.claude/flows`, shared with git) are not supported yet.
- Skill discovery reads only the folders in the list above. Skills that Claude Code finds
  in other places (for example a managed policy folder) are not shown. Type the skill name
  by hand, or add the folder.
