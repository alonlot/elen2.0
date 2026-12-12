#!/usr/bin/env python3
"""Flow MCP server.

Claude Code calls the tools of this server while it does a ticket with the
do-flow skill. Each tool writes the ticket state to one JSON file:

    $XDG_STATE_HOME/ticket-progress/<TICKET-ID>.json   (default ~/.local/state/...)

The GNOME Shell extension "Flow" watches that folder and shows the
progress in the top panel. The server and the extension share only these files,
so the extension can restart and the server can stop without data loss.

Transport: MCP over stdio (one JSON-RPC 2.0 message per line).
Python standard library only. Python 3.9 or later.

The steps of a ticket come from a flow profile. The flows are files, one for each
stage and each profile, so that a human, the app and an agent can make them:

    $XDG_CONFIG_HOME/ticket-progress/flows/            (default ~/.config/...)
        settings.json             {"default_profile": "...", "skill_dirs": [...]}
        stages/<stage-id>.md      front matter (name, icon, description, skill, gate)
                                  + the instructions as Markdown
        profiles/<profile-id>.md  front matter (name, description, stages: list of IDs)

When the folder does not exist, the server reads the old flows.json, else
default-flows.json next to this script. The first change makes the folder.
The tools stage_save and profile_save write these files.

Run as an MCP server:       python3 ticket_progress_mcp.py
Write a demo ticket:        python3 ticket_progress_mcp.py demo
List the flows (JSON):      python3 ticket_progress_mcp.py list
Check the flow files:       python3 ticket_progress_mcp.py check    (exit code 1 = problems)
API for the tray app:        python3 ticket_progress_mcp.py api [--port 47120]   (127.0.0.1 only)
The token of the API:        python3 ticket_progress_mcp.py token
The hook command:            python3 ticket_progress_mcp.py hook-command
Set up for this user:        python3 ticket_progress_mcp.py setup [--no-hook] [--no-claude]
                             (the default flows, "claude mcp add flow", the gate hook; unsetup undoes it)
On Windows use "py -3" in place of "python3". The state is in %LOCALAPPDATA%/ticket-progress/state,
the flows in %APPDATA%/ticket-progress/flows. The test command runs in Git Bash.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    import msvcrt
else:
    import fcntl

SERVER_NAME = "flow"
SERVER_VERSION = "1.1.0"
STATE_VERSION = 1
LATEST_PROTOCOL = "2025-06-18"

# The 10 steps of the do-flow skill. "gate" = a human must approve.
# Used only when no flows file can be read.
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
FLOW_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_STAGES = 30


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
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ticket-progress" / "state"
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "ticket-progress"


@contextlib.contextmanager
def file_lock(lock_path: Path):
    """An exclusive lock on a lock file: fcntl.flock on Linux, msvcrt.locking on Windows."""
    with open(lock_path, "a+") as lock:
        if not IS_WINDOWS:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
            return
        lock.seek(0)
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.05)
        try:
            yield
        finally:
            lock.seek(0)
            with contextlib.suppress(OSError):
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def replace_file(src: str | Path, dst: str | Path) -> None:
    """os.replace. On Windows a reader that has the file open makes it fail for a short time: try again."""
    for attempt in range(50):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not IS_WINDOWS or attempt == 49:
                raise
            time.sleep(0.02)


def ticket_path(ticket_id: str) -> Path:
    if not isinstance(ticket_id, str) or not TICKET_ID_RE.match(ticket_id):
        raise ToolError(
            "ticket_id must be 1 to 64 characters: letters, digits, '.', '_' or '-' "
            f"(for example PROJ-123). Got: {ticket_id!r}")
    return state_dir() / f"{ticket_id}.json"


def now() -> float:
    return round(time.time(), 3)


def new_ticket(ticket_id: str, profile_id: str = "", profile: dict | None = None,
               stages: dict | None = None) -> dict:
    if profile is None:
        profile_id, profile, flows = get_profile()
        stages = flows["stages"]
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
        "profile": {"id": profile_id, "name": profile["name"]},
        "project_dir": "",
        "current_step": 0,
        "steps": profile_steps(profile, stages),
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
        replace_file(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked_ticket(ticket_id: str, create: bool = False, profile: tuple | None = None):
    """Read, change and write one ticket. A lock file stops two Claude sessions
    from writing the same ticket at the same time. A new ticket gets the steps of
    `profile` = (id, profile, flows), else of the default profile."""
    path = ticket_path(ticket_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = path.parent / f".{ticket_id}.lock"
    with file_lock(lock_path):
        ticket = read_ticket(ticket_id)
        if ticket is None:
            if not create:
                raise ToolError(f"Ticket {ticket_id} does not exist. Call ticket_start first.")
            ticket = (new_ticket(ticket_id, profile[0], profile[1], profile[2]["stages"])
                      if profile else new_ticket(ticket_id))
        try:
            yield ticket
        except LimitError:
            save(path, ticket)
            raise
        save(path, ticket)


def save(path: Path, ticket: dict) -> None:
    link_t3(ticket, detect_t3())
    ticket["status"] = derive_status(ticket)
    ticket["updated"] = now()
    write_atomic(path, ticket)


# ----------------------------------------------------------------------------
# Flow profiles
# ----------------------------------------------------------------------------
# A flow profile is an ordered list of stages. A stage has a name, an icon, a
# description, an optional skill that tells Claude how to do the stage, optional
# instructions, and "gate" (a human must approve). The app edits the profiles.

def config_dir() -> Path:
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "ticket-progress"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "ticket-progress"


def flows_dir() -> Path:
    custom = os.environ.get("TICKET_PROGRESS_FLOWS_DIR")
    return Path(custom).expanduser() if custom else config_dir() / "flows"


def flows_path() -> Path:
    """The old single file (before the flows folder). Read only, then migrated."""
    custom = os.environ.get("TICKET_PROGRESS_FLOWS")
    return Path(custom).expanduser() if custom else config_dir() / "flows.json"


def default_flows_path() -> Path:
    return Path(__file__).resolve().parent / "default-flows.json"


# The icons of icon-data.js that a stage can have (a test checks that they agree).
STAGE_ICONS = (
    "requirements", "ticket", "plan", "implement", "test", "checks", "review", "final",
    "merge", "pipeline", "chip", "flag", "bug", "doc", "lock", "rocket", "package",
    "person", "wrench", "eye", "thread", "target", "branch", "sparkle", "clock", "warn",
    "skill", "store", "key",
)


def builtin_flows() -> dict:
    ids = [re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") for name, _ in DO_TICKET_STEPS]
    return {
        "default_profile": "do-flow",
        "stages": {i: {"name": name, "icon": "", "gate": gate}
                   for i, (name, gate) in zip(ids, DO_TICKET_STEPS)},
        "profiles": {"do-flow": {"name": "Do flow", "stages": ids}},
    }


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def clean_source(src: Any) -> dict | None:
    """Where a stage or a profile came from, when it came from a marketplace."""
    if not (isinstance(src, dict) and isinstance(src.get("server"), str) and isinstance(src.get("name"), str)
            and src.get("type") in ("flow", "stage") and isinstance(src.get("version"), int)):
        return None
    out = {"server": src["server"][:300], "type": src["type"], "name": src["name"][:64], "version": src["version"]}
    if isinstance(src.get("stage"), str):
        out["stage"] = src["stage"][:64]
    return out


def clean_stage(st: dict) -> dict:
    out = {
        "name": _text(st.get("name"), 80),
        "icon": _text(st.get("icon"), 40),
        "description": _text(st.get("description"), 300),
        "skill": _text(st.get("skill"), 200),
        "skill_path": _text(st.get("skill_path"), 1000),
        "gate": st.get("gate") is True,
        "instructions": _text(st.get("instructions"), 8000),
    }
    src = clean_source(st.get("source"))
    if src:
        out["source"] = src
    return out


def normalize_flows(raw: Any) -> dict:
    """Keep only the valid parts of the flows. The files are edited by hand, by the app
    and by agents, so a bad stage or profile is dropped, not fatal."""
    if not isinstance(raw, dict):
        raise ValueError("not an object")
    stages = {}
    for sid, st in (raw.get("stages") or {}).items():
        if not (isinstance(sid, str) and FLOW_ID_RE.match(sid) and isinstance(st, dict)):
            continue
        st = clean_stage(st)
        if st["name"]:
            stages[sid] = st
    profiles = {}
    for pid, pr in (raw.get("profiles") or {}).items():
        if not (isinstance(pid, str) and FLOW_ID_RE.match(pid) and isinstance(pr, dict)):
            continue
        order = [s for s in (pr.get("stages") or []) if isinstance(s, str) and s in stages]
        if not order:
            continue
        profiles[pid] = {
            "name": _text(pr.get("name"), 80) or pid,
            "description": _text(pr.get("description"), 300),
            "stages": order[:MAX_STAGES],
        }
        src = clean_source(pr.get("source"))
        if src:
            profiles[pid]["source"] = src
    if not profiles:
        raise ValueError("no valid profile")
    default = raw.get("default_profile")
    if default not in profiles:
        default = next(iter(profiles))
    skill_dirs = [d for d in (raw.get("skill_dirs") or []) if isinstance(d, str) and os.path.isabs(d)][:50]
    return {"default_profile": default, "skill_dirs": skill_dirs, "stages": stages, "profiles": profiles}


# ---- Markdown files with front matter (the same simple YAML subset as app/src/flowfiles.js) ----
_PLAIN_RE = re.compile(r"^[A-Za-z_/~][A-Za-z0-9 _./~()+,;'!?&=-]*$")
_SPECIAL = {"true", "false", "yes", "no", "null", "~", "on", "off"}


def fm_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value)
    if _PLAIN_RE.match(text) and not text.endswith(" ") and text.lower() not in _SPECIAL:
        return text
    return json.dumps(text, ensure_ascii=False)


def fm_write(front: list[tuple[str, Any]], body: str = "") -> str:
    lines = ["---"]
    for key, value in front:
        if isinstance(value, list) and not value:
            lines.append(f"{key}: []")
        elif isinstance(value, list):
            lines.append(f"{key}:")
            lines += [f"  - {fm_scalar(v)}" for v in value]
        else:
            lines.append(f"{key}: {fm_scalar(value)}")
    lines.append("---")
    text = "\n".join(lines) + "\n"
    if body.strip():
        text += "\n" + body.strip() + "\n"
    return text


def _fm_value(raw: str, where: str) -> Any:
    v = raw.strip()
    if v.startswith('"'):
        try:
            return json.loads(v)
        except ValueError:
            raise ValueError(f"{where}: the quoted text is not closed or has a bad escape") from None
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if v.startswith("{"):
        try:
            return json.loads(v)
        except ValueError:
            raise ValueError(f"{where}: the {{...}} value is not valid JSON") from None
    if v.startswith("[") and v.endswith("]"):
        return [_fm_value(x, where) for x in v[1:-1].split(",") if x.strip()]
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", ""):
        return None
    return v


def fm_read(text: str) -> tuple[dict, str]:
    """(front matter, body). Raises ValueError with a line number for a bad file."""
    lines = text.lstrip("﻿").replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("line 1: the file must start with a '---' line (front matter)")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError("the front matter has no closing '---' line") from None
    front: dict = {}
    key, block = None, None
    for n in range(1, end):
        line = lines[n]
        where = f"line {n + 1}"
        if not line.strip() or line.lstrip().startswith("#"):
            if block == "|" and key:
                front[key] += "\n"
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):(?:\s+(.*)|\s*)$", line)
        if m and not line[0].isspace():
            key, value = m.group(1), (m.group(2) or "").strip()
            block = None
            if value in (">", "|", ">-", "|-", ">+", "|+"):
                front[key], block = "", value[0]
            elif value == "":
                front[key], block = None, "open"
            else:
                front[key] = _fm_value(value, where)
            continue
        item = line.strip()
        if key and (item == "-" or item.startswith("- ")) and block in ("open", "list"):
            if front[key] is None:
                front[key] = []
            front[key].append(_fm_value(item[1:], where))
            block = "list"
            continue
        if key and line[0].isspace() and block in (">", "|", "open"):
            if front[key] is None:
                front[key], block = "", ">"
            sep = "\n" if block == "|" else " "
            front[key] = (front[key] + sep + item) if front[key] else item
            continue
        raise ValueError(f"{where}: cannot read {line.strip()[:60]!r}. Use 'key: value'.")
    body = "\n".join(lines[end + 1:]).strip()
    return front, body


STAGE_KEYS = ("name", "icon", "description", "skill", "skill_path", "gate", "source")
PROFILE_KEYS = ("name", "description", "stages", "source")


def stage_file_text(st: dict) -> str:
    front = [("name", st["name"]), ("icon", st.get("icon") or "sparkle"),
             ("description", st.get("description", ""))]
    if st.get("skill"):
        front.append(("skill", st["skill"]))
    if st.get("skill_path"):
        front.append(("skill_path", st["skill_path"]))
    front.append(("gate", st.get("gate") is True))
    if st.get("source"):
        front.append(("source", st["source"]))
    return fm_write(front, st.get("instructions", ""))


def profile_file_text(pr: dict) -> str:
    front = [("name", pr["name"]), ("description", pr.get("description", "")), ("stages", list(pr["stages"]))]
    if pr.get("source"):
        front.append(("source", pr["source"]))
    return fm_write(front, pr.get("notes", ""))


def settings_text(default_profile: str, skill_dirs: list) -> str:
    return json.dumps({"default_profile": default_profile, "skill_dirs": skill_dirs}, indent=1) + "\n"


def read_flows_folder(folder: Path) -> tuple[dict, list[str]]:
    """(raw flows, problems). A bad file is a problem, not an error."""
    problems: list[str] = []
    raw: dict = {"stages": {}, "profiles": {}, "default_profile": "", "skill_dirs": []}
    settings = folder / "settings.json"
    if settings.exists():
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
            raw["default_profile"] = data.get("default_profile") or ""
            raw["skill_dirs"] = data.get("skill_dirs") or []
        except (OSError, ValueError, AttributeError) as e:
            problems.append(f"settings.json: {e}")
    for kind, keys in (("stages", STAGE_KEYS), ("profiles", PROFILE_KEYS)):
        for path in sorted((folder / kind).glob("*.md")):
            rel = f"{kind}/{path.name}"
            if not FLOW_ID_RE.match(path.stem):
                problems.append(f"{rel}: the file name must be an ID (a-z, 0-9, _ and -, then .md)")
                continue
            try:
                front, body = fm_read(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError) as e:
                problems.append(f"{rel}: {e}")
                continue
            unknown = sorted(set(front) - set(keys))
            if unknown:
                problems.append(f"{rel}: unknown keys {', '.join(unknown)} (they are ignored)")
            if not isinstance(front.get("name"), str) or not front["name"].strip():
                problems.append(f"{rel}: 'name' is missing")
                continue
            if kind == "stages":
                if "gate" in front and not isinstance(front["gate"], bool):
                    problems.append(f"{rel}: 'gate' must be true or false")
                if front.get("icon") and front["icon"] not in STAGE_ICONS:
                    problems.append(f"{rel}: unknown icon {front['icon']!r} (the app shows 'sparkle')")
                raw["stages"][path.stem] = {**front, "instructions": body}
            else:
                order = front.get("stages")
                if not isinstance(order, list):
                    problems.append(f"{rel}: 'stages' must be a list of stage IDs")
                    order = []
                raw["profiles"][path.stem] = {**front, "stages": [str(x) for x in order], "notes": body}
    for pid, pr in raw["profiles"].items():
        missing = [s for s in pr["stages"] if s not in raw["stages"]]
        if missing:
            problems.append(f"profiles/{pid}.md: no stage file for {', '.join(missing)}")
    if raw["default_profile"] and raw["default_profile"] not in raw["profiles"]:
        problems.append(f"settings.json: there is no profile {raw['default_profile']!r}")
    return raw, problems


def _seed_raw() -> dict:
    """The flows before the folder exists: the old flows.json, else the default file."""
    for path in (flows_path(), default_flows_path()):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            normalize_flows(raw)
            return raw
        except (OSError, ValueError, AttributeError):
            continue
    return builtin_flows()


def load_flows_full() -> tuple[dict, str, list[str]]:
    """(flows, where they came from, problems)."""
    folder = flows_dir()
    if folder.is_dir():
        raw, problems = read_flows_folder(folder)
        try:
            return normalize_flows(raw), str(folder), problems
        except ValueError as e:
            problems.append(f"{folder}: {e}")
            return normalize_flows(builtin_flows()), f"built-in flow ({'; '.join(problems)})", problems
    problems = []
    for path in (flows_path(), default_flows_path()):
        try:
            with path.open(encoding="utf-8") as f:
                return normalize_flows(json.load(f)), str(path), problems
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            problems.append(f"{path}: {e}")
    where = "built-in flow" + (f" ({'; '.join(problems)})" if problems else "")
    return normalize_flows(builtin_flows()), where, problems


def load_flows() -> tuple[dict, str]:
    """(flows, where they came from). The folder, else the old file, else the default file."""
    flows, where, _ = load_flows_full()
    return flows, where


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        replace_file(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def ensure_flows_folder() -> Path:
    """Make the flows folder from the old flows.json or the default flows, one time."""
    folder = flows_dir()
    if folder.is_dir():
        return folder
    raw = _seed_raw()
    tmp = Path(tempfile.mkdtemp(prefix=f".{folder.name}.", dir=_mkdirs(folder.parent)))
    stages = {sid: clean_stage(st) for sid, st in (raw.get("stages") or {}).items()
              if isinstance(sid, str) and FLOW_ID_RE.match(sid) and isinstance(st, dict)}
    for sid, st in stages.items():
        if st["name"]:
            write_text_atomic(tmp / "stages" / f"{sid}.md", stage_file_text(st))
    for pid, pr in (raw.get("profiles") or {}).items():
        if isinstance(pid, str) and FLOW_ID_RE.match(pid) and isinstance(pr, dict):
            order = [x for x in pr.get("stages") or [] if x in stages and stages[x]["name"]]
            data = {"name": _text(pr.get("name"), 80) or pid, "description": _text(pr.get("description"), 300),
                    "stages": order[:MAX_STAGES], "source": clean_source(pr.get("source"))}
            write_text_atomic(tmp / "profiles" / f"{pid}.md", profile_file_text(data))
    write_text_atomic(tmp / "settings.json",
                      settings_text(raw.get("default_profile") or "", raw.get("skill_dirs") or []))
    try:
        os.rename(tmp, folder)
    except OSError:          # another program made the folder at the same time
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        if not folder.is_dir():
            raise
    legacy = flows_path()
    if legacy.exists():
        with contextlib.suppress(OSError):
            legacy.rename(legacy.with_name(legacy.name + ".migrated"))
    return folder


def _mkdirs(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def flow_word(name: str) -> str:
    """The word that starts a flow: "/do-flow <word> <TICKET>". It comes from the profile name,
    so a new name gives a new word. "Bug fix (small)" -> "bug-fix-small"."""
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:64]


def find_profile_id(flows: dict, wanted: Any) -> str | None:
    """The profile ID for a flow word (from the name) or an ID, or None. The name wins: when
    the human renames a profile, the new word starts it, and the ID is only a fallback."""
    if not isinstance(wanted, str) or not wanted.strip():
        return None
    word = flow_word(wanted)
    hits = [p for p, v in flows["profiles"].items() if word and flow_word(v["name"]) == word]
    if len(hits) == 1:
        return hits[0]
    return wanted if wanted in flows["profiles"] else None


def get_profile(profile_id: Any = None) -> tuple[str, dict, dict]:
    """(profile id, profile, flows). No id = the default profile. A name also works."""
    flows, _ = load_flows()
    if profile_id in (None, ""):
        profile_id = flows["default_profile"]
    found = find_profile_id(flows, profile_id)
    if not found:
        names = ", ".join(f"{flow_word(v['name'])} ({v['name']})" for v in flows["profiles"].values())
        raise ToolError(f"There is no flow profile {profile_id!r}. Start a flow with one of: {names}.")
    return found, flows["profiles"][found], flows


def profile_steps(profile: dict, stages: dict) -> list[dict]:
    steps = []
    for i, sid in enumerate(profile["stages"], 1):
        st = stages[sid]
        steps.append({"n": i, "stage": sid, "name": st["name"], "icon": st["icon"],
                      "gate": st["gate"], "skill": st["skill"], "status": "pending",
                      "runs": 0, "note": "", "started": None, "finished": None})
    return steps


def project_dir() -> str:
    """The folder of the project that Claude works in (Claude starts this server there)."""
    folder = find_env("CLAUDE_PROJECT_DIR") or os.getcwd()
    return folder if os.path.isabs(folder) and len(folder) < 1000 else ""


# ----------------------------------------------------------------------------
# T3 Code link
# ----------------------------------------------------------------------------
# T3 Code starts Claude Code with T3CODE_THREAD_ID=<thread> in its environment
# (apps/server/src/orchestration-v2/Adapters/ClaudeAdapterV2.ts in T3 Code).
# This server is a child of that Claude process, so it normally inherits the
# variable. If not, read it from a parent process, as T3 Code itself does.
# The environment ID is in ${T3CODE_HOME:-~/.t3}/userdata/environment-id.

T3_THREAD_ENV = "T3CODE_THREAD_ID"
T3_ID_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,300}$")
_t3_cache: dict | None = None


def _parent_pid(pid: int) -> int:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat[stat.rindex(")") + 2:].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _process_env(pid: int) -> dict:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    env = {}
    for item in raw.split(b"\0"):
        key, sep, value = item.partition(b"=")
        if sep:
            env[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return env


def find_env(name: str, depth: int = 12) -> str:
    """The variable from this process, else from the nearest parent process that has it."""
    if os.environ.get(name):
        return os.environ[name]
    pid = os.getppid()
    for _ in range(depth):
        if pid <= 1:
            break
        value = _process_env(pid).get(name)
        if value:
            return value
        pid = _parent_pid(pid)
    return ""


def _t3_server(base: Path) -> tuple[str, str, str]:
    """(environment ID, web origin, link scheme) of a T3 Code home folder."""
    for folder, scheme in (("userdata", "t3code"), ("dev", "t3code-dev")):
        state = base / folder
        try:
            env_id = (state / "environment-id").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        origin = ""
        with contextlib.suppress(OSError, ValueError, AttributeError):
            origin = str(json.loads((state / "server-runtime.json").read_text(encoding="utf-8"))
                         .get("origin", ""))
        if not re.match(r"^https?://[^/\s]+$", origin):
            origin = ""
        if T3_ID_RE.match(env_id):
            return env_id, origin, scheme
    return "", "", "t3code"


def detect_t3(thread_id: str = "") -> dict | None:
    """The T3 Code thread that runs this Claude session, or None."""
    global _t3_cache
    if not thread_id and _t3_cache is not None:
        return _t3_cache or None
    thread = thread_id or find_env(T3_THREAD_ENV)
    if not thread or not T3_ID_RE.match(thread):
        if not thread_id:
            _t3_cache = {}
        return None
    home = find_env("T3CODE_HOME").strip()
    base = Path(home).expanduser() if home else Path.home() / ".t3"
    env_id, origin, scheme = _t3_server(base)
    info = {"thread_id": thread, "environment_id": env_id, "scheme": scheme, "web_origin": origin}
    if not thread_id:
        _t3_cache = info
    return info


def link_t3(ticket: dict, info: dict | None) -> None:
    """Save the T3 Code thread in the ticket. A new thread (for example the ticket
    continues in another T3 thread) becomes the current one; the old one is kept."""
    if not info:
        return
    old = ticket.get("t3") or {}
    if old.get("thread_id") == info["thread_id"]:
        if not old.get("environment_id") and info["environment_id"]:
            old.update({k: info[k] for k in ("environment_id", "scheme", "web_origin")})
        return
    previous = list(old.get("previous", []))
    if old.get("thread_id"):
        previous = ([old["thread_id"]] + [t for t in previous if t != old["thread_id"]])[:5]
    ticket["t3"] = {**info, "linked": now(), "previous": previous}
    add_log(ticket, f"Linked to T3 Code thread {info['thread_id']}.")


def derive_status(ticket: dict) -> str:
    attention = ticket.get("attention")
    if attention and attention.get("kind") == "blocked":
        return "blocked"
    if attention and attention.get("kind") in ("gate", "question"):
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
    return f"{ticket['id']}: {done}/{len(ticket['steps'])} steps done, status {derive_status(ticket)}."


# ----------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------

def flow_text(profile_id: str, profile: dict, steps: list[dict]) -> str:
    lines = [f"Flow profile {profile_id!r} ({profile['name']}), {len(steps)} stages:"]
    for s in steps:
        extra = []
        if s.get("skill"):
            extra.append(f"skill {s['skill']}")
        if s.get("gate"):
            extra.append("human gate")
        lines.append(f"  {s['n']}. {s['name']}" + (f" ({', '.join(extra)})" if extra else ""))
    return "\n".join(lines)


def tool_ticket_start(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    reset = bool(args.get("reset", False))
    wanted = args.get("profile")
    ticket_path(ticket_id)  # check the ID before anything is deleted
    if reset:
        before = read_ticket(ticket_id)
        gate_q = open_gate(before) if before else None
        if gate_q:
            raise ToolError("You cannot reset the ticket while a human gate waits. " + gate_wait_text(before, gate_q))
    old = None if reset else read_ticket(ticket_id)
    if old is not None:
        old_profile = (old.get("profile") or {}).get("id", "")
        if wanted and (find_profile_id(load_flows()[0], wanted) or wanted) != old_profile:
            raise ToolError(
                f"Ticket {ticket_id} already uses the flow profile {old_profile or 'of an old version'!r}. "
                "To do it again with another profile, call ticket_start with reset=true.")
        profile = None
    else:
        profile = get_profile(wanted)
    if reset:
        with contextlib.suppress(FileNotFoundError):
            ticket_path(ticket_id).unlink()
    with locked_ticket(ticket_id, create=True, profile=profile) as t:
        fresh = not t["log"]
        if not t.get("project_dir"):
            t["project_dir"] = project_dir()
        for key in ("title", "branch"):
            if args.get(key) is not None:
                t[key] = clean_text(args[key], key, limit=300)
        if args.get("jira_url") is not None:
            t["jira_url"] = clean_url(args["jira_url"], "jira_url")
        if args.get("t3_thread_id"):
            thread = clean_text(args["t3_thread_id"], "t3_thread_id", limit=300)
            if not T3_ID_RE.match(thread):
                raise ToolError("t3_thread_id is not a valid T3 Code thread ID.")
            link_t3(t, detect_t3(thread))
        if fresh:
            add_log(t, f"Ticket started with the flow profile {t['profile']['name']}.")
        else:
            add_log(t, "Ticket details updated.")
        steps = list(t["steps"])
        prof = dict(t.get("profile") or {"id": "", "name": "old version"})
    t3 = (read_ticket(ticket_id) or {}).get("t3") or {}
    linked = (f" Linked to T3 Code thread {t3['thread_id']}." if t3.get("thread_id")
              else " Not started by T3 Code: no thread link.")
    return (f"{'Started' if fresh else 'Updated'} ticket {ticket_id}.{linked} "
            "The GNOME panel shows it now. Call ticket_step with the stage number when a "
            "stage starts or ends.\n" + flow_text(prof.get("id", ""), prof, steps))


def tool_flow_get(args: dict) -> str:
    profile_id, profile, flows = get_profile(args.get("profile"))
    _, where = load_flows()
    out = {
        "profile": profile_id,
        "name": profile["name"],
        "description": profile["description"],
        "is_default": profile_id == flows["default_profile"],
        "stages": [],
        "other_profiles": {p: v["name"] for p, v in flows["profiles"].items() if p != profile_id},
        "source": where,
    }
    for i, sid in enumerate(profile["stages"], 1):
        st = flows["stages"][sid]
        out["stages"].append({"n": i, "id": sid, **{k: st[k] for k in (
            "name", "description", "gate", "skill", "skill_path", "instructions")}})
    return json.dumps(out, ensure_ascii=False, indent=1)


# ---- Make flows (for agents: the create-flow skill) ----

def _skill_roots() -> list[tuple[str, Path]]:
    """(where, folder) pairs that can hold <name>/SKILL.md, in the order Claude Code uses them."""
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    roots = []
    proj = project_dir()
    if proj:
        roots += [("project", Path(proj) / ".claude" / "skills"), ("project", Path(proj) / "skills")]
    roots.append(("personal", claude / "skills"))
    with contextlib.suppress(ValueError):
        for d in load_flows()[0]["skill_dirs"]:
            roots.append(("added folder", Path(d)))
    plugins = claude / "plugins"
    if plugins.is_dir():
        for dirpath, dirnames, _ in os.walk(plugins):
            depth = len(Path(dirpath).relative_to(plugins).parts)
            dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules") and depth < 6]
            if Path(dirpath).name == "skills":
                roots.append(("plugin", Path(dirpath)))
                dirnames[:] = []
    return roots


def _skill_name(path: Path) -> str:
    with contextlib.suppress(OSError, UnicodeDecodeError, ValueError):
        name = fm_read(path.read_text(encoding="utf-8")[:20000])[0].get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return path.parent.name


def find_skills(limit: int = 300) -> list[dict]:
    found, seen = [], set()
    for where, root in _skill_roots():
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            path = entry / "SKILL.md"
            if path.is_file() and str(path) not in seen:
                seen.add(str(path))
                found.append({"name": _skill_name(path), "where": where, "path": str(path)})
                if len(found) >= limit:
                    return found
    return found


def find_skill_path(name: str) -> str:
    for s in find_skills():
        if s["name"] == name or Path(s["path"]).parent.name == name:
            return s["path"]
    return ""


def _check_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not FLOW_ID_RE.match(value):
        raise ToolError(f"{what} must be an ID: 1 to 64 characters, a-z, 0-9, '_' and '-', "
                        "and it starts with a letter or digit. Example: 'unit-test-first'.")
    return value


def _check_long(value: Any, name: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ToolError(f"{name} must be text.")
    value = value.strip()
    if required and not value:
        raise ToolError(f"{name} is necessary.")
    if len(value) > limit:
        raise ToolError(f"{name} is {len(value)} characters. The maximum is {limit}. Make it shorter.")
    return value


def _flows_or_error() -> tuple[dict, Path]:
    folder = ensure_flows_folder()
    raw, _ = read_flows_folder(folder)
    return raw, folder


def tool_flow_list(args: dict) -> str:
    flows, where, problems = load_flows_full()
    used: dict[str, list[str]] = {}
    for pid, pr in flows["profiles"].items():
        for sid in pr["stages"]:
            used.setdefault(sid, []).append(pid)
    out = {
        "folder": str(flows_dir()),
        "read_from": where,
        "default_profile": flows["default_profile"],
        "profiles": {pid: {"name": pr["name"], "command": f"/do-flow {flow_word(pr['name'])}",
                           "description": pr["description"], "stages": pr["stages"],
                           **({"from_marketplace": True} if pr.get("source") else {})}
                     for pid, pr in flows["profiles"].items()},
        "stages": {sid: {"name": st["name"], "icon": st["icon"], "description": st["description"],
                         "skill": st["skill"], "gate": st["gate"], "used_by": used.get(sid, []),
                         **({"from_marketplace": True} if st.get("source") else {})}
                   for sid, st in flows["stages"].items()},
        "problems": problems,
        "icons": list(STAGE_ICONS),
    }
    if args.get("include_skills", True):
        out["skills"] = [{"name": s["name"], "where": s["where"]} for s in find_skills()]
    if args.get("include_instructions"):
        for sid, st in flows["stages"].items():
            out["stages"][sid]["instructions"] = st["instructions"]
    return json.dumps(out, ensure_ascii=False, indent=1)


def tool_stage_save(args: dict) -> str:
    sid = _check_id(args.get("id"), "id")
    name = _check_long(args.get("name"), "name", 80, required=True)
    icon = _check_long(args.get("icon"), "icon", 40) or "sparkle"
    if icon not in STAGE_ICONS:
        raise ToolError(f"Unknown icon {icon!r}. Use one of: {', '.join(STAGE_ICONS)}.")
    description = _check_long(args.get("description"), "description", 300, required=True)
    instructions = _check_long(args.get("instructions"), "instructions", 8000)
    skill = _check_long(args.get("skill"), "skill", 200)
    skill_path = _check_long(args.get("skill_path"), "skill_path", 1000)
    gate = args.get("gate", False)
    if not isinstance(gate, bool):
        raise ToolError("gate must be true or false.")
    if not skill and not instructions:
        raise ToolError("Give a skill or instructions (or both). Without them, Claude does not "
                        "know how to do the stage.")
    notes = []
    if skill_path:
        if not os.path.isabs(skill_path) or not Path(skill_path).is_file():
            raise ToolError(f"skill_path {skill_path!r} is not a file. Give the full path of a SKILL.md, "
                            "or give no skill_path: the server finds it from the skill name.")
    elif skill:
        skill_path = find_skill_path(skill)
        notes.append(f"Found the skill at {skill_path}." if skill_path else
                     f"No skill folder has the name {skill!r} on this computer. Claude looks for it "
                     "by its name when the stage runs. Install the skill, or fix the name.")
    raw, folder = _flows_or_error()
    path = folder / "stages" / f"{sid}.md"
    old = raw["stages"].get(sid)
    if path.exists() and not args.get("replace"):
        users = [p for p, pr in raw["profiles"].items() if sid in pr["stages"]]
        raise ToolError(
            f"The stage {sid!r} exists ({(old or {}).get('name', 'a file that cannot be read')}"
            + (f", used by {', '.join(users)}" if users else "") + "). Ask the human, then call "
            "stage_save again with replace=true to change it, or use a new id.")
    stage = {"name": name, "icon": icon, "description": description, "skill": skill,
             "skill_path": skill_path, "gate": gate, "instructions": instructions}
    if old and clean_source(old.get("source")):
        stage["source"] = clean_source(old["source"])
    write_text_atomic(path, stage_file_text(stage))
    users = [p for p, pr in raw["profiles"].items() if sid in pr["stages"]]
    text = f"{'Changed' if old else 'Saved'} the stage {sid!r} in {path}."
    if users:
        text += f" The profiles {', '.join(users)} use it: they change too."
    return " ".join([text, *notes])


def tool_profile_save(args: dict) -> str:
    pid = _check_id(args.get("id"), "id")
    name = _check_long(args.get("name"), "name", 80, required=True)
    description = _check_long(args.get("description"), "description", 300)
    notes = _check_long(args.get("notes"), "notes", 8000)
    order = args.get("stages")
    if not isinstance(order, list) or not order or not all(isinstance(x, str) for x in order):
        raise ToolError("stages must be a list of stage IDs, in order. Example: [\"requirements\", \"plan\"].")
    if len(order) > MAX_STAGES:
        raise ToolError(f"A profile can have a maximum of {MAX_STAGES} stages, not {len(order)}.")
    raw, folder = _flows_or_error()
    word = flow_word(name)
    if not word:
        raise ToolError("The name must have letters or digits: it gives the word of /do-flow.")
    clash = [p for p, pr in raw["profiles"].items() if p != pid and flow_word(pr["name"]) == word]
    if clash:
        raise ToolError(f"The profile {clash[0]!r} already starts with '/do-flow {word}'. Use another name.")
    missing = [x for x in order if x not in raw["stages"]]
    if missing:
        raise ToolError(f"There is no stage {', '.join(map(repr, missing))}. Make it with stage_save first. "
                        f"Stages: {', '.join(sorted(raw['stages']))}.")
    path = folder / "profiles" / f"{pid}.md"
    old = raw["profiles"].get(pid)
    if path.exists() and not args.get("replace"):
        raise ToolError(f"The profile {pid!r} exists ({(old or {}).get('name', 'a file that cannot be read')}). "
                        "Ask the human, then call profile_save again with replace=true, or use a new id.")
    profile = {"name": name, "description": description, "stages": order, "notes": notes}
    if old and clean_source(old.get("source")) and old.get("stages") == order:
        profile["source"] = clean_source(old["source"])
    write_text_atomic(path, profile_file_text(profile))
    text = f"{'Changed' if old else 'Saved'} the profile {pid!r} ({len(order)} stages) in {path}."
    if args.get("make_default"):
        write_text_atomic(folder / "settings.json", settings_text(pid, raw.get("skill_dirs") or []))
        text += " It is now the default profile."
    gates = [x for x in order if raw["stages"][x].get("gate") is True]
    if not gates:
        text += (" Warning: no stage in this profile has a human gate. The agent does all stages "
                 "without a human approval.")
    return text + f" Start a ticket with it: /do-flow {word} <TICKET>"


def profile_delete(pid: str) -> str:
    """Delete a flow profile (the apps call it; there is no MCP tool: agents do not delete).
    The stages stay in the library. The last profile cannot be deleted. When the default
    profile is deleted, the first other profile becomes the default."""
    pid = _check_id(pid, "id")
    raw, folder = _flows_or_error()
    if pid not in raw["profiles"]:
        raise ToolError(f"There is no profile {pid!r}.")
    others = sorted(p for p in raw["profiles"] if p != pid)
    if not others:
        raise ToolError("This is the only profile. Make another profile first.")
    (folder / "profiles" / f"{pid}.md").unlink()
    text = f"Deleted the profile {pid!r}."
    if raw.get("default_profile") in ("", pid):
        write_text_atomic(folder / "settings.json", settings_text(others[0], raw.get("skill_dirs") or []))
        text += f" The default profile is now {others[0]!r}."
    return text


def tool_flow_check(args: dict) -> str:
    folder = flows_dir()
    if not folder.is_dir():
        flows, where, problems = load_flows_full()
        return json.dumps({"folder": str(folder), "exists": False, "read_from": where, "problems": problems,
                           "warnings": [], "ok": not problems}, indent=1)
    raw, problems = read_flows_folder(folder)
    warnings = []
    flows = None
    try:
        flows = normalize_flows(raw)
    except ValueError as e:
        problems.append(f"No profile can be used: {e}")
    for pid, pr in raw["profiles"].items():
        if not pr["stages"]:
            warnings.append(f"profiles/{pid}.md: no stages (do-flow cannot use it)")
    if flows:
        used = {s for pr in flows["profiles"].values() for s in pr["stages"]}
        for sid, st in flows["stages"].items():
            if st["skill_path"] and not Path(st["skill_path"]).is_file():
                problems.append(f"stages/{sid}.md: skill_path {st['skill_path']} does not exist")
            if st["skill"] and not st["skill_path"] and not find_skill_path(st["skill"]):
                warnings.append(f"stages/{sid}.md: the skill {st['skill']!r} is not installed here")
            if not st["skill"] and not st["instructions"]:
                warnings.append(f"stages/{sid}.md: no skill and no instructions")
            if sid not in used:
                warnings.append(f"stages/{sid}.md: no profile uses this stage")
        for pid, pr in flows["profiles"].items():
            if not any(flows["stages"][x]["gate"] for x in pr["stages"]):
                warnings.append(f"profiles/{pid}.md: no human gate")
            if len(set(pr["stages"])) != len(pr["stages"]):
                warnings.append(f"profiles/{pid}.md: a stage is in the list two times (allowed, but the "
                                "marketplace refuses such a flow)")
    for path in folder.rglob("*"):
        if path.is_file() and path.suffix not in (".md", ".json") and not path.name.startswith("."):
            warnings.append(f"{path.relative_to(folder)}: not a stage, profile or settings file (ignored)")
    return json.dumps({"folder": str(folder), "exists": True, "problems": problems, "warnings": warnings,
                       "ok": not problems}, ensure_ascii=False, indent=1)


def tool_ticket_step(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    status = clean_choice(args.get("status"), "status", STEP_STATUSES)
    note = clean_text(args.get("note"), "note", limit=500)
    extra = ""
    # First save the answers of the human, also when this call is refused below.
    new_msgs = []
    if inbox_files(ticket_id):
        with locked_ticket(ticket_id) as t:
            new_msgs = consume_inbox(t, ticket_id)
    with locked_ticket(ticket_id) as t:
        stage = args.get("stage")
        if args.get("step") is None and isinstance(stage, str):
            match = [s["n"] for s in t["steps"] if s.get("stage") == stage]
            if not match:
                raise ToolError(f"This ticket has no stage {stage!r}.")
            n = match[0]
        else:
            n = clean_int(args.get("step"), "step", 1, len(t["steps"]))
        step = t["steps"][n - 1]
        gate_q = open_gate(t)
        if gate_q and not (status == "waiting" and gate_q.get("stage") == n):
            raise ToolError(gate_wait_text(t, gate_q) + messages_text(new_msgs))
        check_order(t, n, status)
        if status == "done" and step["gate"]:
            check_gate_approved(t, n)
        if status == "done" and step.get("stage") == VERIFY_STAGE:
            check_tests_passed(t, n)
        lock = t.get("locked_tests")
        if lock and n > lock["step"]:
            changed = locked_changes(t)
            if changed:
                raise ToolError(lock_changed_text(t, changed))
        elif lock and status == "active":
            t["locked_tests"] = None
            add_log(t, f"Test lock removed: went back to step {n}.", "warn")
        if status == "waiting" and not step["gate"]:
            raise ToolError(
                f"Step {n} ({step['name']}) is not a human gate in this flow profile. "
                "Use ticket_needs_human to stop and ask the human.")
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
            qid = add_question(t, note or f"Step {n} ({step['name']}) needs human approval.",
                               GATE_CHOICES, "Approve", gate=True)
            extra = f" Human gate (question {qid}). " + ask_native_text(t["questions"][-1])
        elif status in ("done", "failed"):
            step["finished"] = now()
            if step["started"] is None:
                step["started"] = step["finished"]
            if t["attention"] and t["attention"]["kind"] == "gate" and t["current_step"] == n:
                t["attention"] = None
        level = "error" if status == "failed" else "info"
        add_log(t, f"Step {n} {step['name']}: {status}" + (f" ({note})" if note else ""), level)
        line = step_line(t)
    return f"Step {n} is {status}.{extra} {line}" + messages_text(new_msgs)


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


# ---- Questions and messages between the agent and the human ----
# The agent writes a question into the ticket (ticket_ask). The apps and the panel show it (read-only).
# The human answers in T3 Code or Orca: AskUserQuestion (PostToolUse hook) or a chat reply
# (UserPromptSubmit hook). The hooks write the answer to the inbox; consume_inbox reads it.
# The human's answers and messages are files in the hidden inbox folder of the ticket:
#   <state dir>/.<ticket>.inbox/<time>-<random>.json
#   {"kind": "answer", "question": "q3", "choices": ["Approve"], "text": "...", "at": ...}
#   {"kind": "message", "text": "...", "stage": 4, "at": ...}
# The app only adds files there; it never writes the ticket file. The server reads the
# files under the ticket lock, puts them in the ticket and deletes them.
MAX_CHOICES = 8
MAX_QUESTIONS = 50
MAX_MESSAGES = 100
DEFAULT_WAIT = 0  # the human answers in T3 Code / Orca (AskUserQuestion) or in the chat
GATE_CHOICES = [{"label": "Approve", "description": "Go on to the next stage."},
                {"label": "Request changes", "description": "Change the result first. Say what in the notes or in the chat."}]


def inbox_dir(ticket_id: str) -> Path:
    path = ticket_path(ticket_id)
    return path.parent / f".{ticket_id}.inbox"


def inbox_files(ticket_id: str) -> list[Path]:
    try:
        return sorted(p for p in inbox_dir(ticket_id).iterdir()
                      if p.suffix == ".json" and not p.name.startswith("."))
    except OSError:
        return []


def _open_question(t: dict, qid: str) -> dict | None:
    return next((q for q in t.get("questions", []) if q["id"] == qid and q.get("answer") is None), None)


def consume_inbox(t: dict, ticket_id: str) -> list[dict]:
    """Move the inbox files into the ticket (call it under the ticket lock).
    Returns the new messages (an answer to no open question is a message too)."""
    new = []
    for path in inbox_files(ticket_id):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(item, dict):
                raise ValueError("not an object")
        except (OSError, ValueError, UnicodeDecodeError):
            item = None
        with contextlib.suppress(OSError):
            path.unlink()
        if item is None:
            continue
        text = item.get("text").strip()[:4000] if isinstance(item.get("text"), str) else ""
        q = _open_question(t, item.get("question")) if item.get("kind") == "answer" else None
        if q:
            labels = [c["label"] for c in q["choices"]]
            chosen = [c for c in (item.get("choices") or []) if c in labels][: len(labels) if q["multi"] else 1]
            if item.get("via") == "chat" and not chosen:
                typed = text.strip().strip(".!").lower()
                chosen = [c for c in labels if c.lower() == typed][:1]
                if chosen:
                    text = ""
            if not chosen and not text:
                continue
            via = item.get("via") if item.get("via") in ("chat", "ask") else "app"
            q["answer"] = {"choices": chosen, "text": text, "at": now(), "via": via}
            att = t.get("attention") or {}
            if att.get("question") == q["id"]:
                t["attention"] = None
            add_log(t, f"The human answered {q['id']}: {', '.join(chosen) or text[:80]}")
            continue
        if not text:
            continue
        sent = item.get("at")
        sent = sent if isinstance(sent, (int, float)) and 0 < sent <= now() + 60 else now()
        msg = {"at": sent, "text": text, "stage": item.get("stage") if isinstance(item.get("stage"), int) else None,
               "delivered": now()}
        t.setdefault("messages", []).append(msg)
        t["messages"] = t["messages"][-MAX_MESSAGES:]
        add_log(t, f"Message from the human: {text[:80]}")
        new.append(msg)
    return new


def messages_text(msgs: list[dict]) -> str:
    if not msgs:
        return ""
    lines = ["", "MESSAGES FROM THE HUMAN (read them and act on them now):"]
    for m in msgs:
        lines.append(f"- {m['text']}")
    return "\n".join(lines)


def answer_text(q: dict) -> str:
    a = q["answer"]
    parts = [f"The human answered question {q['id']} ({q['text'][:120]!r})."]
    if a["choices"]:
        parts.append(f"Choice: {', '.join(a['choices'])}.")
    if a["text"]:
        parts.append(f"Text: {a['text']}")
    return " ".join(parts)


def wait_for_answer(ticket_id: str, qid: str, wait: int) -> str:
    deadline = time.monotonic() + wait
    got: list[dict] = []
    while True:
        answered = None
        if inbox_files(ticket_id) or not got:
            with locked_ticket(ticket_id) as t:
                got += consume_inbox(t, ticket_id)
                q = next((x for x in t.get("questions", []) if x["id"] == qid), None)
                if q is None:
                    raise ToolError(f"Ticket {ticket_id} has no question {qid!r}.")
                if q.get("answer"):
                    answered = answer_text(q)
        if answered:
            return answered + messages_text(got)
        if time.monotonic() >= deadline:
            q = next((x for x in read_ticket(ticket_id).get("questions", []) if x["id"] == qid), None) or {"id": qid, "text": ""}
            return (f"No answer yet to {qid}. " + ask_native_text(q) + messages_text(got))
        time.sleep(1)


def _clean_choices(value: Any) -> list[dict]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise ToolError("choices must be a list.")
    if len(value) > MAX_CHOICES:
        raise ToolError(f"Give a maximum of {MAX_CHOICES} choices.")
    out = []
    for c in value:
        if isinstance(c, str):
            c = {"label": c}
        if not isinstance(c, dict):
            raise ToolError("Each choice is a text or {label, description}.")
        label = clean_text(c.get("label"), "choice label", limit=80, required=True)
        if any(x["label"] == label for x in out):
            raise ToolError(f"The choice {label!r} is there two times.")
        out.append({"label": label, "description": clean_text(c.get("description"), "choice description", limit=300)})
    return out


def open_question(t: dict) -> dict | None:
    """The question that waits for the human (max one is open), or None."""
    return next((q for q in reversed(t.get("questions", [])) if q.get("answer") is None), None)


def open_gate(t: dict) -> dict | None:
    q = open_question(t)
    return q if q and q.get("gate") else None


def ask_native_text(q: dict) -> str:
    """How the agent asks the human in T3 Code or Orca: their own question UI (AskUserQuestion)."""
    labels = [c["label"] for c in q.get("choices") or []]
    opts = (f" with the options {', '.join(repr(x) for x in labels)}"
            f"{' (multiSelect true)' if q.get('multi') else ''}") if labels else ""
    rec = f" Put the recommended option {q['recommended']!r} first." if q.get("recommended") in labels else ""
    return (f"Ask the human now with the AskUserQuestion tool: the question {q['text'][:300]!r}{opts}.{rec} "
            "Do not fill in the answers yourself. A hook saves the choice of the human as the answer to "
            f"{q['id']}. Then call ticket_wait_answer with question_id {q['id']!r} and wait_seconds 0. "
            "A reply of the human in the chat also counts. If there is no answer, end your turn and wait.")


def gate_wait_text(t: dict, q: dict) -> str:
    return (f"Ticket {t['id']} waits for the human: question {q['id']} ({q['text'][:160]!r}). "
            + ask_native_text(q))


# ---- locked tests: the tests of the lock-test stage cannot change in the later stages ----
MAX_LOCKED = 50


def git_root(folder: str) -> Path:
    if not folder:
        raise ToolError("This ticket has no project folder. Start Claude Code in the git repository.")
    try:
        r = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise ToolError(f"Cannot run git: {e}") from None
    if r.returncode:
        raise ToolError(f"{folder} is not in a git repository.")
    return Path(r.stdout.strip())


def file_hashes(root: Path, paths: list[str]) -> dict[str, str | None]:
    """The git blob hash of each file (None: the file does not exist)."""
    out: dict[str, str | None] = {}
    for rel in paths:
        out[rel] = None
        if (root / rel).is_file():
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                r = subprocess.run(["git", "-C", str(root), "hash-object", "--", rel],
                                   capture_output=True, text=True, timeout=10)
                if r.returncode == 0:
                    out[rel] = r.stdout.strip()
    return out


def repo_relative(root: Path, value: str) -> str | None:
    """The path relative to the repository root, or None when it is outside."""
    p = Path(value)
    full = (p if p.is_absolute() else root / p).resolve()
    try:
        return full.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def locked_changes(t: dict) -> list[str]:
    lock = t.get("locked_tests")
    if not lock:
        return []
    current = file_hashes(Path(lock["root"]), list(lock["files"]))
    return [p for p, h in lock["files"].items() if current.get(p) != h]


# ---- test runs: the server runs the test command, so the result is not the word of the agent ----
MAX_TEST_RUNS = 20
TEST_TIMEOUT_DEFAULT = 900
TEST_TIMEOUT_MAX = 3600
VERIFY_STAGE = "verify-tests"  # a stage with this ID is done only after a passing run


def code_fingerprint(root: Path) -> str:
    """A git tree hash of the working tree (committed, changed and new files, not the ignored
    ones). The same hash = the same code."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}

        def git(*a: str) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True,
                                  timeout=60, env=env)
        git("read-tree", "HEAD")  # fails in a repository with no commit: then all files are new
        if git("add", "-A").returncode:
            return ""
        r = git("write-tree")
        return r.stdout.strip() if r.returncode == 0 else ""


