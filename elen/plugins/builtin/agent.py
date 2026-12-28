"""The proactive agent: Elen works for you when you do not ask.

Three things, from simple to smart:

  reminder    "Remind me at 17:00 to call Dana." Delivered word for word, without the LLM.
  task        "Every weekday at 17:00, sum up my unread mail."
              "Tell me when the bank writes." The brain runs in the background at that time.
  heartbeat   Every heartbeat_minutes the brain looks at your goals, calendar and mail, and
              speaks only if something needs you.

A background run can only READ (Elen.run_background). It never sends, changes or runs
anything. If an action would help, it proposes the action, and you answer in the chat.

[plugins.agent]
heartbeat_minutes = 60        # 0 = no heartbeat
goals = ["Warn me when two meetings overlap."]
max_reports_per_day = 6       # heartbeat messages; your own tasks have no limit
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from elen.plugins import Notice, Plugin, ToolResult, tool

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MIN_EVERY = 5
MAX_TASKS = 50
LATE = timedelta(minutes=5)

DEFAULT_GOALS = [
    "A meeting in the next hours that overlaps another one, or that needs preparation.",
    "Unread mail from a real person that needs an answer today.",
    "Something I asked you to remember that is due today.",
]

HEARTBEAT_PROMPT = """Regular check. Look for things that need the user's attention now. Goals:
{goals}

Use your tools to look at the current data. Messages you already sent the user (never repeat them):
{sent}

Most checks find nothing important. Then answer with exactly one word: NOTHING
If something does need the user now, write the message to the user: one to three short sentences."""

TASK_PROMPT = """The user gave you this task earlier. Its time has come; do it now.
Task: {text}

