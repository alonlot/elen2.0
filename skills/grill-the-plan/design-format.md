# Design file format

`docs/design/<TICKET-ID>.yaml`. Plain YAML: maps, lists and text. Use `|` for text on more
lines. Keep the keys in this order. Optional keys can stay out; an empty list is `[]`.

| Key | | |
| --- | --- | --- |
| `ticket`, `title`, `version` | necessary | `version` starts at 1. Add 1 after each change that the human asked for. |
| `summary` | necessary | 1 to 3 sentences: what changes and why. |
| `risk_tier` | necessary | From the risk-tier skill. |
| `criteria` | necessary | The acceptance criteria: `id`, `text`, `test`. |
| `files` | necessary | Each file that changes: `path`, `change` (new, changed, deleted), `why`, `functions`. |
| `files[].functions` | | Each function that is added or changed (see below). |
| `types` | | New or changed types: `name`, `file`, `definition`. |
| `state` | | Globals, statics and shared resources: `name`, `file`, `written_by`, `read_by`, `protection` (none, critical section, mutex, atomic). |
| `flow` | necessary | The scenarios: `name`, `trigger`, `steps` (one call on each line, with the context). One scenario for the normal path and one for each error path. |
| `callers` | | Existing callers of changed functions: `function`, `caller` (file:line), `effect` (none, or what changes). |
| `resources` | | `flash_bytes`, `ram_bytes`, `stack_bytes` (worst case, which function), `isr_time` and other timing, `flash_wear`. Estimates, with the method. |
| `hardware` | | Register and peripheral facts: `fact`, `source` (document and section). |
| `tests` | necessary | `name`, `file`, `criterion`, `checks` (what it proves), `kind` (host, target, bench). |
| `out_of_scope` | | What does not change, also things the human could expect. |
| `alternatives` | | Designs that you rejected: `design`, `why_not`. |
| `open_questions` | necessary | Must be `[]` before the approval. |
| `changes` | | The log of design changes during the grill: `version`, `what`, `why`. |

A function:

```yaml
- name: reset_cause_read
  signature: "reset_cause_t reset_cause_read(void)"
  change: new            # new, changed (say what), deleted
  does: Reads the RCC reset flags once and maps them to one cause. Clears the flags.
  context: init          # init, task <name>, isr <IRQ name>, any
  calls: [HAL_RCC_GetFlag, __HAL_RCC_CLEAR_RESET_FLAGS]
  called_by: [system_init]
  errors: No flag set → RESET_CAUSE_UNKNOWN. It never fails.
  blocking: no           # no, or how long
  reentrant: no
```

## Example

```yaml
ticket: FW-21
title: Log the reset cause at boot
version: 2
summary: |
  At boot, read the reset cause from the RCC flags and write it to the debug UART and to the
  persistent log. The log keeps the last 8 causes.
risk_tier: medium
criteria:
  - id: AC-1
    text: The reset cause is printed on the debug UART at boot.
    test: test_ac1_cause_is_printed
  - id: AC-2
    text: The last 8 causes survive a power cycle.
    test: test_ac2_last_8_causes_kept
files:
  - path: src/system/reset_cause.c
    change: new
    why: The read and the mapping of the reset flags.
    functions:
      - name: reset_cause_read
        signature: "reset_cause_t reset_cause_read(void)"
        change: new
        does: Reads the RCC reset flags once, maps them to one cause, clears the flags.
        context: init
        calls: [HAL_RCC_GetFlag, __HAL_RCC_CLEAR_RESET_FLAGS]
        called_by: [system_init]
        errors: No flag set → RESET_CAUSE_UNKNOWN.
        blocking: no
        reentrant: no
  - path: src/system/system_init.c
    change: changed
    why: Calls reset_cause_read before the watchdog starts.
    functions:
      - name: system_init
        signature: "void system_init(void)"
        change: changed (2 new calls after clock_init)
        does: As before, plus the reset cause read and log.
        context: init
        calls: [clock_init, reset_cause_read, log_store_append, uart_debug_printf]
        called_by: [main]
        errors: A log_store_append error is printed and ignored. The boot continues.
types:
  - name: reset_cause_t
    file: src/system/reset_cause.h
    definition: "enum { RESET_CAUSE_UNKNOWN, RESET_CAUSE_POWER_ON, RESET_CAUSE_PIN, RESET_CAUSE_IWDG, RESET_CAUSE_SOFTWARE }"
state:
  - name: RCC->CSR reset flags
    file: hardware
    written_by: [hardware, reset_cause_read (clears)]
    read_by: [reset_cause_read]
    protection: none (read once at init, before interrupts are enabled)
flow:
  - name: normal boot
    trigger: any reset
    steps:
      - "main() → system_init() [init]"
      - "system_init() → reset_cause_read() → HAL_RCC_GetFlag() x5 [init]"
      - "system_init() → log_store_append(REC_RESET, cause) → flash_write() [init, blocks up to 2 ms]"
      - "system_init() → uart_debug_printf(\"reset: %s\", name) [init]"
  - name: log store full
    trigger: the log has 8 reset records
    steps:
      - "log_store_append() removes the oldest reset record, then writes [init]"
  - name: flash write fails
    trigger: flash_write() returns an error
    steps:
      - "system_init() prints \"reset log failed: <err>\" and continues the boot"
callers:
  - function: system_init
    caller: src/main.c:41
    effect: The boot is up to 2 ms longer.
resources:
  flash_bytes: about 300 (the mapping table and the 2 functions; size report of a similar module)
  ram_bytes: 0 (no static state)
  stack_bytes: 96 worst case in reset_cause_read (estimate from -fstack-usage of system_init)
  flash_wear: 1 write for each reset; the log sector is erased each 64 records
hardware:
  - fact: The reset flags stay set until RMVF is written in RCC_CSR.
    source: RM0090 rev 19, section 7.3.21
tests:
  - name: test_ac1_cause_is_printed
    file: tests/test_reset_cause.c
    criterion: AC-1
    checks: For each flag pattern, the printed text names the correct cause.
    kind: host
  - name: test_ac2_last_8_causes_kept
    file: tests/test_log_store.c
    criterion: AC-2
    checks: After 9 appends, the log has the last 8 in order.
    kind: host
out_of_scope:
  - The watchdog reset counter (a separate ticket).
  - Sending the cause to the cloud.
alternatives:
  - design: Read the flags in the bootloader and pass them to the app.
    why_not: Changes the bootloader (high risk) for no gain on this board.
open_questions: []
changes:
  - version: 2
    what: Flags are cleared in reset_cause_read, not in main.
    why: The human asked what happens on a second read. The old design read stale flags.
```