def repo_test_command(root: Path) -> str:
    """The test command of the repository: the first line of .claude/test-command (protect the
    file with CODEOWNERS), or "" when there is no such file."""
    try:
        lines = (root / ".claude" / "test-command").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return next((x.strip() for x in lines if x.strip() and not x.strip().startswith("#")), "")


def find_bash() -> str:
    """The bash that runs the test command. On Windows: bash.exe of Git for Windows, never
    C:\\Windows\\System32\\bash.exe (that one starts WSL, a different system)."""
    custom = os.environ.get("TICKET_PROGRESS_BASH") or os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if custom:
        if not Path(custom).is_file():
            raise ToolError(f"The bash in TICKET_PROGRESS_BASH / CLAUDE_CODE_GIT_BASH_PATH does not exist: {custom}")
        return custom
    if not IS_WINDOWS:
        return "bash"
    candidates = []
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        r = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            # <git>/mingw64/libexec/git-core -> <git>/bin/bash.exe
            candidates.append(Path(r.stdout.strip()).parents[2] / "bin" / "bash.exe")
    git = shutil.which("git")
    if git:
        candidates.append(Path(git).resolve().parent.parent / "bin" / "bash.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [Path(base) / "Git" / "bin" / "bash.exe", Path(base) / "Programs" / "Git" / "bin" / "bash.exe"]
    for c in candidates:
        if c.is_file() and not is_wsl_bash(c):
            return str(c)
    raise ToolError("Git Bash was not found. Install Git for Windows, or set TICKET_PROGRESS_BASH to its bash.exe "
                    "(for example C:\\Program Files\\Git\\bin\\bash.exe).")


def is_wsl_bash(path: Path) -> bool:
    windir = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    return os.path.normcase(str(path.resolve())).startswith(os.path.normcase(str(Path(windir))))


class WindowsJob:
    """A Windows Job Object. The children of a process in the job are in the job too, also the
    processes of Git Bash that taskkill /T does not find. Closing the job stops all of them."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        self.k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self.k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.handle = self.k32.CreateJobObjectW(None, None)

    def add(self, proc: subprocess.Popen) -> bool:
        return bool(self.handle) and bool(self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)))

    def stop_all(self) -> None:
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None


def start_job(proc: subprocess.Popen) -> WindowsJob | None:
    if not IS_WINDOWS:
        return None
    try:
        job = WindowsJob()
        return job if job.add(proc) else None
    except (OSError, AttributeError, ValueError):
        return None


def kill_tree(proc: subprocess.Popen, job: WindowsJob | None = None) -> None:
    """Stop the process and all its children."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if IS_WINDOWS:
            if job:
                job.stop_all()
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)


