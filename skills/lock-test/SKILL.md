---
name: lock-test
description: Writes the failing tests of a firmware ticket before any product code, has the server run them to show that they fail for the correct reason, commits them alone and locks them with ticket_lock_tests. Use in the lock-test stage of do-ticket, after the plan is approved.
---
# Lock the test

The tests are the contract of the ticket. You write them first, alone. After the lock, the
code must pass them, and nobody changes them without the human. Studies of coding agents
found that the main way to "pass" a hard test is to change the test. The lock stops this.

## 1. One test for each acceptance criterion
- Read the acceptance criteria in the ticket (`ticket_get`, criteria) and the approved plan
  or design.
- Write at least one test for each criterion. The test name says the criterion
  (`test_ac2_watchdog_reset_is_logged`).
- Bug: the first test is the reproduction from the reproduce stage. It must fail on the
  current code for the same reason as the bug.
- Test through the public interface (the test seam in the plan), not through internals.
- The expected values come from the ticket, the spec or the datasheet. Write the source in
  a comment next to the value (`/* RM0090 table 23 */`). Never copy a value from the
  current code: that tests the bug, not the fix.
- Add only the stubs or fakes that are necessary to build the tests. Do not change product
  code in this stage. If the tests cannot build without a product change, add only the
  declaration (an empty function that returns an error), and say so.

## 2. Show that they fail for the correct reason
First run the test command from CLAUDE.md yourself, as often as you need. When the tests are
ready, commit them (step 3), then call `ticket_run_tests`: the **server** runs the command and
records the result. The lock needs a failing server run on the current code. The command:
`.claude/test-command` in the repository if it exists (protect it with CODEOWNERS), else give
it in `command`. Show the output. For each new test:
- **Correct:** an assertion fails (expected X, got Y), or a "not implemented" error.
- **Wrong:** a build error, a crash in the test setup, a missing file. Fix the test, not
  the product.
- A new test that passes now does not test the change. Change it or remove it, and tell the
  human why.
- All old tests must still pass.

## 3. Commit and lock
1. If there is no branch: create `<type>/<TICKET-ID>-<short-name>` and call `ticket_start`
   with the branch.
2. Commit only the test files (and the stubs) with the message
   `test(<TICKET-ID>): failing tests for AC-1..n`.
3. Call `ticket_run_tests`. The run must fail, for the reasons of step 2.
4. Call `ticket_lock_tests` with the test files (paths from the repository root). The server
   refuses the lock without a failing run, or when the code changed after the run.
5. `ticket_criteria`: for each criterion, `where` = the test name and file:line.

## 4. Done
Done when: each criterion has a test, the server run failed and each new test fails for the
correct reason (show the output), the old tests pass, the commit has only tests, and the
tests are locked.

## After the lock
- The server refuses to pass a later stage if a locked file changed, also when the change
  was made with Bash. The hook refuses Edit and Write on these files.
- More tests in new files are permitted in the later stages.
- The "Tests pass" stage (`verify-tests`) after Implement is done only after a server run
  that passes, with the same command as at the lock, on the code as it is then.
- A locked test is wrong (a wrong expected value, a criterion that changed): stop. Call
  `ticket_needs_human` with the test, the reason and the evidence. Only with the agreement
  of the human: go back to the lock-test stage (`ticket_step ... active`), change the test,
  lock again.
