"""Tests for the Flow MCP server. Run: python3 -m unittest discover mcp"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ticket_progress_mcp as tp  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.flows = self.dir / "config" / "flows.json"
        self.folder = self.dir / "config" / "flows"
        self._old = {k: os.environ.get(k) for k in (
            "TICKET_PROGRESS_DIR", "TICKET_PROGRESS_FLOWS", "TICKET_PROGRESS_FLOWS_DIR",
            "CLAUDE_CONFIG_DIR", "CLAUDE_PROJECT_DIR")}
        os.environ["TICKET_PROGRESS_DIR"] = str(self.dir)
        os.environ["TICKET_PROGRESS_FLOWS"] = str(self.flows)  # does not exist: default flows
        os.environ["TICKET_PROGRESS_FLOWS_DIR"] = str(self.folder)  # does not exist until a write
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.dir / "claude")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.dir / "project")

    def tearDown(self):
        for key, value in self._old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def write_flows(self, data):
        self.flows.parent.mkdir(parents=True, exist_ok=True)
        self.flows.write_text(json.dumps(data))

    def call(self, tool, **args):
        text, is_error = tp.call_tool(tool, {"ticket_id": "T-1", **args})
        return text, is_error

    def ok(self, tool, **args):
        text, is_error = self.call(tool, **args)
        self.assertFalse(is_error, text)
        return text

    def state(self):
        return json.loads((self.dir / "T-1.json").read_text())

    def send(self, item, delay=0.0):
        """What the app does: a new file in the inbox folder."""
        def write():
            time.sleep(delay)
            box = self.dir / ".T-1.inbox"
            box.mkdir(exist_ok=True)
            (box / f"{time.time_ns()}-{os.urandom(4).hex()}.json").write_text(json.dumps(item))
        if delay:
            threading.Thread(target=write, daemon=True).start()
        else:
            write()

    def reach(self, n):
        """Do all steps before step n in order, as Claude must."""
        for k in range(1, n):
            self.ok("ticket_step", step=k, status="active")
            step = self.state()["steps"][k - 1]
            if step["gate"]:
                self.approve(k)
            if step.get("stage") == tp.VERIFY_STAGE:
                self.passing_repo()
                self.ok("ticket_run_tests")
            self.ok("ticket_step", step=k, status="done")

    def passing_repo(self):
        """A git repository in the project folder whose test command passes."""
        repo = Path(self.state()["project_dir"])
        if not (repo / ".git").exists():
            (repo / ".claude").mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
        if not (repo / ".claude" / "test-command").exists():
            (repo / ".claude" / "test-command").write_text("true\n")

    def approve(self, n, choice="Approve", text=""):
        """Ask for the gate of step n and answer it as the human in the app."""
        self.ok("ticket_step", step=n, status="waiting", note="ok?")
        self.send({"kind": "answer", "question": self.state()["questions"][-1]["id"],
                   "choices": [choice], "text": text})


class ProtocolTest(Base):
    def test_stdio_session(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "ticket_start", "arguments": {"ticket_id": "T-1", "title": "x"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "ticket_step", "arguments": {"ticket_id": "T-1", "step": 99,
                                                             "status": "done"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}},
            {"jsonrpc": "2.0", "id": 6, "method": "ping"},
            {"jsonrpc": "2.0", "id": 7, "method": "resources/list"},
        ]
        stdin = "\n".join(json.dumps(m) for m in msgs) + "\nnot json\n"
        proc = subprocess.run([sys.executable, str(HERE / "ticket_progress_mcp.py")],
                              input=stdin, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "TICKET_PROGRESS_DIR": str(self.dir)})
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        by_id = {r["id"]: r for r in replies}

        self.assertEqual(len(replies), 8)  # 7 requests + 1 parse error, no reply to the notification
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", by_id[1]["result"]["capabilities"])
        names = {t["name"] for t in by_id[2]["result"]["tools"]}
        self.assertIn("ticket_step", names)
        for tool in by_id[2]["result"]["tools"]:
            self.assertNotIn("fn", tool)
            self.assertEqual(tool["inputSchema"]["type"], "object")
        self.assertFalse(by_id[3]["result"]["isError"])
        self.assertTrue(by_id[4]["result"]["isError"])
        self.assertEqual(by_id[5]["error"]["code"], -32602)
        self.assertEqual(by_id[6]["result"], {})
        self.assertEqual(by_id[7]["error"]["code"], -32601)
        self.assertEqual(by_id[None]["error"]["code"], -32700)
        self.assertTrue((self.dir / "T-1.json").exists())


class ToolTest(Base):
    def test_bad_ticket_id_is_refused(self):
        for bad in ("../x", "a/b", "", ".hidden", "x" * 65, None):
            text, is_error = tp.call_tool("ticket_start", {"ticket_id": bad})
            self.assertTrue(is_error, bad)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_step_must_exist_first(self):
        _, is_error = self.call("ticket_step", step=1, status="active")
        self.assertTrue(is_error)

    def test_steps_and_going_back(self):
        self.ok("ticket_start", title="t")
        self.reach(9)
        text = self.ok("ticket_step", step=5, status="active", note="CI fix")
        self.assertIn("6, 7, 8", text)
        s = self.state()
        self.assertEqual([x["status"] for x in s["steps"]][:9],
                         ["done"] * 4 + ["active", "pending", "pending", "pending", "pending"])
        self.assertEqual(s["steps"][4]["runs"], 2)
        self.assertEqual(s["current_step"], 5)

    def test_gate_waiting_and_approval(self):
        self.ok("ticket_start")
        g = next(x["n"] for x in self.state()["steps"] if x["gate"])
        self.reach(g)
        _, is_error = self.call("ticket_step", step=g + 1, status="waiting")
        self.assertTrue(is_error)
        self.ok("ticket_step", step=g, status="waiting", note="approve the plan")
        s = self.state()
        self.assertEqual(s["status"], "waiting")
        self.assertEqual(s["attention"]["kind"], "gate")
        self.assertIn("waits for the human", self.call("ticket_step", step=g, status="done")[0])
        self.send({"kind": "answer", "question": s["questions"][-1]["id"], "choices": ["Approve"]})
        self.ok("ticket_step", step=g, status="done")
        s = self.state()
        self.assertEqual(s["status"], "active")
        self.assertIsNone(s["attention"])

    def test_review_loop_done(self):
        self.ok("ticket_start")
        self.ok("ticket_review_round", round=1, confirmed=3, blocking_open=1)
        text = self.ok("ticket_review_round", round=2, confirmed=1, blocking_open=0)
        self.assertIn("loop is done", text)
        self.assertEqual(self.state()["status"], "active")

    def test_review_limit_blocks(self):
        self.ok("ticket_start")
        self.ok("ticket_review_round", round=1, blocking_open=2)
        self.ok("ticket_review_round", round=2, blocking_open=2)
        text = self.ok("ticket_review_round", round=3, blocking_open=1)
        self.assertIn("STOP", text)
        s = self.state()
        self.assertEqual(s["status"], "blocked")
        # Round 4 is refused, and the ticket stays blocked.
        text, is_error = self.call("ticket_review_round", round=4, blocking_open=1)
        self.assertTrue(is_error)
        self.assertEqual(self.state()["status"], "blocked")

    def test_review_round_order(self):
        self.ok("ticket_start")
        _, is_error = self.call("ticket_review_round", round=2, blocking_open=0)
        self.assertTrue(is_error)
        self.ok("ticket_review_round", round=1, blocking_open=1)
        _, is_error = self.call("ticket_review_round", round=3, blocking_open=0)
        self.assertTrue(is_error)
        # A new pass (after a CI fix) starts at round 1 again.
        self.ok("ticket_review_round", round=2, blocking_open=0)
        self.ok("ticket_review_round", round=1, blocking_open=0)
        self.assertEqual(self.state()["review"]["pass"], 2)

    def test_ci_limit_saves_blocked_state(self):
        self.ok("ticket_start")
        self.ok("ticket_ci", status="failed", mr_url="https://gitlab.example.com/mr/1")
        for _ in range(2):
            self.ok("ticket_ci", status="failed", fix_push=True)
        text = self.ok("ticket_ci", status="failed", fix_push=True)
        self.assertIn("STOP", text)
        self.assertEqual(self.state()["status"], "blocked")
        _, is_error = self.call("ticket_ci", status="running", fix_push=True)
        self.assertTrue(is_error)
        s = self.state()
        self.assertEqual(s["ci"]["fix_pushes"], 3)
        self.assertEqual(s["mr_url"], "https://gitlab.example.com/mr/1")

    def test_ci_flaky_and_url_check(self):
        self.ok("ticket_start")
        self.ok("ticket_ci", status="passed", flaky=["hil", "hil"])
        self.assertEqual(self.state()["ci"]["flaky"], ["hil"])
        _, is_error = self.call("ticket_ci", status="passed", mr_url="file:///etc/passwd")
        self.assertTrue(is_error)
        _, is_error = self.call("ticket_start", jira_url="javascript:alert(1)")
        self.assertTrue(is_error)

    def test_needs_human_then_continue(self):
        self.ok("ticket_start")
        self.ok("ticket_needs_human", reason="Hook blocked an edit", details="tests/x.c")
        self.assertEqual(self.state()["status"], "blocked")
        self.ok("ticket_step", step=1, status="active")
        self.assertEqual(self.state()["status"], "active")

    def test_criteria_and_finish(self):
        self.ok("ticket_start")
        self.ok("ticket_criteria", criteria=[{"text": "a", "status": "done", "where": "x.c:1"},
                                             {"text": "b"}])
        s = self.state()
        self.assertEqual([c["status"] for c in s["criteria"]], ["done", "open"])
        _, is_error = self.call("ticket_criteria", criteria=[{"text": "a", "status": "bad"}])
        self.assertTrue(is_error)
        text, err = self.call("ticket_finish", summary="done")
        self.assertTrue(err)
        self.assertIn("not done", text)
        self.reach(len(self.state()["steps"]) + 1)
        self.ok("ticket_finish", summary="done")
        s = self.state()
        self.assertEqual(s["status"], "done")
        # Work after the hand over opens the ticket again.
        self.ok("ticket_step", step=2, status="active")
        self.assertEqual(self.state()["status"], "active")

    def test_log_is_capped(self):
        self.ok("ticket_start")
        for i in range(tp.MAX_LOG + 20):
            self.ok("ticket_log", text=f"line {i}")
        log = self.state()["log"]
        self.assertEqual(len(log), tp.MAX_LOG)
        self.assertEqual(log[-1]["text"], f"line {tp.MAX_LOG + 19}")

    def test_get_and_list(self):
        self.ok("ticket_start", title="t")
        text, _ = tp.call_tool("ticket_get", {})
        self.assertIn("T-1: 0/13", text)
        self.assertEqual(json.loads(self.ok("ticket_get"))["title"], "t")

    def test_demo(self):
        tp.demo("DEMO-1")
        s = json.loads((self.dir / "DEMO-1.json").read_text())
        self.assertEqual(s["steps"][s["current_step"] - 1]["stage"], "hardware-test")
        self.assertEqual(s["status"], "active")
        self.assertTrue(all(x["status"] == "done" for x in s["steps"][: s["current_step"] - 1]))
        self.assertEqual([f.name for f in self.dir.iterdir() if f.name.startswith(".tmp")], [])


class T3LinkTest(Base):
    def setUp(self):
        super().setUp()
        self.t3home = self.dir / "t3home"
        self._saved = {k: os.environ.get(k) for k in ("T3CODE_THREAD_ID", "T3CODE_HOME")}
        tp._t3_cache = None

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        tp._t3_cache = None
        super().tearDown()

    def make_t3(self, folder="userdata", env_id="env-1", origin="http://127.0.0.1:3773"):
        state = self.t3home / folder
        state.mkdir(parents=True)
        (state / "environment-id").write_text(env_id + "\n")
        (state / "server-runtime.json").write_text(json.dumps({"version": 1, "origin": origin}))
        os.environ["T3CODE_HOME"] = str(self.t3home)

    def test_no_t3_no_link(self):
        os.environ.pop("T3CODE_THREAD_ID", None)
        text = self.ok("ticket_start")
        self.assertIn("Not started by T3 Code", text)
        self.assertNotIn("t3", self.state())

    def test_link_from_env(self):
        self.make_t3()
        os.environ["T3CODE_THREAD_ID"] = "thread:project:p1:abc"
        text = self.ok("ticket_start")
        self.assertIn("thread:project:p1:abc", text)
        t3 = self.state()["t3"]
        self.assertEqual(t3["thread_id"], "thread:project:p1:abc")
        self.assertEqual(t3["environment_id"], "env-1")
        self.assertEqual(t3["scheme"], "t3code")
        self.assertEqual(t3["web_origin"], "http://127.0.0.1:3773")

    def test_dev_build_and_bad_origin(self):
        self.make_t3(folder="dev", origin="javascript:alert(1)")
        os.environ["T3CODE_THREAD_ID"] = "t1"
        self.ok("ticket_start")
        t3 = self.state()["t3"]
        self.assertEqual(t3["scheme"], "t3code-dev")
        self.assertEqual(t3["web_origin"], "")

    def test_new_thread_keeps_old(self):
        self.make_t3()
        os.environ["T3CODE_THREAD_ID"] = "t1"
        self.ok("ticket_start")
        tp._t3_cache = None
        os.environ["T3CODE_THREAD_ID"] = "t2"
        self.ok("ticket_step", step=1, status="active")
        t3 = self.state()["t3"]
        self.assertEqual(t3["thread_id"], "t2")
        self.assertEqual(t3["previous"], ["t1"])

    def test_manual_thread_id(self):
        os.environ.pop("T3CODE_THREAD_ID", None)
        self.make_t3()
        self.ok("ticket_start", t3_thread_id="manual-1")
        self.assertEqual(self.state()["t3"]["thread_id"], "manual-1")
        _, is_error = self.call("ticket_start", t3_thread_id="bad\nid")
        self.assertTrue(is_error)

    @unittest.skipIf(tp.IS_WINDOWS, "reads /proc: Linux only (on Windows the variable comes to the server itself)")
    def test_thread_from_parent_process(self):
        # The server itself does not have the variable, its parent shell has it.
        self.make_t3()
        code = ("import sys; sys.path.insert(0, %r); import ticket_progress_mcp as tp; "
                "print(tp.call_tool('ticket_start', {'ticket_id': 'T-1'})[0])") % str(HERE)
        env = {**os.environ, "T3CODE_THREAD_ID": "from-parent"}
        out = subprocess.run(
            ["sh", "-c", 'env -u T3CODE_THREAD_ID "$0" -c "$1"; true', sys.executable, code],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertIn("from-parent", out.stdout, out.stderr)
        self.assertEqual(self.state()["t3"]["thread_id"], "from-parent")


if __name__ == "__main__":
    unittest.main()


CUSTOM = {
    "default_profile": "quick",
    "stages": {
        "grill": {"name": "Grill me", "icon": "requirements", "skill": "grilling",
                  "skill_path": "/x/grilling/SKILL.md", "description": "Ask questions."},
        "approve": {"name": "Approve", "icon": "person", "gate": True},
        "code": {"name": "Code", "icon": "implement", "instructions": "Write it."},
        "bad id!": {"name": "Dropped"},
        "noname": {"icon": "plan"},
    },
    "profiles": {
        "quick": {"name": "Quick", "stages": ["grill", "code", "approve", "missing"]},
        "review-only": {"name": "Review only", "stages": ["approve"]},
        "empty": {"name": "Empty", "stages": ["missing"]},
    },
}


class FlowTest(Base):
    def test_default_file_is_used(self):
        flows, where = tp.load_flows()
        self.assertTrue(where.endswith("default-flows.json"))
        self.assertEqual(flows["default_profile"], "firmware")
        firmware = flows["profiles"]["firmware"]
        self.assertEqual(len(firmware["stages"]), 13)
        gates = [flows["stages"][s]["gate"] for s in firmware["stages"]]
        self.assertEqual([i + 1 for i, g in enumerate(gates) if g], [4, 13])
        # The new flows and their skills.
        self.assertEqual(flows["profiles"]["high-risk"]["stages"][3:6], ["grill-the-plan", "lock-test", "test-review"])
        self.assertEqual(flows["profiles"]["bug-fix"]["stages"][0], "reproduce")
        used = {x for prof in flows["profiles"].values() for x in prof["stages"]}
        self.assertLessEqual(used, set(flows["stages"]))
        for sid in firmware["stages"]:
            self.assertIn(flows["stages"][sid]["icon"], ICON_NAMES)

    def test_custom_file_and_cleanup(self):
        self.write_flows(CUSTOM)
        flows, where = tp.load_flows()
        self.assertEqual(where, str(self.flows))
        self.assertEqual(set(flows["stages"]), {"grill", "approve", "code"})
        self.assertEqual(flows["profiles"]["quick"]["stages"], ["grill", "code", "approve"])
        self.assertNotIn("empty", flows["profiles"])
        data = json.loads(self.ok("flow_get"))
        self.assertEqual(data["profile"], "quick")
        self.assertTrue(data["is_default"])
        self.assertEqual([s["name"] for s in data["stages"]], ["Grill me", "Code", "Approve"])
        self.assertEqual(data["stages"][0]["skill_path"], "/x/grilling/SKILL.md")
        self.assertEqual(data["stages"][1]["instructions"], "Write it.")
        self.assertEqual(data["other_profiles"], {"review-only": "Review only"})

    def test_bad_file_falls_back(self):
        self.flows.parent.mkdir(parents=True)
        self.flows.write_text("{not json")
        flows, where = tp.load_flows()
        self.assertTrue(where.endswith("default-flows.json"))
        self.write_flows({"profiles": {}})
        self.assertIn("firmware", tp.load_flows()[0]["profiles"])

    def test_unknown_profile(self):
        text, is_error = tp.call_tool("flow_get", {"profile": "nope"})
        self.assertTrue(is_error)
        self.assertIn("firmware-ticket (Firmware ticket)", text)
        text, is_error = self.call("ticket_start", profile="nope")
        self.assertTrue(is_error)
        self.assertFalse((self.dir / "T-1.json").exists())

    def test_ticket_uses_profile(self):
        self.write_flows(CUSTOM)
        text = self.ok("ticket_start", profile="quick")
        self.assertIn("1. Grill me (skill grilling)", text)
        self.assertIn("3. Approve (human gate)", text)
        st = self.state()
        self.assertEqual(st["profile"], {"id": "quick", "name": "Quick"})
        self.assertEqual([s["icon"] for s in st["steps"]], ["requirements", "implement", "person"])
        self.assertTrue(st["project_dir"])
        # Only 3 steps, and only step 3 is a gate.
        self.assertTrue(self.call("ticket_step", step=4, status="active")[1])
        self.assertTrue(self.call("ticket_step", step=1, status="waiting")[1])
        self.reach(3)
        self.approve(3)
        self.assertEqual(self.state()["status"], "waiting")
        # A stage ID works in place of the number.
        self.ok("ticket_step", stage="approve", status="done")
        self.assertEqual(self.state()["steps"][2]["status"], "done")
        self.assertTrue(self.call("ticket_step", stage="nope", status="done")[1])

    def test_profile_is_a_snapshot(self):
        self.write_flows(CUSTOM)
        self.ok("ticket_start", profile="quick")
        changed = json.loads(json.dumps(CUSTOM))
        changed["profiles"]["quick"]["stages"] = ["approve"]
        self.write_flows(changed)
        self.ok("ticket_start", title="again")  # no profile: keeps its own
        self.assertEqual(len(self.state()["steps"]), 3)
        text, is_error = self.call("ticket_start", profile="review-only")
        self.assertTrue(is_error)
        self.assertIn("reset=true", text)
        self.ok("ticket_start", profile="review-only", reset=True)
        self.assertEqual(len(self.state()["steps"]), 1)

    def test_add_defaults_keeps_your_files(self):
        self.assertIn("Made the flows folder", tp.add_defaults())
        (self.folder / "stages" / "lock-test.md").unlink()
        (self.folder / "profiles" / "high-risk.md").unlink()
        plan = self.folder / "stages" / "plan.md"
        plan.write_text(plan.read_text().replace("Write a plan", "Write MY plan"))
        mine = plan.read_text()
        text = tp.add_defaults()
        self.assertIn("stages/lock-test.md", text.splitlines()[1])
        self.assertIn("profiles/high-risk.md", text.splitlines()[1])
        self.assertIn("stages/plan.md", text.splitlines()[2])
        self.assertEqual(plan.read_text(), mine)
        self.assertIn("nothing", tp.add_defaults().splitlines()[1])
        self.assertEqual(tp.load_flows_full()[2], [])

    def test_default_profile_without_name(self):
        self.ok("ticket_start")
        self.assertEqual(self.state()["profile"]["id"], "firmware")
        self.assertEqual(len(self.state()["steps"]), 13)


ICON_NAMES = set(re.findall(r"^    '?([a-z-]+)'?:", (HERE.parent / "gnome-extension" /
                 "ticket-progress@alonlot.github.io" / "icon-data.js").read_text(), re.M))


class FlowFilesTest(Base):
    def test_front_matter_round_trip(self):
        values = [("name", "Plan: the 'hard' part"), ("icon", "plan"), ("description", "yes"),
                  ("gate", True), ("n", "3"), ("empty", ""), ("dash", "- not a list"), ("hash", "a #b"),
                  ("stages", ["a", "b-2", "true"]), ("none", []), ("source", {"server": "s", "version": 2}),
                  ("unicode", "Prüfung, 日本"), ("quote", 'say "hi"\nnext line'), ("lead", " x")]
        front, body = tp.fm_read(tp.fm_write(values, "# Body\\n\\nText."))
        self.assertEqual(front, dict(values))
        self.assertEqual(body, "# Body\\n\\nText.")

    def test_front_matter_hand_written(self):
        text = ("---\nname: Hand made   \n# a comment\nicon: 'chip'\ngate: no\nstages: [one, two]\n"
                "description: >\n  first line\n  second line\nlist:\n  - x\n  - \"y z\"\n---\nbody\n")
        front, body = tp.fm_read(text)
        self.assertEqual(front["name"], "Hand made")
        self.assertEqual(front["icon"], "chip")
        self.assertIs(front["gate"], False)
        self.assertEqual(front["stages"], ["one", "two"])
        self.assertEqual(front["description"], "first line second line")
        self.assertEqual(front["list"], ["x", "y z"])
        self.assertEqual(body, "body")
        for bad in ("name: x\n---\n", "---\nname: x\n", "---\nname: \"open\n---\n", "---\njust text\n---\n"):
            with self.assertRaises(ValueError):
                tp.fm_read(bad)

    def test_migration_from_old_file(self):
        self.write_flows(CUSTOM)
        self.ok("stage_save", id="new-one", name="New", description="A new stage.", instructions="Do it.")
        self.assertTrue((self.folder / "stages" / "grill.md").exists())
        self.assertTrue((self.folder / "profiles" / "quick.md").exists())
        self.assertFalse(self.flows.exists())
        self.assertTrue(self.flows.with_name("flows.json.migrated").exists())
        flows, where = tp.load_flows()
        self.assertEqual(where, str(self.folder))
        self.assertEqual(flows["default_profile"], "quick")
        self.assertEqual(flows["profiles"]["quick"]["stages"], ["grill", "code", "approve"])
        self.assertEqual(flows["stages"]["grill"]["skill_path"], "/x/grilling/SKILL.md")
        self.assertEqual(flows["stages"]["code"]["instructions"], "Write it.")
        self.assertIn("new-one", flows["stages"])

    def test_default_flows_are_written_and_read_the_same(self):
        before, _ = tp.load_flows()
        tp.ensure_flows_folder()
        after, where = tp.load_flows()
        self.assertEqual(where, str(self.folder))
        self.assertEqual(after, before)

    def test_bad_files_are_problems(self):
        tp.ensure_flows_folder()
        (self.folder / "stages" / "broken.md").write_text("no front matter")
        (self.folder / "stages" / "Bad Name.md").write_text("---\nname: x\n---\n")
        (self.folder / "profiles" / "lost.md").write_text("---\nname: Lost\nstages:\n  - ghost\n---\n")
        flows, _, problems = tp.load_flows_full()
        text = "\n".join(problems)
        self.assertIn("stages/broken.md: line 1", text)
        self.assertIn("Bad Name.md", text)
        self.assertIn("profiles/lost.md: no stage file for ghost", text)
        self.assertIn("firmware", flows["profiles"])
        check = json.loads(self.ok("flow_check"))
        self.assertFalse(check["ok"])

    def test_flow_word_starts_a_flow_and_delete(self):
        self.assertEqual(tp.flow_word("Bug fix (small)"), "bug-fix-small")
        self.ok("profile_save", id="bfx", name="Bench fix", stages=["requirements"])
        self.assertEqual(json.loads(self.ok("flow_get", profile="bench-fix"))["profile"], "bfx")
        self.assertEqual(json.loads(self.ok("flow_get", profile="Bench Fix"))["profile"], "bfx")
        self.assertEqual(json.loads(self.ok("flow_list"))["profiles"]["bfx"]["command"], "/do-flow bench-fix")
        # Two profiles cannot start with the same word.
        text, err = self.call("profile_save", id="other", name="bench  FIX", stages=["requirements"])
        self.assertTrue(err)
        self.assertIn("/do-flow bench-fix", text)
        # A new name gives a new word. The name wins over an ID.
        self.ok("profile_save", id="bfx", name="Hot fix", stages=["requirements"], replace=True)
        self.assertEqual(json.loads(self.ok("flow_get", profile="hot-fix"))["profile"], "bfx")
        self.ok("profile_save", id="firmware2", name="bfx", stages=["requirements"])
        self.assertEqual(json.loads(self.ok("flow_get", profile="bfx"))["profile"], "firmware2")
        # A ticket can start with the word.
        self.ok("ticket_start", profile="hot-fix")
        self.assertEqual(self.state()["profile"]["id"], "bfx")
        self.ok("ticket_start", profile="hot-fix")  # the same profile again: no error
        # Delete: the stages stay; the default moves; the last profile stays.
        tp.call_tool("profile_save", {"id": "bfx", "name": "Hot fix", "stages": ["requirements"],
                                      "replace": True, "make_default": True})
        self.assertIn("default profile is now", tp.profile_delete("bfx"))
        self.assertTrue(self.call("flow_get", profile="hot-fix")[1])
        self.assertIn("requirements", tp.load_flows()[0]["stages"])
        for pid in list(tp.load_flows()[0]["profiles"])[:-1]:
            tp.profile_delete(pid)
        with self.assertRaises(tp.ToolError):
            tp.profile_delete(next(iter(tp.load_flows()[0]["profiles"])))
        with self.assertRaises(tp.ToolError):
            tp.profile_delete("no-such")

    def test_create_stage_and_profile(self):
        skill = self.dir / "claude" / "skills" / "bench" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: bench-test\ndescription: x\n---\n")
        text = self.ok("stage_save", id="hil", name="Bench test", icon="chip", skill="bench-test",
                       description="Run the HIL bench.", gate=True)
        self.assertIn(str(skill), text)
        self.assertEqual(tp.load_flows()[0]["stages"]["hil"]["skill_path"], str(skill))
        _, err = self.call("stage_save", id="hil", name="Again", description="x", instructions="y")
        self.assertTrue(err)
        self.ok("stage_save", id="hil", name="Again", description="x", instructions="y", replace=True,
                gate=True, icon="chip")
        text = self.ok("profile_save", id="bench", name="Bench", stages=["requirements", "hil"],
                       make_default=True)
        self.assertIn("/do-flow bench <TICKET>", text)
        flows, _ = tp.load_flows()
        self.assertEqual(flows["default_profile"], "bench")
        self.assertEqual(flows["stages"]["hil"]["name"], "Again")
        data = json.loads(self.ok("flow_get"))
        self.assertEqual([s["id"] for s in data["stages"]], ["requirements", "hil"])
        self.assertIn("bench-test", [s["name"] for s in json.loads(self.ok("flow_list"))["skills"]])
        check = json.loads(self.ok("flow_check"))
        self.assertTrue(check["ok"], check)

    def test_save_refusals(self):
        cases = [
            ("stage_save", dict(id="Bad Id", name="x", description="x", instructions="x"), "must be an ID"),
            ("stage_save", dict(id="a", name="x", description="x", instructions="x", icon="nope"), "Unknown icon"),
            ("stage_save", dict(id="a", name="x", description="x"), "skill or instructions"),
            ("stage_save", dict(id="a", name="x" * 81, description="x", instructions="x"), "maximum is 80"),
            ("stage_save", dict(id="a", name="x", description="x", skill="s", skill_path="/no/SKILL.md"), "not a file"),
            ("profile_save", dict(id="p", name="P", stages=[]), "list of stage IDs"),
            ("profile_save", dict(id="p", name="P", stages=["ghost"]), "no stage 'ghost'"),
            ("profile_save", dict(id="firmware", name="P", stages=["plan"]), "exists"),
        ]
        for tool, args, expect in cases:
            text, err = self.call(tool, **args)
            self.assertTrue(err, (tool, args))
            self.assertIn(expect, text)

    def test_same_stage_two_times(self):
        self.ok("profile_save", id="twice", name="Twice", stages=["implement", "cheap-checks", "cheap-checks"])
        self.assertEqual(tp.load_flows()[0]["profiles"]["twice"]["stages"],
                         ["implement", "cheap-checks", "cheap-checks"])
        self.assertIn("two times", "\n".join(json.loads(self.ok("flow_check"))["warnings"]))

    def test_no_gate_warning(self):
        text = self.ok("profile_save", id="auto", name="Auto", stages=["implement"])
        self.assertIn("no stage in this profile has a human gate", text)

    def test_stage_icons_agree_with_app(self):
        js = (HERE.parent / "app" / "src" / "icon-data.js").read_text()
        block = re.search(r"STAGE_ICONS = \[(.*?)\]", js, re.S).group(1)
        self.assertEqual(tuple(re.findall(r"'([a-z-]+)'", block)), tp.STAGE_ICONS)


class QuestionTest(Base):
    def setUp(self):
        super().setUp()
        self.ok("ticket_start")

    def test_ask_and_answer(self):
        self.send({"kind": "answer", "question": "q1", "choices": ["Option B"], "text": "but keep it small"}, 1.0)
        text = self.ok("ticket_ask", question="Which option?", recommended="Option A", wait_seconds=10,
                       choices=[{"label": "Option A", "description": "safe"}, "Option B"])
        self.assertIn("Choice: Option B", text)
        self.assertIn("keep it small", text)
        q = self.state()["questions"][0]
        self.assertEqual(q["answer"]["choices"], ["Option B"])
        self.assertIsNone(self.state()["attention"])
        self.assertEqual(self.state()["status"], "active")
        self.assertFalse((self.dir / ".T-1.inbox").exists() and list((self.dir / ".T-1.inbox").iterdir()))

    def test_no_answer_then_wait(self):
        text = self.ok("ticket_ask", question="Ready?", wait_seconds=0)
        self.assertIn("No answer yet to q1", text)
        st = self.state()
        self.assertEqual(st["status"], "waiting")
        self.assertEqual(st["attention"]["kind"], "question")
        self.assertEqual(st["attention"]["question"], "q1")
        self.send({"kind": "answer", "question": "q1", "text": "yes"})
        self.assertIn("Text: yes", self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0))
        self.assertTrue(self.call("ticket_wait_answer", question_id="q9", wait_seconds=0)[1])

    def test_choices_are_checked(self):
        for args, expect in ((dict(question="x", choices=["a", "a"]), "two times"),
                             (dict(question="x", choices=["a"], recommended="b"), "recommended"),
                             (dict(question="x", choices=[str(i) for i in range(9)]), "maximum"),
                             (dict(question=""), "question")):
            text, err = self.call("ticket_ask", wait_seconds=0, **args)
            self.assertTrue(err, args)
            self.assertIn(expect, text)
        # A choice that the question does not have is ignored.
        self.ok("ticket_ask", question="Pick", choices=["a", "b"], wait_seconds=0)
        self.send({"kind": "answer", "question": "q1", "choices": ["zzz", "b", "a"]})
        self.assertIn("Choice: b.", self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0))

    def test_messages_go_with_the_next_tool_result(self):
        self.ok("ticket_step", step=1, status="active")
        self.send({"kind": "message", "text": "Use the HAL timer, not the busy loop.", "stage": 1})
        self.send({"kind": "message", "text": "   "})
        (self.dir / ".T-1.inbox" / "bad.json").write_text("{not json")
        text = self.ok("ticket_log", text="working")
        self.assertIn("MESSAGES FROM THE HUMAN", text)
        self.assertIn("HAL timer", text)
        self.assertEqual([m["text"] for m in self.state()["messages"]], ["Use the HAL timer, not the busy loop."])
        self.assertNotIn("MESSAGES", self.ok("ticket_log", text="again"))
        self.assertEqual(list((self.dir / ".T-1.inbox").iterdir()), [])
        self.assertIn("No new messages", self.ok("ticket_messages"))
        # An answer to a question that is not open is a message.
        self.send({"kind": "answer", "question": "q7", "text": "late answer"})
        self.assertIn("late answer", self.ok("ticket_messages"))

    def test_gate_is_a_question(self):
        gate = next(s["n"] for s in self.state()["steps"] if s["gate"])
        self.reach(gate)
        text = self.ok("ticket_step", step=gate, status="waiting", note="Approve the plan?")
        self.assertIn("ticket_wait_answer", text)
        q = self.state()["questions"][-1]
        self.assertTrue(q["gate"])
        self.assertEqual([c["label"] for c in q["choices"]], ["Approve", "Request changes"])
        self.send({"kind": "answer", "question": q["id"], "choices": ["Approve"]})
        self.assertIn("Choice: Approve", self.ok("ticket_wait_answer", question_id=q["id"], wait_seconds=0))
        self.assertEqual(self.state()["status"], "active")
        self.ok("ticket_step", step=gate, status="done")
        self.assertTrue(all(x["answer"] for x in self.state()["questions"]))

    def test_claude_cannot_pass_a_gate_alone(self):
        gate = next(s["n"] for s in self.state()["steps"] if s["gate"])
        self.reach(gate)
        # No skip: a later step needs the gate done.
        text, err = self.call("ticket_step", step=gate + 1, status="active")
        self.assertTrue(err)
        self.assertIn("not approved", text)
        self.ok("ticket_step", step=gate, status="waiting", note="Approve the plan?")
        # While the gate waits: no other step, no done, no new question, no reset.
        for tool, args in (("ticket_step", dict(step=1, status="active")),
                           ("ticket_step", dict(step=gate, status="done")),
                           ("ticket_step", dict(step=gate + 1, status="active")),
                           ("ticket_ask", dict(question="Other?", wait_seconds=0)),
                           ("ticket_start", dict(reset=True))):
            text, err = self.call(tool, **args)
            self.assertTrue(err, (tool, args, text))
            self.assertIn("waits for the human", text)
        # Asking again for the same gate is permitted.
        self.ok("ticket_step", step=gate, status="waiting", note="Approve the new plan?")
        q = self.state()["questions"][-1]
        # "Request changes": the step cannot be done. Claude does the changes and asks again.
        self.send({"kind": "answer", "question": q["id"], "choices": ["Request changes"], "text": "split the module"})
        text, err = self.call("ticket_step", step=gate, status="done")
        self.assertTrue(err)
        self.assertIn("split the module", text)
        self.ok("ticket_step", step=gate, status="active")
        self.approve(gate)
        self.ok("ticket_step", step=gate, status="done")
        self.ok("ticket_step", step=gate + 1, status="active")

    def test_a_refused_step_keeps_the_answer(self):
        gate = next(s["n"] for s in self.state()["steps"] if s["gate"])
        self.reach(gate)
        self.ok("ticket_step", step=gate, status="waiting")
        self.send({"kind": "message", "text": "look at the DMA too"})
        text, err = self.call("ticket_step", step=1, status="active")
        self.assertTrue(err)
        self.assertIn("look at the DMA too", text)
        self.assertEqual([m["text"] for m in self.state()["messages"]], ["look at the DMA too"])

    def test_new_question_closes_the_old_one(self):
        self.ok("ticket_ask", question="First?", wait_seconds=0)
        self.ok("ticket_ask", question="Second?", wait_seconds=0)
        qs = self.state()["questions"]
        self.assertTrue(qs[0]["answer"]["skipped"])
        self.assertIsNone(qs[1]["answer"])


class HookTest(Base):
    def setUp(self):
        super().setUp()
        self.ok("ticket_start")

    def hook(self, tool=None, prompt=None, session="sess-1", **tool_input):
        if prompt is not None:
            data = {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": prompt}
        else:
            data = {"hook_event_name": "PreToolUse", "session_id": session, "tool_name": tool,
                    "tool_input": tool_input}
        out = tp.hook_decision(data)
        if not out:
            return out
        spec = json.loads(out)["hookSpecificOutput"]
        return spec if prompt is None else spec["additionalContext"]

    def denied(self, tool, **kw):
        out = self.hook(tool, **kw)
        return bool(out) and out["permissionDecision"] == "deny"

    def test_blocks_changes_only_while_the_human_must_answer(self):
        # The session is linked to the ticket by its ticket tool calls.
        self.assertFalse(self.denied("mcp__flow__ticket_step", ticket_id="T-1"))
        self.assertEqual(tp.session_ticket("sess-1"), "T-1")
        self.assertIn("no stage of ticket T-1 is active", self.hook("Edit")["permissionDecisionReason"])
        self.ok("ticket_step", step=1, status="active")
        self.assertFalse(self.denied("Edit", file_path="/x"))
        self.ok("ticket_ask", question="Which UART?", wait_seconds=0)
        for tool in ("Edit", "Write", "Bash", "MultiEdit", "NotebookEdit", "Agent", "Task", "mcp__jira__create_issue"):
            self.assertTrue(self.denied(tool), tool)
        out = self.hook("Bash", command="make")
        self.assertIn("q1", out["permissionDecisionReason"])
        self.assertIn("ticket_wait_answer", out["permissionDecisionReason"])
        for tool in ("Read", "Grep", "Glob", "WebSearch", "TodoWrite", "AskUserQuestion",
                     "mcp__flow__ticket_wait_answer",
                     "mcp__plugin_tp_flow__ticket_messages"):
            self.assertFalse(self.denied(tool), tool)
        # Another session (no ticket) is not affected.
        self.assertFalse(self.denied("Edit", session="other"))
        # The human answered in the app: still refused until Claude reads the answer.
        self.send({"kind": "answer", "question": "q1", "text": "UART2"})
        self.assertIn("answered", self.hook("Edit")["permissionDecisionReason"])
        self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0)
        self.assertFalse(self.denied("Edit"))

    def test_a_chat_reply_is_the_answer(self):
        self.hook("mcp__flow__ticket_step", ticket_id="T-1")
        gate = next(s["n"] for s in self.state()["steps"] if s["gate"])
        for n in range(1, gate):
            self.ok("ticket_step", step=n, status="active")
            self.ok("ticket_step", step=n, status="done")
        self.ok("ticket_step", step=gate, status="waiting", note="Approve the plan?")
        self.assertTrue(self.denied("Edit"))
        self.assertEqual(self.hook(prompt="/compact"), "")  # a command is not an answer
        out = self.hook(prompt="approve.")
        self.assertIn("saved as the answer", out)
        self.assertIn("Choice: Approve", self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0))
        self.assertEqual(self.state()["questions"][-1]["answer"]["via"], "chat")
        self.ok("ticket_step", step=gate, status="done")
        self.assertTrue(self.denied("Edit"))  # between two stages
        self.ok("ticket_step", step=gate + 1, status="active")
        self.assertFalse(self.denied("Edit"))
        self.assertEqual(self.hook(prompt="thanks"), "")  # no open question: nothing to do

    def post_ask(self, tool_input, tool_response=None, session="sess-1"):
        out = tp.hook_decision({"hook_event_name": "PostToolUse", "session_id": session,
                                "tool_name": "AskUserQuestion", "tool_input": tool_input,
                                "tool_response": tool_response})
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def gate(self):
        self.hook("mcp__flow__ticket_step", ticket_id="T-1")
        gate = next(s["n"] for s in self.state()["steps"] if s["gate"])
        for n in range(1, gate):
            self.ok("ticket_step", step=n, status="active")
            self.ok("ticket_step", step=n, status="done")
        return gate, self.ok("ticket_step", step=gate, status="waiting", note="Approve the plan?")

    def test_the_gate_is_answered_in_the_native_question(self):
        gate, text = self.gate()
        # The result tells Claude to ask in T3 Code / Orca, not in an app.
        self.assertIn("AskUserQuestion", text)
        self.assertIn("'Approve', 'Request changes'", text)
        self.assertNotIn("app", text.replace("Approve", ""))
        q = self.state()["questions"][-1]
        # Claude must not answer its own question.
        out = self.hook("AskUserQuestion", questions=[{"question": q["text"]}], answers={q["text"]: "Approve"})
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertFalse(self.denied("AskUserQuestion", questions=[{"question": q["text"]}]))
        # The human clicks in the T3 / Orca question UI: the hook saves it.
        ctx = self.post_ask({"questions": [{"question": q["text"], "options": [{"label": "Approve"}]}],
                             "answers": {q["text"]: "Approve"}})
        self.assertIn("ticket_wait_answer", ctx)
        self.assertIn("Choice: Approve", self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0))
        self.assertEqual(self.state()["questions"][-1]["answer"]["via"], "ask")
        self.ok("ticket_step", step=gate, status="done")
        # No open question: the hook does nothing.
        self.assertEqual(self.post_ask({"questions": [{"question": "x"}], "answers": {"x": "y"}}), "")

    def test_native_answer_forms(self):
        self.hook("mcp__flow__ticket_step", ticket_id="T-1")
        self.ok("ticket_step", step=1, status="active")
        text = self.ok("ticket_ask", question="Which UARTs?", choices=["UART1", "UART2", "UART3"], multi=True)
        self.assertIn("AskUserQuestion", text)
        self.assertIn("No answer yet to q1", text)
        # Another session has no ticket: nothing is saved.
        self.assertEqual(self.post_ask({"answers": {"Which UARTs?": "UART1"}}, session="other"), "")
        # The answers only in the tool result text; several choices.
        self.assertTrue(self.post_ask({"questions": [{"question": "Which UARTs?"}]},
                                      'User has answered your questions: "Which UARTs?"="uart1, UART3". '
                                      "You can now continue with the user's answers in mind."))
        self.assertIn("Choice: UART1, UART3", self.ok("ticket_wait_answer", question_id="q1", wait_seconds=0))
        # Own text ("Other") and notes become the text of the answer.
        self.ok("ticket_ask", question="Baud rate?", choices=["9600", "115200"])
        self.assertTrue(self.post_ask({"questions": [{"question": "A different text"}],
                                       "annotations": {"A different text": {"notes": "test on the bench"}}},
                                      {"answers": {"A different text": "230400"}}))
        out = self.ok("ticket_wait_answer", question_id="q2", wait_seconds=0)
        self.assertIn("230400", out)
        self.assertIn("test on the bench", out)

    def test_stages_go_in_order(self):
        self.hook("mcp__flow__ticket_start", ticket_id="T-1")
        text, err = self.call("ticket_step", step=2, status="active")
        self.assertTrue(err)
        self.assertIn("Step 1 (Requirements) is not done", text)
        self.assertIn("not started", self.call("ticket_step", step=1, status="done")[0])
        self.ok("ticket_step", step=1, status="active")
        # The next stage does not start while the current one is active.
        self.assertTrue(self.call("ticket_step", step=2, status="active")[1])
        self.ok("ticket_step", step=1, status="done")
        self.assertIn("step 2 (Ticket) and status 'active'", self.hook("Write")["permissionDecisionReason"])
        self.ok("ticket_step", step=2, status="active")
        self.assertFalse(self.denied("Write"))
        # A failed stage must run again and become done before the next one.
        self.ok("ticket_step", step=2, status="failed")
        self.assertTrue(self.call("ticket_step", step=3, status="active")[1])
        self.assertTrue(self.call("ticket_finish", summary="x")[1])
        self.ok("ticket_step", step=2, status="active")
        self.ok("ticket_step", step=2, status="done")
        # Going back is permitted: the later stages are pending again.
        self.ok("ticket_step", step=1, status="active")
        self.assertEqual(self.state()["steps"][1]["status"], "pending")
        # After the hand over the hook does nothing.
        self.reach(len(self.state()["steps"]) + 1)
        self.ok("ticket_finish", summary="all done")
        self.assertFalse(self.denied("Write"))

    def test_bad_input_lets_the_call_go_on(self):
        for data in ({}, {"hook_event_name": "PreToolUse", "session_id": "../x", "tool_name": "Edit"},
                     {"hook_event_name": "PreToolUse", "session_id": "s", "tool_name": "mcp__flow__x",
                      "tool_input": {"ticket_id": "../../etc"}}):
            self.assertEqual(tp.hook_decision(data), "")
        self.assertFalse((self.dir / ".sessions" / "s").exists())
        proc = subprocess.run([sys.executable, tp.__file__, "hook"], input="{not json",
                              capture_output=True, text=True, env=os.environ)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")

    def test_install_and_remove_in_settings(self):
        path = self.dir / "claude" / "settings.json"
        path.parent.mkdir(parents=True)
        mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-check"}]}
        path.write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": [mine]}}))
        tp.set_hooks(path, True)
        tp.set_hooks(path, True)  # two times: one entry only
        data = json.loads(path.read_text())
        self.assertEqual(data["model"], "x")
        pre = data["hooks"]["PreToolUse"]
        self.assertEqual(pre[0], mine)
        self.assertEqual(len(pre), 2)
        self.assertTrue(tp.is_our_hook(pre[1]["hooks"][0]["command"]))
        self.assertEqual(pre[1]["hooks"][0]["command"], tp.hook_command())
        self.assertEqual(len(data["hooks"]["UserPromptSubmit"]), 1)
        self.assertEqual(data["hooks"]["PostToolUse"][0]["matcher"], "AskUserQuestion")
        self.assertTrue((path.parent / "settings.json.before-ticket-progress").exists())
        tp.set_hooks(path, False)
        self.assertEqual(json.loads(path.read_text()), {"model": "x", "hooks": {"PreToolUse": [mine]}})
        path.write_text("{bad")
        with self.assertRaises(SystemExit):
            tp.set_hooks(path, True)
        self.assertEqual(path.read_text(), "{bad")


class LockTest(Base):
    def setUp(self):
        super().setUp()
        self.repo = self.dir / "project"
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "tests" / "test_uart.c").write_text("void test_a(void) { TEST_ASSERT(0); }\n")
        (self.repo / "src.c").write_text("int x;\n")
        # The "test command": it passes when the product code has the fix.
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "test-command").write_text("# the tests\ngrep -q FIXED src.c\n")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.ok("ticket_start")
        self.hook = HookTest.hook.__get__(self)

    def test_run_tests_uses_the_repo_command(self):
        self.ok("ticket_step", step=1, status="active")
        text, err = self.call("ticket_run_tests", command="true")
        self.assertTrue(err)
        self.assertIn("grep -q FIXED src.c", text)
        (self.repo / ".claude" / "test-command").unlink()
        self.assertIn("PASSED", self.ok("ticket_run_tests", command="true"))
        self.assertIn("the human must check", self.ok("ticket_run_tests", command="true"))
        self.assertIn("TIMEOUT", self.ok("ticket_run_tests", command="sleep 5", timeout_seconds=1))

    def test_verify_stage_needs_a_passing_server_run(self):
        self.ok("profile_save", id="tdd", name="TDD", stages=["lock-test", "implement-to-tests", "verify-tests"])
        self.ok("ticket_start", profile="tdd", reset=True)
        self.ok("ticket_step", step=1, status="active")
        self.ok("ticket_run_tests")
        self.ok("ticket_lock_tests", files=["tests/test_uart.c"])
        self.ok("ticket_step", step=1, status="done")
        self.ok("ticket_step", step=2, status="active")
        self.ok("ticket_step", step=2, status="done")  # Claude says it passes; it does not
        self.ok("ticket_step", step=3, status="active")
        self.assertIn("ran the tests in this stage", self.call("ticket_step", step=3, status="done")[0])
        self.ok("ticket_run_tests")
        self.assertIn("last test run failed", self.call("ticket_step", step=3, status="done")[0])
        # Back to Implement, fix the product code, then verify again.
        self.ok("ticket_step", step=2, status="active")
        (self.repo / "src.c").write_text("int x; /* FIXED */\n")
        self.ok("ticket_step", step=2, status="done")
        self.ok("ticket_step", step=3, status="active")
        self.assertIn("PASSED", self.ok("ticket_run_tests"))
        # A change after the passing run: run again.
        (self.repo / "src.c").write_text("int x; /* FIXED */ int y;\n")
        self.assertIn("changed after the passing", self.call("ticket_step", step=3, status="done")[0])
        self.ok("ticket_run_tests")
        self.ok("ticket_step", step=3, status="done")

    def deny(self, tool, **kw):
        out = self.hook(tool, **kw)
        return bool(out) and out["permissionDecision"] == "deny"

    def test_locked_tests_cannot_change(self):
        self.hook("mcp__flow__ticket_step", ticket_id="T-1")
        text, err = self.call("ticket_lock_tests", files=["tests/test_uart.c"])
        self.assertTrue(err)  # no active stage
        self.ok("ticket_step", step=1, status="active")
        for bad in (["../outside.c"], ["tests/nope.c"], []):
            self.assertTrue(self.call("ticket_lock_tests", files=bad)[1], bad)
        # No lock without a failing server run.
        self.assertIn("must fail before the lock", self.call("ticket_lock_tests", files=["tests/test_uart.c"])[0])
        self.assertIn("FAILED: exit code 1", self.ok("ticket_run_tests"))
        self.ok("ticket_lock_tests", files=[str(self.repo / "tests" / "test_uart.c")])
        self.assertEqual(self.state()["locked_tests"]["command"], "grep -q FIXED src.c")
        self.assertEqual(list(self.state()["locked_tests"]["files"]), ["tests/test_uart.c"])
        test_file = self.repo / "tests" / "test_uart.c"
        # In the lock stage the test can still change.
        self.assertFalse(self.deny("Edit", file_path=str(test_file)))
        self.ok("ticket_step", step=1, status="done")
        self.ok("ticket_step", step=2, status="active")
        # Later: the hook refuses edits to the locked file, not to other files.
        self.assertTrue(self.deny("Edit", file_path=str(test_file)))
        self.assertTrue(self.deny("Write", file_path="tests/test_uart.c"))
        self.assertFalse(self.deny("Edit", file_path=str(self.repo / "src.c")))
        # A change with Bash: the server refuses to pass the stage.
        original = test_file.read_text()
        test_file.write_text("void test_a(void) { TEST_ASSERT(1); }\n")
        text, err = self.call("ticket_step", step=2, status="done")
        self.assertTrue(err)
        self.assertIn("locked test files changed: tests/test_uart.c", text)
        test_file.write_text(original)
        self.ok("ticket_step", step=2, status="done")
        # Going back to the lock stage removes the lock.
        self.ok("ticket_step", step=1, status="active")
        self.assertIsNone(self.state()["locked_tests"])


class PlatformTest(Base):
    """The parts that differ on Windows. The Windows CI job runs them on a real Windows."""

    def test_file_lock_lets_one_writer_in_at_a_time(self):
        lock = self.dir / ".x.lock"
        inside, overlap = [], []

        def work():
            for _ in range(20):
                with tp.file_lock(lock):
                    inside.append(1)
                    if len(inside) > 1:
                        overlap.append(1)
                    time.sleep(0.001)
                    inside.pop()
        threads = [threading.Thread(target=work) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(overlap, [])

    def test_bash_from_the_environment(self):
        fake = self.dir / "bash.exe"
        fake.write_text("")
        old = os.environ.get("TICKET_PROGRESS_BASH")
        try:
            os.environ["TICKET_PROGRESS_BASH"] = str(fake)
            self.assertEqual(tp.find_bash(), str(fake))
            os.environ["TICKET_PROGRESS_BASH"] = str(self.dir / "missing.exe")
            with self.assertRaises(tp.ToolError):
                tp.find_bash()
        finally:
            if old is None:
                os.environ.pop("TICKET_PROGRESS_BASH", None)
            else:
                os.environ["TICKET_PROGRESS_BASH"] = old

    @unittest.skipUnless(tp.IS_WINDOWS, "Windows only")
    def test_windows_finds_git_bash_not_wsl(self):
        bash = tp.find_bash()
        self.assertTrue(Path(bash).is_file(), bash)
        self.assertFalse(tp.is_wsl_bash(Path(bash)), bash)
        r = subprocess.run([bash, "-c", "echo $((40+2))"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "42")

    @unittest.skipUnless(tp.IS_WINDOWS, "Windows only")
    def test_windows_folders(self):
        os.environ.pop("TICKET_PROGRESS_DIR")
        try:
            self.assertEqual(tp.state_dir(), Path(os.environ["LOCALAPPDATA"]) / "ticket-progress" / "state")
            self.assertEqual(tp.config_dir(), Path(os.environ["APPDATA"]) / "ticket-progress")
        finally:
            os.environ["TICKET_PROGRESS_DIR"] = str(self.dir)

    @unittest.skipUnless(tp.IS_WINDOWS, "Windows only")
    def test_windows_replace_waits_for_a_reader(self):
        target = self.dir / "t.json"
        target.write_text("old")
        reader = open(target)

        def close_later():
            time.sleep(0.2)
            reader.close()
        threading.Thread(target=close_later).start()
        tmp = self.dir / "t.tmp"
        tmp.write_text("new")
        tp.replace_file(tmp, target)
        self.assertEqual(target.read_text(), "new")

    def test_hook_command_is_found_again(self):
        cmd = tp.hook_command()
        self.assertTrue(tp.is_our_hook(cmd), cmd)
        self.assertTrue(tp.is_our_hook("python3 /a/ticket_progress_mcp.py hook"))
        self.assertTrue(tp.is_our_hook('"C:/Py/python.exe" "C:/x/ticket_progress_mcp.py" hook'))
        self.assertFalse(tp.is_our_hook("python3 /a/other.py hook"))
        self.assertTrue(tp.is_our_hook('"C:/Users/a/AppData/Local/Programs/Flow/server/flow-server.exe" hook'))
        self.assertFalse(tp.is_our_hook('"C:/x/flow-server.exe" api'))
        if tp.IS_WINDOWS:
            self.assertNotIn("\\", cmd)
            self.assertTrue(cmd.startswith('"'))

    @unittest.skipIf(tp.IS_WINDOWS, "the fake claude is a shell script")
    def test_setup_and_unsetup(self):
        # A fake "claude" on the PATH that logs its arguments.
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        log = self.dir / "claude.log"
        fake = bin_dir / "claude"
        fake.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
        fake.chmod(0o755)
        settings = self.dir / "claude" / "settings.json"
        old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{old_path}"
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(tp.main(["x", "setup"]), 0)
            self.assertIn('Registered the MCP server "flow"', out.getvalue())
            lines = log.read_text().splitlines()
            self.assertEqual(lines[:2], ["mcp remove --scope user ticket-progress", "mcp remove --scope user flow"])
            self.assertTrue(lines[2].startswith("mcp add --scope user flow -- python3 "), lines[2])
            self.assertTrue(lines[2].endswith("ticket_progress_mcp.py"), lines[2])
            hooks = json.loads(settings.read_text())["hooks"]
            self.assertTrue(any(tp.is_our_hook(h["command"]) for g in hooks["PreToolUse"] for h in g["hooks"]))
            self.assertTrue((tp.flows_dir() / "profiles").is_dir())
            log.unlink()
            with contextlib.redirect_stdout(io.StringIO()):
                tp.main(["x", "unsetup"])
            self.assertEqual(log.read_text().splitlines(),
                             ["mcp remove --scope user ticket-progress", "mcp remove --scope user flow"])
            self.assertNotIn("ticket_progress_mcp.py", settings.read_text())
            self.assertTrue((tp.flows_dir() / "profiles").is_dir())  # the flows stay
            # No claude on the PATH: the command to run later.
            os.environ["PATH"] = str(self.dir / "nothing")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                tp.main(["x", "setup", "--no-hook"])
            self.assertIn("claude mcp add --scope user flow -- python3", out.getvalue())
            self.assertIn("No gate hook", out.getvalue())
        finally:
            os.environ["PATH"] = old_path

    def test_install_hook_replaces_an_old_entry(self):
        settings = self.dir / "claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        old = {"type": "command", "command": "python3 /old/ticket_progress_mcp.py hook"}
        settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [old]}]}}))
        tp.set_hooks(settings, True)
        data = json.loads(settings.read_text())
        cmds = [h["command"] for g in data["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertEqual(cmds, [tp.hook_command()])
        tp.set_hooks(settings, False)
        self.assertNotIn("hooks", json.loads(settings.read_text()))

    def test_hook_reads_and_writes_utf8(self):
        self.ok("ticket_start")
        self.ok("ticket_step", step=1, status="active")
        self.ok("ticket_ask", question="Which UART?", wait_seconds=0)
        tp.remember_session("sess-u", "T-1")
        data = {"hook_event_name": "UserPromptSubmit", "session_id": "sess-u", "prompt": "UART2 – über ✓ שלום"}
        env = {**os.environ, "PYTHONIOENCODING": ""}
        env.pop("PYTHONIOENCODING")
        proc = subprocess.run([sys.executable, tp.__file__, "hook"], input=json.dumps(data, ensure_ascii=False).encode(),
                              capture_output=True, env=env, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"q1", proc.stdout)
        text, _ = self.call("ticket_wait_answer", question_id="q1", wait_seconds=0)
        self.assertIn("UART2 – über ✓ שלום", text)

    def test_run_tests_timeout_stops_the_children(self):
        self.ok("ticket_start")
        self.ok("ticket_step", step=1, status="active")
        self.passing_repo()
        repo = Path(self.state()["project_dir"])
        (repo / ".claude" / "test-command").unlink()
        marker = repo / "late.txt"
        start = time.monotonic()
        text = self.ok("ticket_run_tests", command="(sleep 3; echo late > late.txt) & sleep 30",
                       timeout_seconds=1)
        self.assertIn("TIMEOUT", text)
        self.assertLess(time.monotonic() - start, 20)
        time.sleep(3.5)
        self.assertFalse(marker.exists(), "a child of the test command still runs after the timeout")


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        self.server = tp.make_api_server(0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()
        self.token = tp.api_token()
        self.ok("ticket_start")

    def tearDown(self):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def req(self, path, body=None, token=True, headers=None, method=None):
        import urllib.error
        import urllib.request
        h = {"Authorization": f"Bearer {self.token}"} if token else {}
        h.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw and "json" in resp.headers.get("Content-Type", "") else raw), resp.headers
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw[:1] == b"{" else raw), e.headers

    def test_token_file(self):
        self.assertGreaterEqual(len(self.token), 32)
        self.assertEqual(tp.api_token(), self.token)
        if not tp.IS_WINDOWS:
            self.assertEqual(tp.api_token_path().stat().st_mode & 0o777, 0o600)

    def test_api_needs_the_token(self):
        self.assertEqual(self.req("/api/tickets", token=False)[0], 401)
        self.assertEqual(self.req("/api/tickets", headers={"Authorization": "Bearer nope"})[0], 401)
        code, data, _ = self.req("/api/tickets")
        self.assertEqual(code, 200)
        self.assertEqual([t["id"] for t in data["tickets"]], ["T-1"])

    def test_no_web_page(self):
        self.assertEqual(self.req("/", token=False)[0], 401)
        self.assertEqual(self.req("/")[0], 404)

    def test_refuses_other_hosts_and_browser_pages(self):
        # DNS rebinding: the browser sends the name of the other site as Host.
        self.assertEqual(self.req("/api/tickets", headers={"Host": "evil.example:80"})[0], 403)
        # A browser page of any site sends an Origin. The app sends none.
        self.assertEqual(self.req("/api/tickets", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("/api/tickets", headers={"Origin": "http://127.0.0.1:47120"})[0], 403)
        code, _, headers = self.req("/api/tickets")
        self.assertEqual(code, 200)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        # Through an SSH tunnel the port is a different one: the name is what counts.
        self.assertEqual(self.req("/api/tickets", headers={"Host": "localhost:51234"})[0], 200)
        self.assertEqual(self.req("/api/tickets", method="OPTIONS", token=False,
                                  headers={"Origin": "https://evil.example"})[0], 403)

    def test_api_is_read_only(self):
        # The human decides in T3 Code or Orca, never in the app.
        self.ok("ticket_step", step=1, status="active")
        self.ok("ticket_ask", question="Which UART?", choices=["UART1", "UART2"])
        code, data, _ = self.req("/api/tickets/T-1")
        self.assertEqual(code, 200)
        self.assertEqual(data["ticket"]["questions"][-1]["id"], "q1")
        for path, body in (("/api/tickets/T-1/answer", {"question": "q1", "choices": ["UART2"]}),
                           ("/api/tickets/T-1/message", {"text": "use DMA"})):
            self.assertEqual(self.req(path, body)[0], 405)
            self.assertEqual(self.req(path, body, method="PUT")[0], 405)
        self.assertEqual(self.req("/api/tickets/T-1/answer", {"x": 1}, token=False)[0], 401)
        self.assertFalse(list(self.dir.glob(".T-1.inbox/*.json")))
        self.assertIsNone(self.state()["questions"][-1].get("answer"))

    def test_summary_has_the_t3_thread(self):
        self.assertIsNone(self.req("/api/tickets")[1]["tickets"][0]["t3"])
        t = self.state()
        t["t3"] = {"thread_id": "th-1", "environment_id": "env-1", "scheme": "t3code"}
        (self.dir / "T-1.json").write_text(json.dumps(t))
        self.assertEqual(self.req("/api/tickets")[1]["tickets"][0]["t3"],
                         {"thread_id": "th-1", "environment_id": "env-1", "scheme": "t3code"})

    def test_events_tell_about_a_change(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/events", headers={"Authorization": f"Bearer {self.token}"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.readline(), b"event: changed\n")  # the first state
        resp.readline(), resp.readline()
        self.ok("ticket_step", step=1, status="active")
        self.assertEqual(resp.readline(), b"event: changed\n")
        conn.close()