def last_run(t: dict) -> dict | None:
    runs = t.get("test_runs") or []
    return runs[-1] if runs else None


def tool_ticket_run_tests(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    wanted = clean_text(args.get("command"), "command", limit=1000)
    timeout = clean_int(args.get("timeout_seconds", TEST_TIMEOUT_DEFAULT), "timeout_seconds", 1, TEST_TIMEOUT_MAX)
    t = read_ticket(ticket_id) if TICKET_ID_RE.match(str(ticket_id)) else None
    if t is None:
        raise ToolError(f"Ticket {ticket_id} does not exist. Call ticket_start first.")
    n = t["current_step"]
    if not n or t["steps"][n - 1]["status"] != "active":
        raise ToolError("Run the tests in the active stage.")
    root = git_root(t.get("project_dir") or project_dir())
    fixed = repo_test_command(root)
    locked = (t.get("locked_tests") or {}).get("command", "")
    command = fixed or locked or wanted
    if not command:
        raise ToolError("Give the test command (from CLAUDE.md), or add it to .claude/test-command in the repository.")
    if wanted and wanted != command:
        source = ".claude/test-command" if fixed else "the lock of the tests"
        raise ToolError(f"The test command is {command!r} (from {source}). Do not give another command.")
    bash = find_bash()
    started = time.monotonic()
    try:
        # A new process group: on a timeout, stop the test processes too, not only bash.
        group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if IS_WINDOWS
                 else {"start_new_session": True})
        proc = subprocess.Popen([bash, "-c", command], cwd=root, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **group)
    except OSError as e:
        raise ToolError(f"Cannot run the test command: {e}") from None
    job = start_job(proc)
    try:
        out, _ = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        kill_tree(proc, job)
        try:
            out, _ = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:  # a process outside the job still has the output pipe
            proc.kill()
            out = b""
        code = -1
        out += f"\nTIMEOUT after {timeout} s: the test processes were stopped.".encode()
    finally:
        if job:
            job.close()
    output = out.decode(errors="replace")
    run = {"at": now(), "step": n, "command": command, "source": "repo" if fixed else "agent",
           "exit": code, "passed": code == 0, "seconds": round(time.monotonic() - started, 1),
           "fingerprint": code_fingerprint(root), "output": output[-4000:]}
    with locked_ticket(ticket_id) as t:
        t.setdefault("test_runs", []).append(run)
        t["test_runs"] = t["test_runs"][-MAX_TEST_RUNS:]
        add_log(t, f"Tests {'passed' if run['passed'] else 'FAILED'} (exit {code}, {run['seconds']} s): {command[:80]}",
                "info" if run["passed"] else "warn")
    note = "" if fixed else (" The command came from you, not from .claude/test-command: the human must check "
                             "that it is the real test command.")
    return (f"{'PASSED' if run['passed'] else 'FAILED'}: exit code {code}, {run['seconds']} s. Command: {command}.{note}\n"
            f"Last lines of the output:\n{output[-2500:]}")


