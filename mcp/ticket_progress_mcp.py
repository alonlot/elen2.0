#!/usr/bin/env python3
"""Ticket Progress MCP server.

Claude Code calls the tools of this server while it does a ticket with the
do-ticket skill. Each tool writes the ticket state to one JSON file:

    $XDG_STATE_HOME/ticket-progress/<TICKET-ID>.json   (default ~/.local/state/...)

The GNOME Shell extension "Ticket Progress" watches that folder and shows the
progress in the top panel. The server and the extension share only these files,
so the extension can restart and the server can stop without data loss.

Transport: MCP over stdio (one JSON-RPC 2.0 message per line).
Python standard library only. Python 3.9 or later.

Run as an MCP server:       python3 ticket_progress_mcp.py
Write a demo ticket:        python3 ticket_progress_mcp.py demo
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

SERVER_NAME = "ticket-progress"
SERVER_VERSION = "1.0.0"
STATE_VERSION = 1
LATEST_PROTOCOL = "2025-06-18"

# The 10 steps of the do-ticket skill. "gate" = a human must approve.
DO_TICKET_STEPS = [
    ("Requirements", False),
    ("Ticket", False),
    ("Plan", True),
    ("Implement", False),
    ("Cheap checks", False),
    ("Review loop", False),
    ("Final checks", False),
    ("Draft MR and CI", False),
    ("Hardware test", False),
    ("Hand over", True),
]

MAX_REVIEW_ROUNDS = 3
MAX_CI_FIX_PUSHES = 3
MAX_LOG = 60

STEP_STATUSES = ("pending", "active", "done", "failed", "waiting")
CI_STATUSES = ("running", "passed", "failed")
CRITERION_STATUSES = ("open", "done", "partial", "missing")
LOG_LEVELS = ("info", "warn", "error")
TICKET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ToolError(Exception):
    """A tool input or a rule is not correct. Sent back to Claude as isError."""


class LimitError(ToolError):
    """A loop limit is reached. The ticket state is saved (it shows "blocked"),
    then the error goes back to Claude."""


# ----------------------------------------------------------------------------
# State files
# ----------------------------------------------------------------------------

def state_dir() -> Path:
    custom = os.environ.get("TICKET_PROGRESS_DIR")
    if custom:
        return Path(custom).expanduser()
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "ticket-progress"


def ticket_path(ticket_id: str) -> Path:
    if not isinstance(ticket_id, str) or not TICKET_ID_RE.match(ticket_id):
        raise ToolError(
            "ticket_id must be 1 to 64 characters: letters, digits, '.', '_' or '-' "
            f"(for example PROJ-123). Got: {ticket_id!r}")
    return state_dir() / f"{ticket_id}.json"


def now() -> float:
    return round(time.time(), 3)


def new_ticket(ticket_id: str) -> dict:
    t = now()
    return {
        "version": STATE_VERSION,
        "id": ticket_id,
        "title": "",
        "jira_url": "",
        "mr_url": "",
        "pipeline_url": "",
        "branch": "",
        "status": "active",
        "attention": None,
        "summary": "",
        "finished": None,
        "current_step": 0,
        "steps": [
            {"n": i + 1, "name": name, "gate": gate, "status": "pending",
             "runs": 0, "note": "", "started": None, "finished": None}
            for i, (name, gate) in enumerate(DO_TICKET_STEPS)
        ],
        "review": {"max_rounds": MAX_REVIEW_ROUNDS, "pass": 0, "rounds": []},
        "ci": {"max_fix_pushes": MAX_CI_FIX_PUSHES, "status": "", "fix_pushes": 0,
               "flaky": []},
        "criteria": [],
        "log": [],
        "created": t,
        "updated": t,
    }


def read_ticket(ticket_id: str) -> dict | None:
    path = ticket_path(ticket_id)
    try:
        with path.open(encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def write_atomic(path: Path, data: dict) -> None:
    """Write to a temp file and rename it, so the extension never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked_ticket(ticket_id: str, create: bool = False):
    """Read, change and write one ticket. A lock file stops two Claude sessions
    from writing the same ticket at the same time."""
    path = ticket_path(ticket_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = path.parent / f".{ticket_id}.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ticket = read_ticket(ticket_id)
        if ticket is None:
            if not create:
                raise ToolError(f"Ticket {ticket_id} does not exist. Call ticket_start first.")
            ticket = new_ticket(ticket_id)
        try:
            yield ticket
        except LimitError:
            save(path, ticket)
            raise
        save(path, ticket)


def save(path: Path, ticket: dict) -> None:
    ticket["status"] = derive_status(ticket)
    ticket["updated"] = now()
    write_atomic(path, ticket)


def derive_status(ticket: dict) -> str:
    attention = ticket.get("attention")
    if attention and attention.get("kind") == "blocked":
        return "blocked"
    if attention and attention.get("kind") == "gate":
        return "waiting"
    if ticket.get("finished"):
        return "done"
    return "active"


def add_log(ticket: dict, text: str, level: str = "info") -> None:
    ticket["log"].append({"at": now(), "level": level, "text": text})
    del ticket["log"][:-MAX_LOG]


def set_attention(ticket: dict, kind: str, message: str) -> None:
    ticket["attention"] = {"kind": kind, "message": message, "since": now()}


def clean_text(value: Any, name: str, limit: int = 2000, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ToolError(f"{name} must be a string.")
    value = value.strip()
    if required and not value:
        raise ToolError(f"{name} is required.")
    return value[:limit]


def clean_url(value: Any, name: str) -> str:
    url = clean_text(value, name, limit=1000)
    if url and not re.match(r"^https?://", url):
        raise ToolError(f"{name} must start with http:// or https://.")
    return url


def clean_int(value: Any, name: str, low: int = 0, high: int = 10_000) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{name} must be an integer.")
    if not low <= value <= high:
        raise ToolError(f"{name} must be from {low} to {high}.")
    return value


def clean_choice(value: Any, name: str, choices: tuple) -> str:
    if value not in choices:
        raise ToolError(f"{name} must be one of: {', '.join(choices)}.")
    return value


def step_line(ticket: dict) -> str:
    done = sum(1 for s in ticket["steps"] if s["status"] == "done")
    return f"{ticket['id']}: {done}/{len(ticket['steps'])} steps done, status {ticket['status']}."


# ----------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------

def tool_ticket_start(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    reset = bool(args.get("reset", False))
    if reset:
        with contextlib.suppress(FileNotFoundError):
            ticket_path(ticket_id).unlink()
    with locked_ticket(ticket_id, create=True) as t:
        fresh = not t["log"]
        for key in ("title", "branch"):
            if args.get(key) is not None:
                t[key] = clean_text(args[key], key, limit=300)
        if args.get("jira_url") is not None:
            t["jira_url"] = clean_url(args["jira_url"], "jira_url")
        if fresh:
            add_log(t, "Ticket started.")
        else:
            add_log(t, "Ticket details updated.")
    return (f"{'Started' if fresh else 'Updated'} ticket {ticket_id}. "
            "The GNOME panel shows it now. Call ticket_step when a step starts or ends.")


def tool_ticket_step(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    n = clean_int(args.get("step"), "step", 1, len(DO_TICKET_STEPS))
    status = clean_choice(args.get("status"), "status", STEP_STATUSES)
    note = clean_text(args.get("note"), "note", limit=500)
    extra = ""
    with locked_ticket(ticket_id) as t:
        step = t["steps"][n - 1]
        if status == "waiting" and not step["gate"]:
            raise ToolError(
                f"Step {n} ({step['name']}) is not a human gate. Use ticket_needs_human "
                "to stop and ask the human.")
        if t.get("finished") and status in ("active", "waiting"):
            t["finished"] = None
            t["summary"] = ""
        step["status"] = status
        if note:
            step["note"] = note
        if status == "active":
            step["runs"] += 1
            step["started"] = now()
            step["finished"] = None
            t["current_step"] = n
            # Going back (for example a CI fix goes back to step 5): the later
            # steps must run again on the new commit.
            reopened = []
            for later in t["steps"][n:]:
                if later["status"] in ("done", "failed", "active", "waiting"):
                    later["status"] = "pending"
                    reopened.append(str(later["n"]))
            if reopened:
                extra = f" Steps {', '.join(reopened)} are pending again and must run again."
            if t["attention"]:
                t["attention"] = None
        elif status == "waiting":
            t["current_step"] = n
            set_attention(t, "gate", note or f"Step {n} ({step['name']}) needs human approval.")
        elif status in ("done", "failed"):
            step["finished"] = now()
            if step["started"] is None:
                step["started"] = step["finished"]
            if t["attention"] and t["attention"]["kind"] == "gate" and t["current_step"] == n:
                t["attention"] = None
        level = "error" if status == "failed" else "info"
        add_log(t, f"Step {n} {step['name']}: {status}" + (f" ({note})" if note else ""), level)
        line = step_line(t)
    return f"Step {n} is {status}.{extra} {line}"


def tool_ticket_criteria(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    items = args.get("criteria")
    if not isinstance(items, list) or not items:
        raise ToolError("criteria must be a non-empty list.")
    if len(items) > 50:
        raise ToolError("criteria can have 50 items at most.")
    criteria = []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ToolError(f"criteria[{i}] must be an object.")
        criteria.append({
            "n": i,
            "text": clean_text(item.get("text"), f"criteria[{i}].text", limit=400, required=True),
            "status": clean_choice(item.get("status", "open"), f"criteria[{i}].status",
                                   CRITERION_STATUSES),
            "where": clean_text(item.get("where"), f"criteria[{i}].where", limit=300),
        })
    with locked_ticket(ticket_id) as t:
        t["criteria"] = criteria
        counts = {s: sum(1 for c in criteria if c["status"] == s) for s in CRITERION_STATUSES}
        add_log(t, "Acceptance criteria: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))
    return f"Saved {len(criteria)} acceptance criteria for {ticket_id}."


def tool_ticket_review_round(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    rnd = clean_int(args.get("round"), "round", 1, 99)
    record = {
        "round": rnd,
        "confirmed": clean_int(args.get("confirmed", 0), "confirmed"),
        "rejected": clean_int(args.get("rejected", 0), "rejected"),
        "unsure": clean_int(args.get("unsure", 0), "unsure"),
        "fixed": clean_int(args.get("fixed", 0), "fixed"),
        "blocking_open": clean_int(args.get("blocking_open", 0), "blocking_open"),
        "note": clean_text(args.get("note"), "note", limit=500),
        "at": now(),
    }
    with locked_ticket(ticket_id) as t:
        review = t["review"]
        limit = review["max_rounds"]
        if rnd > limit:
            set_attention(t, "blocked",
                          f"Review loop went past the limit of {limit} rounds.")
            add_log(t, f"Review round {rnd} refused: limit is {limit}.", "error")
            raise LimitError(
                f"The review loop limit is {limit} rounds. Do not start round {rnd}. "
                "Stop and report the open findings to the human.")
        current = [r for r in review["rounds"] if r.get("pass") == review["pass"]]
        if rnd == 1 or review["pass"] == 0:
            # Round 1 starts a new pass (for example after a CI or hardware fix).
            review["pass"] += 1
            current = []
        expected = len(current) + 1
        if rnd != expected:
            raise ToolError(f"The next review round of this pass is {expected}, not {rnd}.")
        record["pass"] = review["pass"]
        review["rounds"].append(record)
        msg = (f"Review pass {review['pass']} round {rnd}/{limit}: "
               f"{record['confirmed']} confirmed, {record['rejected']} rejected, "
               f"{record['unsure']} unsure, {record['fixed']} fixed, "
               f"{record['blocking_open']} blocking open")
        if record["blocking_open"] == 0:
            add_log(t, msg + ". Loop done.")
            result = f"{msg}. Zero blocking findings: the review loop is done."
        elif rnd >= limit:
            set_attention(t, "blocked",
                          f"Review round {rnd} of {limit} ended with "
                          f"{record['blocking_open']} blocking finding(s).")
            add_log(t, msg + ". Limit reached.", "error")
            result = (f"{msg}. The limit of {limit} rounds is reached with blocking findings. "
                      "STOP. Report the open findings and what you tried to the human. "
                      "Do not continue alone.")
        else:
            add_log(t, msg + ".", "warn")
            result = f"{msg}. Fix the CONFIRMED findings, run the cheap checks, then do round {rnd + 1}."
    return result


def tool_ticket_ci(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    status = clean_choice(args.get("status"), "status", CI_STATUSES)
    fix_push = bool(args.get("fix_push", False))
    note = clean_text(args.get("note"), "note", limit=500)
    flaky = args.get("flaky") or []
    if not isinstance(flaky, list) or not all(isinstance(j, str) for j in flaky):
        raise ToolError("flaky must be a list of job names.")
    with locked_ticket(ticket_id) as t:
        ci = t["ci"]
        limit = ci["max_fix_pushes"]
        for key in ("mr_url", "pipeline_url"):
            if args.get(key) is not None:
                t[key] = clean_url(args[key], key)
        if fix_push:
            if ci["fix_pushes"] >= limit:
                set_attention(t, "blocked", f"CI fix push limit of {limit} reached.")
                add_log(t, f"CI fix push refused: limit is {limit}.", "error")
                raise LimitError(
                    f"The CI fix push limit is {limit}. Do not push again. "
                    "Stop and report the failed job logs and the causes to the human.")
            ci["fix_pushes"] += 1
        ci["status"] = status
        for job in flaky:
            job = job.strip()[:200]
            if job and job not in ci["flaky"]:
                ci["flaky"].append(job)
        msg = f"CI {status}, fix pushes {ci['fix_pushes']}/{limit}"
        if note:
            msg += f" ({note})"
        if flaky:
            msg += f". Flaky: {', '.join(flaky)}"
        result = msg + "."
        if status == "failed" and ci["fix_pushes"] >= limit:
            set_attention(t, "blocked",
                          f"Pipeline failed after {limit} fix pushes.")
            add_log(t, msg + ". Limit reached.", "error")
            result = (f"{msg}. The limit of {limit} fix pushes is reached. STOP. "
                      "Report the failed job logs and the causes to the human.")
        else:
            add_log(t, msg + ".", "error" if status == "failed" else "info")
    return result


def tool_ticket_needs_human(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    reason = clean_text(args.get("reason"), "reason", limit=300, required=True)
    details = clean_text(args.get("details"), "details", limit=1500)
    with locked_ticket(ticket_id) as t:
        message = reason + (f"\n{details}" if details else "")
        set_attention(t, "blocked", message)
        add_log(t, f"Stopped: {reason}", "error")
    return ("The panel shows that you stopped and need the human. Now tell the human the "
            "same in the chat and wait. When you continue, set a step to active.")


def tool_ticket_log(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    text = clean_text(args.get("text"), "text", limit=500, required=True)
    level = clean_choice(args.get("level", "info"), "level", LOG_LEVELS)
    with locked_ticket(ticket_id) as t:
        add_log(t, text, level)
    return "Logged."


def tool_ticket_finish(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    summary = clean_text(args.get("summary"), "summary", limit=1500, required=True)
    with locked_ticket(ticket_id) as t:
        open_steps = [s["n"] for s in t["steps"] if s["status"] != "done"]
        t["summary"] = summary
        t["finished"] = now()
        t["attention"] = None
        add_log(t, "Handed over to the human. " + summary)
    warn = ""
    if open_steps:
        warn = (f" Note: steps {', '.join(map(str, open_steps))} are not done. "
                "Say this in your report.")
    return f"Ticket {ticket_id} is marked as handed over.{warn}"


def tool_ticket_get(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    if ticket_id:
        t = read_ticket(ticket_id)
        if t is None:
            raise ToolError(f"Ticket {ticket_id} does not exist.")
        return json.dumps(t, ensure_ascii=False, indent=1)
    rows = []
    folder = state_dir()
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            if path.name.startswith("."):
                continue
            with contextlib.suppress(OSError, ValueError, KeyError):
                rows.append(step_line(json.loads(path.read_text(encoding="utf-8"))))
    return "\n".join(rows) or "No tickets."


TICKET_ID = {"type": "string", "description": "The Jira ticket ID, for example PROJ-123."}

TOOLS: list[dict] = [
    {
        "name": "ticket_start",
        "description": (
            "Start to show a ticket in the GNOME panel, or change its title, branch or Jira link. "
            "Call it at the start of do-ticket, before step 1. Call it again when you know the "
            "branch. reset=true deletes the old progress of this ticket."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "title": {"type": "string", "description": "Short ticket title."},
                "jira_url": {"type": "string", "description": "Link to the Jira ticket (https)."},
                "branch": {"type": "string", "description": "Git branch name."},
                "reset": {"type": "boolean", "description": "Delete old progress first."},
            },
            "required": ["ticket_id"],
        },
        "fn": tool_ticket_start,
    },
    {
        "name": "ticket_step",
        "description": (
            "Set the status of one do-ticket step (1 to 10): 1 Requirements, 2 Ticket, "
            "3 Plan (human gate), 4 Implement, 5 Cheap checks, 6 Review loop, 7 Final checks, "
            "8 Draft MR and CI, 9 Hardware test, 10 Hand over (human gate). "
            "Set 'active' when a step starts and 'done' or 'failed' when it ends. "
            "Use 'waiting' only on steps 3 and 10 when you wait for the human. "
            "When you go back to an earlier step (for example a CI fix goes back to step 5), "
            "set that step to 'active': the later steps become pending again."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "step": {"type": "integer", "minimum": 1, "maximum": 10},
                "status": {"type": "string", "enum": list(STEP_STATUSES)},
                "note": {"type": "string",
                         "description": "One short line, for example 'build ok, 2 tests added'."},
            },
            "required": ["ticket_id", "step", "status"],
        },
        "fn": tool_ticket_step,
    },
    {
        "name": "ticket_criteria",
        "description": (
            "Replace the list of acceptance criteria of the ticket. Call it in step 2 after you "
            "write the criteria into Jira (status 'open'), and again after each review round "
            "with the focus agent result (done, partial or missing, with file:line)."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "criteria": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "status": {"type": "string", "enum": list(CRITERION_STATUSES)},
                            "where": {"type": "string", "description": "file:line that does it."},
                        },
                        "required": ["text"],
                    },
                },
            },
            "required": ["ticket_id", "criteria"],
        },
        "fn": tool_ticket_criteria,
    },
    {
        "name": "ticket_review_round",
        "description": (
            "Record the result of one review loop round after the verifier ran and after you "
            "fixed the CONFIRMED findings. Round 1 starts a new review pass. The limit is 3 rounds. "
            "If round 3 ends with blocking findings, the tool marks the ticket as blocked and you "
            "must stop and report."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "round": {"type": "integer", "minimum": 1, "maximum": 3},
                "confirmed": {"type": "integer", "minimum": 0,
                              "description": "Findings the verifier CONFIRMED."},
                "rejected": {"type": "integer", "minimum": 0},
                "unsure": {"type": "integer", "minimum": 0},
                "fixed": {"type": "integer", "minimum": 0,
                          "description": "CONFIRMED findings you fixed in this round."},
                "blocking_open": {"type": "integer", "minimum": 0,
                                  "description": "CONFIRMED blocking findings the verifier returned "
                                                 "in this round. 0 ends the loop."},
                "note": {"type": "string"},
            },
            "required": ["ticket_id", "round", "blocking_open"],
        },
        "fn": tool_ticket_review_round,
    },
    {
        "name": "ticket_ci",
        "description": (
            "Record the draft MR and the pipeline state in step 8. Give mr_url when you open "
            "the draft MR. Set fix_push=true on each push that fixes a CI failure (limit 3). "
            "Give flaky job names when a job failed and then passed with no code change."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "status": {"type": "string", "enum": list(CI_STATUSES)},
                "fix_push": {"type": "boolean"},
                "mr_url": {"type": "string"},
                "pipeline_url": {"type": "string"},
                "flaky": {"type": "array", "items": {"type": "string"}},
                "note": {"type": "string", "description": "For example the failed job name."},
            },
            "required": ["ticket_id", "status"],
        },
        "fn": tool_ticket_ci,
    },
    {
        "name": "ticket_needs_human",
        "description": (
            "Show in the panel that you stopped and need the human: a limit is reached, the "
            "same finding came back, a test or CI file looks wrong, the hook blocked an edit, "
            "a hardware test needs a forbidden action, or the bench is in the wrong state. "
            "The human gets a desktop notification. For the plan and hand-over approvals, "
            "use ticket_step with status 'waiting' instead."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "reason": {"type": "string", "description": "One sentence."},
                "details": {"type": "string"},
            },
            "required": ["ticket_id", "reason"],
        },
        "fn": tool_ticket_needs_human,
    },
    {
        "name": "ticket_log",
        "description": "Add one line to the activity log of the ticket in the panel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "text": {"type": "string"},
                "level": {"type": "string", "enum": list(LOG_LEVELS)},
            },
            "required": ["ticket_id", "text"],
        },
        "fn": tool_ticket_log,
    },
    {
        "name": "ticket_finish",
        "description": (
            "Mark the ticket as handed over to the human at the end of step 10, after the MR "
            "is marked as ready. Give a short summary: what was done and what was not done."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "summary": {"type": "string"},
            },
            "required": ["ticket_id", "summary"],
        },
        "fn": tool_ticket_finish,
    },
    {
        "name": "ticket_get",
        "description": (
            "Read the saved progress of a ticket (JSON), or a list of all tickets when you give "
            "no ticket_id. Use it to continue a ticket after a restart or a context summary."),
        "inputSchema": {
            "type": "object",
            "properties": {"ticket_id": TICKET_ID},
        },
        "fn": tool_ticket_get,
    },
]

