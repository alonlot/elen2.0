---
name: grill-the-plan
description: Designs a firmware change exactly (the files, every function with its signature, the types, the call flow, the context and the memory) as a YAML design file, then helps the human grill the agent until the human understands exactly what will be done. Use in the grill-the-plan stage of do-ticket, or when the user asks to grill or review a plan before code is written.
---
# Grill the plan

The normal grill-me interviews the human about the task. This skill does the opposite: you
show the human the exact design, and the human questions you until they understand it and
agree. No product code is written in this stage.

## 1. Read before you design
- The ticket, the acceptance criteria, the requirements notes and the risk tier.
- The code that the change touches and **all callers** of each function that you change
  (search for them, do not guess). The CLAUDE.md of the repo.
- For hardware: the register or peripheral facts from the datasheet or the reference
  manual. Write the source (document and section) next to each fact.

## 2. Write the design file
Write `docs/design/<TICKET-ID>.yaml` (or the design folder that CLAUDE.md names). The format
is in [design-format.md](design-format.md). It must be exact:
- Every file that changes, and why.
- Every function that is added or changed: the full C signature, what it does, what it
  calls, who calls it, the context (task, ISR, init), the errors and what it does on each.
- Every type, global and shared resource, and who writes it.
- The call flow for each scenario: the normal path and each error path.
- The memory: flash, RAM and stack estimates, and the timing in ISRs.
- Each acceptance criterion with its test.
- What does NOT change (out of scope), and the open questions.

Check the file before you show it:
- Each function in `flow` is in `files`.
- Each changed function lists its callers, and the callers are in the file or are not
  affected (say why).
- Each acceptance criterion has a test.
- Each value from hardware has a source.
- Do not write "TBD". If you do not know, put it in `open_questions`.

## 3. Walk the human through it
Show it in the chat, in this order. Keep each part short. Do not paste the full YAML: give
the path.
1. The change in 3 sentences.
2. A table of the files: path, new or changed, why.
3. For each scenario, the call flow as an indented list:
   ```
   boot: main() → reset_cause_init() → HAL_RCC_GetFlag(RCC_FLAG_IWDGRST) [init, no ISR]
         → log_store_append(REC_RESET, cause) → flash_write() [may block 2 ms]
   ```
4. What changes for the existing code and its callers.
5. The risks, and the open questions.

## 4. The human grills you
Ask the human what they want to know with `ticket_ask` (it shows in the app and the panel;
also write it in the chat). Give 4 to 8 choices: the questions that matter most for THIS
design, for example:
- "What runs in interrupt context, and what does it share with tasks?"
- "What happens when <the call that can fail> fails?"
- "Which existing callers behave differently after this change?"
- "What is the worst case for stack, time in the ISR, and flash wear?"
- "What do the tests not cover?"
- "Why this design, and not <the alternative that you rejected>?"
- "Check my understanding" (see step 5)
- "I have no more questions"

Recommend the question about the highest risk. The human can also type their own question.

For each question:
- Answer from the code and the design, with file:line of the current code or the YAML
  section. Say "I do not know" when you do not know, then find out.
- If the question shows a gap or a mistake, **change the design file**. Say what changed.
  Do not defend the design: the human is here to find its problems.
- Then ask the next question (`ticket_ask` again).

Continue until the human selects "I have no more questions".

## 5. Check of understanding (when the human asks for it)
Ask 3 short questions about the design with `ticket_ask`, one at a time, each with 3 or 4
choices of which one is correct. Ask about the risky parts (the ISR context, the error path,
the shared state). Do not show which choice is correct before the answer. After each
answer, explain the correct answer with the file and the function. A wrong answer is a sign
that the walkthrough was not clear: explain that part again.

## 6. Approval
1. `open_questions` must be empty. If the human decided an open question, write the decision
   in the file.
2. `ticket_step` with status `waiting` and a note: the summary in one sentence and the path
   of the design file.
3. Wait for the answer (`ticket_wait_answer`). "Request changes": change the design, show
   what changed, ask again.
4. After the approval: commit the design file alone (`docs(<TICKET-ID>): design`).

## After the approval
The later stages follow the design. If the code must differ from it (a new function, a
changed signature, another file), update the design file in the same commit and tell the
human what changed and why. A large change (another file, a new ISR, a new shared
resource) needs a new approval: call `ticket_needs_human`.
