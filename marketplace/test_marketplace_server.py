"""Tests for the marketplace server. They start a real HTTP server on a free port.

Run: python3 -m unittest discover -s marketplace -v
"""
import base64
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import marketplace_server as ms  # noqa: E402

SERVER = Path(__file__).resolve().parent / "marketplace_server.py"

SKILL_MD = """---
name: grill-me
description: Interview the user until every branch of the plan is clear.
disable-model-invocation: true
---
# Grill me
Ask one question at a time.
"""

STAGE = {"name": "Requirements", "icon": "requirements", "description": "Grill the human.",
         "skill": "grill-me", "gate": False, "instructions": "Ask until it is clear.",
         "skill_path": "/home/alice/.claude/skills/grill-me/SKILL.md", "source": {"x": 1}}

FLOW = {"profile": {"name": "Tiny flow", "description": "Two stages."},
        "stages": [{"id": "requirements", **STAGE},
                   {"id": "tdd", "name": "TDD", "icon": "test", "skill": "mattpocock-skills:tdd"},
                   {"id": "hand-over", "name": "Hand over", "icon": "flag", "gate": True}]}


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.app = ms.Marketplace(self.dir / "m.db", name="Test market", write_limit=0)
        self.server = ms.make_server(self.app, "127.0.0.1", 0, quiet=True)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)

    # token: the user name (there are no tokens; the name goes in the X-User header).
    def call(self, method, path, body=None, token=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("X-User", token)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def register(self, name):
        return name   # no account step: the first upload with a name makes the user

    def skill(self, md=SKILL_MD, more=()):
        return {"files": [{"path": "SKILL.md", "text": md}, *more]}


class ApiTest(ServerTest):
    def test_info_and_root(self):
        status, info = self.call("GET", "/info")
        self.assertEqual(status, 200)
        self.assertEqual(info["name"], "Test market")
        self.assertEqual(info["users"], "name")
        self.assertEqual(info["counts"], {"flow": 0, "stage": 0, "skill": 0})
        with urllib.request.urlopen(self.url.replace("/api/v1", "/"), timeout=5) as r:
            self.assertIn(b"/api/v1/info", r.read())

    def test_name_is_the_user(self):
        self.assertEqual(self.call("GET", "/me", token="alice"),
                         (200, {"name": "alice", "disabled": False, "items": []}))
        self.assertEqual(self.call("GET", "/me", token="Alice")[1]["name"], "alice")
        self.assertEqual(self.call("GET", "/me")[0], 401)
        self.assertEqual(self.call("GET", "/me", token="../x")[0], 400)
        self.assertEqual(self.call("PUT", "/items/skill/grill-me", {"content": self.skill()})[0], 401)
        self.assertEqual(self.call("POST", "/register", {"name": "alice"})[0], 404)
        # A dry run does not make the user. An upload does.
        self.call("PUT", "/items/skill/grill-me?dry_run=1", {"content": self.skill()}, "alice")
        with ms.closing(self.app.db()) as db:
            self.assertIsNone(db.execute("SELECT * FROM users WHERE name = 'alice'").fetchone())
        self.assertEqual(self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, "alice")[0], 201)
        self.assertEqual([i["name"] for i in self.call("GET", "/me", token="alice")[1]["items"]], ["grill-me"])
        # The same name from another client is the same user: there is no password.
        self.assertEqual(self.call("PUT", "/items/skill/grill-me",
                                   {"content": self.skill(SKILL_MD + "More.\n")}, "alice")[0], 201)

    def test_upload_skill_stage_flow_and_pins(self):
        alice = self.register("alice")
        status, out = self.call("PUT", "/items/skill/grill-me", {"content": self.skill(), "notes": "first"}, alice)
        self.assertEqual(status, 201, out)
        self.assertEqual((out["version"], out["new_item"]), (1, True))
        skill_sha = out["sha256"]

        status, out = self.call("PUT", "/items/stage/requirements", {"content": {"stage": STAGE}}, alice)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["requires"], {"skills": [{"name": "grill-me", "version": 1, "sha256": skill_sha,
                                                       "owner": "alice"}], "external": []})
        status, item = self.call("GET", "/items/stage/requirements")
        stage = json.loads(item["latest"]["content_json"])["stage"]
        # Local fields are not stored: they have home folder paths.
        self.assertNotIn("skill_path", stage)
        self.assertNotIn("source", stage)
        self.assertEqual(item["icon"], "requirements")
        self.assertEqual(item["info"], {"gate": False, "skill": "grill-me"})

        status, out = self.call("PUT", "/items/flow/tiny", {"content": FLOW}, alice)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["requires"]["external"], ["mattpocock-skills:tdd"])
        self.assertEqual([s["name"] for s in out["requires"]["skills"]], ["grill-me"])

        # A new skill version does not change the pin of the stage.
        md2 = SKILL_MD.replace("one question", "one short question")
        self.assertEqual(self.call("PUT", "/items/skill/grill-me", {"content": self.skill(md2)}, alice)[1]["version"], 2)
        _, item = self.call("GET", "/items/stage/requirements")
        self.assertEqual(item["latest"]["requires"]["skills"][0]["version"], 1)

    def test_sha256_is_over_content_json(self):
        alice = self.register("alice")
        _, out = self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        _, v = self.call("GET", "/items/skill/grill-me/versions/1")
        self.assertEqual(hashlib.sha256(v["content_json"].encode()).hexdigest(), out["sha256"])
        self.assertEqual(v["sha256"], out["sha256"])
        self.assertEqual(v["info"]["user_invoked"], True)

    def test_unchanged_upload_makes_no_version(self):
        alice = self.register("alice")
        self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        status, out = self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        self.assertEqual((status, out["unchanged"], out["version"]), (200, True, 1))

    def test_dry_run_saves_nothing(self):
        alice = self.register("alice")
        status, out = self.call("PUT", "/items/flow/tiny?dry_run=1", {"content": FLOW}, alice)
        self.assertEqual((status, out["dry_run"], out["new_item"], out["version"]), (200, True, True, 1))
        self.assertEqual(self.call("GET", "/items/flow/tiny")[0], 404)

    def test_owner_rules(self):
        alice, bob = self.register("alice"), self.register("bob")
        self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        status, out = self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, bob)
        self.assertEqual(status, 409)
        self.assertIn("alice", out["error"])
        self.assertEqual(self.call("DELETE", "/items/skill/grill-me", token=bob)[0], 403)
        self.assertEqual(self.call("PUT", "/items/skill/grill-me", {"content": self.skill()})[0], 401)

    def test_remove_hides_but_pinned_versions_stay(self):
        alice = self.register("alice")
        self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        self.call("PUT", "/items/stage/requirements", {"content": {"stage": STAGE}}, alice)
        self.assertEqual(self.call("DELETE", "/items/skill/grill-me", token=alice)[0], 200)
        self.assertEqual(self.call("GET", "/items/skill/grill-me")[0], 404)
        self.assertEqual(self.call("GET", "/items?type=skill")[1]["total"], 0)
        self.assertEqual(self.call("GET", "/items/skill/grill-me/versions/1")[0], 200)
        # A new stage upload does not pin a hidden skill.
        st = dict(STAGE, description="changed")
        _, out = self.call("PUT", "/items/stage/requirements", {"content": {"stage": st}}, alice)
        self.assertEqual(out["requires"], {"skills": [], "external": ["grill-me"]})
        # The owner can upload it again; the name stays the owner's.
        self.assertEqual(self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)[0], 200)
        self.assertEqual(self.call("GET", "/items/skill/grill-me")[0], 200)

    def test_list_search_sort_and_downloads(self):
        alice = self.register("alice")
        self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, alice)
        self.call("PUT", "/items/stage/requirements", {"content": {"stage": STAGE}}, alice)
        self.call("PUT", "/items/flow/tiny", {"content": FLOW}, alice)
        _, out = self.call("GET", "/items")
        self.assertEqual(out["total"], 3)
        _, out = self.call("GET", "/items?q=branch")       # in the skill description
        self.assertEqual([i["name"] for i in out["items"]], ["grill-me"])
        _, out = self.call("GET", "/items?q=100%25")       # % is not a wildcard
        self.assertEqual(out["total"], 0)
        _, out = self.call("GET", "/items?type=flow")
        self.assertEqual(out["items"][0]["info"], {"stages": 3, "gates": 1})
        self.call("GET", "/items/stage/requirements/versions/1?download=1")
        _, out = self.call("GET", "/items?sort=popular")
        self.assertEqual(out["items"][0]["name"], "requirements")
        self.assertEqual(out["items"][0]["downloads"], 1)
        _, out = self.call("GET", "/items?sort=name&limit=1&offset=1")
        self.assertEqual([i["name"] for i in out["items"]], ["requirements"])
        self.assertEqual(self.call("GET", "/items?sort=bad")[0], 400)
        self.assertEqual(self.call("GET", "/items?owner=alice")[1]["total"], 3)
        _, me = self.call("GET", "/me", token=alice)
        self.assertEqual(len(me["items"]), 3)