def lock_changed_text(t: dict, changed: list[str]) -> str:
    lock = t["locked_tests"]
    return (f"The locked test files changed: {', '.join(changed[:10])}. The tests were locked at step {lock['step']}. "
            "Make the code pass the tests, do not change the tests. Restore them with git (for example "
            "git checkout -- <file>). If a test is wrong, call ticket_needs_human: to change a locked test, "
            f"go back to step {lock['step']} with the agreement of the human.")


def check_tests_passed(t: dict, n: int) -> None:
    run = last_run(t)
    if not run or run["step"] != n:
        raise ToolError(f"Step {n} is done only after the server ran the tests in this stage. Call ticket_run_tests.")
    if not run["passed"]:
        raise ToolError(f"The last test run failed (exit {run['exit']}). Go back to the Implement stage, fix the code, "
                        "and run the tests again.")
    lock = t.get("locked_tests")
    if lock and run["command"] != lock.get("command"):
        raise ToolError(f"The tests must pass with the command of the lock: {lock.get('command')!r}.")
    root = Path(lock["root"]) if lock else git_root(t.get("project_dir") or project_dir())
    if run["fingerprint"] != code_fingerprint(root):
        raise ToolError("The code changed after the passing test run. Run the tests again with ticket_run_tests.")


def check_order(t: dict, n: int, status: str) -> None:
    """The stages go in order: a stage starts only when all stages before it are done, and only the
    started stage can become done or failed."""
    for s in t["steps"][: n - 1]:
        if s["status"] == "done":
            continue
        if s["gate"]:
            raise ToolError(
                f"Step {s['n']} ({s['name']}) is a human gate and is not approved. Ask for the approval "
                f"first: ticket_step with step {s['n']} and status 'waiting', then wait for the answer.")
        raise ToolError(
            f"Step {s['n']} ({s['name']}) is not done. The stages go in order: finish step {s['n']} and "
            f"set it to done (ticket_step with step {s['n']} and status 'done') before step {n}.")
    if status in ("done", "failed") and t["steps"][n - 1]["status"] not in ("active", "waiting"):
        raise ToolError(f"Step {n} is not started. Set it to active first, do the work, then set it to {status}.")


