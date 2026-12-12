---
name: do-flow
description: Does one software ticket from requirements to a merge request that is ready for human review, with the stages of a flow profile. Use when the user writes /do-flow <flow> <TICKET> ("/do-flow bug-fix FW-12"), or asks to do, implement or fix a ticket with a flow.
argument-hint: "<flow> <TICKET-ID>"
---
# Do flow

The human starts a flow with `/do-flow <flow> <TICKET-ID>`, for example
`/do-flow bug-fix FW-12`. `<flow>` is the name of a flow profile as a word (the profile
"Bug fix" is `bug-fix`). When the human renames a profile in the Flow app, the word changes.
The stages of the work come from the profile. The human makes, renames, deletes and orders
the profiles in the Flow app (or with the create-flow skill). Do not change a flow while you
do a ticket. The flow MCP tools give you the profile and show your progress in Flow and in
the GNOME panel.

Arguments: $ARGUMENTS

## Start
1. Find the flow and the ticket in the arguments. The ticket ID has the form `ABC-123`;
   the other word is the flow. Only a ticket ID: for a bug report propose `bug-fix`, and for
   a bootloader, linker, startup, ISR, RTOS, OTA or crypto change propose `high-risk`, and
   ask. Else use the default profile (no flow). No ticket ID: ask for it.
2. Call `flow_get` with the flow word (no flow = the default). It gives the stages in
   order. Each stage has a number, a name, a skill, `skill_path`, instructions and `gate`.
   If the flow does not exist, the result lists the flows: ask the human which one.
3. Call `ticket_start` with the ticket ID, the title and the profile ID from `flow_get`.
4. After a restart or a context summary: call `ticket_get` with the ticket ID and
   continue from the saved state. The ticket keeps the stages that it started with.
   Call `flow_get` with the profile in `ticket_get` to read the instructions again.

## Each stage, in order
1. `ticket_step` with the stage number and status `active`.
2. If the stage has a skill, start it with the Skill tool. If the Skill tool cannot start
   it (a user-invoked skill, or the name is not found), read the file at `skill_path` and
   do what it says. If there is no file, say so in the chat and use the instructions.
3. Do the instructions of the stage. They are the rules of this flow, so they win when
   they do not agree with the skill.
4. A stage with `gate: true` needs the human: `ticket_step` with status `waiting` and a
   note that says what to approve. Then ask with the AskUserQuestion tool, as the result
   says: the same question, the options Approve and Request changes. Do not fill in the
   answers yourself (the hook refuses that). A hook saves the choice of the human as the
   answer. Then `ticket_wait_answer` with the question ID and `wait_seconds` 0.
   "Request changes": do the changes (from the notes of the human, or ask in the chat
   what to change), then ask for the approval again.
   If there is no answer, stop your turn and wait for the human.
   The server does not let you pass a gate without the answer of the human, and while a
   question waits, a hook refuses edits and commands. A reply of the human in the chat is
   also saved as the answer: call `ticket_wait_answer` to read it into the ticket.
5. When the stage ends: `ticket_step` with `done` or `failed` and a short note with the
   result (for example "build ok, 2 tests added").

Do the stages in the order of the profile, all of them. The human sets the order. If you
think that a stage is wrong for this ticket, stop and ask.

The server enforces the order: a stage starts only when all stages before it are done,
only the active stage can become done, and `ticket_finish` needs all stages done. A hook
refuses edits and commands while no stage is active. If a stage does not apply to this
ticket, ask the human; if they agree, set it to `done` with a note that says why.

## Questions
The human answers in T3 Code or Orca, never in an app. The apps (Flow, the panel) only
show that a question waits and open the thread. Use this in all stages that need the
human, for example the requirements interview (grill-me):
- `ticket_ask` with one question, 2 to 8 `choices` (label and description) and your
  `recommended` label. Use `multi: true` when more than one answer is possible. Ask one
  question at a time. This records the question in the ticket.
- Then ask the same question with the AskUserQuestion tool (the same options, the
  recommended one first). Do not fill in the answers yourself. A hook saves the choice of
  the human as the answer. Then `ticket_wait_answer` with `wait_seconds` 0.
- No answer: stop your turn. A reply of the human in the chat is also an answer. When you
  ask the next question, the server closes the old one.
- If a tool result ends with "MESSAGES FROM THE HUMAN", read them and act on them before
  you continue.

## Go back to an earlier stage
When instructions say "go back to the <name> stage" (for example a CI fix goes back to
the cheap checks), call `ticket_step` on that stage with `active`. The later stages become
pending. Do them again, so the commit that merges is the commit that passed all stages.

## Locked tests
After the lock-test stage, the locked tests are the contract. Make the code pass them. Do
not change them: the server refuses to pass a stage if one changed, and the hook refuses
edits. If a locked test is wrong, call `ticket_needs_human` with the evidence.

The server runs the tests, not you: `ticket_run_tests`. The lock needs a failing server run,
and the "Tests pass" stage needs a passing server run on the current code. If it fails, go
back to Implement, fix the product code, and run again.

## Loops
- Review loop: after each round, `ticket_review_round` with the verifier counts. The
  server stops the loop at 3 rounds.
- CI: `ticket_ci` when you open the draft MR, when the pipeline ends, and with
  `fix_push: true` on each push that fixes CI. The server stops at 3 fix pushes.
- Acceptance criteria: `ticket_criteria` when you write them and after each review round.

## Rules for all stages
- The acceptance criteria of the ticket are the source of truth.
- Only the main session edits code. Review agents only read.
- Make a check pass by a correct change to the product code. Keep CI files, tests,
  assertions, expected values, timeouts, tolerances, warnings and static analysis rules as
  they are. If you think that one of them is wrong, stop and ask the human.
- Show the command output or the log for each check that you say passed.
- When a limit is reached, or a tool result says STOP: `ticket_needs_human` with the
  reason, tell the human in the chat, and wait.
- If a flow tool fails, continue the work. The panel is not a gate.
- In T3 Code, `ticket_start` links the ticket to the T3 Code thread. If its result says
  "no thread link" and you run in T3 Code, give `t3_thread_id` to `ticket_start`.
- At the end of the last stage: `ticket_finish` with a summary of what was done and what
  was not done. Do not merge. A human reviews and merges.