TOOLS_BY_NAME: dict[str, Callable[[dict], str]] = {t["name"]: t["fn"] for t in TOOLS}


def call_tool(name: str, args: dict) -> tuple[str, bool]:
    """Returns (text, is_error)."""
    try:
        return TOOLS_BY_NAME[name](args or {}), False
    except ToolError as e:
        return str(e), True
    except OSError as e:
        return f"Cannot write the ticket state in {state_dir()}: {e}", True


# ----------------------------------------------------------------------------
# MCP over stdio
# ----------------------------------------------------------------------------

def handle(msg: dict) -> dict | None:
    """Handle one JSON-RPC message. Returns the response, or None for a notification."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    is_request = "id" in msg

    def ok(result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def err(code: int, text: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}

    if not is_request:
        return None  # notifications/initialized, notifications/cancelled, ...
    if method == "initialize":
        # Only tools are used, and they did not change between protocol versions,
        # so accept the version that the client asks for.
        version = params.get("protocolVersion") or LATEST_PROTOCOL
        return ok({
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "Shows the progress of a do-ticket run in the GNOME top panel. "
                "Call ticket_start first, then ticket_step at the start and end of each step."),
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        tools = [{k: v for k, v in t.items() if k != "fn"} for t in TOOLS]
        return ok({"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        if name not in TOOLS_BY_NAME:
            return err(-32602, f"Unknown tool: {name}")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return err(-32602, "arguments must be an object")
        text, is_error = call_tool(name, args)
        return ok({"content": [{"type": "text", "text": text}], "isError": is_error})
    return err(-32601, f"Method not found: {method}")


def serve(stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(msg, list):  # JSON-RPC batch (old protocol versions)
                replies = [r for r in (handle(m) for m in msg if isinstance(m, dict)) if r]
                reply = replies or None
            elif isinstance(msg, dict):
                try:
                    reply = handle(msg)
                except Exception as e:  # never kill the server on one bad message
                    print(f"{SERVER_NAME}: internal error: {e!r}", file=sys.stderr)
                    reply = {"jsonrpc": "2.0", "id": msg.get("id"),
                             "error": {"code": -32603, "message": "Internal error"}}
            else:
                reply = {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32600, "message": "Invalid request"}}
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


# ----------------------------------------------------------------------------
# Demo: fills a ticket, so you can see the extension without Claude
# ----------------------------------------------------------------------------

def demo(ticket_id: str = "DEMO-42") -> None:
    def run(name: str, **args) -> None:
        text, is_error = call_tool(name, {"ticket_id": ticket_id, **args})
        print(("ERROR: " if is_error else "") + text)

    run("ticket_start", title="UART DMA drops bytes at 921600 baud", reset=True,
        jira_url="https://jira.example.com/browse/DEMO-42", branch="fix/DEMO-42-uart-dma")
    for n in (1, 2):
        run("ticket_step", step=n, status="active")
        run("ticket_step", step=n, status="done")
    run("ticket_criteria", criteria=[
        {"text": "No byte loss at 921600 baud for 10 minutes", "status": "done",
         "where": "drivers/uart_dma.c:212"},
        {"text": "RX overrun is counted and reported", "status": "partial",
         "where": "drivers/uart_dma.c:240"},
        {"text": "Unit test reproduces the old bug", "status": "done",
         "where": "tests/test_uart_dma.c:31"},
    ])
    run("ticket_step", step=3, status="waiting", note="Plan is ready. Approve it in the chat.")
    run("ticket_step", step=3, status="done", note="Approved")
    for n in (4, 5):
        run("ticket_step", step=n, status="active")
        run("ticket_step", step=n, status="done")
    run("ticket_step", step=6, status="active")
    run("ticket_review_round", round=1, confirmed=4, rejected=7, unsure=1, fixed=4, blocking_open=2)
    run("ticket_review_round", round=2, confirmed=1, rejected=3, unsure=1, fixed=1, blocking_open=0)
    run("ticket_step", step=6, status="done", note="2 rounds")
    run("ticket_step", step=7, status="active")
    run("ticket_step", step=7, status="done")
    run("ticket_step", step=8, status="active")
    run("ticket_ci", status="failed", mr_url="https://gitlab.example.com/fw/-/merge_requests/17",
        note="unit-tests: test_rx_overrun")
    run("ticket_ci", status="running", fix_push=True)
    run("ticket_ci", status="passed", flaky=["hil-smoke"])
    run("ticket_step", step=8, status="done")
    run("ticket_step", step=9, status="active", note="Bench B, board rev C")
    print(f"\nState file: {ticket_path(ticket_id)}")


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "demo":
        demo(*(argv[2:3]))
        return 0
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
