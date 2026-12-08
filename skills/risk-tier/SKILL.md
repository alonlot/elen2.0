---
name: risk-tier
description: Gives the risk tier (high, medium or low) of a firmware change from path rules, with a script, not by judgment. Use in the scope-and-risk stage of do-ticket, before a plan, and again on the real diff before the merge request.
---
# Risk tier

The tier comes from the paths that the change touches. A script decides, not you. Do not
change the tier by your own judgment, and never change the rules file.

## 1. The files
- Before the code exists: list the files that the change will touch (from the ticket, the
  plan and the code that you read). Include new files.
- After the code exists: use the real diff (no file arguments).

## 2. Run the script
```bash
python3 <this skill folder>/risk_tier.py drivers/uart.c include/uart.h   # planned files
python3 <this skill folder>/risk_tier.py                                  # the real diff
python3 <this skill folder>/risk_tier.py --base origin/main               # against a branch
```
The rules are in `<repo>/.claude/risk-tiers` (format: [risk-tiers.example](risk-tiers.example)).
The output is JSON: the tier, and for each file its tier and the rule that matched.

## 3. Use the result
- Tell the human the tier and the files that set it (the `rule` of each high or medium file).
  Save it with `ticket_log`.
- `unknown` (no rules file): ask the human for the tier with `ticket_ask` (choices high,
  medium, low; recommend the highest tier that the files could have). Tell them that
  `risk-tiers.example` is a start for the rules file, and that the rules file must be
  protected by CODEOWNERS.
- **high** and the ticket does not use the `high-risk` flow profile: call
  `ticket_needs_human`. Tell the human to start again with
  `/do-ticket <TICKET-ID> profile high-risk`.
- The real diff gives a higher tier than the planned files: call `ticket_needs_human`. The
  change grew out of its plan.

## Rules
- Do not edit `.claude/risk-tiers`, CODEOWNERS or the script.
- If a file is in the wrong tier, tell the human. Do not work around the rule.
