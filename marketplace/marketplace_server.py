#!/usr/bin/env python3
"""Ticket Progress marketplace server.

People share flow profiles, stages and Claude Code skills here. The Ticket Progress app is
the client (the "Marketplace" tab of the Flows window). Python standard library only.

Start:     python3 marketplace_server.py serve --host 0.0.0.0 --port 8787
Help:      python3 marketplace_server.py --help

There are no passwords and no tokens. A user is only a name: the client sends it in the
header "X-User: <name>". The first upload with a name makes the user. Anyone who can reach
the server can use any name, so use it only on a network that you trust.

HTTP API (JSON). All paths start with /api/v1.
  GET    /info                                  server name, counts, limits
  GET    /me                                    your items                               (name)
  GET    /items?type=&q=&owner=&sort=&limit=&offset=
  GET    /items/<type>/<name>                   the item, its versions and the latest content
  GET    /items/<type>/<name>/versions/<n>      one version; ?download=1 counts an install
  PUT    /items/<type>/<name>[?dry_run=1]       {content, notes}: upload a new version  (name)
  DELETE /items/<type>/<name>                   hide your item                           (name)

<type> is flow, stage or skill.

The server keeps each version. A version does not change after the upload. Its SHA-256 is
over the exact JSON text in "content_json", so a client can check what it gets. When a stage
or a flow names a skill that is on this marketplace, the server pins that skill version
(name, version, SHA-256) at upload time.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import ssl
import sys
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SERVER_VERSION = "1.0.0"
TYPES = ("flow", "stage", "skill")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
STAGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ICON_RE = re.compile(r"^[a-z0-9-]{1,32}$")
SKILL_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,199}$")
PATH_PART_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")   # no hidden files, no ".."

MAX_BODY = 4 * 1024 * 1024
MAX_SKILL_FILES = 50
MAX_SKILL_FILE = 512 * 1024
MAX_SKILL_TOTAL = 2 * 1024 * 1024
MAX_PATH_DEPTH = 6
MAX_STAGES = 30
MAX_OUTPUTS = 8
USER_HEADER = "X-User"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  created REAL NOT NULL, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL,
  owner_id INTEGER NOT NULL REFERENCES users(id), created REAL NOT NULL, updated REAL NOT NULL,
  removed INTEGER NOT NULL DEFAULT 0, downloads INTEGER NOT NULL DEFAULT 0, UNIQUE(type, name));
CREATE TABLE IF NOT EXISTS versions (
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  created REAL NOT NULL, sha256 TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
  icon TEXT NOT NULL, notes TEXT NOT NULL, info TEXT NOT NULL, requires TEXT NOT NULL,
  content TEXT NOT NULL, PRIMARY KEY (item_id, version));
"""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Content checks. The server does not trust a client.
# ---------------------------------------------------------------------------
def text(value, field: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(400, f"{field} must be a string.")
    value = value.strip()
    if "\x00" in value:
        raise ApiError(400, f"{field} has a NUL character.")
    if required and not value:
        raise ApiError(400, f"{field} is missing.")
    if len(value) > limit:
        raise ApiError(400, f"{field} is longer than {limit} characters.")
    return value


def front_matter(md: str) -> dict:
    """The YAML front matter of a SKILL.md, simple form ("key: value", quotes, folded values)."""
    lines = md.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            key, value = m.group(1), m.group(2).strip()
            if re.fullmatch(r"[>|][-+]?", value):
                value = ""
            elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            out[key] = value
        elif key and re.match(r"^\s+\S", line):
            out[key] = f"{out[key]} {line.strip()}".strip()
    return out


def clean_stage(raw, where: str = "stage") -> dict:
    """A stage without local fields (skill_path, source): they have home folder paths."""
    if not isinstance(raw, dict):
        raise ApiError(400, f"{where} must be a JSON object.")
    icon = raw.get("icon") or "sparkle"
    if not isinstance(icon, str) or not ICON_RE.match(icon):
        raise ApiError(400, f"{where}.icon must be an icon name (a-z, 0-9, -).")
    skill = text(raw.get("skill"), f"{where}.skill", 200)
    if skill and not SKILL_REF_RE.match(skill):
        raise ApiError(400, f"{where}.skill is not a skill name.")
    gate = raw.get("gate", False)
    if not isinstance(gate, bool):
        raise ApiError(400, f"{where}.gate must be true or false.")
    out = {
        "name": text(raw.get("name"), f"{where}.name", 80, required=True),
        "icon": icon,
        "description": text(raw.get("description"), f"{where}.description", 300),
        "skill": skill,
        "gate": gate,
        "instructions": text(raw.get("instructions"), f"{where}.instructions", 8000),
    }
    outputs = clean_outputs(raw.get("outputs"), f"{where}.outputs")
    if outputs:  # only then: the SHA-256 of a stage with no outputs stays the same
        out["outputs"] = outputs
    return out


def clean_outputs(raw, where: str) -> list:
    """The results of a stage that need another way than "go on"."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_OUTPUTS:
        raise ApiError(400, f"{where} must be a list of max {MAX_OUTPUTS} outputs.")
    out = []
    for i, o in enumerate(raw, 1):
        oid = o.get("id") if isinstance(o, dict) else None
        if not isinstance(oid, str) or not STAGE_ID_RE.match(oid) or oid == "next" or any(x["id"] == oid for x in out):
            raise ApiError(400, f"{where}[{i}].id must be a different ID (a-z, 0-9, _ and -, not 'next').")
        out.append({"id": oid, "name": text(o.get("name"), f"{where}[{i}].name", 60, required=True),
                    "description": text(o.get("description"), f"{where}[{i}].description", 300)})
    return out


def clean_routes(raw, stages: list) -> list:
    """Where the outputs go in this flow: [{from, output, to, max}]."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_STAGES * MAX_OUTPUTS:
        raise ApiError(400, "profile.routes must be a list.")
    outputs = {s["id"]: [o["id"] for o in s.get("outputs", [])] for s in stages}
    out = []
    for i, r in enumerate(raw, 1):
        where = f"profile.routes[{i}]"
        if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in ("from", "output", "to")):
            raise ApiError(400, f"{where} must have from, output and to.")
        if r["output"] not in outputs.get(r["from"], []) or (r["to"] not in outputs and r["to"] not in ("next", "human")):
            raise ApiError(400, f"{where}: the stage or the output is not in the flow.")
        if any(x["from"] == r["from"] and x["output"] == r["output"] for x in out):
            raise ApiError(400, f"{where}: the output has two routes.")
        top = r.get("max", 3)
        if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= 20:
            raise ApiError(400, f"{where}.max must be from 1 to 20.")
        out.append({"from": r["from"], "output": r["output"], "to": r["to"], "max": top})
    return out