def next_step(t: dict) -> dict | None:
    return next((s for s in t["steps"] if s["status"] != "done"), None)


def check_gate_approved(t: dict, n: int) -> None:
    """A gate step is done only after a human answer to its gate question."""
    q = next((x for x in reversed(t.get("questions", [])) if x.get("gate") and x.get("stage") == n), None)
    a = (q or {}).get("answer")
    if not q or not a or a.get("skipped"):
        raise ToolError(
            f"Step {n} is a human gate. Ask for the approval first: ticket_step with status 'waiting', "
            "then wait for the answer.")
    if "Request changes" in a.get("choices", []):
        raise ToolError(
            f"The human asked for changes on step {n}: {a.get('text') or '(no text: ask the human in the chat what to change)'}. Set step {n} to active, "
            "do the changes, then ask for the approval again with status 'waiting'.")


def add_question(t: dict, text: str, choices: list[dict], recommended: str = "", multi: bool = False,
                 gate: bool = False) -> str:
    qs = t.setdefault("questions", [])
    n = max([int(q["id"][1:]) for q in qs if q["id"][1:].isdigit()] + [0]) + 1
    qid = f"q{n}"
    # A new question replaces an open one: the agent asks only one at a time.
    for q in qs:
        if q.get("answer") is None:
            q["answer"] = {"choices": [], "text": "", "at": now(), "skipped": True}
    qs.append({"id": qid, "text": text, "choices": choices, "recommended": recommended, "multi": multi,
               "gate": gate, "stage": t.get("current_step") or None, "asked": now(), "answer": None})
    t["questions"] = qs[-MAX_QUESTIONS:]
    set_attention(t, "gate" if gate else "question", text)
    t["attention"]["question"] = qid
    return qid