class ValidationTest(ServerTest):
    def put_skill(self, files, name="grill-me"):
        token = getattr(self, "_tok", None) or self.register("alice")
        self._tok = token
        return self.call("PUT", f"/items/skill/{name}", {"content": {"files": files}}, token)

    def test_bad_paths(self):
        for path in ("../x.md", "/etc/passwd", ".hidden", "a/../../b", "a/.git/config", "a\\b", "",
                     "a//b", "x/" * 7 + "f"):
            status, out = self.put_skill([{"path": "SKILL.md", "text": SKILL_MD}, {"path": path, "text": "x"}])
            self.assertEqual(status, 400, f"{path}: {out}")

    def test_skill_rules(self):
        md = {"path": "SKILL.md", "text": SKILL_MD}
        self.assertEqual(self.put_skill([{"path": "README.md", "text": "x"}])[0], 400)          # no SKILL.md
        self.assertEqual(self.put_skill([md], name="other")[0], 400)                             # name differs
        self.assertEqual(self.put_skill([{"path": "SKILL.md", "text": "---\nname: grill-me\n---\n"}])[0], 400)
        self.assertEqual(self.put_skill([md, {"path": "a.md", "text": "1"}, {"path": "A.md", "text": "2"}])[0], 400)
        self.assertEqual(self.put_skill([md, {"path": "b.bin", "base64": "not base64!"}])[0], 400)
        self.assertEqual(self.put_skill([md, {"path": "b.bin", "text": "x", "base64": "eA=="}])[0], 400)
        big = base64.b64encode(b"x" * (ms.MAX_SKILL_FILE + 1)).decode()
        self.assertEqual(self.put_skill([md, {"path": "big.bin", "base64": big}])[0], 400)
        many = [md] + [{"path": f"f{i}.md", "text": "x"} for i in range(ms.MAX_SKILL_FILES)]
        self.assertEqual(self.put_skill(many)[0], 400)
        status, out = self.put_skill([md, {"path": "scripts/run.sh", "text": "echo hi\n"},
                                      {"path": "img.png", "base64": base64.b64encode(b"\x89PNG\0").decode()}])
        self.assertEqual(status, 201, out)

    def test_outputs_and_routes(self):
        tok = self.register("alice")
        out = {"id": "needs-development", "name": "Needs development", "description": "More work."}
        route = {"from": "cr", "output": "needs-development", "to": "code", "max": 2}
        stages = [{"id": "code", "name": "Code"}, {"id": "cr", "name": "CR", "outputs": [out]}]

        def put(routes, st=stages):
            return self.call("PUT", "/items/flow/f", {"content": {"profile": {"name": "F", "routes": routes},
                                                                  "stages": st}}, tok)
        self.assertEqual(put([route])[0], 201)
        content = json.loads(self.call("GET", "/items/flow/f")[1]["latest"]["content_json"])
        self.assertEqual(content["profile"]["routes"], [route])
        self.assertEqual(content["stages"][1]["outputs"], [out])
        self.assertNotIn("outputs", content["stages"][0])  # the SHA-256 of old items stays the same
        for bad in ("x", ["x"], [{**route, "to": "ghost"}], [{**route, "from": "code"}], [{**route, "max": 0}],
                    [{**route, "max": True}], [route, route]):
            self.assertEqual(put(bad)[0], 400, bad)
        for bad in ("x", ["x"], [out, out], [{**out, "id": "next"}], [{**out, "id": "A b"}], [{"id": "a"}],
                    [{"id": f"o{i}", "name": "x"} for i in range(9)]):
            self.assertEqual(put([], [{"id": "cr", "name": "CR", "outputs": bad}])[0], 400, bad)

    def test_stage_and_flow_rules(self):
        tok = self.register("alice")
        bad = [{"stage": {"icon": "x"}},                                   # no name
               {"stage": {**STAGE, "icon": "<b>"}},
               {"stage": {**STAGE, "gate": "yes"}},
               {"stage": {**STAGE, "skill": "a b"}},
               {"stage": {**STAGE, "instructions": "x" * 8001}},
               {"stage": "text"}]
        for content in bad:
            self.assertEqual(self.call("PUT", "/items/stage/s", {"content": content}, tok)[0], 400, content)
        flows = [{"profile": {"name": "x"}, "stages": []},
                 {"profile": {"name": "x"}, "stages": [{"id": "a", "name": "A"}, {"id": "a", "name": "B"}]},
                 {"profile": {"name": "x"}, "stages": [{"id": "A B", "name": "A"}]},
                 {"profile": {"name": "x"}, "stages": [{"id": f"s{i}", "name": "S"} for i in range(31)]},
                 {"stages": [{"id": "a", "name": "A"}]}]
        for content in flows:
            self.assertEqual(self.call("PUT", "/items/flow/f", {"content": content}, tok)[0], 400, content)
        for name in ("Bad", "-x", "a_b", "x" * 65):
            self.assertEqual(self.call("PUT", f"/items/stage/{name}", {"content": {"stage": STAGE}}, tok)[0], 400)
        self.assertEqual(self.call("PUT", "/items/plugin/x", {"content": {}}, tok)[0], 404)

    def test_bad_bodies(self):
        tok = self.register("alice")
        self.assertEqual(self.call("PUT", "/items/stage/s", raw=b"{nope", token=tok)[0], 400)
        self.assertEqual(self.call("PUT", "/items/stage/s", raw=b"[1]", token=tok)[0], 400)
        status, _ = self.call("PUT", "/items/stage/s", raw=b"{}", token=tok,
                              headers={"Content-Length": str(ms.MAX_BODY + 1)})
        self.assertEqual(status, 413)


