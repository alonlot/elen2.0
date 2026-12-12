"""Tests for flow_market.py against a fake GitLab API (standard library only).
Run: python3 -m unittest discover -s mcp -p 'test_flow_market.py'"""

import io
import json
import os
import re
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow_market as fm  # noqa: E402
import ticket_progress_mcp as tp  # noqa: E402

TOKEN = "glpat-test-token-123"


class FakeGitLab:
    """Just enough of the GitLab API v4 for flow_market: one project, branches, commits,
    merge requests and the archive."""

    def __init__(self, project="team/flows"):
        self.project = project
        self.branches = {"master": {}}
        self.mrs: dict[int, dict] = {}
        self.calls: list[str] = []
        self.merge_ok = True
        gl = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body=None, raw=None, ctype="application/json"):
                data = raw if raw is not None else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def route(self, method):
                u = urllib.parse.urlparse(self.path)
                prefix = f"/api/v4/projects/{urllib.parse.quote(gl.project, safe='')}"
                if not u.path.startswith(prefix):
                    return self.send(404, {"message": "404 Project Not Found"})
                path = u.path[len(prefix):]
                gl.calls.append(f"{method} {path}")
                token = self.headers.get("PRIVATE-TOKEN")
                if token not in (None, TOKEN):
                    return self.send(401, {"message": "401 Unauthorized"})
                if method != "GET" and token != TOKEN:
                    return self.send(401, {"message": "401 Unauthorized"})
                body = {}
                if method in ("POST", "PUT"):
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}")
                q = dict(urllib.parse.parse_qsl(u.query))
                if method == "GET" and path == "/repository/archive.tar.gz":
                    return self.send(200, raw=gl.archive(q.get("sha", "master")), ctype="application/gzip")
                m = re.fullmatch(r"/repository/branches/(.+)", path)
                if method == "GET" and m:
                    name = urllib.parse.unquote(m.group(1))
                    if name not in gl.branches:
                        return self.send(404, {"message": "404 Branch Not Found"})
                    return self.send(200, {"name": name, "commit": {"short_id": "abc1234", "title": "x",
                                                                    "author_name": "me", "committed_date": "2026"}})
                if method == "POST" and path == "/repository/commits":
                    files = dict(gl.branches[body["start_branch"]])
                    for a in body["actions"]:
                        if a["action"] == "delete":
                            files.pop(a["file_path"])
                            continue
                        if a["action"] == "create" and a["file_path"] in files:
                            return self.send(400, {"message": "A file with this name already exists"})
                        if a["action"] == "update" and a["file_path"] not in files:
                            return self.send(400, {"message": "A file with this name doesn't exist"})
                        data = a["content"].encode() if a.get("encoding", "text") == "text" else \
                            __import__("base64").b64decode(a["content"])
                        files[a["file_path"]] = data
                    gl.branches[body["branch"]] = files
                    return self.send(201, {"id": "c1"})
                if method == "POST" and path == "/merge_requests":
                    iid = len(gl.mrs) + 1
                    gl.mrs[iid] = {"iid": iid, "state": "opened", "merge_status": "checking",
                                   "source": body["source_branch"], "target": body["target_branch"],
                                   "web_url": f"http://gitlab.test/{gl.project}/-/merge_requests/{iid}"}
                    return self.send(201, gl.mrs[iid])
                m = re.fullmatch(r"/merge_requests/(\d+)(/merge)?", path)
                if m:
                    mr = gl.mrs[int(m.group(1))]
                    if method == "GET":
                        out = dict(mr)
                        mr["merge_status"] = "can_be_merged"  # checked after the first look
                        return self.send(200, out)
                    if method == "PUT" and m.group(2):
                        if not gl.merge_ok:
                            return self.send(405, {"message": "Method Not Allowed"})
                        gl.branches[mr["target"]] = gl.branches.pop(mr["source"])
                        mr["state"] = "merged"
                        return self.send(200, mr)
                return self.send(404, {"message": "404 Not Found"})

            def do_GET(self):
                self.route("GET")

            def do_POST(self):
                self.route("POST")

            def do_PUT(self):
                self.route("PUT")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def archive(self, branch: str) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for path, data in sorted(self.branches[branch].items()):
                info = tarfile.TarInfo(f"flows-master-abc/{path}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            link = tarfile.TarInfo("flows-master-abc/skills/evil/link")
            link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(link)
        return buf.getvalue()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class MarketTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.env = {k: os.environ.get(k) for k in ("TICKET_PROGRESS_FLOWS_DIR", "CLAUDE_CONFIG_DIR",
                                                   "FLOW_MARKET_CONFIG", "XDG_CONFIG_HOME", "APPDATA",
                                                   "FLOW_GITLAB_TOKEN", "CLAUDE_PROJECT_DIR")}
        os.environ["TICKET_PROGRESS_FLOWS_DIR"] = str(self.dir / "flows")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.dir / "claude")
        os.environ["FLOW_MARKET_CONFIG"] = str(self.dir / "market.json")
        os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = str(self.dir / "config")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.dir / "project")
        os.environ.pop("FLOW_GITLAB_TOKEN", None)
        self.gl = FakeGitLab()
        fm.save_config({"gitlab_url": self.gl.url, "project": "team/flows", "branch": "master", "token": TOKEN})

    def tearDown(self):
        self.gl.stop()
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def skill(self, name, text="do it"):
        folder = self.dir / "claude" / "skills" / name
        (folder / "scripts").mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: The {name} skill.\n---\n{text}\n")
        (folder / "scripts" / "run.sh").write_text("echo hi\n")
        (folder / "__pycache__").mkdir(exist_ok=True)
        (folder / "__pycache__" / "x.pyc").write_bytes(b"\0")
        return folder

    def test_settings_keep_the_token_private(self):
        cfg = fm.load_config()
        self.assertEqual(cfg["token"], TOKEN)
        pub = fm.public_config()
        self.assertNotIn("token", pub)
        self.assertTrue(pub["has_token"])
        if not tp.IS_WINDOWS:
            self.assertEqual(Path(os.environ["FLOW_MARKET_CONFIG"]).stat().st_mode & 0o777, 0o600)
        fm.save_config({"branch": "main"})  # a missing key keeps the token
        self.assertEqual(fm.load_config()["token"], TOKEN)
        self.assertFalse(fm.save_config({"token": ""})["has_token"])
        for bad in ({"gitlab_url": "http://gitlab.example.com"}, {"gitlab_url": "https://x/y"},
                    {"project": "../x"}, {"token": "bad token\n"}, {"branch": "a..b"}):
            with self.assertRaises(fm.MarketError, msg=bad):
                fm.save_config(bad)

    def test_publish_install_and_render(self):
        tp.ensure_flows_folder()
        self.skill("bench-test")
        tp.call_tool("stage_save", {"id": "hil", "name": "Bench test", "icon": "chip", "skill": "bench-test",
                                    "description": "Run the HIL bench.", "gate": True})
        tp.call_tool("profile_save", {"id": "bench", "name": "Bench flow", "stages": ["requirements", "hil"]})
        out = fm.publish("flow", "bench", "Add the bench flow")
        self.assertTrue(out["merged"], out)
        repo = self.gl.branches["master"]
        self.assertIn("profiles/bench.md", repo)
        self.assertIn("stages/hil.md", repo)
        self.assertIn("skills/bench-test/SKILL.md", repo)
        self.assertIn("skills/bench-test/scripts/run.sh", repo)
        self.assertNotIn("skills/bench-test/__pycache__/x.pyc", repo)
        self.assertNotIn(b"skill_path", repo["stages/hil.md"])  # no local path in the repo
        self.assertEqual([c for c in self.gl.calls if c.startswith(("POST", "PUT"))],
                         ["POST /repository/commits", "POST /merge_requests", "PUT /merge_requests/1/merge"])
        self.assertEqual(list(self.gl.branches), ["master"])  # the publish branch is merged and gone
        # The same again: nothing to publish.
        self.assertIn("Nothing to publish", fm.publish("flow", "bench")["text"])
        # A change: an update.
        tp.call_tool("stage_save", {"id": "hil", "name": "Bench test", "icon": "chip", "skill": "bench-test",
                                    "description": "Run the HIL bench two times.", "gate": True, "replace": True})
        self.assertEqual(fm.publish("stage", "hil")["changed"], ["stages/hil.md"])

        # The list shows the repository, with the local state.
        cat = fm.catalog()
        by = {(i["type"], i["id"]): i for i in cat["items"]}
        self.assertEqual(by[("flow", "bench")]["state"], "installed")
        self.assertEqual(by[("flow", "bench")]["skills"], ["bench-test"])
        self.assertEqual(by[("skill", "bench-test")]["files"], ["SKILL.md", "scripts/run.sh"])
        self.assertFalse(any("evil" in p for p in cat["problems"]) and ("skill", "evil") in by)

        # Another computer: empty folders. Install the flow: profile, stages and skill.
        os.environ["TICKET_PROGRESS_FLOWS_DIR"] = str(self.dir / "flows2")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.dir / "claude2")
        tp.ensure_flows_folder()
        cat = fm.catalog()
        self.assertEqual({(i["type"], i["id"]): i["state"] for i in cat["items"]}[("flow", "bench")], "new")
        out = fm.install("flow", "bench")
        self.assertTrue(out["ok"], out)
        self.assertIn("/do-flow bench-flow", out["text"])
        flows = tp.load_flows()[0]
        self.assertEqual(flows["profiles"]["bench"]["stages"], ["requirements", "hil"])
        self.assertEqual(flows["stages"]["hil"]["source"]["server"], f"{self.gl.url}/team/flows")
        installed = self.dir / "claude2" / "skills" / "bench-test" / "SKILL.md"
        self.assertTrue(installed.is_file())
        self.assertEqual(flows["stages"]["hil"]["skill_path"], str(installed))
        self.assertEqual(json.loads(tp.call_tool("flow_get", {"profile": "bench-flow"})[0])["profile"], "bench")
        self.assertIn("nothing changed", fm.install("flow", "bench")["text"])

        # A local change is a conflict; replace overwrites it.
        tp.call_tool("stage_save", {"id": "hil", "name": "My bench", "icon": "chip", "instructions": "mine",
                                    "description": "x", "replace": True})
        out = fm.install("flow", "bench")
        self.assertFalse(out["ok"])
        self.assertEqual(out["conflicts"], ["stage hil"])
        self.assertTrue(fm.install("flow", "bench", replace=True)["ok"])
        self.assertEqual(tp.load_flows()[0]["stages"]["hil"]["name"], "Bench test")

    def test_skill_publish_removes_deleted_files(self):
        folder = self.skill("lint")
        self.assertTrue(fm.publish("skill", "lint")["merged"])
        (folder / "scripts" / "run.sh").unlink()
        out = fm.publish("skill", "lint")
        self.assertEqual(out["changed"], ["skills/lint/scripts/run.sh"])
        self.assertNotIn("skills/lint/scripts/run.sh", self.gl.branches["master"])

    def test_errors(self):
        fm.save_config({"token": ""})
        with self.assertRaises(fm.MarketError) as e:
            fm.publish("skill", "x")
        self.assertIn("token", str(e.exception))
        fm.save_config({"token": "glpat-wrong-token-9"})
        with self.assertRaises(fm.MarketError) as e:
            fm.catalog()
        self.assertIn("401", str(e.exception))
        fm.save_config({"token": TOKEN, "project": "team/none"})
        with self.assertRaises(fm.MarketError) as e:
            fm.catalog()
        self.assertIn("project path", str(e.exception))
        fm.save_config({"project": "team/flows"})
        with self.assertRaises(fm.MarketError):
            fm.install("flow", "no-such")
        with self.assertRaises(fm.MarketError):
            fm.publish("flow", "no-such")
        # A merge that GitLab refuses: the merge request stays open, the result says so.
        self.skill("lint")
        self.gl.merge_ok = False
        out = fm.publish("skill", "lint")
        self.assertFalse(out["merged"])
        self.assertIn("/-/merge_requests/1", out["text"])

    def test_cli(self):
        import subprocess
        run = lambda *a, stdin="": subprocess.run(  # noqa: E731
            [sys.executable, str(Path(fm.__file__)), *a], input=stdin, capture_output=True, text=True, env=os.environ)
        r = run("config")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(TOKEN, r.stdout)
        self.assertTrue(json.loads(r.stdout)["has_token"])
        r = run("set-config", stdin=json.dumps({"branch": "master"}))
        self.assertEqual(json.loads(r.stdout)["branch"], "master")
        r = run("list")
        self.assertEqual(json.loads(r.stdout)["items"], [])
        r = run("install", "flow", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no flow", json.loads(r.stdout)["error"])


if __name__ == "__main__":
    unittest.main()
