---
name: create-flow
description: Makes or changes do-ticket flows - flow profiles (an ordered list of stages) and the stages in the stage library - with the ticket-progress MCP tools. Use when the user asks to create, design, change or review a flow, a flow profile, a stage or a workflow for do-ticket ("make a flow for bootloader fixes", "add a HIL test stage", "make a quick flow for doc changes").
---
# Create a flow

A **stage** is one step of the do-ticket work, for example "Plan" or "Bench test". Stages
are in a library. A **flow profile** is an ordered list of stage IDs. Many profiles can use
the same stage, so a change to a stage changes all profiles that use it.

The flows are files in `~/.config/ticket-progress/flows/` (see [reference.md](reference.md)).
The Ticket Progress app shows a change at once. Use the MCP tools to write them: they check
the data and do not overwrite by accident.

## 1. Read what exists
Call `flow_list`. It gives the profiles, the stages and the profiles that use each stage,
the icons, the installed skills and the problems in the files. Use
`include_instructions: true` when you must read the instructions of the stages.

If the tools are not available, tell the user to connect the ticket-progress MCP server.
Only if the user agrees, edit the files directly with the format in reference.md, then run
`python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py check`.

## 2. Ask the human
Ask one question at a time. Give your recommended answer with each question. Stop when you
know:
- The kind of ticket that the flow is for, and what "done" is for it.
- The stages, in order. Start from a profile that exists when one is near.
- Where a human must approve (gates). Always before an action that cannot be undone or
  that other people see: a merge, a release, a flash to shared hardware, a message to a
  customer.
- The routing: in which stages can something happen that needs another stage than the next
  one (a review that needs development, a failed bench test), and where it goes in this flow.
- The skills to use. Use only skills in the `skills` list of `flow_list`. If a necessary
  skill is not installed, say so. Do not invent a skill name.
- The profile ID and name, and if it must be the default profile.

Do not ask about things that the files or `flow_list` already tell you.

## 3. Reuse stages
Use a library stage when it does what is necessary. Make a new stage only when the work is
different. To change a stage that other profiles use, tell the human which profiles change
and ask. If they do not agree, make a new stage with a new ID.

## 4. Write good stages
- One outcome for each stage. The description is one sentence with the result
  ("The plan is approved by a human"), not the activity.
- The instructions tell how to do it and **how to know it is done**: the exit condition
  and the evidence to show (command output, a log, a link).
- Give limits to loops (for example "a maximum of 3 rounds, then call ticket_needs_human").
- Say what the stage must not do (for example "do not change the tests").
- A stage that only starts a skill can have short instructions. The instructions win
  when they do not agree with the skill.
- Keep the instructions short: a maximum of about 30 lines. Put long procedures in a skill.
- Put a `gate: true` stage where the human must see the result before the next stage.
  A profile with no gate is permitted, but say so to the human.
- Put each "if X, go back to stage Y" in `outputs`, not only in the instructions: an ID, a
  short name, and when it happens. In the instructions, say "end the stage with the output
  <id>". Do not name the target there: each profile has its own.
- Choose an icon from the `icons` list that shows the work (`chip` for hardware,
  `test` for tests, `review` for reviews, `person` for human approval).

## 5. Save
1. `stage_save` for each new or changed stage. Use `replace: true` only after the human
   agreed. Do not give `skill_path`: the server finds it from the skill name and tells you
   if it does not find it.
2. `profile_save` with the stage IDs in order and `routes`: for each output, `to` is a stage ID
   of the flow, `human` or `next`, and `max` is the limit for going back (default 3). A route
   cannot skip a human gate. `make_default: true` only if the human asked.
   `replace: true` only after the human agreed.
3. `flow_check`. Fix all `problems`. Tell the human about the `warnings`.

## 6. Tell the human
- The profile ID, the stages in order, which stages are gates, and where each output goes.
- The files that you wrote (the tool results give the paths).
- How to use it: `/do-ticket <TICKET-ID> profile <profile-id>`.
- They can change the order or the details in the app: `ticket-progress --flows`.

## Rules
- Do not delete a stage or a profile. Tell the human to do it in the app.
- Do not change a stage or profile from a marketplace (`from_marketplace: true`) without
  asking: the next update from the marketplace can replace the change.
- Do not put secrets (tokens, passwords) in a stage. Stages can be shared.