def check_path(path) -> None:
    if not isinstance(path, str) or not path or len(path) > 300:
        raise ApiError(400, "Each file must have a path.")
    parts = path.split("/")
    if len(parts) > MAX_PATH_DEPTH or not all(PATH_PART_RE.match(p) for p in parts):
        raise ApiError(400, f"Bad file path {path!r}. Use a relative path with letters, digits, "
                            "'.', '_' and '-'. Hidden files and '..' are not permitted.")


def clean_skill(content: dict, name: str):
    files = content.get("files")
    if not isinstance(files, list) or not files:
        raise ApiError(400, "content.files must be a list of files.")
    if len(files) > MAX_SKILL_FILES:
        raise ApiError(400, f"A skill can have a maximum of {MAX_SKILL_FILES} files.")
    out, seen, total, skill_md = [], set(), 0, None
    for f in files:
        if not isinstance(f, dict):
            raise ApiError(400, "Each file must be a JSON object.")
        path = f.get("path")
        check_path(path)
        if path.lower() in seen:     # also stops "a.md" and "A.md" on a case-insensitive disk
            raise ApiError(400, f"The file {path!r} is in the list two times.")
        seen.add(path.lower())
        if ("text" in f) == ("base64" in f):
            raise ApiError(400, f"The file {path!r} must have 'text' or 'base64'.")
        if "text" in f:
            body = f["text"]
            if not isinstance(body, str) or "\x00" in body:
                raise ApiError(400, f"The text of {path!r} is not valid text.")
            size = len(body.encode("utf-8"))
            entry = {"path": path, "text": body}
        else:
            try:
                data = base64.b64decode(f["base64"], validate=True)
            except Exception:
                raise ApiError(400, f"The base64 of {path!r} is not valid.") from None
            size = len(data)
            entry = {"path": path, "base64": base64.b64encode(data).decode("ascii")}
        if size > MAX_SKILL_FILE:
            raise ApiError(400, f"The file {path!r} is larger than {MAX_SKILL_FILE // 1024} KB.")
        total += size
        if total > MAX_SKILL_TOTAL:
            raise ApiError(400, f"The skill is larger than {MAX_SKILL_TOTAL // 1024} KB.")
        if path == "SKILL.md":
            if "text" not in entry:
                raise ApiError(400, "SKILL.md must be text.")
            skill_md = entry["text"]
        out.append(entry)
    if skill_md is None:
        raise ApiError(400, "The skill must have a SKILL.md file at the top.")
    fm = front_matter(skill_md)
    if fm.get("name", "").strip() != name:
        raise ApiError(400, f"The 'name' in the front matter of SKILL.md must be {name!r}, "
                            "the same as the marketplace name.")
    description = fm.get("description", "").strip()
    if not description:
        raise ApiError(400, "SKILL.md must have a 'description' in its front matter.")
    out.sort(key=lambda e: e["path"])
    info = {"files": len(out), "size": total,
            "user_invoked": fm.get("disable-model-invocation", "").lower() in ("true", "yes")}
    return {"files": out}, name, description[:300], "", [], info


