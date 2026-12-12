"""Flow (the tray app): the logic without the UI (hosts file, SSH tunnel, API client, T3 links).

Flow only shows progress. The human decides in T3 Code or Orca, not in Flow.

The app shows the tickets of many hosts: this PC ("local") and Linux PCs over SSH ("ssh").
On each host, "ticket_progress_mcp.py api" serves a JSON API on 127.0.0.1 only. For an SSH
host, the app opens a tunnel (ssh -L) with your SSH keys and reads the token over SSH.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

IS_WINDOWS = os.name == "nt"
DEFAULT_PORT = 47120
HOST_NAME_RE = re.compile(r"^[^\x00-\x1f]{1,60}$")
SSH_TARGET_RE = re.compile(r"^[A-Za-z0-9._@%+:\[\]-]{1,200}$")  # user@host, alias, [ipv6]
# Windows: no console window for ssh and python.
NO_WINDOW = {"creationflags": 0x08000000} if IS_WINDOWS else {}


def config_dir() -> Path:
    if IS_WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "ticket-progress"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ticket-progress"


def hosts_path() -> Path:
    custom = os.environ.get("TICKET_PROGRESS_HOSTS")
    return Path(custom).expanduser() if custom else config_dir() / "hosts.json"


def bundled_server() -> str | None:
    """flow-server.exe of the Windows installer: <Flow.exe folder>/server/flow-server.exe."""
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve().parent / "server" / ("flow-server.exe" if IS_WINDOWS else "flow-server")
    return str(exe) if exe.is_file() else None


def default_local_mcp() -> str:
    if not IS_WINDOWS and not (Path.home() / ".local/share/ticket-progress/ticket_progress_mcp.py").is_file() \
            and Path("/usr/share/flow/mcp/ticket_progress_mcp.py").is_file():
        return "/usr/share/flow/mcp/ticket_progress_mcp.py"  # the .deb package
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return str(base / "ticket-progress" / "ticket_progress_mcp.py")
    return str(Path.home() / ".local" / "share" / "ticket-progress" / "ticket_progress_mcp.py")


def default_local_python() -> list[str]:
    if getattr(sys, "frozen", False):  # the PyInstaller exe has no Python for the server
        if IS_WINDOWS and shutil.which("py"):
            return ["py", "-3"]
        return ["python3" if not IS_WINDOWS else "python"]
    return [sys.executable]


def default_hosts() -> list[dict]:
    return [{"name": "This PC", "kind": "local", "port": DEFAULT_PORT}]


def clean_host(h: Any) -> dict | None:
    """A valid host entry, or None."""
    if not isinstance(h, dict):
        return None
    kind = h.get("kind")
    name = str(h.get("name") or "").strip()
    if kind not in ("local", "ssh") or not HOST_NAME_RE.match(name):
        return None
    try:
        port = int(h.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        return None
    if not 1 <= port <= 65535:
        return None
    out = {"name": name, "kind": kind, "port": port}
    if kind == "ssh":
        target = str(h.get("target") or "").strip()
        if not SSH_TARGET_RE.match(target) or target.startswith("-"):
            return None
        out["target"] = target
        out["python"] = str(h.get("python") or "python3").strip() or "python3"
        out["mcp"] = str(h.get("mcp") or "~/.local/share/ticket-progress/ticket_progress_mcp.py").strip()
    else:
        if h.get("python"):
            out["python"] = str(h["python"]).strip()
        if h.get("mcp"):
            out["mcp"] = str(h["mcp"]).strip()
        out["start"] = h.get("start", True) is not False
    return out


def load_hosts() -> list[dict]:
    try:
        raw = json.loads(hosts_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default_hosts()
    except (OSError, ValueError):
        return default_hosts()
    items = raw.get("hosts") if isinstance(raw, dict) else raw
    hosts, names = [], set()
    for h in items if isinstance(items, list) else []:
        c = clean_host(h)
        if c and c["name"] not in names:
            hosts.append(c)
            names.add(c["name"])
    return hosts or default_hosts()


def save_hosts(hosts: list[dict]) -> None:
    clean = [c for c in (clean_host(h) for h in hosts) if c]
    path = hosts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".hosts.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"hosts": clean}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# ---- SSH ----

SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
               "-o", "ServerAliveCountMax=3"]


def ssh_binary() -> str:
    if IS_WINDOWS:
        system = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "OpenSSH" / "ssh.exe"
        if system.is_file():
            return str(system)
    return shutil.which("ssh") or "ssh"


def ssh_token_command(h: dict) -> list[str]:
    """Reads the API token on the SSH host. The remote shell expands ~ in the path."""
    return [ssh_binary(), *SSH_OPTIONS, "--", h["target"], f"{h['python']} {h['mcp']} token"]


def ssh_tunnel_command(h: dict, local_port: int) -> list[str]:
    return [ssh_binary(), "-N", *SSH_OPTIONS, "-o", "ExitOnForwardFailure=yes",
            "-L", f"127.0.0.1:{local_port}:127.0.0.1:{h['port']}", "--", h["target"]]


def local_command(h: dict, *args: str) -> list[str]:
    """The command for the server on this PC. "python" is a path (it can have spaces) or a command
    with arguments such as "py -3"."""
    raw = (h.get("python") or "").strip()
    if not raw and not h.get("mcp") and bundled_server():
        return [bundled_server(), *args]
    py = ([raw] if Path(raw).is_file() else raw.split()) if raw else default_local_python()
    return [*py, h.get("mcp") or default_local_mcp(), *args]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_text(cmd: list[str], timeout: float = 30) -> str:
    """Runs a command and returns its stdout. Raises RuntimeError with stderr on a failure."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", **NO_WINDOW)
    except FileNotFoundError:
        raise RuntimeError(f"Not found: {cmd[0]}") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"No answer in {timeout:.0f} s: {' '.join(cmd[:3])} ...") from None
    if r.returncode:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"exit code {r.returncode}")
    return r.stdout.strip()


