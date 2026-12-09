# The do-ticket skill and the flow profiles

The MCP server only shows what Claude tells it. The skill in
[skills/do-ticket/SKILL.md](../skills/do-ticket/SKILL.md) tells Claude how to do a ticket
with a flow profile and when to call the tools.

## Install the skill

Copy it into the repo where Claude does the tickets (the team gets it with the repo):

```bash
cp -r skills/do-ticket <your repo>/.claude/skills/
```

Or into `~/.claude/skills/` for all your repos. If you already have a do-ticket skill,
compare the two first. The install script does not replace your skill.

## Use it

```
/do-ticket PROJ-123                        the default profile
/do-ticket PROJ-123 profile small-change   a named profile
```

The skill does this:

1. It calls `flow_get` with the profile. The result has the stages in order, and for each
   stage: the name, the skill, the SKILL.md path, the instructions and the human gate.
2. It calls `ticket_start` with the profile. The ticket keeps a copy of the stages, so a
   change in the app does not change a ticket that runs. To use the new stages, start the
   ticket again with `reset`.
3. For each stage: `ticket_step` active, the skill of the stage (with the Skill tool, or
   from the SKILL.md file), the instructions, `waiting` at a human gate, then `done` or
   `failed` with a note.

The stages, their order and the default profile come from the app (`ticket-progress --flows`).
The skill does not have stage names in it. So you change the flow in the app, not in the skill.

## Skills that only the user can start

Some skills have `disable-model-invocation: true` in their front matter (the app shows them
as USER-INVOKED). The Skill tool cannot start them. For a stage with such a skill, Claude
reads the SKILL.md file at the path of the stage and follows it. So set the SKILL.md file
in the stage. The app does this when you make the stage from the skill.

## Permissions

Each MCP tool call asks for permission, unless a rule allows it. Add this rule to
`permissions.allow` in `.claude/settings.json` (the project file, so the team gets it):

```json
{
  "permissions": {
    "allow": ["mcp__ticket-progress"]
  }
}
```

The `ticket_*` tools write only to the state folder. `flow_get` and `flow_list` only read
the flows folder (they give the SKILL.md path, Claude reads the file). `stage_save` and
`profile_save` write stage and profile files in the flows folder. The tools cannot change
code, run commands or send data to the network.

A flow file tells Claude what to do in later tickets. With the rule `mcp__ticket-progress`,
Claude can write flow files without a prompt. If you want a prompt for each flow change,
allow the other tools by name and leave out `stage_save` and `profile_save`:

```json
"allow": ["mcp__ticket-progress__flow_get", "mcp__ticket-progress__flow_list",
          "mcp__ticket-progress__flow_check", "mcp__ticket-progress__ticket_start",
          "mcp__ticket-progress__ticket_step", "mcp__ticket-progress__ticket_criteria",
          "mcp__ticket-progress__ticket_review_round", "mcp__ticket-progress__ticket_ci",
          "mcp__ticket-progress__ticket_needs_human", "mcp__ticket-progress__ticket_log",
          "mcp__ticket-progress__ticket_ask", "mcp__ticket-progress__ticket_wait_answer",
          "mcp__ticket-progress__ticket_messages", "mcp__ticket-progress__ticket_lock_tests",
          "mcp__ticket-progress__ticket_run_tests",
          "mcp__ticket-progress__ticket_finish", "mcp__ticket-progress__ticket_get"]
```

When Claude reads a SKILL.md file that is not in the project, the Read tool can ask for
permission. Allow it, or put the skills in `.claude/skills` of the project.
