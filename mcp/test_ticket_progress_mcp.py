"""Tests for the Ticket Progress MCP server. Run: python3 -m unittest discover mcp"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ticket_progress_mcp as tp  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._old = os.environ.get("TICKET_PROGRESS_DIR")
        os.environ["TICKET_PROGRESS_DIR"] = str(self.dir)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TICKET_PROGRESS_DIR", None)
        else:
            os.environ["TICKET_PROGRESS_DIR"] = self._old
        self._tmp.cleanup()

    def call(self, name, **args):
        text, is_error = tp.call_tool(name, {"ticket_id": "T-1", **args})
        return text, is_error

    def ok(self, name, **args):
        text, is_error = self.call(name, **args)
        self.assertFalse(is_error, text)
        return text

    def state(self):
        return json.loads((self.dir / "T-1.json").read_text())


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
        for n in range(1, 9):
            self.ok("ticket_step", step=n, status="active")
            self.ok("ticket_step", step=n, status="done")
        text = self.ok("ticket_step", step=5, status="active", note="CI fix")
        self.assertIn("6, 7, 8", text)
        s = self.state()
        self.assertEqual([x["status"] for x in s["steps"]][:9],
                         ["done"] * 4 + ["active", "pending", "pending", "pending", "pending"])
        self.assertEqual(s["steps"][4]["runs"], 2)
        self.assertEqual(s["current_step"], 5)

    def test_gate_waiting_and_approval(self):
        self.ok("ticket_start")
        _, is_error = self.call("ticket_step", step=4, status="waiting")
        self.assertTrue(is_error)
        self.ok("ticket_step", step=3, status="waiting", note="approve the plan")
        s = self.state()
        self.assertEqual(s["status"], "waiting")
        self.assertEqual(s["attention"]["kind"], "gate")
        self.ok("ticket_step", step=3, status="done")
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
        self.ok("ticket_step", step=4, status="active")
        self.assertEqual(self.state()["status"], "active")

    def test_criteria_and_finish(self):
        self.ok("ticket_start")
        self.ok("ticket_criteria", criteria=[{"text": "a", "status": "done", "where": "x.c:1"},
                                             {"text": "b"}])
        s = self.state()
        self.assertEqual([c["status"] for c in s["criteria"]], ["done", "open"])
        _, is_error = self.call("ticket_criteria", criteria=[{"text": "a", "status": "bad"}])
        self.assertTrue(is_error)
        text = self.ok("ticket_finish", summary="done")
        self.assertIn("not done", text)
        s = self.state()
        self.assertEqual(s["status"], "done")
        # Work after the hand over opens the ticket again.
        self.ok("ticket_step", step=8, status="active")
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
        self.assertIn("T-1: 0/10", text)
        self.assertEqual(json.loads(self.ok("ticket_get"))["title"], "t")

    def test_demo(self):
        tp.demo("DEMO-1")
        s = json.loads((self.dir / "DEMO-1.json").read_text())
        self.assertEqual(s["current_step"], 9)
        self.assertEqual(s["status"], "active")
        self.assertEqual([f.name for f in self.dir.iterdir() if f.name.startswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
