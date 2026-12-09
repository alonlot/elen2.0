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
        self.assertEqual(body, "Approve the plan?")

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
    def wait_for(self, cond, timeout=15):
        app = QApplication.instance()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_app_shows_the_question_and_sends_the_answer(self):
        import ticket_progress_tray as tray
        import tray_ui
        qapp = QApplication.instance() or QApplication([])
        tray_ui.apply_theme(qapp)
        self.call("ticket_start", title="UART DMA drops bytes at 921600 baud", branch="fix/T-1-uart-dma",
                  jira_url="https://jira.example.com/browse/T-1")
        self.call("ticket_step", step=1, status="active")
        tp.call_tool("ticket_ask", {"ticket_id": "T-1", "question": "Which UART?", "choices": ["UART1", "UART2"],
                                    "recommended": "UART2", "wait_seconds": 0})
        server = tp.make_api_server(0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        port = server.server_address[1]
        core.save_hosts([{"name": "This PC", "kind": "local", "port": port, "mcp": str(MCP),
                          "python": sys.executable, "start": False}])
        app = tray.TrayApp(qapp, show=True)
        try:
            self.assertTrue(self.wait_for(lambda: app.tickets.get("This PC")), app.status)
            self.assertEqual(list(app.waiting), [("This PC", "T-1", "q1")])
            self.assertTrue(self.wait_for(lambda: app.window.detail_data is not None))
            page = app.window.scroll.widget()
            from PySide6.QtWidgets import QPlainTextEdit, QPushButton
            import tray_ui
            options = {b.property("label"): b for b in page.findChildren(tray_ui.OptionButton)}
            self.assertEqual(set(options), {"UART1", "UART2"})
            options["UART1"].click()
            options["UART2"].click()  # one choice only: UART1 is not chosen now
            self.assertFalse(options["UART1"].isChecked())
            for b in options.values():  # each choice must be visible (a Windows run showed them with no height)
                self.assertGreater(b.height(), 20, b.property("label"))
                self.assertTrue(b.isVisible())
            page.findChild(QPlainTextEdit, "answer-q1").setPlainText("the fast one")
            if os.environ.get("TRAY_SCREENSHOT"):
                app.window.grab().save(os.environ["TRAY_SCREENSHOT"])
            send = next(b for b in page.findChildren(QPushButton) if b.text() == "Send answer")
            send.click()
            box = Path(os.environ["TICKET_PROGRESS_DIR"]) / ".T-1.inbox"
            self.assertTrue(self.wait_for(lambda: box.is_dir() and any(box.glob("*.json"))))
            item = json.loads(next(box.glob("*.json")).read_text())
            self.assertEqual((item["question"], item["choices"], item["text"]), ("q1", ["UART2"], "the fast one"))
            text, _ = tp.call_tool("ticket_wait_answer", {"ticket_id": "T-1", "question_id": "q1", "wait_seconds": 0})
            self.assertIn("UART2", text)
            # The answer is read: nothing waits any more.
            self.assertTrue(self.wait_for(lambda: not app.waiting))
        finally:
            for c in app.conns.values():
                c.stop()
            app.window.hide()
            server.stopping = True
            server.shutdown()
            server.server_close()

    def test_host_that_does_not_answer_shows_an_error(self):
        import ticket_progress_tray as tray
        qapp = QApplication.instance() or QApplication([])
        core.save_hosts([{"name": "Gone", "kind": "local", "port": core.free_port(), "mcp": str(MCP),
                          "python": sys.executable, "start": False}])
        app = tray.TrayApp(qapp, show=False)
        try:
            self.assertTrue(self.wait_for(lambda: "No API service" in app.status.get("Gone", "")), app.status)
        finally:
            for c in app.conns.values():
                c.stop()


if __name__ == "__main__":
    unittest.main()