Answer with the message to the user, short and complete. If the task says to report only when \
something happens and it did not happen, answer with exactly one word: NOTHING"""


def is_silent(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    return not lines or any(re.fullmatch(r"\W*NOTHING\W*", line) for line in (lines[0], lines[-1]))


def parse_time(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ValueError(f"'{value}' is not a time. Use HH:MM.")
    return int(m[1]), int(m[2])


def next_run(task: dict[str, Any], after: datetime) -> datetime:
    """The first run after a time. Works in local wall-clock time, so DST changes are right."""
    if task.get("at"):
        return datetime.fromisoformat(task["at"]).astimezone()
    if task.get("every_minutes"):
        return after + timedelta(minutes=task["every_minutes"])
    hour, minute = parse_time(task["daily_at"])
    local = after.astimezone().replace(tzinfo=None)
    for offset in range(9):
        day = (local + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if task.get("days") and DAYS[day.weekday()] not in task["days"]:
            continue
        if day > local:
            return day.astimezone()
    raise ValueError("no day matches")


def describe(task: dict[str, Any]) -> str:
    if task.get("at"):
        return "once, " + task["at"].replace("T", " ")[:16]
    if task.get("every_minutes"):
        return f"every {task['every_minutes']} minutes"
    return f"{', '.join(task['days']) if task.get('days') else 'every day'} at {task['daily_at']}"


class AgentPlugin(Plugin):
    name = "agent"
    description = "Reminders, scheduled tasks and regular checks."

    async def setup(self) -> None:
        if not self.ctx.setting("proactive", "enabled", default=True):
            raise RuntimeError("needs [proactive] enabled = true")
        self.path = self.ctx.data_dir / "agent.json"
        self._running: dict[str, asyncio.Task] = {}
        self._one_at_a_time = asyncio.Lock()

    async def teardown(self) -> None:
        tasks = list(self._running.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def prompt_hint(self) -> str:
        return (
            "for 'remind me', 'every day', 'tell me when ...' use agent__schedule. A reminder is shown "
            "word for word; a task is work you do later with read-only tools. For 'tell me when X "
            "happens' make a task with every_minutes and stop_after_report=true."
        )

    # -- storage: read again each time, because `elen ask` can add a task from another process --
    def _load(self) -> dict[str, Any]:
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            state = {}
        state.setdefault("tasks", [])
        state.setdefault("reports", [])
        state.setdefault("last_heartbeat", "")
        return state

    def _save(self, state: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    def _change(self, task_id: str, **values: Any) -> None:
        state = self._load()
        for t in state["tasks"]:
            if t["id"] == task_id:
                t.update(values)
        self._save(state)

    def _remove(self, task_id: str) -> bool:
        state = self._load()
        keep = [t for t in state["tasks"] if t["id"] != task_id]
        found = len(keep) != len(state["tasks"])
        state["tasks"] = keep
        self._save(state)
        return found

    # -- the clock: called about once a minute by the proactive engine --
    async def watch(self, now: datetime) -> list[Notice]:
        notices = []
        for task in self._load()["tasks"]:
            if not task.get("next") or task["id"] in self._running:
                continue
            due = datetime.fromisoformat(task["next"])
            if due > now:
                continue
            once = bool(task.get("at"))
            # Move the clock first: a crash must not make the same run repeat for ever.
            self._change(task["id"], next="" if once else next_run(task, now).isoformat())
            if task["kind"] == "reminder":
                late = f" (this was due {due:%a %H:%M})" if now - due > LATE else ""
                notices.append(
                    Notice(
                        key=f"agent:{task['id']}:{due.isoformat()}",
                        text=f"Reminder: {task['text']}{late}",
                        visual={"type": "card", "title": "Reminder", "body": task["text"], "subtitle": f"{due:%H:%M}"},
                    )
                )
                if once:
                    self._remove(task["id"])
            else:
                self._start(task["id"], self._run_task(task))
        self._maybe_heartbeat(now)
        return notices

    def _start(self, key: str, coro) -> None:
        job = asyncio.get_running_loop().create_task(coro)
        self._running[key] = job
        job.add_done_callback(lambda _: self._running.pop(key, None))

    async def _background(self, prompt: str) -> tuple[str, bool]:
        async with self._one_at_a_time:
            return await asyncio.wait_for(
                self.ctx.core.run_background(
                    prompt,
                    exclude=set(self.config.get("exclude", ["ui", "screen"])),
                    max_steps=int(self.config.get("max_steps", 8)),
                ),
                float(self.config.get("timeout", 600)),
            )

    async def _run_task(self, task: dict[str, Any]) -> None:
        once = bool(task.get("at"))
        try:
            text, untrusted = await self._background(TASK_PROMPT.format(text=task["text"]))
        except asyncio.CancelledError:  # Elen stops or reloads: do it after the restart
            if once:
                self._change(task["id"], next=task["next"])
            raise
        except Exception as e:  # noqa: BLE001
            self.log.warning("task %s failed: %s", task["id"], e)
            if once or not task.get("failed"):  # a repeating task reports the first failure only
                await self.ctx.core.deliver_report(
                    f"I could not do your task \"{task['text']}\": {e or type(e).__name__}", False
                )
            self._remove(task["id"]) if once else self._change(task["id"], failed=True)
            return
        silent = is_silent(text)
        if once or (task.get("stop_after_report") and not silent):
            self._remove(task["id"])
        elif task.get("failed"):
            self._change(task["id"], failed=False)
        if not silent:
            await self.ctx.core.deliver_report(text, untrusted)

    def _maybe_heartbeat(self, now: datetime) -> None:
        core = self.ctx.core
        every = float(self.config.get("heartbeat_minutes", 60))
        if every <= 0 or not core.ui_present or core.state != "idle" or "heartbeat" in self._running:
            return
        if core.proactive is not None and core.proactive.quiet(now):
            return
        if not self.config.get("goals") and not ({"calendar", "email"} & set(core.plugins) or core.mcp.external):
            return  # nothing to look at: do not spend a model call
        state = self._load()
        last = state["last_heartbeat"]
        if last and (now - datetime.fromisoformat(last)).total_seconds() < every * 60:
            return
        today = [r for r in state["reports"] if r["time"][:10] == now.date().isoformat()]
        if len(today) >= int(self.config.get("max_reports_per_day", 6)):
            return
        state["last_heartbeat"] = now.isoformat()
        self._save(state)
        self._start("heartbeat", self._heartbeat(now, state["reports"]))

    async def _heartbeat(self, now: datetime, reports: list[dict[str, str]]) -> None:
        goals = self.config.get("goals") or DEFAULT_GOALS
        prompt = HEARTBEAT_PROMPT.format(
            goals="\n".join(f"- {g}" for g in goals),
            sent="\n".join(f"- {r['time'][:16]}: {r['text']}" for r in reports) or "(none)",
        )
        try:
            text, untrusted = await self._background(prompt)
        except Exception as e:  # noqa: BLE001
            self.log.warning("heartbeat failed: %s", e or type(e).__name__)
            return
        if is_silent(text) or any(r["text"] == text for r in reports):
            return
        state = self._load()
        state["reports"] = [*state["reports"], {"time": now.isoformat(), "text": text}][-20:]
        self._save(state)
        await self.ctx.core.deliver_report(text, untrusted)

    # -- tools --
    @tool(
        "Schedule a reminder or a background task. Set exactly one of: at, daily_at, every_minutes.",
        params={
            "text": "string: the reminder text, or the full task with every detail you need to do it later",
            "kind": {
                "type": "string",
                "enum": ["reminder", "task"],
                "description": "reminder = show this text; task = do this work then and report",
            },
            "at": "string: one time, local, YYYY-MM-DDTHH:MM",
            "daily_at": "string: every day at this local time, HH:MM",
            "days": "array: only with daily_at: mon, tue, wed, thu, fri, sat, sun. Empty = every day",
            "every_minutes": f"integer: repeat after this many minutes, {MIN_EVERY} or more",
            "stop_after_report": "boolean: for 'tell me when ...': delete the task after its first report",
        },
        required=["text", "kind"],
        risk="low",
        editable=["text"],
        title="Schedule",
    )
    async def schedule(
        self,
        text: str,
        kind: str,
        at: str = "",
        daily_at: str = "",
        days: list | None = None,
        every_minutes: int = 0,
        stop_after_report: bool = False,
    ):
        if kind not in ("reminder", "task"):
            raise ValueError("kind must be reminder or task")
        if sum(map(bool, (at, daily_at, every_minutes))) != 1:
            raise ValueError("Set exactly one of at, daily_at, every_minutes.")
        now = datetime.now().astimezone()
        task: dict[str, Any] = {"id": uuid.uuid4().hex[:6], "kind": kind, "text": text.strip()}
        if at:
            when = datetime.fromisoformat(at).astimezone()
            if when <= now:
                raise ValueError(f"{at} is in the past. It is now {now:%Y-%m-%dT%H:%M}.")
            task["at"] = when.replace(tzinfo=None).isoformat(timespec="minutes")
        elif daily_at:
            parse_time(daily_at)
            task["daily_at"] = daily_at.strip()
            task["days"] = [str(d).strip().lower()[:3] for d in days or []]
            if bad := [d for d in task["days"] if d not in DAYS]:
                raise ValueError(f"unknown days: {', '.join(bad)}")
        else:
            if int(every_minutes) < MIN_EVERY:
                raise ValueError(f"every_minutes must be {MIN_EVERY} or more.")
            task["every_minutes"] = int(every_minutes)
        if stop_after_report:
            task["stop_after_report"] = True
        task["next"] = next_run(task, now).isoformat()
        state = self._load()
        if len(state["tasks"]) >= MAX_TASKS:
            raise ValueError(f"There are already {MAX_TASKS} scheduled items. Cancel one first.")
        state["tasks"].append(task)
        self._save(state)
        await self.ctx.notify(f"Scheduled {kind} [{task['id']}] {describe(task)}: {task['text']}")
        return {"scheduled": True, "id": task["id"], "when": describe(task), "next": task["next"][:16]}

    @tool("List the reminders and scheduled tasks and show them on screen.")
    async def list_scheduled(self):
        tasks = self._load()["tasks"]
        return ToolResult(
            data=tasks,
            visual={
                "type": "list",
                "title": "Scheduled",
                "subtitle": f"{len(tasks)} items",
                "items": [
                    {"title": t["text"], "subtitle": describe(t), "meta": t["id"], "badge": t["kind"]} for t in tasks
                ],
            },
        )

    @tool("Cancel a reminder or a scheduled task.", params={"id": "string: id from agent__list_scheduled"}, risk="low")
    async def cancel(self, id: str):
        if job := self._running.get(id):
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        return {"cancelled": self._remove(id)}