def tool_ticket_ask(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    text = clean_text(args.get("question"), "question", limit=2000, required=True)
    choices = _clean_choices(args.get("choices"))
    recommended = clean_text(args.get("recommended"), "recommended", limit=80)
    if recommended and recommended not in [c["label"] for c in choices]:
        raise ToolError("recommended must be the label of one of the choices.")
    multi = args.get("multi") is True
    wait = clean_int(args.get("wait_seconds", DEFAULT_WAIT), "wait_seconds", 0, 600)
    with locked_ticket(ticket_id) as t:
        gate_q = open_gate(t)
        if gate_q:
            raise ToolError("You cannot ask a new question while a human gate waits. " + gate_wait_text(t, gate_q))
        qid = add_question(t, text, choices, recommended, multi)
        add_log(t, f"Question {qid}: {text[:100]}")
    return wait_for_answer(ticket_id, qid, wait)


def tool_ticket_wait_answer(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    qid = clean_text(args.get("question_id"), "question_id", limit=20, required=True)
    wait = clean_int(args.get("wait_seconds", DEFAULT_WAIT), "wait_seconds", 0, 600)
    return wait_for_answer(ticket_id, qid, wait)


def tool_ticket_messages(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    with locked_ticket(ticket_id) as t:
        new = consume_inbox(t, ticket_id)
        open_q = [q for q in t.get("questions", []) if q.get("answer") is None]
    text = messages_text(new).strip() or "No new messages from the human."
    if open_q:
        text += f" Open question: {open_q[-1]['id']} (call ticket_wait_answer to wait for it)."
    return text


def deliver_messages(args: dict) -> str:
    """After any tool call: the new messages of the human, as text for the tool result."""
    ticket_id = args.get("ticket_id")
    if not isinstance(ticket_id, str) or not TICKET_ID_RE.match(ticket_id) or not inbox_files(ticket_id):
        return ""
    if read_ticket(ticket_id) is None:
        return ""
    with locked_ticket(ticket_id) as t:
        return messages_text(consume_inbox(t, ticket_id))


def tool_ticket_lock_tests(args: dict) -> str:
    ticket_id = args.get("ticket_id")
    files = args.get("files")
    if not isinstance(files, list) or not files or len(files) > MAX_LOCKED:
        raise ToolError(f"files must be a list of 1 to {MAX_LOCKED} test file paths.")
    with locked_ticket(ticket_id) as t:
        n = t["current_step"]
        if not n or t["steps"][n - 1]["status"] != "active":
            raise ToolError("Lock the tests in the active stage (normally the lock-test stage).")
        root = git_root(t.get("project_dir") or project_dir())
        rels = []
        for f in files:
            if not isinstance(f, str) or not f.strip():
                raise ToolError("Each file must be a path.")
            rel = repo_relative(root, f.strip())
            if rel is None:
                raise ToolError(f"{f} is not in the repository {root}.")
            if rel not in rels:
                rels.append(rel)
        hashes = file_hashes(root, rels)
        missing = [p for p, h in hashes.items() if h is None]
        if missing:
            raise ToolError(f"These files do not exist: {', '.join(missing)}")
        run = last_run(t)
        if not run or run["step"] != n or run["passed"]:
            raise ToolError("The new tests must fail before the lock. Run them with ticket_run_tests in this stage: "
                            "the run must fail (an assertion, not a build error). Then lock.")
        if run["fingerprint"] != code_fingerprint(root):
            raise ToolError("The code changed after the last test run. Run the tests again with ticket_run_tests.")
        t["locked_tests"] = {"step": n, "root": str(root), "files": hashes, "at": now(),
                             "command": run["command"], "failed_run": run["at"]}
        add_log(t, f"Locked {len(rels)} test files at step {n}: {', '.join(rels)[:200]}")
    return (f"Locked {len(rels)} test files at step {n}. In the later stages the server refuses to pass a stage "
            "if one of them changed, and the hook refuses edits to them. To change a locked test, go back to "
            f"step {n} with the agreement of the human.")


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
        if open_steps:
            raise ToolError(
                f"Steps {', '.join(map(str, open_steps))} are not done. Do all stages in order before you hand "
                "over. If you cannot finish a stage, call ticket_needs_human and tell the human.")
        changed = locked_changes(t)
        if changed:
            raise ToolError(lock_changed_text(t, changed))
        t["summary"] = summary
        t["finished"] = now()
        t["attention"] = None
        add_log(t, "Handed over to the human. " + summary)
    return f"Ticket {ticket_id} is marked as handed over."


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
            "Call it at the start of do-flow, before stage 1, with the flow profile. The steps of "
            "the ticket are the stages of that profile; the result lists them. Call it again when "
            "you know the branch. reset=true deletes the old progress of this ticket. When T3 Code "
            "runs this session, the ticket is linked to the T3 Code thread automatically."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "title": {"type": "string", "description": "Short ticket title."},
                "jira_url": {"type": "string", "description": "Link to the Jira ticket (https)."},
                "branch": {"type": "string", "description": "Git branch name."},
                "reset": {"type": "boolean", "description": "Delete old progress first."},
                "profile": {"type": "string",
                            "description": "The flow profile: its ID or its name (the word after "
                                           "/do-flow). Empty = the default profile. A ticket keeps "
                                           "its profile."},
                "t3_thread_id": {"type": "string",
                                 "description": "Only if the automatic link fails: the T3 Code "
                                                "thread ID that runs this session."},
            },
            "required": ["ticket_id"],
        },
        "fn": tool_ticket_start,
    },
    {
        "name": "ticket_step",
        "description": (
            "Set the status of one step of the ticket. The steps are the stages of the flow profile "
            "of the ticket, numbered from 1 (see the ticket_start result or flow_get). Give the "
            "number in 'step', or the stage ID in 'stage'. "
            "Set 'active' when a stage starts and 'done' or 'failed' when it ends. "
            "The stages go in order: a stage starts only when all stages before it are done, so set "
            "the current stage to 'done' before you start the next one. "
            "Use 'waiting' only on a human-gate stage when you wait for the human. "
            "When you go back to an earlier stage (for example a CI fix goes back to the cheap "
            "checks), set that stage to 'active': the later stages become pending again."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "step": {"type": "integer", "minimum": 1, "maximum": MAX_STAGES},
                "stage": {"type": "string", "description": "The stage ID, instead of 'step'."},
                "status": {"type": "string", "enum": list(STEP_STATUSES)},
                "note": {"type": "string",
                         "description": "One short line, for example 'build ok, 2 tests added'."},
            },
            "required": ["ticket_id", "status"],
        },
        "fn": tool_ticket_step,
    },
    {
        "name": "ticket_criteria",
        "description": (
            "Replace the list of acceptance criteria of the ticket. Call it after you "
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
            "Record the draft MR and the pipeline state. Give mr_url when you open "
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
        "name": "ticket_ask",
        "description": (
            "Record a question for the human in the ticket (the Flow app and the panel show that it "
            "waits). Then ask it with the AskUserQuestion tool in T3 Code or Orca, as the result "
            "says: a hook saves the choice of the human as the answer. Give choices when there are "
            "clear options, and your recommended choice. Ask one question at a time."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "question": {"type": "string", "description": "The question, with the facts the human needs to answer."},
                "choices": {"type": "array", "description": "Optional: up to 8 choices.",
                            "items": {"type": "object", "properties": {
                                "label": {"type": "string"}, "description": {"type": "string"}},
                                "required": ["label"]}},
                "recommended": {"type": "string", "description": "The label of your recommended choice."},
                "multi": {"type": "boolean", "description": "The human can select more than one choice."},
                "wait_seconds": {"type": "integer", "description": "How long to wait, 0 to 600. Default 0."},
            },
            "required": ["ticket_id", "question"],
        },
        "fn": tool_ticket_ask,
    },
    {
        "name": "ticket_wait_answer",
        "description": "Wait again for the answer to a question of ticket_ask (or of a human gate).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "question_id": {"type": "string", "description": "For example q3."},
                "wait_seconds": {"type": "integer", "description": "0 to 600. Default 0."},
            },
            "required": ["ticket_id", "question_id"],
        },
        "fn": tool_ticket_wait_answer,
    },
    {
        "name": "ticket_messages",
        "description": (
            "Read the new messages that the human sent for the current stage in the app. The "
            "other ticket tools also add new messages to their result. Call it before you end a "
            "stage, and act on the messages."),
        "inputSchema": {"type": "object", "properties": {"ticket_id": TICKET_ID}, "required": ["ticket_id"]},
        "fn": tool_ticket_messages,
    },
    {
        "name": "ticket_run_tests",
        "description": (
            "The server runs the test command in the repository and records the result: the exit code, the "
            "last lines of the output and the state of the code. Use it in the lock-test stage (the new tests "
            "must fail) and in the verify-tests stage (all tests must pass). The command comes from "
            ".claude/test-command in the repository if it exists, else from 'command' (from CLAUDE.md). After "
            "the lock, the command of the lock is used."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "command": {"type": "string", "description": "The test command, for example 'make test'."},
                "timeout_seconds": {"type": "integer", "description": "1 to 3600. Default 900."},
            },
            "required": ["ticket_id"],
        },
        "fn": tool_ticket_run_tests,
    },
    {
        "name": "ticket_lock_tests",
        "description": (
            "Lock the test files of this ticket (in the lock-test stage, after the failing tests are written, "
            "committed, and failed in a ticket_run_tests run of this stage). The server saves their git hashes. In the later stages it refuses to pass a stage "
            "if a locked file changed, and the hook refuses edits to them."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": TICKET_ID,
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "Test file paths, relative to the repository root."},
            },
            "required": ["ticket_id", "files"],
        },
        "fn": tool_ticket_lock_tests,
    },
    {
        "name": "ticket_needs_human",
        "description": (
            "Show in the panel that you stopped and need the human: a limit is reached, the "
            "same finding came back, a test or CI file looks wrong, the hook blocked an edit, "
            "a hardware test needs a forbidden action, or the bench is in the wrong state. "
            "The human gets a desktop notification. For the approval at a human-gate stage, "
            "use ticket_step with status 'waiting' instead. To ask a question, use ticket_ask."),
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
            "Mark the ticket as handed over to the human at the end of the last stage. All stages "
            "must be done. Give a short summary: what was done and what was not done."),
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
        "name": "flow_get",
        "description": (
            "Read a flow profile: the stages of the flow in order. Each stage has a "
            "name, a description, a skill that tells you how to do it, instructions, and 'gate' "
            "(a human must approve). Give no profile to get the default profile. The human edits "
            "the profiles in the Flow app; agents use stage_save and profile_save."),
        "inputSchema": {
            "type": "object",
            "properties": {"profile": {"type": "string",
                                       "description": "Profile ID or name (the word after /do-flow)."}},
        },
        "fn": tool_flow_get,
    },
    {
        "name": "flow_list",
        "description": (
            "List the flow profiles and the stage library (the stages that profiles can use), the "
            "icons, the installed skills and the problems in the flow files. Call it before you "
            "make or change a stage or a profile, so that you reuse stages."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_instructions": {"type": "boolean", "description": "Also give the instructions of each stage."},
                "include_skills": {"type": "boolean", "description": "Give the installed skills (default true)."},
            },
        },
        "fn": tool_flow_list,
    },
    {
        "name": "stage_save",
        "description": (
            "Make or change a stage in the stage library. It writes stages/<id>.md in the flows "
            "folder. The app shows it at once. A stage that exists is not changed unless "
            "replace=true: ask the human first, because all profiles that use the stage change."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "a-z, 0-9, '_' and '-'. Example: 'hil-test'."},
                "name": {"type": "string", "description": "Short name, max 80 characters."},
                "description": {"type": "string", "description": "One sentence: the result of the stage. Max 300."},
                "icon": {"type": "string", "description": "An icon name from flow_list. Default 'sparkle'."},
                "skill": {"type": "string", "description": "The name of a skill that does the stage (optional)."},
                "skill_path": {"type": "string", "description": "Full path of the SKILL.md. Leave empty: the server finds it."},
                "gate": {"type": "boolean", "description": "true: a human must approve before the next stage."},
                "instructions": {"type": "string", "description": "Markdown: how to do the stage, how to know it is done. Max 8000."},
                "replace": {"type": "boolean", "description": "Change a stage that exists."},
            },
            "required": ["id", "name", "description"],
        },
        "fn": tool_stage_save,
    },
    {
        "name": "profile_save",
        "description": (
            "Make or change a flow profile: an ordered list of stage IDs from the library. It "
            "writes profiles/<id>.md in the flows folder. Make the stages first with stage_save. "
            "A profile that exists is not changed unless replace=true (ask the human first)."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "a-z, 0-9, '_' and '-'. Example: 'bootloader-fix'."},
                "name": {"type": "string", "description": "Short name, max 80 characters."},
                "description": {"type": "string", "description": "When to use this profile. Max 300."},
                "stages": {"type": "array", "items": {"type": "string"}, "description": "Stage IDs in order, 1 to 30."},
                "notes": {"type": "string", "description": "Markdown notes for humans (why the profile is like this)."},
                "make_default": {"type": "boolean", "description": "Make it the default profile."},
                "replace": {"type": "boolean", "description": "Change a profile that exists."},
            },
            "required": ["id", "name", "stages"],
        },
        "fn": tool_profile_save,
    },
    {
        "name": "flow_check",
        "description": (
            "Check the flow files: files that cannot be read, profiles with missing stages, skill "
            "paths that do not exist, stages that no profile uses, profiles with no human gate. "
            "Call it after you edit the files directly, and at the end of the create-flow skill."),
        "inputSchema": {"type": "object", "properties": {}},
        "fn": tool_flow_check,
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
        text = TOOLS_BY_NAME[name](args or {})
        if name not in ("ticket_ask", "ticket_wait_answer", "ticket_messages"):
            text += deliver_messages(args or {})
        return text, False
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
                "Shows the progress of a do-flow run in the GNOME top panel and gives the flow "
                "profiles (the stages to do, in order). Call flow_get, then ticket_start with the "
                "profile, then ticket_step at the start and end of each stage."),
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

    run("ticket_start", title="UART DMA drops bytes at 921600 baud", reset=True, profile="firmware",
        jira_url="https://jira.example.com/browse/DEMO-42", branch="fix/DEMO-42-uart-dma")
    # The stages in order, up to the hardware test. The demo answers the gates as the human.
    for step in read_ticket(ticket_id)["steps"]:
        n, stage = step["n"], step.get("stage")
        if stage == "hardware-test":
            run("ticket_step", step=n, status="active", note="Bench B, board rev C")
            break
        run("ticket_step", step=n, status="active")
        if stage == "jira-ticket":
            run("ticket_criteria", criteria=[
                {"text": "No byte loss at 921600 baud for 10 minutes", "status": "done",
                 "where": "drivers/uart_dma.c:212"},
                {"text": "RX overrun is counted and reported", "status": "partial",
                 "where": "drivers/uart_dma.c:240"},
                {"text": "Unit test reproduces the old bug", "status": "done",
                 "where": "tests/test_uart_dma.c:31"},
            ])
        elif stage == "review-loop":
            run("ticket_review_round", round=1, confirmed=4, rejected=7, unsure=1, fixed=4, blocking_open=2)
            run("ticket_review_round", round=2, confirmed=1, rejected=3, unsure=1, fixed=1, blocking_open=0)
        elif stage == "mr-ci":
            run("ticket_ci", status="failed", mr_url="https://gitlab.example.com/fw/-/merge_requests/17",
                note="unit-tests: test_rx_overrun")
            run("ticket_ci", status="running", fix_push=True)
            run("ticket_ci", status="passed", flaky=["hil-smoke"])
        if stage == VERIFY_STAGE:
            # The demo has no repository to run tests in: it shows the stage as passed.
            with locked_ticket(ticket_id) as t:
                t["steps"][n - 1].update(status="done", finished=now(), note="demo: 214 tests passed")
            continue
        if step["gate"]:
            run("ticket_step", step=n, status="waiting", note="Plan is ready. Approve it in the chat.")
            send_chat_answer(ticket_id, open_question(read_ticket(ticket_id))["id"], "Approve")  # the human
        run("ticket_step", step=n, status="done")
    print(f"\nState file: {ticket_path(ticket_id)}")