class LimitTest(ServerTest):
    def test_write_limit_per_address(self):
        self.app.write_limit = 2
        for i, name in enumerate(("a1", "a2")):
            self.assertEqual(self.call("PUT", f"/items/stage/s{i}", {"content": {"stage": {
                "name": "S", "instructions": "x"}}}, name)[0], 201)
        # Another name from the same address does not get more uploads.
        self.assertEqual(self.call("PUT", "/items/stage/s3", {"content": {"stage": {
            "name": "S", "instructions": "x"}}}, "a3")[0], 429)


class OldDatabaseTest(unittest.TestCase):
    def test_database_with_token_column(self):
        d = Path(tempfile.mkdtemp())
        try:
            import sqlite3
            db = sqlite3.connect(d / "m.db")
            db.executescript(ms.SCHEMA.replace("name TEXT UNIQUE NOT NULL,\n",
                                               "name TEXT UNIQUE NOT NULL, token_hash TEXT UNIQUE NOT NULL,\n", 1))
            db.execute("INSERT INTO users (name, token_hash, created) VALUES ('old', 'h', 0)")
            db.commit()
            db.close()
            app = ms.Marketplace(d / "m.db")
            with ms.closing(app.db()) as db:
                app.need_user(db, "new-user")
                app.need_user(db, "old")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 2)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class AdminTest(ServerTest):
    def admin(self, *args):
        r = subprocess.run([sys.executable, str(SERVER), "--db", str(self.dir / "m.db"), *args],
                           capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip(), r.stderr.strip()

    def test_admin_commands(self):
        self.call("PUT", "/items/skill/grill-me", {"content": self.skill()}, "alice")
        self.assertIn("grill-me", self.admin("items")[1])
        self.assertIn("alice", self.admin("users")[1])

        self.assertEqual(self.admin("user-disable", "alice")[0], 0)
        self.assertTrue(self.call("GET", "/me", token="alice")[1]["disabled"])
        self.assertEqual(self.call("DELETE", "/items/skill/grill-me", token="alice")[0], 403)
        self.admin("user-enable", "alice")
        self.assertFalse(self.call("GET", "/me", token="alice")[1]["disabled"])
        self.assertEqual(self.admin("user-disable", "nobody")[0], 1)

        self.assertEqual(self.admin("remove", "skill", "grill-me")[0], 0)
        self.assertEqual(self.call("GET", "/items/skill/grill-me")[0], 404)
        self.assertEqual(self.call("GET", "/items/skill/grill-me/versions/1")[0], 200)
        self.assertEqual(self.admin("purge", "skill", "grill-me")[0], 0)
        self.assertEqual(self.call("GET", "/items/skill/grill-me/versions/1")[0], 404)
        self.assertEqual(self.admin("purge", "skill", "grill-me")[0], 1)


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
class TlsTest(unittest.TestCase):
    def test_https(self):
        import ssl
        d = Path(tempfile.mkdtemp())
        try:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                            "-keyout", str(d / "k.pem"), "-out", str(d / "c.pem")],
                           check=True, capture_output=True, timeout=60)
            app = ms.Marketplace(d / "m.db")
            server = ms.make_server(app, "127.0.0.1", 0, str(d / "c.pem"), str(d / "k.pem"), quiet=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            ctx = ssl.create_default_context(cafile=str(d / "c.pem"))
            url = f"https://127.0.0.1:{server.server_address[1]}/api/v1/info"
            with urllib.request.urlopen(url, context=ctx, timeout=10) as r:
                self.assertEqual(json.loads(r.read())["api"], 1)
            server.shutdown()
            server.server_close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
