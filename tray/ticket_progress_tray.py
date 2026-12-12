#!/usr/bin/env python3
"""Flow: a native tray app (Qt) for Windows and Linux.

It shows the tickets of this PC and of Linux PCs over SSH, tells you when a question or a
human gate waits, and opens the T3 Code thread. It is read-only: you answer and approve in
T3 Code or Orca (the question of Claude, or a reply in the chat), never in Flow.

Run:            python ticket_progress_tray.py          (Windows: pythonw, no console)
Show window:    python ticket_progress_tray.py --show
Hosts file:     %APPDATA%\\ticket-progress\\hosts.json  (Linux: ~/.config/ticket-progress/hosts.json)
Needs:          PySide6 (pip install PySide6-Essentials)
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMenu, QPushButton, QSpinBox, QSystemTrayIcon, QVBoxLayout,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tray_core as core  # noqa: E402
from tray_ui import MainWindow, apply_theme, open_link  # noqa: E402

APP_NAME = "Flow"
INSTANCE_KEY = "ticket-progress-tray"


# ----------------------------------------------------------------------------
# One host: the connection runs in a thread and reports with Qt signals
# ----------------------------------------------------------------------------

class HostConnection(QObject):
    status = Signal(str, str)           # host name, status text
    tickets = Signal(str, list)         # host name, ticket summaries
    detail = Signal(str, str, dict)     # host name, ticket id, {"ticket":..., "pending":...}
    failed = Signal(str, str, str)  # host name, ticket id, error

    def __init__(self, host: dict):
        super().__init__()
        self.host = host
        self.name = host["name"]
        self.client: core.ApiClient | None = None
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name=f"host-{self.name}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _emit(self, signal, *args) -> None:
        """Send only while running: a stopped connection (after a change of the hosts) can still
        wait in its event stream for some seconds, and must not send old tickets."""
        if not self._stop.is_set():
            signal.emit(*args)

    def stop(self) -> None:
        self._stop.set()
        self._kill_proc()

    def _kill_proc(self) -> None:
        p, self._proc = self._proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

    # -- connect --
    def _connect_local(self) -> core.ApiClient:
        h = self.host
        token = core.run_text(core.local_command(h, "token"))
        client = core.ApiClient(h["port"], token)
        if client.alive():
            return client
        if not h.get("start", True):
            raise RuntimeError(f"No API service on 127.0.0.1:{h['port']}")
        self._emit(self.status, self.name, "Starting the API service ...")
        self._proc = subprocess.Popen(core.local_command(h, "api", "--port", str(h["port"])),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, **core.NO_WINDOW)
        self._wait_alive(client)
        return client

    def _connect_ssh(self) -> core.ApiClient:
        h = self.host
        self._emit(self.status, self.name, f"Connecting to {h['target']} ...")
        token = core.run_text(core.ssh_token_command(h), timeout=40)
        port = core.free_port()
        self._proc = subprocess.Popen(core.ssh_tunnel_command(h, port), stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **core.NO_WINDOW)
        client = core.ApiClient(port, token)
        self._wait_alive(client)
        return client

    def _wait_alive(self, client: core.ApiClient) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not self._stop.is_set():
            if self._proc and self._proc.poll() is not None:
                err = (self._proc.stderr.read().decode(errors="replace").strip() if self._proc.stderr else "")
                raise RuntimeError(err.splitlines()[-1] if err else "The process stopped.")
            if client.alive():
                return
            time.sleep(0.3)
        raise RuntimeError("The API service does not answer. Is it installed on this host?")

    def _run(self) -> None:
        wait = 1.0
        while not self._stop.is_set():
            try:
                self.client = (self._connect_ssh if self.host["kind"] == "ssh" else self._connect_local)()
                self._emit(self.status, self.name, "")
                wait = 1.0
                for _ in self.client.events(stop=self._stop.is_set):
                    self._emit(self.tickets, self.name, self.client.get("/api/tickets").get("tickets", []))
                if not self._stop.is_set():
                    raise RuntimeError("The connection ended.")
            except Exception as e:  # noqa: BLE001  any failure: show it and try again
                self.client = None
                self._kill_proc()
                if self._stop.is_set():
                    break
                self._emit(self.status, self.name, f"{e} (again in {wait:.0f} s)")
                self._stop.wait(wait)
                wait = min(wait * 2, 30)

    # -- calls from the UI (each in its own thread) --
    def _call(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def load_detail(self, tid: str) -> None:
        def run():
            c = self.client
            if c:
                try:
                    self._emit(self.detail, self.name, tid, c.get(f"/api/tickets/{tid}"))
                except Exception as e:  # noqa: BLE001
                    self._emit(self.failed, self.name, tid, str(e) or "Error")
        self._call(run)


# ----------------------------------------------------------------------------
# Icons
# ----------------------------------------------------------------------------

def app_icon(count: int = 0, size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#2f6fde"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(4, 4, size - 8, size - 8, 12, 12)
    p.setBrush(QColor("#ffffff"))
    bar_h = size // 9
    for i, w in enumerate((0.62, 0.45, 0.30)):
        p.drawRoundedRect(int(size * 0.2), int(size * 0.24) + i * int(bar_h * 1.8), int(size * w), bar_h, 3, 3)
    if count:
        r = int(size * 0.46)
        p.setBrush(QColor("#d93636"))
        p.drawEllipse(size - r, size - r, r, r)
        p.setPen(QColor("#ffffff"))
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(r * 0.7))
        p.setFont(f)
        p.drawText(size - r, size - r, r, r, Qt.AlignCenter, str(count) if count < 10 else "9+")
    p.end()
    return QIcon(pm)


# ----------------------------------------------------------------------------
# Hosts dialog
# ----------------------------------------------------------------------------

class HostsDialog(QDialog):
    def __init__(self, hosts: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hosts")
        self.hosts = [dict(h) for h in hosts]
        self.list = QListWidget()
        self.name = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItem("This PC", "local")
        self.kind.addItem("Linux PC over SSH", "ssh")
        self.target = QLineEdit()
        self.target.setPlaceholderText("user@linux-pc   or an alias from ~/.ssh/config")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.python = QLineEdit()
        self.mcp = QLineEdit()
        self.error = QLabel()
        self.error.setObjectName("err")
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Kind", self.kind)
        form.addRow("SSH target", self.target)
        form.addRow("API port on the host", self.port)
        form.addRow("Python on the host", self.python)
        form.addRow("Server file on the host", self.mcp)
        hint = QLabel("SSH uses your keys (ssh-agent). A password prompt is not possible.\n"
                      "Install the server on the Linux PC with: ./install.sh --server-only")
        hint.setWordWrap(True)
        hint.setObjectName("small")
        add, remove = QPushButton("Add"), QPushButton("Remove")
        left = QVBoxLayout()
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        left.addLayout(row)
        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(hint)
        right.addWidget(self.error)
        right.addStretch(1)
        top = QHBoxLayout()
        top.addLayout(left, 1)
        top.addLayout(right, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        outer = QVBoxLayout(self)
        outer.addLayout(top)
        outer.addWidget(buttons)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        add.clicked.connect(self.add)
        remove.clicked.connect(self.remove)
        self.list.currentRowChanged.connect(self.show_host)
        self.kind.currentIndexChanged.connect(self.kind_changed)
        for w in (self.name, self.target, self.python, self.mcp):
            w.textEdited.connect(self.store)
        self.port.valueChanged.connect(self.store)
        self.kind.currentIndexChanged.connect(self.store)
        self._loading = False
        self.refill()
        self.resize(720, 380)

    def refill(self, row: int = 0) -> None:
        self.list.clear()
        for h in self.hosts:
            self.list.addItem(h["name"] + ("" if h["kind"] == "local" else f"  ({h.get('target', '')})"))
        if self.hosts:
            self.list.setCurrentRow(min(row, len(self.hosts) - 1))

    def show_host(self, row: int) -> None:
        if not 0 <= row < len(self.hosts):
            return
        h = self.hosts[row]
        self._loading = True
        self.name.setText(h["name"])
        self.kind.setCurrentIndex(0 if h["kind"] == "local" else 1)
        self.target.setText(h.get("target", ""))
        self.port.setValue(int(h.get("port") or core.DEFAULT_PORT))
        self.python.setText(h.get("python", ""))
        self.mcp.setText(h.get("mcp", ""))
        self._loading = False
        self.kind_changed()

    def kind_changed(self) -> None:
        ssh = self.kind.currentData() == "ssh"
        self.target.setEnabled(ssh)
        self.python.setPlaceholderText("python3" if ssh else "this Python (default)")
        self.mcp.setPlaceholderText("~/.local/share/ticket-progress/ticket_progress_mcp.py" if ssh
                                    else core.default_local_mcp())

    def store(self) -> None:
        row = self.list.currentRow()
        if self._loading or not 0 <= row < len(self.hosts):
            return
        h = {"name": self.name.text().strip(), "kind": self.kind.currentData(), "port": self.port.value()}
        if h["kind"] == "ssh":
            h["target"] = self.target.text().strip()
        if self.python.text().strip():
            h["python"] = self.python.text().strip()
        if self.mcp.text().strip():
            h["mcp"] = self.mcp.text().strip()
        self.hosts[row] = h
        self.list.item(row).setText(h["name"] + ("" if h["kind"] == "local" else f"  ({h.get('target', '')})"))

    def add(self) -> None:
        n = 1
        while any(h["name"] == f"Linux PC {n}" for h in self.hosts):
            n += 1
        self.hosts.append({"name": f"Linux PC {n}", "kind": "ssh", "target": "", "port": core.DEFAULT_PORT})
        self.refill(len(self.hosts) - 1)

    def remove(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.hosts):
            del self.hosts[row]
            self.refill(row)

    def save(self) -> None:
        names = set()
        for h in self.hosts:
            c = core.clean_host(h)
            if c is None:
                self.error.setText(f"Host {h.get('name') or '(no name)'!r}: check the name, the SSH target and the port.")
                return
            if c["name"] in names:
                self.error.setText(f"Two hosts have the name {c['name']!r}.")
                return
            names.add(c["name"])
        core.save_hosts(self.hosts)
        self.accept()


# ----------------------------------------------------------------------------
# The app: tray icon, hosts, notifications
# ----------------------------------------------------------------------------

class TrayApp(QObject):
    def __init__(self, qapp: QApplication, show: bool):
        super().__init__()
        self.qapp = qapp
        self.conns: dict[str, HostConnection] = {}
        self.order: list[str] = []
        self.status: dict[str, str] = {}
        self.tickets: dict[str, list] = {}
        self.waiting: dict[tuple, dict] = {}
        self.first_load: set[str] = set()
        self.last_note: tuple | None = None
        self.tray: QSystemTrayIcon | None = None
        self.window = MainWindow(self, app_icon())
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(app_icon(), self)
            self.tray.setToolTip(APP_NAME)
            menu = QMenu()
            menu.addAction("Open", self.show_window)
            menu.addAction("Hosts ...", self.edit_hosts)
            menu.addSeparator()
            menu.addAction("Quit", self.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self.tray_clicked)
            self.tray.messageClicked.connect(self.note_clicked)
            self.tray.show()
        self.connect_hosts(core.load_hosts())
        if show or not self.tray:
            self.show_window()

    def connect_hosts(self, hosts: list[dict]) -> None:
        for c in self.conns.values():
            c.stop()
        self.conns, self.status, self.tickets, self.waiting = {}, {}, {}, {}
        self.first_load = set()
        self.order = [h["name"] for h in hosts]
        for h in hosts:
            c = HostConnection(h)
            c.status.connect(self.host_status)
            c.tickets.connect(self.host_tickets)
            c.detail.connect(self.window.set_detail)
            c.failed.connect(self.window.load_failed)
            self.conns[h["name"]] = c
            self.status[h["name"]] = "Connecting ..."
            c.start()
        self.window.rebuild_tree()
        self.update_badge()

    def host_status(self, name: str, text: str) -> None:
        if name not in self.conns:
            return
        self.status[name] = text
        if text:  # not connected: its tickets and questions are not known now
            self.tickets[name] = []
            self.waiting = {k: v for k, v in self.waiting.items() if k[0] != name}
            self.update_badge()
        self.window.rebuild_tree()

    def host_tickets(self, name: str, tickets: list) -> None:
        if name not in self.conns:
            return
        self.tickets[name] = tickets
        now = core.waiting_items(name, tickets)
        before = {k: v for k, v in self.waiting.items() if k[0] == name}
        new = core.new_waiting(before, now)
        self.waiting = {**{k: v for k, v in self.waiting.items() if k[0] != name}, **now}
        if name not in self.first_load:
            self.first_load.add(name)
            if new:
                self.notify_many(name, new, now)
        else:
            for k in new:
                self.notify(name, now[k])
        self.window.rebuild_tree()
        if self.window.selected and self.window.selected[0] == name:
            self.load_detail(*self.window.selected)
        self.update_badge()

    def notify(self, host: str, t: dict) -> None:
        title, body = core.notification_text(host, t)
        self.last_note = (host, t["id"], core.t3_link(t.get("t3")))
        if self.tray:
            self.tray.showMessage(title, body, QSystemTrayIcon.Warning if t["question"].get("gate")
                                  else QSystemTrayIcon.Information, 15000)

    def notify_many(self, host: str, keys: list, now: dict) -> None:
        if len(keys) == 1:
            self.notify(host, now[keys[0]])
            return
        self.last_note = (host, now[keys[0]]["id"], "")
        if self.tray:
            self.tray.showMessage(f"{len(keys)} tickets on {host} wait for you",
                                  ", ".join(now[k]["id"] for k in keys[:6]), QSystemTrayIcon.Information, 15000)

    def update_badge(self) -> None:
        n = len(self.waiting)
        if self.tray:
            self.tray.setIcon(app_icon(n))
            down = [h for h, s in self.status.items() if s]
            tip = APP_NAME + (f": {n} waiting for you" if n else "")
            if down:
                tip += "\nNot connected: " + ", ".join(down)
            self.tray.setToolTip(tip)
        self.window.setWindowTitle(APP_NAME + (f" ({n} waiting)" if n else ""))

    def load_detail(self, host: str, tid: str) -> None:
        c = self.conns.get(host)
        if c:
            c.load_detail(tid)

    def tray_clicked(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.window.isVisible() and self.window.isActiveWindow():
                self.window.hide()
            else:
                self.show_window()

    def note_clicked(self) -> None:
        """A click on a notification: open the T3 Code thread, where the human answers.
        No thread link (Orca, or an old ticket): show the ticket in Flow."""
        if not self.last_note:
            self.show_window()
            return
        host, tid, link = self.last_note
        if link and open_link(link):
            return
        self.show_window()
        self.window.tabs.setCurrentIndex(0)
        self.window.select(host, tid)

    def show_window(self) -> None:
        self.window.show()
        self.window.setWindowState(self.window.windowState() & ~Qt.WindowMinimized)
        self.window.raise_()
        self.window.activateWindow()

    def edit_hosts(self) -> None:
        dlg = HostsDialog(core.load_hosts(), self.window)
        if dlg.exec() == QDialog.Accepted:
            self.window.selected = None
            self.window.show_empty("Choose a ticket.")
            self.connect_hosts(core.load_hosts())

    def shutdown(self) -> None:
        """Stop the connections and close the window and the tray icon."""
        for c in self.conns.values():
            c.stop()
        self.conns = {}
        if self.tray:
            self.tray.hide()
        self.window.hide()
        self.window.deleteLater()

    def quit(self) -> None:
        self.shutdown()
        self.qapp.quit()


def main(argv: list[str]) -> int:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qapp = QApplication(argv)
    qapp.setApplicationName(APP_NAME)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(app_icon())
    apply_theme(qapp)
    try:  # follow the light or dark mode of Windows when it changes
        qapp.styleHints().colorSchemeChanged.connect(lambda *_: (apply_theme(qapp), app.window.rebuild_tree(),
                                                                  app.window.detail_data and app.window.build_detail()))
    except AttributeError:
        pass
    # One instance only: a second start shows the window of the first one.
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)
    app = TrayApp(qapp, show="--show" in argv)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), app.show_window()))
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