# ---- API client ----

class ApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class ApiClient:
    def __init__(self, port: int, token: str, timeout: float = 15):
        self.port, self.token, self.timeout = port, token, timeout

    def _conn(self, timeout: float | None = None) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout or self.timeout)

    def request(self, method: str, path: str, body: dict | None = None) -> Any:
        conn = self._conn()
        try:
            headers = {"Authorization": f"Bearer {self.token}"}
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            try:
                result = json.loads(raw) if raw else {}
            except ValueError:
                result = {"error": raw[:200].decode(errors="replace")}
            if resp.status >= 400:
                raise ApiError(resp.status, result.get("error") if isinstance(result, dict) else str(result))
            return result
        finally:
            conn.close()

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def alive(self) -> bool:
        """True when an API service answers on the port (any token)."""
        try:
            self.get("/api/info")
            return True
        except ApiError as e:
            return e.status == 401
        except OSError:
            return False

    def events(self, stop=lambda: False) -> Iterator[str]:
        """Yields the event names of /api/events until the connection ends or stop() is true."""
        conn = self._conn(timeout=45)  # the service sends a keep-alive every 15 s
        try:
            conn.request("GET", "/api/events", headers={"Authorization": f"Bearer {self.token}"})
            resp = conn.getresponse()
            if resp.status != 200:
                raise ApiError(resp.status, resp.read()[:200].decode(errors="replace"))
            event = ""
            while not stop():
                line = resp.readline()
                if not line:
                    return
                line = line.decode(errors="replace").rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line == "" and event:
                    yield event
                    event = ""
        finally:
            conn.close()


# ---- what the human must see ----

def waiting_items(host: str, tickets: list[dict]) -> dict[tuple, dict]:
    """(host, ticket, question id) -> ticket summary, for each open question or gate."""
    return {(host, t["id"], t["question"]["id"]): t for t in tickets
            if isinstance(t, dict) and isinstance(t.get("question"), dict) and t.get("id")}


def new_waiting(before: dict, now: dict) -> list[tuple]:
    return [k for k in now if k not in before]


def notification_text(host: str, t: dict) -> tuple[str, str]:
    q = t["question"]
    kind = "Gate waits for you" if q.get("gate") else "Question from the agent"
    where = "Click to answer in T3 Code." if t3_link(t.get("t3")) else "Answer in T3 Code or Orca."
    return f"{t['id']} on {host}: {kind}", f"{(q.get('text') or '')[:220]}\n{where}"


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def t3_link(t3: Any) -> str:
    """The link that opens the T3 Code thread of a ticket, or "". Built from the IDs (as
    t3Thread in app/src/model.js), so a changed state file cannot open some other link.
    The desktop app link (t3code://threads/<env>/<thread>) when both IDs are known, else the
    web address when the origin is known."""
    from urllib.parse import quote
    if not isinstance(t3, dict):
        return ""
    thread, env = t3.get("thread_id"), t3.get("environment_id")
    if not isinstance(thread, str) or not thread or _CTRL_RE.search(thread):
        return ""
    if not isinstance(env, str) or not env or _CTRL_RE.search(env):
        return ""
    path = f"{quote(env, safe='')}/{quote(thread, safe='')}"
    scheme = t3.get("scheme") if t3.get("scheme") in ("t3code", "t3code-dev") else "t3code"
    return f"{scheme}://threads/{path}"


def t3_web_link(t3: Any) -> str:
    """The same thread in the T3 Code web app, or "" (needs web_origin in the ticket)."""
    link = t3_link(t3)
    origin = t3.get("web_origin") if isinstance(t3, dict) else None
    if not link or not isinstance(origin, str) or not re.fullmatch(r"https?://[^/\s]+", origin):
        return ""
    return f"{origin}/{link.split('://threads/', 1)[1]}"