def clean_flow(content: dict):
    profile = content.get("profile")
    if not isinstance(profile, dict):
        raise ApiError(400, "content.profile must be a JSON object.")
    name = text(profile.get("name"), "profile.name", 80, required=True)
    description = text(profile.get("description"), "profile.description", 300)
    stages = content.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ApiError(400, "A flow must have at least one stage.")
    if len(stages) > MAX_STAGES:
        raise ApiError(400, f"A flow can have a maximum of {MAX_STAGES} stages.")
    out, ids = [], set()
    for i, raw in enumerate(stages, 1):
        sid = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(sid, str) or not STAGE_ID_RE.match(sid):
            raise ApiError(400, f"stages[{i}].id must be a stage ID (a-z, 0-9, _ and -).")
        if sid in ids:
            raise ApiError(400, f"The stage ID {sid!r} is in the flow two times.")
        ids.add(sid)
        out.append({"id": sid, **clean_stage(raw, f"stages[{i}]")})
    refs = [s["skill"] for s in out if s["skill"]]
    info = {"stages": len(out), "gates": sum(s["gate"] for s in out)}
    routes = clean_routes(profile.get("routes"), out)
    return ({"profile": {"name": name, "description": description, **({"routes": routes} if routes else {})},
             "stages": out},
            name, description, "steps", refs, info)


def clean_content(type_: str, name: str, content):
    """-> (content, title, description, icon, skill names, info)"""
    if not isinstance(content, dict):
        raise ApiError(400, "content must be a JSON object.")
    if type_ == "skill":
        return clean_skill(content, name)
    if type_ == "flow":
        return clean_flow(content)
    stage = clean_stage(content.get("stage"))
    info = {"gate": stage["gate"], "skill": stage["skill"]}
    return ({"stage": stage}, stage["name"], stage["description"], stage["icon"],
            [stage["skill"]] if stage["skill"] else [], info)


def canonical(content) -> str:
    return json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
def default_db_path() -> Path:
    if os.environ.get("MARKETPLACE_DB"):
        return Path(os.environ["MARKETPLACE_DB"]).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "ticket-progress-marketplace" / "marketplace.db"


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=15, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
    finally:
        db.close()


