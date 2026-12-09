# FW-21: Log the reset cause at boot

Design version 2 · Risk tier: medium · Status: approved
Exact design: [FW-21.yaml](FW-21.yaml)

## In short
Today, when the device resets, nobody knows why: a power loss, the reset pin, the watchdog
or a software reset all look the same. After this change, the firmware reads the reset
cause one time at boot, prints it on the debug UART, and keeps the last 8 causes in the
persistent log. A field engineer can then see if a device resets because of the watchdog.

## What changes
| File | Change | Why |
| --- | --- | --- |
| `src/system/reset_cause.c` | new | Reads the reset flags of the RCC and maps them to one cause. |
| `src/system/reset_cause.h` | new | The type `reset_cause_t` and the function declaration. |
| `src/system/system_init.c` | changed | Calls the new function after the clock start, before the watchdog start. |

## How it works
### Normal boot
At each reset, `system_init` reads the cause, writes it to the log, and prints it. This
runs before the interrupts are on, so nothing else runs at the same time.

```mermaid
sequenceDiagram
    participant main
    participant system_init
    participant reset_cause
    participant RCC as RCC (hardware)
    participant log_store
    participant uart_debug
    main->>system_init: boot [init, interrupts off]
    system_init->>reset_cause: reset_cause_read()
    reset_cause->>RCC: HAL_RCC_GetFlag() x5
    reset_cause->>RCC: clear the flags (RMVF)
    reset_cause-->>system_init: RESET_CAUSE_IWDG
    system_init->>log_store: log_store_append(REC_RESET, cause)
    Note over log_store: flash_write(), blocks up to 2 ms
    system_init->>uart_debug: uart_debug_printf("reset: watchdog")
```

### The log has 8 reset records
The log keeps only the last 8 causes. `log_store_append` removes the oldest reset record,
then writes the new one.

### The flash write fails
The boot must not stop because of a log. `system_init` prints the error and continues.

```mermaid
sequenceDiagram
    participant system_init
    participant log_store
    participant uart_debug
    system_init->>log_store: log_store_append(REC_RESET, cause)
    log_store-->>system_init: error
    system_init->>uart_debug: "reset log failed: <err>"
    Note over system_init: the boot continues
```

## The functions
### `src/system/reset_cause.c`
#### `reset_cause_t reset_cause_read(void)` (new)
Reads the 5 reset flags in `RCC->CSR` one time and gives one cause. If more than one flag is
set, the order is: watchdog, software, pin, power on (the power-on reset also sets the pin
flag, so the pin flag alone is not enough). Then it clears the flags, so that the next
boot does not read old flags.
- Context: init only, before the interrupts are on.
- Calls: `HAL_RCC_GetFlag`, `__HAL_RCC_CLEAR_RESET_FLAGS`.
- Called by: `system_init`.
- Errors: none. No flag set gives `RESET_CAUSE_UNKNOWN`.

### `src/system/system_init.c`
#### `void system_init(void)` (changed)
3 new calls after `clock_init`: `reset_cause_read`, then `log_store_append`, then
`uart_debug_printf`. The rest is as before.
- Errors: a `log_store_append` error is printed and ignored.

## Shared state
| State | Written by | Read by | Protection |
| --- | --- | --- | --- |
| `RCC->CSR` reset flags | the hardware; cleared by `reset_cause_read` | `reset_cause_read` | None needed: read one time at init, with the interrupts off. |

Nothing in this change runs in an ISR or in a task.

## Effect on the existing code
| Function | Caller | What changes for the caller |
| --- | --- | --- |
| `system_init` | `src/main.c:41` | The boot is up to 2 ms longer (one flash write). |

## Memory, timing and flash wear
- Flash: about 300 bytes (from the size report of a similar module).
- RAM: 0 bytes (no static state).
- Stack: 96 bytes worst case, in `reset_cause_read` (estimate from `-fstack-usage`).
- Boot time: up to 2 ms more.
- Flash wear: one write for each reset. The log sector is erased each 64 records.

## Hardware facts
| Fact | Source |
| --- | --- |
| The reset flags stay set until RMVF is written in RCC_CSR. | RM0090 rev 19, section 7.3.21 |

## Tests
| Criterion | Test | What it proves | Kind |
| --- | --- | --- | --- |
| AC-1: the cause is printed at boot | `test_ac1_cause_is_printed` | For each flag pattern, the text names the correct cause. | host |
| AC-2: the last 8 causes survive a power cycle | `test_ac2_last_8_causes_kept` | After 9 appends, the log has the last 8, in order. | host |

## Not in this change
- The watchdog reset counter (a separate ticket).
- Sending the cause to the cloud.
- A change to the bootloader.

## Rejected designs
- **Read the flags in the bootloader and pass them to the app.** This changes the
  bootloader (high risk), and this board gives no gain from it.

## Questions from the review
| # | Question of the human | Answer | Design change |
| --- | --- | --- | --- |
| 1 | What happens on a second read of the flags? | In version 1 the flags were cleared in `main`, after the read. A second read before that gave old flags. | Version 2: `reset_cause_read` clears the flags itself. |
| 2 | Can the flash write make the watchdog reset the device? | No. The watchdog starts after `system_init`. | No change. |
| 3 | What if more than one flag is set? | A power-on reset also sets the pin flag. The order watchdog, software, pin, power on gives the real cause. | No change; the order is now in "The functions". |

## Decisions
- The log keeps 8 causes (the human decided; the design proposed 16).

## Changes after the approval
None.
