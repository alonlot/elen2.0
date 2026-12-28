# Flow files

The folder is `$XDG_CONFIG_HOME/ticket-progress/flows/` (normally
`~/.config/ticket-progress/flows/`). Set `TICKET_PROGRESS_FLOWS_DIR` to use another folder.
The Ticket Progress app, the MCP server and agents read and write the same files.

```text
flows/
  settings.json            {"default_profile": "firmware", "skill_dirs": []}
  stages/<stage-id>.md     one stage
  profiles/<profile-id>.md one flow profile
```

The file name is the ID: 1 to 64 characters, `a-z`, `0-9`, `_` and `-`, and it starts with a
letter or a digit.

## Stage file

```markdown
---
name: Bench test
icon: chip
description: The firmware passes the smoke test on the test board.
skill: hardware-test
skill_path: /home/me/.claude/skills/hardware-test/SKILL.md
gate: false
outputs:
  - {"id": "code-changed", "name": "Code changed", "description": "A test failed and you changed the code."}
---

Flash the build from the MR pipeline to the bench board.
Run the smoke test. Attach the log to the MR.
Done when: the smoke test passes. If it fails two times, call ticket_needs_human.
```

| Key | | |
| --- | --- | --- |
| `name` | necessary | Max 80 characters. |
| `description` | | One sentence, max 300 characters. |
| `icon` | | An icon name. Default `sparkle`. See the list below. |
| `skill` | | The name of a skill that does the stage. |
| `skill_path` | | The full path of the `SKILL.md`. `stage_save` finds it. |
| `gate` | | `true`: a human must approve before the next stage. Default `false`. |
| `outputs` | | Cases that need another way than the next stage, max 8. One JSON object on each line: `id` (not `next`), `name` (max 60), `description` (when it happens, max 300). |
| `source` | | Only for items from a marketplace. Do not write it. |

The text after the front matter is the instructions (Markdown, max 8000 characters).

## Profile file

```markdown
---
name: Bootloader fix
description: For small fixes in the bootloader. No Jira stage.
stages:
  - requirements
  - plan
  - implement
  - cheap-checks
  - hardware-test
  - hand-over
routes:
  - {"from": "hardware-test", "output": "code-changed", "to": "cheap-checks", "max": 3}
---

Notes for humans: why this profile is like this.
```

`stages` is the order of the flow: 1 to 30 stage IDs. Each ID must have a file in
`stages/`. A stage can be in the list two times, but the marketplace refuses such a flow.

`routes` says where the outputs go in this flow, one JSON object on each line:

| Key | |
| --- | --- |
| `from`, `output` | The stage ID and the ID of one of its outputs. One route for each output. |
| `to` | A stage ID of this flow, `next`, or `human` (stop and ask). An earlier stage or the same stage: go back. A later stage: skip the stages between. |
| `max` | How many times one ticket can go back this way, 1 to 20. Default 3. Then Claude stops. |

An output with no route goes to the next stage. A route that skips a human gate or
`verify-tests` is a problem in `flow_check`, and the ticket stops for the human there. If
`to` is in the flow two times, the nearest one before the stage is used.

## Front matter rules

The front matter is a small part of YAML:

- `key: value` on one line. Quote a value that has `:`, `#`, starts with a digit or a
  symbol, or is `true`, `false`, `yes`, `no` or `null`: `name: "Step 2: build"`.
- Quoted text uses JSON rules (`"a \"b\" c"`). Single quotes also work (`'it''s'`).
- Lists: `- item` lines under the key, or `[a, b]` on one line.
- `>` or `|` for text on more lines.
- `true` and `false` for `gate`.

- `{"key": "value"}` (JSON on one line) for `outputs` and `routes`.

Other YAML (anchors, nested objects) is not supported. A file that cannot be read is shown as
a problem in the app and in `flow_check`. The other files still work.

## Icons

requirements, ticket, plan, implement, test, checks, review, final, merge, pipeline, chip,
flag, bug, doc, lock, rocket, package, person, wrench, eye, thread, target, branch, sparkle,
clock, warn, skill, store, key

## Check

```bash
python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py check   # exit code 1 = problems
python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py list    # the flows as JSON
```