SUMMARY_SQL = """
SELECT i.id, i.type, i.name, u.name AS owner, i.created, i.updated, i.downloads, i.removed,
       v.version, v.title, v.description, v.icon, v.sha256, v.info
FROM items i JOIN users u ON u.id = i.owner_id
JOIN versions v ON v.item_id = i.id
 AND v.version = (SELECT MAX(version) FROM versions WHERE item_id = i.id)
"""


def summary(row) -> dict:
    out = {k: row[k] for k in ("type", "name", "owner", "created", "updated", "downloads",
                               "version", "title", "description", "icon", "sha256")}
    out["info"] = json.loads(row["info"])
    if row["removed"]:
        out["removed"] = True
    return out


# ---------------------------------------------------------------------------
# The application (no HTTP code here, so that the tests and the admin commands can use it)
# ---------------------------------------------------------------------------
class RateLimit:
    def __init__(self):
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def check(self, key: str, limit: int, window: float) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 10000:
                self._hits.clear()
            hits = [t for t in self._hits.get(key, []) if now - t < window]
            if len(hits) >= limit:
                raise ApiError(429, "Too many requests. Wait some minutes and try again.")
            hits.append(now)
            self._hits[key] = hits


class Marketplace:
    def __init__(self, db_path: Path, name: str = "Ticket Progress marketplace", write_limit: int = 60):
        self.db_path = db_path
        self.name = name
        self.write_limit = write_limit          # uploads and deletes per client address and 10 minutes
        self.limits = RateLimit()
        init_db(db_path)
        with closing(self.db()) as db:
            # A database from version 1.0 has a token column. Users have no tokens now.
            cols = [r["name"] for r in db.execute("PRAGMA table_info(users)")]
            self._old_token_column = "token_hash" in cols

    # ---- helpers ----
    def db(self) -> sqlite3.Connection:
        return connect(self.db_path)

    @staticmethod
    def user_name(header: str | None) -> str:
        name = (header or "").strip().lower()
        if not name:
            raise ApiError(401, "Your name is necessary. Set it in the app: Marketplace, Account.")
        if not NAME_RE.match(name):
            raise ApiError(400, "A user name has 1 to 64 characters: a-z, 0-9 and '-'.")
        return name

    def need_user(self, db, header: str | None):
        """The user with this name. A new name makes a new user (no password)."""
        name = self.user_name(header)
        row = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        if not row:
            self.add_user(name, db)
            row = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        if row["disabled"]:
            raise ApiError(403, f"The admin stopped the user {name!r}.")
        return row

    @staticmethod
    def check_type_name(type_: str, name: str) -> None:
        if type_ not in TYPES:
            raise ApiError(404, f"Unknown type {type_!r}. Use flow, stage or skill.")
        if not NAME_RE.match(name):
            raise ApiError(400, "A name has 1 to 64 characters: a-z, 0-9 and '-'. "
                                "The first character is a letter or a digit.")

    def item_row(self, db, type_: str, name: str):
        return db.execute("SELECT i.*, u.name AS owner FROM items i JOIN users u ON u.id = i.owner_id "
                          "WHERE i.type = ? AND i.name = ?", (type_, name)).fetchone()

    @staticmethod
    def latest(db, item_id: int):
        return db.execute("SELECT * FROM versions WHERE item_id = ? ORDER BY version DESC LIMIT 1",
                          (item_id,)).fetchone()

    def resolve_requires(self, db, refs: list[str]) -> dict:
        skills, external = [], []
        for ref in sorted(set(refs)):
            row = None
            if NAME_RE.match(ref):
                row = db.execute(SUMMARY_SQL + " WHERE i.type = 'skill' AND i.name = ? AND i.removed = 0",
                                 (ref,)).fetchone()
            if row:
                skills.append({"name": ref, "version": row["version"], "sha256": row["sha256"],
                               "owner": row["owner"]})
            else:
                external.append(ref)
        return {"skills": skills, "external": external}

    @staticmethod
    def version_out(item, v) -> dict:
        return {"type": item["type"], "name": item["name"], "owner": item["owner"],
                "version": v["version"], "created": v["created"], "sha256": v["sha256"],
                "title": v["title"], "description": v["description"], "icon": v["icon"],
                "notes": v["notes"], "info": json.loads(v["info"]),
                "requires": json.loads(v["requires"]), "content_json": v["content"]}

    # ---- API ----
    def info(self) -> dict:
        with closing(self.db()) as db:
            counts = {t: 0 for t in TYPES}
            for row in db.execute("SELECT type, COUNT(*) AS n FROM items WHERE removed = 0 GROUP BY type"):
                counts[row["type"]] = row["n"]
        return {"name": self.name, "server_version": SERVER_VERSION, "api": 1,
                "users": "name", "counts": counts,
                "limits": {"skill_files": MAX_SKILL_FILES, "skill_file_bytes": MAX_SKILL_FILE,
                           "skill_bytes": MAX_SKILL_TOTAL, "stages": MAX_STAGES}}

    def add_user(self, name: str, db=None) -> None:
        """Make a user. Nothing happens if the user exists."""
        own = db is None
        db = db or self.db()
        try:
            if self._old_token_column:
                db.execute("INSERT OR IGNORE INTO users (name, token_hash, created) VALUES (?, ?, ?)",
                           (name, f"no-token:{name}", time.time()))
            else:
                db.execute("INSERT OR IGNORE INTO users (name, created) VALUES (?, ?)", (name, time.time()))
        finally:
            if own:
                db.close()

    def me(self, header: str | None) -> dict:
        name = self.user_name(header)
        with closing(self.db()) as db:
            row = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
            rows = db.execute(SUMMARY_SQL + " WHERE i.owner_id = ? ORDER BY i.updated DESC",
                              (row["id"],)).fetchall() if row else []
        return {"name": name, "disabled": bool(row and row["disabled"]), "items": [summary(r) for r in rows]}

    def list_items(self, query: dict) -> dict:
        def one(key, default=""):
            return (query.get(key) or [default])[0]
        where, args = ["i.removed = 0"], []
        type_ = one("type")
        if type_:
            if type_ not in TYPES:
                raise ApiError(400, "type must be flow, stage or skill.")
            where.append("i.type = ?")
            args.append(type_)
        if one("owner"):
            where.append("u.name = ?")
            args.append(one("owner"))
        for word in one("q").split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(i.name LIKE ? ESCAPE '\\' OR v.title LIKE ? ESCAPE '\\' "
                         "OR v.description LIKE ? ESCAPE '\\')")
            args += [like, like, like]
        order = {"popular": "i.downloads DESC, i.updated DESC", "new": "i.updated DESC",
                 "name": "i.name ASC"}.get(one("sort", "popular"))
        if not order:
            raise ApiError(400, "sort must be popular, new or name.")
        try:
            limit = max(1, min(200, int(one("limit", "50"))))
            offset = max(0, int(one("offset", "0")))
        except ValueError:
            raise ApiError(400, "limit and offset must be numbers.") from None
        sql_where = " WHERE " + " AND ".join(where)
        with closing(self.db()) as db:
            total = db.execute("SELECT COUNT(*) FROM (" + SUMMARY_SQL + sql_where + ")", args).fetchone()[0]
            rows = db.execute(SUMMARY_SQL + sql_where + f" ORDER BY {order} LIMIT ? OFFSET ?",
                              args + [limit, offset]).fetchall()
        return {"items": [summary(r) for r in rows], "total": total}

    def get_item(self, type_: str, name: str) -> dict:
        self.check_type_name(type_, name)
        with closing(self.db()) as db:
            row = db.execute(SUMMARY_SQL + " WHERE i.type = ? AND i.name = ? AND i.removed = 0",
                             (type_, name)).fetchone()
            if not row:
                raise ApiError(404, f"There is no {type_} {name!r} on this marketplace.")
            versions = db.execute("SELECT version, created, sha256, notes FROM versions WHERE item_id = ? "
                                  "ORDER BY version DESC", (row["id"],)).fetchall()
            item = self.item_row(db, type_, name)
            latest = self.latest(db, row["id"])
        out = summary(row)
        out["versions"] = [dict(v) for v in versions]
        out["latest"] = self.version_out(item, latest)
        return out

    def get_version(self, type_: str, name: str, version: str, count: bool) -> dict:
        self.check_type_name(type_, name)
        if not version.isdigit():
            raise ApiError(400, "The version must be a number.")
        with closing(self.db()) as db:
            item = self.item_row(db, type_, name)
            v = item and db.execute("SELECT * FROM versions WHERE item_id = ? AND version = ?",
                                    (item["id"], int(version))).fetchone()
            if not v:
                raise ApiError(404, f"There is no version {version} of {type_} {name!r}.")
            if count:
                db.execute("UPDATE items SET downloads = downloads + 1 WHERE id = ?", (item["id"],))
        return self.version_out(item, v)

    def put_item(self, type_: str, name: str, body: dict, auth: str | None, dry_run: bool,
                 client: str = "") -> tuple[int, dict]:
        self.check_type_name(type_, name)
        notes = text(body.get("notes"), "notes", 500)
        content, title, description, icon, refs, info = clean_content(type_, name, body.get("content"))
        content_json = canonical(content)
        sha = sha256_text(content_json)
        db = self.db()
        try:
            self.limits.check(f"write:{client}", self.write_limit, 600)
            db.execute("BEGIN IMMEDIATE")
            user = self.need_user(db, auth) if not dry_run else self._dry_user(db, auth)
            item = self.item_row(db, type_, name)
            if item and item["owner_id"] != user["id"]:
                raise ApiError(409, f"The {type_} name {name!r} belongs to {item['owner']}. "
                                    "Choose another name.")
            latest = self.latest(db, item["id"]) if item else None
            out = {"type": type_, "name": name, "sha256": sha, "new_item": item is None,
                   "dry_run": dry_run, "unchanged": False}
            if latest and latest["sha256"] == sha:
                out.update(version=latest["version"], unchanged=True, requires=json.loads(latest["requires"]))
                if not dry_run and item["removed"]:
                    db.execute("UPDATE items SET removed = 0, updated = ? WHERE id = ?", (time.time(), item["id"]))
                db.execute("ROLLBACK" if dry_run else "COMMIT")
                return 200, out
            requires = self.resolve_requires(db, refs)
            version = latest["version"] + 1 if latest else 1
            out.update(version=version, requires=requires)
            if dry_run:
                db.execute("ROLLBACK")
                return 200, out
            now = time.time()
            if item:
                item_id = item["id"]
                db.execute("UPDATE items SET updated = ?, removed = 0 WHERE id = ?", (now, item_id))
            else:
                item_id = db.execute("INSERT INTO items (type, name, owner_id, created, updated) "
                                     "VALUES (?, ?, ?, ?, ?)", (type_, name, user["id"], now, now)).lastrowid
            db.execute("INSERT INTO versions (item_id, version, created, sha256, title, description, icon, "
                       "notes, info, requires, content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (item_id, version, now, sha, title, description, icon, notes,
                        json.dumps(info), json.dumps(requires), content_json))
            db.execute("COMMIT")
            return 201, out
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def _dry_user(self, db, header):
        """For a dry run: the user, or a stand-in for a name that is not used yet."""
        name = self.user_name(header)
        row = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        if row and row["disabled"]:
            raise ApiError(403, f"The admin stopped the user {name!r}.")
        return row or {"id": None, "name": name}

    def delete_item(self, type_: str, name: str, auth: str | None, client: str = "") -> dict:
        self.check_type_name(type_, name)
        with closing(self.db()) as db:
            self.limits.check(f"write:{client}", self.write_limit, 600)
            user = self.need_user(db, auth)
            item = self.item_row(db, type_, name)
            if not item or item["removed"]:
                raise ApiError(404, f"There is no {type_} {name!r} on this marketplace.")
            if item["owner_id"] != user["id"]:
                raise ApiError(403, f"Only {item['owner']} can remove this {type_}.")
            db.execute("UPDATE items SET removed = 1, updated = ? WHERE id = ?", (time.time(), item["id"]))
        return {"type": type_, "name": name, "removed": True}

    # ---- routing ----
    def route(self, method: str, path: str, headers, read_body, client: str) -> tuple[int, object]:
        url = urlsplit(path)
        query = parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        if not parts and method == "GET":
            return 200, f"{self.name}. This is the server of the Ticket Progress app. API: /api/v1/info\n"
        if parts[:2] != ["api", "v1"]:
            raise ApiError(404, "Not found. The API is at /api/v1.")
        rest, auth = parts[2:], headers.get(USER_HEADER)

        def flag(key):
            return (query.get(key) or [""])[0] in ("1", "true", "yes")

        if rest == ["info"] and method == "GET":
            return 200, self.info()
        if rest == ["me"] and method == "GET":
            return 200, self.me(auth)
        if rest == ["items"] and method == "GET":
            return 200, self.list_items(query)
        if len(rest) == 3 and rest[0] == "items":
            if method == "GET":
                return 200, self.get_item(rest[1], rest[2])
            if method == "PUT":
                return self.put_item(rest[1], rest[2], read_body(), auth, flag("dry_run"), client)
            if method == "DELETE":
                return 200, self.delete_item(rest[1], rest[2], auth, client)
            raise ApiError(405, "Use GET, PUT or DELETE.")
        if len(rest) == 5 and rest[0] == "items" and rest[3] == "versions" and method == "GET":
            return 200, self.get_version(rest[1], rest[2], rest[4], flag("download"))
        raise ApiError(404, "Not found.")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = f"TicketProgressMarketplace/{SERVER_VERSION}"
    protocol_version = "HTTP/1.1"
    timeout = 30

    def setup(self):
        super().setup()
        if isinstance(self.connection, ssl.SSLSocket):
            self.connection.do_handshake()     # in this thread, not in the accept loop

    def log_message(self, fmt, *args):
        if not self.server.quiet:
            sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

    def _read_body(self) -> dict:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ApiError(411, "Send the body with a Content-Length.")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, f"The body is larger than {MAX_BODY // (1024 * 1024)} MB.")
        raw = self.rfile.read(length)
        self._body_read = True
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "The body is not valid JSON.") from None
        if not isinstance(body, dict):
            raise ApiError(400, "The body must be a JSON object.")
        return body

    def _handle(self, method: str):
        self._body_read = False
        try:
            status, body = self.server.app.route(method, self.path, self.headers, self._read_body,
                                                 self.client_address[0])
        except ApiError as e:
            status, body = e.status, {"error": e.message}
        except Exception as e:     # noqa: BLE001 - one bad request must not stop the server
            sys.stderr.write(f"marketplace: error on {method} {self.path}: {e!r}\n")
            status, body = 500, {"error": "Internal server error."}
        if not self._body_read and self.headers.get("Content-Length") not in (None, "0"):
            self.close_connection = True   # the body was not read: do not reuse the connection
        if isinstance(body, str):
            data, ctype = body.encode("utf-8"), "text/plain; charset=utf-8"
        else:
            data, ctype = json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, app: Marketplace, quiet: bool = False):
        super().__init__(address, Handler)
        self.app = app
        self.quiet = quiet

    def handle_error(self, request, client_address):
        if not self.quiet:
            sys.stderr.write(f"marketplace: connection error from {client_address[0]}: "
                             f"{sys.exc_info()[1]!r}\n")


