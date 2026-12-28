---
name: do-ticket
description: Does one software ticket from requirements to a merge request that is ready for human review, with the stages of a flow profile. Use when the user asks to do, implement or fix a ticket, optionally with a named profile ("do FW-12 with profile small-change").
---
# Do ticket

The stages of the work come from a **flow profile**. The human makes and orders the
profiles in the Ticket Progress app (or with the create-flow skill). Do not change a flow
while you do a ticket. The ticket-progress MCP tools give you the profile
and show your progress in the GNOME panel.

## Start
1. Find the profile. If the human names a profile ("profile small-change", "with the
   firmware flow"), use it. Else, for a bug report propose `bug-fix`, and for a bootloader,
   linker, startup, ISR, RTOS, OTA or crypto change propose `high-risk`, and ask. Else use
   the default profile.
2. Call `flow_get` with that profile (no profile = the default). It gives the stages in
   order. Each stage has a number, a name, a skill, `skill_path`, instructions and `gate`.
   If the profile does not exist, the result lists the profiles: ask the human which one.
3. Call `ticket_start` with the ticket ID, the title and the profile ID.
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
   note that says what to approve. Show it in the chat too. Then `ticket_wait_answer`
   with the question ID from the result. The human approves in the chat or in the app.
   "Request changes" with a text: do the changes, then ask for the approval again.
   If the wait ends with no answer, stop your turn and wait for the human.
   The server does not let you pass a gate without the answer of the human, and while a
   question waits, a hook refuses edits and commands. A reply of the human in the chat is
   saved as the answer: call `ticket_wait_answer` to read it into the ticket.
5. When the stage ends: `ticket_step` with `done` or `failed` and a short note with the
   result (for example "build ok, 2 tests added").
   If `flow_get` shows `outputs` for the stage, also give `output`: the ID of the output that
   happened, or `next` if none did. See "Routing".

Do the stages in the order of the profile, all of them. The human sets the order. If you
think that a stage is wrong for this ticket, stop and ask.

The server enforces the order: a stage starts only when all stages before it are done,
only the active stage can become done, and `ticket_finish` needs all stages done. A hook
refuses edits and commands while no stage is active. If a stage does not apply to this
ticket, ask the human; if they agree, set it to `done` with a note that says why.

## Questions and messages
The Ticket Progress app shows your questions with buttons and a text field, like the
question tool in the chat. Use it in all stages that need the human, for example the
requirements interview (grill-me):
- `ticket_ask` with one question, 2 to 8 `choices` (label and description) and your
  `recommended` label. Use `multi: true` when more than one answer is possible. Ask one
  question at a time. Also write the question in the chat, because the human can answer
  there too. Give `wait_seconds` (up to 600) to wait for the answer in the app.
- No answer in the time: `ticket_wait_answer` again, or stop your turn. An answer in the
  chat is also an answer. When you ask the next question, the server closes the old one.
- The human can send a message for the current stage at any time. All ticket tools add
  the new messages at the end of their result ("MESSAGES FROM THE HUMAN"). Read them and
  act on them before you continue. `ticket_messages` gives all of them.

## Routing
Some stages have `outputs`: cases that need another way than the next stage, for example
`needs-development` in the review loop. The flow of the human says where each one goes.
- Read `when` of each output and select the one that is true. Be honest: do not select `next`
  to avoid work. Put the reason in the note, with the facts that the next stage needs.
- The server does the route and the result says what is next:
  - back: the earlier stage is already active. Do it again for that reason, then all the
    stages after it.
  - skip: set the stage that the result names to active.
  - stop: tell the human in the chat and wait.
- A route has a maximum number of times. When the result says STOP, tell the human.
- If the output goes to another stage than the instructions say, the flow wins.

## Go back to an earlier stage
For a case with no output, you can go back by hand.
When instructions say "go back to the <name> stage" (for example a CI fix goes back to
the cheap checks), call `ticket_step` on that stage with `active`. The later stages become
pending. Do them again, so the commit that merges is the commit that passed all stages.

## Locked tests
After the lock-test stage, the locked tests are the contract. Make the code pass them. Do
not change them: the server refuses to pass a stage if one changed, and the hook refuses
edits. If a locked test is wrong, call `ticket_needs_human` with the evidence.

The server runs the tests, not you: `ticket_run_tests`. The lock needs a failing server run,
and the "Tests pass" stage needs a passing server run on the current code. If it fails, end
the stage with its output (`tests-fail`), or go back to Implement. Fix the product code, and
run again.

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
- If a ticket-progress tool fails, continue the work. The panel is not a gate.
- In T3 Code, `ticket_start` links the ticket to the T3 Code thread. If its result says
  "no thread link" and you run in T3 Code, give `t3_thread_id` to `ticket_start`.
- At the end of the last stage: `ticket_finish` with a summary of what was done and what
  was not done. Do not merge. A human reviews and merges.