# ----------------------------------------------------------------------------
# Claude Code hook: while a question or a human gate waits, Claude cannot change things
# ----------------------------------------------------------------------------
# settings.json: "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command",
#   "command": "python3 .../ticket_progress_mcp.py hook"}]}], "UserPromptSubmit": [same]}
# The hook knows the ticket of a session from the ticket tool calls of that session.

# Tools that only read or talk. All other tools are refused while the human must answer.
HOOK_SAFE_TOOLS = frozenset({
    "Read", "Grep", "Glob", "LS", "NotebookRead", "WebFetch", "WebSearch", "TodoWrite", "TodoRead",
    "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "AskUserQuestion", "Skill", "ToolSearch",
    "EnterPlanMode", "ExitPlanMode", "ListMcpResourcesTool", "ReadMcpResourceTool",
})
TICKET_TOOL_RE = re.compile(r"^mcp__(?:plugin_[\w-]+_)?(?:flow|ticket[-_]progress)__\w+$")  # old name too
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
SESSION_DAYS = 30


def sessions_dir() -> Path:
    return state_dir() / ".sessions"


def session_ticket(session_id: str) -> str | None:
    if not SESSION_ID_RE.match(session_id or ""):
        return None
    try:
        tid = (sessions_dir() / session_id).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return tid if TICKET_ID_RE.match(tid) else None


def remember_session(session_id: str, ticket_id: str) -> None:
    if not SESSION_ID_RE.match(session_id or "") or not TICKET_ID_RE.match(ticket_id or ""):
        return
    folder = sessions_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / session_id
    if session_ticket(session_id) == ticket_id:
        return
    tmp = folder / f".{session_id}.tmp"
    tmp.write_text(ticket_id, encoding="utf-8")
    replace_file(tmp, path)
    old = time.time() - SESSION_DAYS * 86400
    for f in folder.iterdir():
        with contextlib.suppress(OSError):
            if f.stat().st_mtime < old:
                f.unlink()


def write_inbox(ticket_id: str, item: dict) -> None:
    """Same file as the app writes (app/src/inbox.js). The agent reads it into the ticket."""
    folder = inbox_dir(ticket_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{int(time.time() * 1000)}-{os.urandom(4).hex()}.json"
    tmp = folder / f".{name}.tmp"
    tmp.write_text(json.dumps({**item, "at": now()}), encoding="utf-8")
    replace_file(tmp, folder / name)


def send_chat_answer(ticket_id: str, qid: str, text: str) -> None:
    write_inbox(ticket_id, {"kind": "answer", "question": qid, "choices": [], "text": text[:4000], "via": "chat"})


FILE_EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
                   "NotebookEdit": "notebook_path"}


def locked_edit_decision(t: dict, tool: str, tool_input: dict) -> str:
    lock = t.get("locked_tests")
    key = FILE_EDIT_TOOLS.get(tool)
    if not lock or not key or t["current_step"] <= lock["step"] or not isinstance(tool_input.get(key), str):
        return ""
    rel = repo_relative(Path(lock["root"]), tool_input[key])
    if rel not in lock["files"]:
        return ""
    reason = (f"{rel} is a locked test file of ticket {t['id']} (locked at step {lock['step']}). Make the code pass "
              "the test, do not change the test. If the test is wrong, call ticket_needs_human.")
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}})


def hook_decision(data: dict) -> str:
    """Returns the hook output (JSON or text), or "" for no change."""
    event = data.get("hook_event_name")
    session_id = data.get("session_id") or ""
    if event == "PreToolUse":
        tool = str(data.get("tool_name") or "")
        if TICKET_TOOL_RE.match(tool):
            tid = (data.get("tool_input") or {}).get("ticket_id")
            if isinstance(tid, str):
                remember_session(session_id, tid)
            return ""
        if tool == "AskUserQuestion" and (data.get("tool_input") or {}).get("answers"):
            tid = session_ticket(session_id)
            t = read_ticket(tid) if tid else None
            if t and not t.get("finished"):
                return json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": (
                        "Do not fill in the answers of AskUserQuestion yourself: the human answers. "
                        "Call AskUserQuestion again with the questions only.")}})
        if tool in HOOK_SAFE_TOOLS:
            return ""
        tid = session_ticket(session_id)
        t = read_ticket(tid) if tid else None
        q = open_question(t) if t else None
        if not q:
            if not t or t.get("finished"):
                return ""
            nxt = next_step(t)
            if nxt is None or any(s["status"] == "active" for s in t["steps"]):
                return locked_edit_decision(t, tool, data.get("tool_input") or {})
            reason = (f"You cannot use {tool} now: no stage of ticket {tid} is active. The stages go in order. "
                      f"Set the stage that you work on to active first: ticket_step with step {nxt['n']} "
                      f"({nxt['name']}) and status 'active'.")
            return json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}})
        if inbox_files(tid):
            reason = (f"The human answered in the Flow app or the chat. Before you use {tool}, call "
                      f"ticket_wait_answer with ticket_id {tid!r} and question_id {q['id']!r} to read the answer.")
        else:
            reason = f"You cannot use {tool} now. " + gate_wait_text(t, q)
        return json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}})
    if event == "PostToolUse" and data.get("tool_name") == "AskUserQuestion":
        return native_answer(session_id, data.get("tool_input") or {}, data.get("tool_response"))
    if event == "UserPromptSubmit":
        tid = session_ticket(session_id)
        t = read_ticket(tid) if tid else None
        q = open_question(t) if t else None
        prompt = data.get("prompt")
        if not q or not isinstance(prompt, str) or not prompt.strip() or prompt.lstrip().startswith("/"):
            return ""
        send_chat_answer(tid, q["id"], prompt.strip())
        return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": (
            f"Flow: this message of the human is saved as the answer to question {q['id']} of "
            f"ticket {tid}. Call ticket_wait_answer with question_id {q['id']!r} to read it into the ticket.")}})
    return ""


HOOK_EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")
HOOK_MATCHERS = {"PreToolUse": "*", "PostToolUse": "AskUserQuestion"}


def ask_answers(tool_input: dict, tool_response: Any) -> dict[str, str]:
    """{question text: answer} of an AskUserQuestion call. Claude Code puts the answers of the
    human in the tool input ("answers"); the tool result also has them. Both forms are read."""
    for src in (tool_input.get("answers"), tool_response.get("answers") if isinstance(tool_response, dict) else None):
        if isinstance(src, dict) and src:
            return {str(k): str(v) for k, v in src.items() if isinstance(v, (str, int, float))}
    text = tool_response if isinstance(tool_response, str) else ""
    if isinstance(tool_response, dict):
        text = str(tool_response.get("result") or tool_response.get("content") or "")
    elif isinstance(tool_response, list):
        text = " ".join(str(x.get("text", "")) for x in tool_response if isinstance(x, dict))
    return {m.group(1): m.group(2) for m in re.finditer(r'"([^"\n]{1,2000})"\s*=\s*"([^"\n]{0,4000})"', text)}


def native_answer(session_id: str, tool_input: dict, tool_response: Any) -> str:
    """PostToolUse of AskUserQuestion: the choice of the human in T3 Code or Orca becomes the answer
    to the open question of the ticket of this session."""
    tid = session_ticket(session_id)
    t = read_ticket(tid) if tid else None
    q = open_question(t) if t and not t.get("finished") else None
    if not q:
        return ""
    answers = ask_answers(tool_input, tool_response)
    if not answers:
        return ""
    norm = lambda x: re.sub(r"\s+", " ", str(x)).strip().lower()  # noqa: E731
    key = next((k for k in answers if norm(k) == norm(q["text"])), None)
    if key is None and len(answers) == 1:
        key = next(iter(answers))
    if key is None:
        return ""
    value = answers[key].strip()
    labels = {c["label"].lower(): c["label"] for c in q.get("choices") or []}
    parts = [x.strip() for x in value.split(",")] if q.get("multi") else [value]
    chosen = [labels[x.lower()] for x in parts if x.lower() in labels]
    if not chosen and value.lower() in labels:
        chosen = [labels[value.lower()]]
    text = "" if chosen else value
    notes = (tool_input.get("annotations") or {}).get(key) if isinstance(tool_input.get("annotations"), dict) else None
    if isinstance(notes, dict) and isinstance(notes.get("notes"), str) and notes["notes"].strip():
        text = (text + "\n" + notes["notes"].strip()).strip()
    if not chosen and not text:
        return ""
    write_inbox(tid, {"kind": "answer", "question": q["id"], "choices": chosen[: len(labels) if q.get("multi") else 1],
                      "text": text[:4000], "via": "ask"})
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
        f"Flow: the answer of the human is saved for question {q['id']} of ticket {tid}. "
        f"Call ticket_wait_answer with question_id {q['id']!r} and wait_seconds 0 to read it into the ticket.")}})
HOOK_MARK = "ticket_progress_mcp.py hook"
# The script (install.sh, install.ps1, the .deb) or the bundled exe of the Windows installer.
HOOK_MARK_RE = re.compile(r"(?:ticket_progress_mcp\.py|flow-server(?:\.exe)?)[\"']? hook\b")


def claude_settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def python_command() -> str:
    """The command that starts this script's Python. Windows has no python3 by default: use the
    full path of the Python that runs now, with forward slashes and double quotes (these work in
    Git Bash, cmd and PowerShell)."""
    if IS_WINDOWS:
        return f'"{Path(sys.executable).as_posix()}"'
    return "python3"


def script_arg() -> str:
    script = Path(__file__).resolve()
    return f'"{script.as_posix()}"' if IS_WINDOWS else shlex.quote(str(script))


def frozen() -> bool:
    """True in flow-server.exe (PyInstaller): there is no script and no Python. (Flow.exe also
    has this module inside, but it is not the server.)"""
    return bool(getattr(sys, "frozen", False)) and Path(sys.executable).stem.lower() == "flow-server"


def server_command() -> list[str]:
    """The command that starts this server (for Claude Code and the hook)."""
    if frozen():
        return [str(Path(sys.executable).resolve())]
    if IS_WINDOWS:
        return [str(Path(sys.executable).resolve()), str(Path(__file__).resolve())]
    return ["python3", str(Path(__file__).resolve())]


def hook_command() -> str:
    if frozen():
        return f'"{Path(sys.executable).resolve().as_posix()}" hook'
    return f"{python_command()} {script_arg()} hook"


def claude_cli() -> str | None:
    return shutil.which("claude")


def register_mcp(add: bool) -> str:
    """Register this server with Claude Code (user scope) as "flow". The old name goes too."""
    claude = claude_cli()
    cmd = server_command()
    if not claude:
        return ("Claude Code (claude) is not on the PATH. Register the MCP server later with:\n"
                f"    claude mcp add --scope user flow -- {shlex.join(cmd)}" if add else
                "Claude Code (claude) is not on the PATH: remove the MCP server \"flow\" by hand.")
    for old in ("ticket-progress", "flow"):
        subprocess.run([claude, "mcp", "remove", "--scope", "user", old], capture_output=True, check=False,
                       stdin=subprocess.DEVNULL, timeout=60)
    if not add:
        return "Removed the MCP server \"flow\" from Claude Code."
    r = subprocess.run([claude, "mcp", "add", "--scope", "user", "flow", "--", *cmd], capture_output=True,
                       text=True, check=False, stdin=subprocess.DEVNULL, timeout=60)
    if r.returncode:
        return f"claude mcp add failed: {(r.stderr or r.stdout).strip()[:300]}"
    return f"Registered the MCP server \"flow\" with Claude Code: {shlex.join(cmd)}"


def cmd_setup(args: list[str], install: bool) -> int:
    """setup: the per-user part of a package install (the flows, the MCP registration, the hook).
    unsetup: the opposite (the flows and the tickets stay). Options: --no-hook, --no-claude."""
    out = []
    if install:
        out.append(add_defaults())
    if "--no-claude" not in args:
        out.append(register_mcp(install))
    if install and "--no-hook" in args:
        out.append(f"No gate hook (--no-hook). Add it later with: {hook_command().removesuffix(' hook')} install-hook")
    else:
        out.append(set_hooks(claude_settings_path(), install))
    print("\n".join(out))
    return 0