def make_server(app: Marketplace, host: str, port: int, cert: str = "", key: str = "",
                quiet: bool = False) -> Server:
    server = Server((host, port), app, quiet)
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key or None)
        server.socket = ctx.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def cmd_serve(args) -> int:
    app = Marketplace(args.db, name=args.name)
    server = make_server(app, args.host, args.port, args.cert, args.key, args.quiet)
    scheme = "https" if args.cert else "http"
    print(f"{args.name}: {scheme}://{args.host}:{server.server_address[1]}  (database {args.db})", flush=True)
    if not is_loopback(args.host):
        print("WARNING: there are no passwords. All people who can reach this address can upload, "
              "with any user name, also the name of another person. Use it only on a network "
              "that you trust.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def admin_db(args) -> sqlite3.Connection:
    init_db(args.db)
    return connect(args.db)


def cmd_user_disable(args, disabled: int) -> int:
    with closing(admin_db(args)) as db:
        n = db.execute("UPDATE users SET disabled = ? WHERE name = ?", (disabled, args.name)).rowcount
    if not n:
        print(f"No user {args.name!r}.", file=sys.stderr)
        return 1
    print(f"{args.name}: {'disabled' if disabled else 'enabled'}")
    return 0


def cmd_users(args) -> int:
    with closing(admin_db(args)) as db:
        for r in db.execute("SELECT u.name, u.created, u.disabled, COUNT(i.id) AS n FROM users u "
                            "LEFT JOIN items i ON i.owner_id = u.id GROUP BY u.id ORDER BY u.name"):
            when = time.strftime("%Y-%m-%d", time.localtime(r["created"]))
            print(f"{r['name']:24} {when}  items {r['n']:3}{'  DISABLED' if r['disabled'] else ''}")
    return 0


def cmd_items(args) -> int:
    with closing(admin_db(args)) as db:
        for r in db.execute(SUMMARY_SQL + " ORDER BY i.type, i.name"):
            print(f"{r['type']:6} {r['name']:32} v{r['version']:<3} {r['owner']:16} "
                  f"downloads {r['downloads']:4}{'  REMOVED' if r['removed'] else ''}")
    return 0


def cmd_remove(args, purge: bool) -> int:
    with closing(admin_db(args)) as db:
        if purge:
            n = db.execute("DELETE FROM items WHERE type = ? AND name = ?", (args.type, args.name)).rowcount
        else:
            n = db.execute("UPDATE items SET removed = 1 WHERE type = ? AND name = ?",
                           (args.type, args.name)).rowcount
    if not n:
        print(f"No {args.type} {args.name!r}.", file=sys.stderr)
        return 1
    print(f"{args.type} {args.name}: {'deleted with all versions' if purge else 'hidden'}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ticket Progress marketplace server (flows, stages, skills).")
    p.add_argument("--db", type=Path, default=default_db_path(),
                   help="SQLite database (default: $MARKETPLACE_DB or ~/.local/share/ticket-progress-marketplace/marketplace.db)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="start the HTTP server")
    s.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1; 0.0.0.0 = all)")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--name", default=os.environ.get("MARKETPLACE_NAME", "Ticket Progress marketplace"))
    s.add_argument("--cert", default="", help="TLS certificate (PEM). With --key, the server uses HTTPS.")
    s.add_argument("--key", default="", help="TLS private key (PEM)")
    s.add_argument("--quiet", action="store_true", help="no request log")

    s = sub.add_parser("user-disable", help="stop a user name: it cannot upload or remove (its items stay)")
    s.add_argument("name")
    s = sub.add_parser("user-enable", help="start a stopped user name again")
    s.add_argument("name")
    sub.add_parser("users", help="list the user names")
    sub.add_parser("items", help="list all items, also the hidden items")
    for cmd, helptext in (("remove", "hide an item (its versions stay for the flows that pin them)"),
                          ("purge", "delete an item and all its versions")):
        s = sub.add_parser(cmd, help=helptext)
        s.add_argument("type", choices=TYPES)
        s.add_argument("name")

    args = p.parse_args(argv)
    try:
        return {
            "serve": cmd_serve,
            "user-disable": lambda a: cmd_user_disable(a, 1),
            "user-enable": lambda a: cmd_user_disable(a, 0),
            "users": cmd_users,
            "items": cmd_items,
            "remove": lambda a: cmd_remove(a, False),
            "purge": lambda a: cmd_remove(a, True),
        }[args.cmd](args)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
