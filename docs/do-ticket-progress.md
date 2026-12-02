# Add the progress panel to the do-ticket skill

The MCP server only shows what Claude tells it. Claude calls the tools only if the
skill tells it when. Add the text below to `.claude/skills/do-ticket/SKILL.md`.

1. Add the section "Progress panel" after "Rules for all steps".
2. Add the lines that start with "Panel:" to the steps.

The step numbers agree with the do-ticket draft in
"Do-Ticket Flow: Changes and Agent Definitions". If your skill has other steps,
change the numbers in the server (`DO_TICKET_STEPS` in `mcp/ticket_progress_mcp.py`).

## Text for SKILL.md

```markdown
## Progress panel
The human sees the progress in the GNOME panel. Update it with the
ticket-progress MCP tools (mcp__ticket-progress__*).
- At the start of each step: ticket_step with status "active".
- At the end of each step: ticket_step with status "done" or "failed", with a short note.
- When you go back to an earlier step (CI fix or hardware fix), set that step to "active".
  The later steps become pending again. Do them again.
- When you stop and ask the human for any reason in "When Claude stops and asks":
  ticket_needs_human with the reason. Then ask in the chat.
- If a tool says STOP, stop and report. Do not continue alone.
- After a restart or a context summary: ticket_get, then continue from the saved state.
- If a ticket-progress tool fails, continue the work. The panel is not a gate.
- In T3 Code, ticket_start links the ticket to the T3 Code thread by itself. If its result
  says "no thread link" and you run in T3 Code, give t3_thread_id to ticket_start.

## 1. Requirements
- Panel: before this step, ticket_start with the ticket ID and title.

## 2. Ticket
- Panel: ticket_start again with jira_url. ticket_criteria with all criteria, status "open".

## 3. Plan (human gate)
- Panel: ticket_step 3 "waiting" with the note "Plan is ready. Approve it in the chat."
- Panel: when the human approves, ticket_step 3 "done".

## 4. Implement
- Panel: ticket_start again with the branch name.

## 6. Review loop (maximum 3 rounds)
- Panel: after the verifier and the fixes of each round, ticket_review_round with the round
  number and the verifier counts (confirmed, rejected, unsure, fixed, blocking_open).
- Panel: after each round, ticket_criteria with the focus agent result (status and file:line).

## 8. Draft MR and CI (maximum 3 fix pushes)
- Panel: when you open the draft MR, ticket_ci with status "running" and mr_url.
- Panel: when the pipeline ends, ticket_ci with "passed" or "failed".
- Panel: on each push that fixes CI, ticket_ci with fix_push true.
- Panel: flaky jobs go in the "flaky" list of ticket_ci.

## 10. Hand over (human gate)
- Panel: ticket_step 10 "waiting" with the note "MR is ready for your review."
- Panel: after the report, ticket_finish with a summary: what was done, what was not done.
```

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

The tools write only to the state folder. They cannot change code, run commands or
send data to the network.