def is_our_hook(command: str) -> bool:
    return bool(HOOK_MARK_RE.search(command))


def set_hooks(settings_path: Path, install: bool) -> str:
    """Add (or remove) the hook entries in a Claude Code settings.json. Other entries stay."""
    data: dict = {}
    if settings_path.exists():
        raw = settings_path.read_text(encoding="utf-8")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError as e:
            raise SystemExit(f"{settings_path} is not valid JSON ({e}). Nothing is changed.") from None
        if not isinstance(data, dict):
            raise SystemExit(f"{settings_path} is not a JSON object. Nothing is changed.")
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    for event in HOOK_EVENTS:
        groups = hooks.get(event) if isinstance(hooks.get(event), list) else []
        groups = [g for g in groups if not (isinstance(g, dict) and any(
            is_our_hook(str(h.get("command", ""))) for h in g.get("hooks", []) if isinstance(h, dict)))]
        if install:
            entry = {"type": "command", "timeout": 10, "command": hook_command()}
            groups.append({"matcher": HOOK_MATCHERS[event], "hooks": [entry]} if event in HOOK_MATCHERS
                          else {"hooks": [entry]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    if settings_path.exists():
        backup = settings_path.with_name(settings_path.name + ".before-ticket-progress")
        if not backup.exists():
            backup.write_bytes(settings_path.read_bytes())
    tmp = settings_path.with_name(f".{settings_path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    replace_file(tmp, settings_path)
    return f"{'Added' if install else 'Removed'} the flow hook {'in' if install else 'from'} {settings_path}"


def hook_cli() -> int:
    # A failure lets the tool call go on: a bug in this hook must not stop all Claude sessions.
    try:
        out = hook_decision(json.load(sys.stdin))
    except Exception as e:  # noqa: BLE001
        print(f"flow hook: {e}", file=sys.stderr)
        return 0
    if out:
        print(out)
    return 0


def add_defaults() -> str:
    """Add the default stages and profiles that the flows folder does not have. It never changes
    or deletes a file that exists. Lists the files that are not the same as the default."""
    folder = flows_dir()
    if not folder.is_dir():
        ensure_flows_folder()
        return f"Made the flows folder {folder} with the default flows."
    defaults = json.loads(default_flows_path().read_text(encoding="utf-8"))
    current, _ = read_flows_folder(folder)
    added, differ = [], []
    for sid, st in defaults.get("stages", {}).items():
        path = folder / "stages" / f"{sid}.md"
        new = clean_stage(st)
        if not path.exists():
            write_text_atomic(path, stage_file_text(new))
            added.append(f"stages/{sid}.md")
        elif any((current["stages"].get(sid) or {}).get(k) != new.get(k)
                 for k in ("name", "gate", "skill", "instructions")):
            differ.append(f"stages/{sid}.md")
    for pid, pr in defaults.get("profiles", {}).items():
        path = folder / "profiles" / f"{pid}.md"
        if not path.exists():
            data = {"name": _text(pr.get("name"), 80) or pid, "description": _text(pr.get("description"), 300),
                    "stages": list(pr.get("stages") or [])[:MAX_STAGES], "source": ""}
            write_text_atomic(path, profile_file_text(data))
            added.append(f"profiles/{pid}.md")
        elif list((current["profiles"].get(pid) or {}).get("stages") or []) != list(pr.get("stages") or []):
            differ.append(f"profiles/{pid}.md")
    lines = [f"Flows folder: {folder}"]
    lines.append("Added: " + (", ".join(added) if added else "nothing (you have all default stages and profiles)"))
    if differ:
        lines.append("Not changed, because they are not the same as the new default (your version stays): "
                     + ", ".join(differ))
        lines.append(f"To compare: {default_flows_path()}. Change them in the app (flow --flows).")
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# API service: the ticket state for the Flow tray app (Windows and Linux)
# ----------------------------------------------------------------------------
# "ticket_progress_mcp.py api" listens on 127.0.0.1 only. It is a JSON API, not a web page. Each
# request needs the token of "ticket_progress_mcp.py token". The tray app on another PC reaches it
# through an SSH tunnel that the app opens.

API_PORT_DEFAULT = 47120
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "[::1]", "::1"}


def api_token_path() -> Path:
    return state_dir() / ".api-token"


def api_token() -> str:
    """The token of the API service. Made at the first call; only this user can read the file."""
    path = api_token_path()
    with contextlib.suppress(OSError):
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= 32:
            return token
    import secrets
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    token = secrets.token_urlsafe(32)
    fd, tmp = tempfile.mkstemp(prefix=".api-token.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    replace_file(tmp, path)
    return path.read_text(encoding="utf-8").strip()  # another process can win the race: use its token


def api_port() -> int:
    try:
        port = int(os.environ.get("TICKET_PROGRESS_PORT") or API_PORT_DEFAULT)
    except ValueError:
        port = API_PORT_DEFAULT
    return port if 0 <= port < 65536 else API_PORT_DEFAULT


def ticket_files() -> list[Path]:
    try:
        return sorted(p for p in state_dir().iterdir()
                      if p.suffix == ".json" and not p.name.startswith(".") and TICKET_ID_RE.match(p.stem))
    except OSError:
        return []


def ticket_summary(t: dict) -> dict:
    steps = t.get("steps") or []
    n = t.get("current_step") or 0
    q = open_question(t)
    return {
        "id": t.get("id"), "title": t.get("title", ""), "status": t.get("status", ""),
        "profile": (t.get("profile") or {}).get("name", ""), "branch": t.get("branch", ""),
        "project_dir": t.get("project_dir", ""), "current_step": n, "steps": len(steps),
        "done": sum(1 for x in steps if x.get("status") in ("done", "skipped")),
        "stage": steps[n - 1].get("name", "") if 0 < n <= len(steps) else "",
        "attention": t.get("attention"), "finished": t.get("finished"), "updated": t.get("updated"),
        "question": {k: q.get(k) for k in ("id", "text", "gate")} if q else None,
        "t3": {k: (t.get("t3") or {}).get(k, "") for k in ("thread_id", "environment_id", "scheme")}
        if (t.get("t3") or {}).get("thread_id") else None,
    }


def api_tickets() -> list[dict]:
    out = []
    for path in ticket_files():
        with contextlib.suppress(OSError, ValueError):
            t = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(t, dict) and t.get("id") == path.stem:
                out.append(ticket_summary(t))
    out.sort(key=lambda x: (x["finished"] is not None, -(x["updated"] or 0)))
    return out


def api_state_mark() -> tuple:
    """Changes when a ticket file or an inbox changes (the API service polls it for the events)."""
    mark = []
    try:
        for p in state_dir().iterdir():
            if p.suffix == ".json" or p.name.endswith(".inbox"):
                with contextlib.suppress(OSError):
                    st = p.stat()
                    mark.append((p.name, st.st_mtime_ns, st.st_size))
    except OSError:
        pass
    return tuple(sorted(mark))


def make_api_server(port: int | None = None):
    """The HTTP server (not started). Port 0 = a free port (for the tests)."""
    import hmac
    import socket
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlsplit

    token = api_token()
    host_name = socket.gethostname()

    def loopback(netloc: str) -> bool:
        name = netloc.rsplit(":", 1)[0] if not netloc.endswith("]") else netloc
        return name.lower() in LOOPBACK_NAMES

    class Handler(BaseHTTPRequestHandler):
        server_version = f"{SERVER_NAME}/{SERVER_VERSION}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):  # quiet: no log of each request
            pass

        def origin_ok(self) -> bool:
            """The app sends no Origin header. A browser page of any site does: refuse it."""
            return not self.headers.get("Origin")

        def send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, code: int, data: Any) -> None:
            self.send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def refuse(self) -> bool:
            """DNS rebinding: a page of another site that points its name to 127.0.0.1 sends its own Host.
            CSRF: a browser page sends an Origin. Both are refused. Each request also needs the token."""
            if not loopback(self.headers.get("Host", "")):
                self.json(403, {"error": "Host not allowed"})
                return True
            if not self.origin_ok():
                self.json(403, {"error": "Origin not allowed"})
                return True
            auth = self.headers.get("Authorization", "")
            if not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()):
                self.json(401, {"error": "Missing or wrong token"})
                return True
            return False

        def do_OPTIONS(self):  # no CORS: browsers cannot use this API
            self.send(403, b"", "text/plain")

        def do_GET(self):
            if self.refuse():
                return
            path = urlsplit(self.path).path
            if not path.startswith("/api/"):
                self.json(404, {"error": "Not found. This is a JSON API for the Flow app."})
                return
            if path == "/api/info":
                self.json(200, {"host": host_name, "version": SERVER_VERSION, "os": "windows" if IS_WINDOWS else sys.platform})
            elif path == "/api/tickets":
                self.json(200, {"host": host_name, "tickets": api_tickets()})
            elif path.startswith("/api/tickets/"):
                tid = path[len("/api/tickets/"):]
                t = read_ticket(tid) if TICKET_ID_RE.match(tid) else None
                if t is None:
                    self.json(404, {"error": f"No ticket {tid}"})
                else:
                    self.json(200, {"ticket": t, "pending": len(inbox_files(tid))})
            elif path == "/api/events":
                self.events()
            else:
                self.json(404, {"error": "Not found"})

        def events(self):
            """Server-Sent Events: "changed" when a ticket or an inbox changes, a comment every 15 s."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.close_connection = True
            mark, quiet = None, 0.0
            try:
                while not self.server.stopping:
                    new = api_state_mark()
                    if new != mark:
                        mark = new
                        self.wfile.write(b"event: changed\ndata: {}\n\n")
                        self.wfile.flush()
                        quiet = 0.0
                    elif quiet >= 15:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        quiet = 0.0
                    time.sleep(0.5)
                    quiet += 0.5
            except OSError:  # the client went away
                pass

        def do_POST(self):  # read-only: the human decides in T3 Code or Orca, not in the app
            if self.refuse():
                return
            self.json(405, {"error": "Read-only API. Answer in T3 Code or Orca."})

        do_PUT = do_DELETE = do_PATCH = do_POST

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = not IS_WINDOWS  # on Windows this lets two servers use one port
        stopping = False

    return Server(("127.0.0.1", API_PORT_DEFAULT if port is None else port), Handler)


def cmd_api(argv: list[str]) -> int:
    port = api_port()
    if "--port" in argv:
        try:
            port = int(argv[argv.index("--port") + 1])
        except (IndexError, ValueError):
            print("--port needs a number", file=sys.stderr)
            return 2
    try:
        server = make_api_server(port)
    except OSError as e:
        print(f"Cannot listen on 127.0.0.1:{port}: {e}. Is the API service running already? "
              "Set another port with --port or TICKET_PROGRESS_PORT.", file=sys.stderr)
        return 1
    print(f"Flow API on 127.0.0.1:{server.server_address[1]} (for the tray app)", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stopping = True
        server.server_close()
    return 0


def utf8_stdio() -> None:
    """MCP and hook messages are UTF-8 JSON lines. Windows uses the ANSI code page and CRLF by default."""
    for stream, kw in ((sys.stdin, {}), (sys.stdout, {"newline": "\n"})):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", **kw)


def main(argv: list[str]) -> int:
    utf8_stdio()
    if len(argv) > 1 and argv[1] == "hook":
        return hook_cli()
    if len(argv) > 1 and argv[1] == "add-defaults":
        print(add_defaults())
        return 0
    if len(argv) > 1 and argv[1] in ("install-hook", "remove-hook"):
        # install-hook [settings.json]: default ~/.claude/settings.json
        path = Path(argv[2]).expanduser() if len(argv) > 2 else claude_settings_path()
        print(set_hooks(path, argv[1] == "install-hook"))
        return 0
    if len(argv) > 1 and argv[1] in ("setup", "unsetup"):
        return cmd_setup(argv[2:], argv[1] == "setup")
    if len(argv) > 1 and argv[1] == "api":
        return cmd_api(argv[2:])
    if len(argv) > 1 and argv[1] == "token":
        print(api_token())
        return 0
    if len(argv) > 1 and argv[1] == "hook-command":
        print(hook_command())
        return 0
    if len(argv) > 1 and argv[1] == "demo":
        demo(*(argv[2:3]))
        return 0
    if len(argv) > 1 and argv[1] in ("check", "list"):
        # For an agent that edits the flow files without the MCP tools.
        text = tool_flow_check({}) if argv[1] == "check" else tool_flow_list({"include_skills": False})
        print(text)
        return 0 if argv[1] == "list" or json.loads(text)["ok"] else 1
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
