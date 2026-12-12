"""Tests for the tray app. Run: python -m unittest discover -s tray
The Qt test runs with QT_QPA_PLATFORM=offscreen (no screen needed)."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MCP = HERE.parent / "mcp" / "ticket_progress_mcp.py"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(MCP.parent))

import tray_core as core  # noqa: E402
import ticket_progress_mcp as tp  # noqa: E402

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._old = {k: os.environ.get(k) for k in ("TICKET_PROGRESS_DIR", "TICKET_PROGRESS_FLOWS_DIR",
                                                    "TICKET_PROGRESS_HOSTS", "CLAUDE_PROJECT_DIR")}
        os.environ["TICKET_PROGRESS_DIR"] = str(self.dir / "state")
        os.environ["TICKET_PROGRESS_FLOWS_DIR"] = str(self.dir / "flows")
        os.environ["TICKET_PROGRESS_HOSTS"] = str(self.dir / "hosts.json")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.dir / "project")

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def call(self, tool, **args):
        text, err = tp.call_tool(tool, {"ticket_id": "T-1", **args})
        self.assertFalse(err, text)
        return text


class CoreTest(Env):
    def test_hosts_default_and_save(self):
        self.assertEqual(core.load_hosts(), core.default_hosts())
        core.save_hosts([{"name": "This PC", "kind": "local"},
                         {"name": "lab", "kind": "ssh", "target": "me@lab-pc", "port": 47121},
                         {"name": "bad", "kind": "ssh", "target": "-oProxyCommand=evil"},
                         {"name": "bad2", "kind": "ftp"}])
        hosts = core.load_hosts()
        self.assertEqual([h["name"] for h in hosts], ["This PC", "lab"])
        self.assertEqual(hosts[1]["python"], "python3")
        self.assertEqual(hosts[1]["port"], 47121)

    def test_broken_hosts_file_gives_the_default(self):
        Path(os.environ["TICKET_PROGRESS_HOSTS"]).write_text("{not json")
        self.assertEqual(core.load_hosts(), core.default_hosts())

    def test_ssh_commands(self):
        h = core.clean_host({"name": "lab", "kind": "ssh", "target": "me@lab-pc"})
        tunnel = core.ssh_tunnel_command(h, 50001)
        self.assertIn("-N", tunnel)
        self.assertIn("127.0.0.1:50001:127.0.0.1:47120", tunnel)
        self.assertIn("BatchMode=yes", tunnel)
        self.assertIn("ExitOnForwardFailure=yes", tunnel)
        self.assertEqual(tunnel[-2:], ["--", "me@lab-pc"])  # "--": the target is never an option
        token = core.ssh_token_command(h)
        self.assertEqual(token[-1], "python3 ~/.local/share/ticket-progress/ticket_progress_mcp.py token")

    def test_waiting_and_notification(self):
        a = [{"id": "A-1", "question": {"id": "q1", "text": "Approve the plan?", "gate": True}},
             {"id": "A-2", "question": None}]
        before = core.waiting_items("lab", a)
        self.assertEqual(list(before), [("lab", "A-1", "q1")])
        b = [{"id": "A-1", "question": {"id": "q2", "text": "Which UART?", "gate": False}},
             {"id": "A-2", "question": {"id": "q1", "text": "x"}}]
        now = core.waiting_items("lab", b)
        self.assertEqual(sorted(core.new_waiting(before, now)), [("lab", "A-1", "q2"), ("lab", "A-2", "q1")])
        title, body = core.notification_text("lab", a[0])
        self.assertEqual(title, "A-1 on lab: Gate waits for you")
        self.assertEqual(body, "Approve the plan?\nAnswer in T3 Code or Orca.")
        a[0]["t3"] = {"thread_id": "th-1", "environment_id": "env-1", "scheme": "t3code"}
        self.assertIn("Click to answer in T3 Code.", core.notification_text("lab", a[0])[1])

    def test_t3_link(self):
        self.assertEqual(core.t3_link({"thread_id": "thread:p1:6b1e", "environment_id": "env 1"}),
                         "t3code://threads/env%201/thread%3Ap1%3A6b1e")
        self.assertEqual(core.t3_link({"thread_id": "t", "environment_id": "e", "scheme": "t3code-dev"}),
                         "t3code-dev://threads/e/t")
        # Only the known schemes; no link without both IDs; no control characters.
        self.assertEqual(core.t3_link({"thread_id": "t", "environment_id": "e", "scheme": "javascript"}),
                         "t3code://threads/e/t")
        for bad in (None, "x", {}, {"thread_id": "t"}, {"thread_id": "t\n", "environment_id": "e"},
                    {"thread_id": 5, "environment_id": "e"}):
            self.assertEqual(core.t3_link(bad), "", bad)
        t3 = {"thread_id": "t", "environment_id": "e", "web_origin": "https://t3.example:3773"}
        self.assertEqual(core.t3_web_link(t3), "https://t3.example:3773/e/t")
        self.assertEqual(core.t3_web_link({**t3, "web_origin": "javascript:alert(1)"}), "")

    def test_client_cannot_send(self):
        self.assertFalse(hasattr(core.ApiClient, "post"))

    def test_api_client_against_the_server(self):
        self.call("ticket_start")
        server = tp.make_api_server(0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        try:
            port = server.server_address[1]
            c = core.ApiClient(port, tp.api_token())
            self.assertTrue(c.alive())
            self.assertTrue(core.ApiClient(port, "wrong").alive())  # the service is there
            with self.assertRaises(core.ApiError) as e:
                core.ApiClient(port, "wrong").get("/api/tickets")
            self.assertEqual(e.exception.status, 401)
            self.assertEqual([t["id"] for t in c.get("/api/tickets")["tickets"]], ["T-1"])
            events = c.events()
            self.assertEqual(next(events), "changed")
            self.call("ticket_step", step=1, status="active")
            self.assertEqual(next(events), "changed")
            events.close()
            self.assertFalse(core.ApiClient(core.free_port(), "x").alive())
        finally:
            server.stopping = True
            server.shutdown()
            server.server_close()


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class QtAppTest(Env):
    def close_app(self, app):
        app.shutdown()
        QApplication.instance().processEvents()
        self.kept.append(app)  # keep the Python object: a late signal must find a live receiver

    kept: list = []

    def wait_for(self, cond, timeout=15):
        app = QApplication.instance()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_app_shows_the_question_read_only(self):
        import ticket_progress_tray as tray
        import tray_ui
        from PySide6.QtWidgets import QAbstractButton, QLineEdit, QPlainTextEdit, QPushButton
        qapp = QApplication.instance() or QApplication([])
        tray_ui.apply_theme(qapp)
        self.call("ticket_start", title="UART DMA drops bytes at 921600 baud", branch="fix/T-1-uart-dma",
                  jira_url="https://jira.example.com/browse/T-1")
        state = Path(os.environ["TICKET_PROGRESS_DIR"]) / "T-1.json"
        t = json.loads(state.read_text())
        t["t3"] = {"thread_id": "thread:p1:6b1e", "environment_id": "env-1", "scheme": "t3code"}
        state.write_text(json.dumps(t))
        self.call("ticket_step", step=1, status="active")
        tp.call_tool("ticket_ask", {"ticket_id": "T-1", "question": "Which UART?", "choices": ["UART1", "UART2"],
                                    "recommended": "UART2"})
        server = tp.make_api_server(0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        port = server.server_address[1]
        core.save_hosts([{"name": "This PC", "kind": "local", "port": port, "mcp": str(MCP),
                          "python": sys.executable, "start": False}])
        opened = []
        old_open, tray_ui.open_link = tray_ui.open_link, lambda link: opened.append(link) or True
        app = tray.TrayApp(qapp, show=True)
        try:
            self.assertTrue(self.wait_for(lambda: app.tickets.get("This PC")), app.status)
            self.assertEqual(list(app.waiting), [("This PC", "T-1", "q1")])
            self.assertTrue(self.wait_for(lambda: app.window.detail_data is not None))
            page = app.window.scroll.widget()
            # The question and its choices are shown, each one visible.
            rows = page.findChildren(tray_ui.ChoiceRow)
            self.assertEqual(len(rows), 2)
            for r in rows:
                self.assertGreater(r.height(), 10)  # a Windows run once showed choices with no height
                self.assertTrue(r.isVisible())
            # No way to decide in the app: no text field, no choice buttons, no send button.
            self.assertFalse(page.findChildren(QLineEdit))
            self.assertFalse([w for w in page.findChildren(QPlainTextEdit) if not w.isReadOnly()])
            texts = {b.text() for b in page.findChildren(QAbstractButton)}
            self.assertFalse({x for x in texts if "Send" in x or "Approve" in x})
            if os.environ.get("TRAY_SCREENSHOT"):
                app.window.grab().save(os.environ["TRAY_SCREENSHOT"])
            # "Answer in T3 Code" opens the thread.
            b = next(b for b in page.findChildren(QPushButton) if b.text() == "Answer in T3 Code")
            b.click()
            self.assertEqual(opened, ["t3code://threads/env-1/thread%3Ap1%3A6b1e"])
            # The human answers in T3 Code: the hook of AskUserQuestion saves it. Nothing waits then.
            tp.remember_session("s-1", "T-1")
            tp.native_answer("s-1", {"questions": [{"question": "Which UART?"}],
                                     "answers": {"Which UART?": "UART2"}}, None)
            text, _ = tp.call_tool("ticket_wait_answer", {"ticket_id": "T-1", "question_id": "q1", "wait_seconds": 0})
            self.assertIn("UART2", text)
            self.assertTrue(self.wait_for(lambda: not app.waiting))
        finally:
            tray_ui.open_link = old_open
            self.close_app(app)
            server.stopping = True
            server.shutdown()
            server.server_close()

    def test_flows_tab_new_rename_order_delete(self):
        import tray_ui
        from flows_ui import FlowsTab
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        qapp = QApplication.instance() or QApplication([])
        tray_ui.apply_theme(qapp)
        tab = FlowsTab()
        names = lambda: {p["name"] for p in tab.raw["profiles"].values()}  # noqa: E731
        start = len(tab.raw["profiles"])
        tab.new()
        self.assertEqual(len(tab.raw["profiles"]), start + 1)
        self.assertIn("New flow", names())
        pid = tab.selected
        # Rename: the /do-flow word follows the name.
        tab.name.setText("Bench fix")
        stages = list(tp.load_flows()[0]["stages"])[:3]
        tab.stages.clear()
        for sid in stages:
            item = QListWidgetItem(sid)
            item.setData(Qt.UserRole, sid)
            tab.stages.addItem(item)
        self.assertTrue(tab.save())
        self.assertEqual(tab.command.text(), "/do-flow bench-fix PROJ-123")
        self.assertEqual(json.loads(tp.call_tool("flow_get", {"profile": "bench-fix"})[0])["profile"], pid)
        # The order of the list is the order of the flow (a drag changes the list).
        moved = tab.stages.takeItem(0)
        tab.stages.addItem(moved)
        self.assertTrue(tab.save())
        self.assertEqual(tp.load_flows()[0]["profiles"][pid]["stages"], stages[1:] + stages[:1])
        # A name that another flow has: refused, with the reason.
        tab.name.setText("Bug fix")
        self.assertFalse(tab.save())
        self.assertIn("/do-flow bug-fix", tab.status.text())
        # Duplicate gets its own word; delete removes the flow.
        tab.reload()
        tab.duplicate()
        self.assertIn("Bench fix copy", names())
        tab.delete(confirm=False)
        self.assertNotIn("Bench fix copy", names())
        self.assertTrue(tp.call_tool("flow_get", {"profile": "bench-fix-copy"})[1])

    def test_marketplace_tab_install_and_publish(self):
        import tray_ui
        from flows_ui import MarketTab, fm
        from test_flow_market import TOKEN, FakeGitLab
        qapp = QApplication.instance() or QApplication([])
        tray_ui.apply_theme(qapp)
        os.environ["FLOW_MARKET_CONFIG"] = str(self.dir / "market.json")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.dir / "claude")
        gl = FakeGitLab()
        try:
            gl.branches["master"] = {
                "README.md": b"# Team flows\n\nShared flows of the firmware team.",
                "stages/bench.md": b"---\nname: Bench\ndescription: On the board.\ngate: true\n---\nFlash it.\n",
                "profiles/board.md": b"---\nname: Board flow\ndescription: x\nstages: [bench]\n---\n",
            }
            tab = MarketTab()
            self.assertIn("Settings", tab.status.text())
            fm.save_config({"gitlab_url": gl.url, "project": "team/flows", "token": TOKEN})
            tab.show_config()
            tab.refresh()
            self.assertTrue(self.wait_for(lambda: tab.data), tab.status.text())
            self.assertIn("Team flows", tab.readme.toPlainText())
            cards = {c.property("item"): c for c in tab.scroll.widget().findChildren(tray_ui.QFrame)
                     if c.property("item")}
            self.assertEqual(set(cards), {"flow:board", "stage:bench"})
            tab.install(next(i for i in tab.data["items"] if i["id"] == "board"))
            self.assertTrue(self.wait_for(lambda: "board" in tp.load_flows()[0]["profiles"]))
            self.assertTrue(self.wait_for(lambda: tab.jobs.busy == 0 and tab.data and all(
                i["state"] == "installed" for i in tab.data["items"])))
            if os.environ.get("TRAY_SCREENSHOT"):
                tab.resize(1100, 700)
                tab.grab().save(os.environ["TRAY_SCREENSHOT"].replace(".png", "-market.png"))
            # Publish a local flow: the merge puts it on master.
            res = fm.publish("flow", "bug-fix", "Share the bug fix flow")
            self.assertTrue(res["merged"], res)
            self.assertIn("profiles/bug-fix.md", gl.branches["master"])
        finally:
            gl.stop()
            os.environ.pop("FLOW_MARKET_CONFIG", None)
            os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def test_host_that_does_not_answer_shows_an_error(self):
        import ticket_progress_tray as tray
        qapp = QApplication.instance() or QApplication([])
        core.save_hosts([{"name": "Gone", "kind": "local", "port": core.free_port(), "mcp": str(MCP),
                          "python": sys.executable, "start": False}])
        app = tray.TrayApp(qapp, show=False)
        try:
            self.assertTrue(self.wait_for(lambda: "No API service" in app.status.get("Gone", "")), app.status)
        finally:
            self.close_app(app)


if __name__ == "__main__":
    unittest.main()
