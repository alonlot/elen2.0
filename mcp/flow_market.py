#!/usr/bin/env python3
"""The Flow marketplace: a GitLab repository, shown as it is.

The repository has the same layout as the local flows folder, plus the skills:

    profiles/<id>.md        a flow (profile) file
    stages/<id>.md          a stage file
    skills/<name>/...       a Claude Code skill folder (SKILL.md and its files)
    README.md               optional, the apps show it

Git keeps the history, so there are no versions, accounts or ratings. The apps show what is
on the branch (normally master), install items into the flows folder and ~/.claude/skills,
and publish: a new branch with one commit, a merge request, and a merge into the branch.

Settings: <config dir>/marketplace.json (mode 0600), or FLOW_MARKET_CONFIG:
    {"gitlab_url": "https://gitlab.com", "project": "group/flows", "branch": "master", "token": "..."}
The token is a GitLab personal (or project) access token with the "api" scope. It is sent
only to gitlab_url, and only over HTTPS (http is accepted for 127.0.0.1 and localhost).

CLI (for the GTK app; JSON on stdout, exit code 1 on an error):
    flow_market.py config                 the settings, without the token
    flow_market.py set-config < JSON      change the settings ("token": "" clears it)
    flow_market.py list                   the items of the repository and their local state
    flow_market.py install TYPE ID [--replace]
    flow_market.py publish TYPE ID [--message TEXT]
TYPE is flow, stage or skill.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_progress_mcp as tp  # noqa: E402

TYPES = ("flow", "stage", "skill")
SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PATH_PART_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
MAX_FILE = 512 * 1024
MAX_SKILL_FILES = 50
MAX_SKILL_TOTAL = 2 * 1024 * 1024
MAX_ARCHIVE = 20 * 1024 * 1024
MAX_DEPTH = 6
TIMEOUT = 30
SKIP_NAMES = {".git", "__pycache__", ".marketplace.json", ".DS_Store"}


class MarketError(Exception):
    pass


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def config_path() -> Path:
    custom = os.environ.get("FLOW_MARKET_CONFIG")
    return Path(custom).expanduser() if custom else tp.config_dir() / "marketplace.json"


def load_config() -> dict:
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    out = {
        "gitlab_url": str(raw.get("gitlab_url") or "https://gitlab.com").rstrip("/"),
        "project": str(raw.get("project") or ""),
        "branch": str(raw.get("branch") or "master"),
        "token": str(raw.get("token") or ""),
    }
    out["token"] = os.environ.get("FLOW_GITLAB_TOKEN") or out["token"]
    return out


def public_config(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    return {k: cfg[k] for k in ("gitlab_url", "project", "branch")} | {"has_token": bool(cfg["token"])}


def check_url(url: str) -> str:
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname or u.path not in ("", "/") or u.query or u.username:
        raise MarketError(f"The GitLab address must be like https://gitlab.example.com, not {url!r}.")
    if u.scheme == "http" and u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise MarketError("Use https: the token must not go over the network as plain text.")
    return f"{u.scheme}://{u.netloc}"


def save_config(new: dict) -> dict:
    """Change the settings. A missing key keeps its value; "token": "" clears the token."""
    if not isinstance(new, dict):
        raise MarketError("The settings must be a JSON object.")
    cur = load_config()
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        cur["token"] = str(raw.get("token") or "")  # not the environment token
    except (OSError, ValueError, AttributeError):
        cur["token"] = ""
    if "gitlab_url" in new:
        cur["gitlab_url"] = check_url(str(new["gitlab_url"]).strip())
    if "project" in new:
        project = str(new["project"]).strip().strip("/")
        if project and (not re.fullmatch(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+){1,5}", project)
                        or any(x in (".", "..") for x in project.split("/"))):
            raise MarketError("The project must be its path, like group/flows or group/sub/flows.")
        cur["project"] = project
    if "branch" in new:
        branch = str(new["branch"]).strip() or "master"
        if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", branch) or ".." in branch:
            raise MarketError("The branch name is not valid.")
        cur["branch"] = branch
    if "token" in new:
        token = str(new["token"]).strip()
        if token and not re.fullmatch(r"[A-Za-z0-9_.\-]{8,200}", token):
            raise MarketError("The token has characters that a GitLab token does not have.")
        cur["token"] = token
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=1)
    if not tp.IS_WINDOWS:
        os.chmod(tmp, 0o600)
    tp.replace_file(tmp, path)
    return public_config(load_config())


# ---------------------------------------------------------------------------
# GitLab API
# ---------------------------------------------------------------------------

class GitLab:
    def __init__(self, cfg: dict | None = None):
        cfg = cfg or load_config()
        if not cfg["project"]:
            raise MarketError("Set the GitLab project of the marketplace first (Settings).")
        self.base = check_url(cfg["gitlab_url"])
        self.project = cfg["project"]
        self.branch = cfg["branch"]
        self.token = cfg["token"]
        self.pid = urllib.parse.quote(self.project, safe="")

    def _request(self, method: str, path: str, body: Any = None, raw: bool = False) -> Any:
        url = f"{self.base}/api/v4/projects/{self.pid}{path}"
        headers = {"Accept": "application/json", "User-Agent": "flow-marketplace"}
        if self.token:
            headers["PRIVATE-TOKEN"] = self.token
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                content = resp.read(MAX_ARCHIVE + 1)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                err = json.loads(e.read(20000) or b"{}")
                detail = err.get("message") or err.get("error") or ""
            except (ValueError, OSError):
                pass
            if isinstance(detail, (dict, list)):
                detail = json.dumps(detail)[:300]
            hint = {401: " Check the token (Settings).",
                    403: " The token needs the 'api' scope and Developer access to the project.",
                    404: " Check the GitLab address and the project path (Settings)."}.get(e.code, "")
            raise MarketError(f"GitLab: {e.code} {detail or e.reason}.{hint}") from None
        except (urllib.error.URLError, OSError) as e:
            raise MarketError(f"Cannot reach {self.base}: {getattr(e, 'reason', e)}") from None
        if len(content) > MAX_ARCHIVE:
            raise MarketError("The answer of GitLab is too large (over 20 MB).")
        if raw:
            return content
        try:
            return json.loads(content) if content else {}
        except ValueError:
            raise MarketError("GitLab did not send JSON. Check the GitLab address.") from None

    def project_info(self) -> dict:
        return self._request("GET", "")

    def head(self) -> dict:
        b = self._request("GET", f"/repository/branches/{urllib.parse.quote(self.branch, safe='')}")
        return b.get("commit") or {}

    def files(self) -> dict[str, bytes]:
        """All the files of the branch (from one archive)."""
        data = self._request("GET", f"/repository/archive.tar.gz?sha={urllib.parse.quote(self.branch, safe='')}",
                             raw=True)
        return read_archive(data)

    def commit(self, branch: str, message: str, actions: list[dict]) -> dict:
        return self._request("POST", "/repository/commits", {
            "branch": branch, "start_branch": self.branch, "commit_message": message, "actions": actions})

    def merge_request(self, source: str, title: str, description: str) -> dict:
        return self._request("POST", "/merge_requests", {
            "source_branch": source, "target_branch": self.branch, "title": title,
            "description": description, "remove_source_branch": True})

    def merge(self, iid: int, wait: float = 20.0) -> dict:
        """Merge, after GitLab has checked the merge request. Returns the merge request."""
        end = time.monotonic() + wait
        while True:
            mr = self._request("GET", f"/merge_requests/{iid}")
            status = mr.get("detailed_merge_status") or mr.get("merge_status") or ""
            if status not in ("checking", "unchecked", "preparing", "approvals_syncing") or time.monotonic() > end:
                break
            time.sleep(0.5)
        return self._request("PUT", f"/merge_requests/{iid}/merge", {"should_remove_source_branch": True})


def read_archive(data: bytes) -> dict[str, bytes]:
    """{path: content} of the regular files in a GitLab archive. The first folder (project-sha)
    is removed. Links, devices and too large files are left out."""
    out: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for m in tar:
                if not m.isfile() or m.size > MAX_FILE:
                    continue
                parts = m.name.split("/")[1:]
                if not parts or not all(PATH_PART_RE.match(p) for p in parts) or len(parts) > MAX_DEPTH + 2:
                    continue
                total += m.size
                if total > MAX_ARCHIVE:
                    raise MarketError("The repository is too large (over 20 MB of files).")
                f = tar.extractfile(m)
                if f:
                    out["/".join(parts)] = f.read()
    except (tarfile.TarError, OSError, EOFError) as e:
        raise MarketError(f"Cannot read the archive of the repository: {e}") from None
    return out


# ---------------------------------------------------------------------------
# The repository as items
# ---------------------------------------------------------------------------

def _text(data: bytes) -> str:
    return data.decode("utf-8")


def repo_items(files: dict[str, bytes]) -> tuple[dict, list[str]]:
    """({"flow": {id: item}, "stage": {...}, "skill": {...}}, problems)."""
    items: dict[str, dict] = {"flow": {}, "stage": {}, "skill": {}}
    problems: list[str] = []
    for path, data in sorted(files.items()):
        parts = path.split("/")
        if len(parts) == 2 and parts[0] in ("profiles", "stages") and parts[1].endswith(".md"):
            iid = parts[1][:-3]
            if not tp.FLOW_ID_RE.match(iid):
                problems.append(f"{path}: the file name is not an ID")
                continue
            try:
                front, body = tp.fm_read(_text(data))
            except (UnicodeDecodeError, ValueError) as e:
                problems.append(f"{path}: {e}")
                continue
            if not isinstance(front.get("name"), str) or not front["name"].strip():
                problems.append(f"{path}: 'name' is missing")
                continue
            if parts[0] == "stages":
                items["stage"][iid] = {"type": "stage", "id": iid, "name": front["name"],
                                       "description": str(front.get("description") or ""),
                                       "icon": str(front.get("icon") or "sparkle"),
                                       "skill": str(front.get("skill") or ""), "gate": front.get("gate") is True,
                                       "front": front, "body": body, "path": path}
            else:
                order = front.get("stages")
                if not isinstance(order, list) or not order:
                    problems.append(f"{path}: 'stages' must be a list of stage IDs")
                    continue
                items["flow"][iid] = {"type": "flow", "id": iid, "name": front["name"],
                                      "description": str(front.get("description") or ""),
                                      "stages": [str(x) for x in order], "front": front, "body": body, "path": path}
        elif len(parts) >= 3 and parts[0] == "skills" and SKILL_NAME_RE.match(parts[1]):
            sk = items["skill"].setdefault(parts[1], {"type": "skill", "id": parts[1], "name": parts[1],
                                                      "description": "", "files": {}})
            sk["files"]["/".join(parts[2:])] = data
    for name, sk in list(items["skill"].items()):
        if "SKILL.md" not in sk["files"]:
            problems.append(f"skills/{name}: no SKILL.md")
            del items["skill"][name]
            continue
        try:
            front, _ = tp.fm_read(_text(sk["files"]["SKILL.md"])[:20000])
            sk["description"] = str(front.get("description") or "")[:300]
        except (UnicodeDecodeError, ValueError):
            pass
    for fid, fl in items["flow"].items():
        missing = [s for s in fl["stages"] if s not in items["stage"]]
        if missing:
            problems.append(f"profiles/{fid}.md: no stage file for {', '.join(missing)}")
        fl["skills"] = sorted({items["stage"][s]["skill"] for s in fl["stages"]
                               if s in items["stage"] and items["stage"][s]["skill"] in items["skill"]})
    return items, problems


def source_of(gl: GitLab, type_: str, name: str) -> dict:
    return {"server": f"{gl.base}/{gl.project}", "type": type_, "name": name, "version": 1}


def stage_repo_text(st: dict) -> str:
    """A stage as it is in the repository: no local path, no source."""
    return tp.stage_file_text({**st, "skill_path": "", "source": None,
                               "instructions": st.get("instructions") or st.get("body") or ""})


def profile_repo_text(pr: dict) -> str:
    return tp.profile_file_text({**pr, "source": None, "notes": pr.get("notes") or pr.get("body") or ""})


def _front_to_stage(front: dict, body: str) -> dict:
    return {"name": front["name"], "icon": front.get("icon") or "sparkle",
            "description": str(front.get("description") or ""), "skill": str(front.get("skill") or ""),
            "gate": front.get("gate") is True, "instructions": body}


def _front_to_profile(front: dict, body: str) -> dict:
    return {"name": front["name"], "description": str(front.get("description") or ""),
            "stages": [str(x) for x in front.get("stages") or []], "notes": body}


def skills_root() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser() / "skills"


def local_skill_files(folder: Path) -> dict[str, bytes]:
    """The files of a local skill folder, with the same limits as the repository."""
    out: dict[str, bytes] = {}
    total = 0
    for dirpath, dirnames, filenames in os.walk(folder):
        rel = Path(dirpath).relative_to(folder)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES and not d.startswith(".")
                             and len(rel.parts) < MAX_DEPTH)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if name in SKIP_NAMES or name.startswith(".") or p.is_symlink() or not p.is_file():
                continue
            parts = [*rel.parts, name]
            if not all(PATH_PART_RE.match(x) for x in parts):
                continue
            size = p.stat().st_size
            if size > MAX_FILE:
                raise MarketError(f"{p} is over 512 KB. Remove it from the skill or make it smaller.")
            total += size
            if len(out) >= MAX_SKILL_FILES or total > MAX_SKILL_TOTAL:
                raise MarketError(f"The skill {folder.name} has too many files (max {MAX_SKILL_FILES}, 2 MB).")
            out["/".join(parts)] = p.read_bytes()
    return out


def local_state(items: dict) -> None:
    """Add "state" to each item: "installed" (the same), "different" or "new"."""
    raw, _ = tp.read_flows_folder(tp.ensure_flows_folder())
    for sid, st in items["stage"].items():
        loc = raw["stages"].get(sid)
        st["state"] = "new" if not loc else (
            "installed" if stage_repo_text(loc) == stage_repo_text(_front_to_stage(st["front"], st["body"]))
            else "different")
    for name, sk in items["skill"].items():
        folder = skills_root() / name
        if not (folder / "SKILL.md").is_file():
            sk["state"] = "new"
            continue
        try:
            sk["state"] = "installed" if local_skill_files(folder) == sk["files"] else "different"
        except MarketError:
            sk["state"] = "different"
    for fid, fl in items["flow"].items():
        loc = raw["profiles"].get(fid)
        if not loc:
            fl["state"] = fl["file_state"] = "new"
            continue
        same = profile_repo_text(loc) == profile_repo_text(_front_to_profile(fl["front"], fl["body"]))
        fl["file_state"] = "installed" if same else "different"  # the profile file alone
        parts = [items["stage"].get(s, {}).get("state") for s in fl["stages"]]
        fl["state"] = "installed" if same and all(p == "installed" for p in parts) else "different"


def catalog() -> dict:
    gl = GitLab()
    files = gl.files()
    items, problems = repo_items(files)
    local_state(items)
    head = {}
    try:
        c = gl.head()
        head = {k: c.get(k) for k in ("short_id", "title", "author_name", "committed_date", "web_url")}
    except MarketError:
        pass
    readme = ""
    for name in ("README.md", "readme.md", "README"):
        if name in files:
            readme = files[name].decode("utf-8", "replace")[:20000]
            break
    out_items = []
    for type_ in TYPES:
        for it in items[type_].values():
            out_items.append({k: v for k, v in it.items() if k not in ("front", "body", "files", "path", "file_state")}
                             | ({"files": sorted(it["files"])} if type_ == "skill" else {}))
    return {"ok": True, "repo": {"url": f"{gl.base}/{gl.project}", "project": gl.project, "branch": gl.branch,
                                 "head": head}, "readme": readme, "items": out_items, "problems": problems}


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------

def _write_skill(name: str, files: dict[str, bytes]) -> None:
    folder = skills_root() / name
    if folder.exists():
        backup = tp.config_dir() / "marketplace-backups" / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder), str(backup))
    for rel, data in files.items():
        parts = rel.split("/")
        if not all(PATH_PART_RE.match(p) for p in parts):
            raise MarketError(f"Bad file name in the skill {name}: {rel!r}")
        dest = folder.joinpath(*parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


def install(type_: str, iid: str, replace: bool = False) -> dict:
    """Install an item of the repository. Without replace, a local item that is different
    stops the install, and the result names it ("conflicts")."""
    if type_ not in TYPES:
        raise MarketError(f"The type must be one of {', '.join(TYPES)}.")
    gl = GitLab()
    items, _ = repo_items(gl.files())
    local_state(items)
    item = items[type_].get(iid)
    if not item:
        raise MarketError(f"The repository has no {type_} {iid!r}.")
    if type_ == "flow":
        missing = [s for s in item["stages"] if s not in items["stage"]]
        if missing:
            raise MarketError(f"The flow {iid} needs the stages {', '.join(missing)}, but they are not in the repository.")
        stages = [items["stage"][s] for s in dict.fromkeys(item["stages"])]
    elif type_ == "stage":
        stages = [item]
    else:
        stages = []
    skills = sorted({s["skill"] for s in stages if s["skill"] in items["skill"]} | ({iid} if type_ == "skill" else set()))
    parts = ([("flow", item)] if type_ == "flow" else []) + [("stage", s) for s in stages] + \
        [("skill", items["skill"][n]) for n in skills]
    conflicts = [f"{t} {p['id']}" for t, p in parts if p.get("file_state", p["state"]) == "different"]
    folder = tp.ensure_flows_folder()
    raw, _ = tp.read_flows_folder(folder)
    if type_ == "flow":
        word = tp.flow_word(item["name"])
        clash = [p for p, pr in raw["profiles"].items() if p != iid and tp.flow_word(pr["name"]) == word]
        if clash:
            raise MarketError(f"Your profile {clash[0]!r} already starts with /do-flow {word}. Rename it first.")
    if conflicts and not replace:
        return {"ok": False, "conflicts": conflicts,
                "error": "These items are different on this computer: " + ", ".join(conflicts)
                         + ". Install again with replace to overwrite them (skills are kept as a backup)."}
    done = []
    for name in skills:
        sk = items["skill"][name]
        if sk["state"] != "installed":
            _write_skill(name, sk["files"])
            done.append(f"skill {name}")
    for st in stages:
        if st["state"] == "installed":
            continue
        stage = _front_to_stage(st["front"], st["body"])
        stage["skill_path"] = tp.find_skill_path(stage["skill"]) if stage["skill"] else ""
        stage["source"] = source_of(gl, "stage" if type_ == "stage" else "flow", iid) | (
            {"stage": st["id"]} if type_ == "flow" else {})
        tp.write_text_atomic(folder / "stages" / f"{st['id']}.md", tp.stage_file_text(stage))
        done.append(f"stage {st['id']}")
    if type_ == "flow" and item["file_state"] != "installed":
        prof = _front_to_profile(item["front"], item["body"])
        prof["source"] = source_of(gl, "flow", iid)
        tp.write_text_atomic(folder / "profiles" / f"{iid}.md", tp.profile_file_text(prof))
        done.append(f"flow {iid}")
    text = ("Installed " + ", ".join(done) + ".") if done else "Already installed: nothing changed."
    if type_ == "flow":
        text += f" Start it with /do-flow {tp.flow_word(item['name'])} <TICKET>."
    return {"ok": True, "installed": done, "text": text}


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------

def local_files_for(type_: str, iid: str) -> dict[str, bytes]:
    """{repo path: content} of a local item, as it goes into the repository."""
    raw, _ = tp.read_flows_folder(tp.ensure_flows_folder())
    out: dict[str, bytes] = {}

    def add_stage(sid: str) -> None:
        st = raw["stages"].get(sid)
        if not st:
            raise MarketError(f"There is no local stage {sid!r}.")
        out[f"stages/{sid}.md"] = stage_repo_text(st).encode()
        if st.get("skill"):
            path = st.get("skill_path") or tp.find_skill_path(st["skill"])
            if path and Path(path).is_file():
                folder = Path(path).parent
                name = folder.name if SKILL_NAME_RE.match(folder.name) else ""
                if name:
                    for rel, data in local_skill_files(folder).items():
                        out[f"skills/{name}/{rel}"] = data

    if type_ == "flow":
        pr = raw["profiles"].get(iid)
        if not pr:
            raise MarketError(f"There is no local flow {iid!r}.")
        if len(set(pr["stages"])) != len(pr["stages"]):
            raise MarketError("The flow has a stage two times. Remove one, then publish.")
        out[f"profiles/{iid}.md"] = profile_repo_text(pr).encode()
        for sid in pr["stages"]:
            add_stage(sid)
    elif type_ == "stage":
        tp._check_id(iid, "The stage ID")
        add_stage(iid)
    elif type_ == "skill":
        if not SKILL_NAME_RE.match(iid):
            raise MarketError("Not a skill name.")
        folder = skills_root() / iid
        if not (folder / "SKILL.md").is_file():
            raise MarketError(f"There is no skill {iid!r} in {skills_root()}.")
        for rel, data in local_skill_files(folder).items():
            out[f"skills/{iid}/{rel}"] = data
    else:
        raise MarketError(f"The type must be one of {', '.join(TYPES)}.")
    return out


def publish(type_: str, iid: str, message: str = "") -> dict:
    """Push the item to a new branch, open a merge request and merge it into the branch."""
    cfg = load_config()
    if not cfg["token"]:
        raise MarketError("Add your GitLab token in Settings to publish.")
    gl = GitLab(cfg)
    files = local_files_for(type_, iid)
    repo = gl.files()
    actions = []
    for path, data in sorted(files.items()):
        if repo.get(path) == data:
            continue
        try:
            content, encoding = data.decode("utf-8"), "text"
        except UnicodeDecodeError:
            import base64
            content, encoding = base64.b64encode(data).decode(), "base64"
        actions.append({"action": "update" if path in repo else "create", "file_path": path,
                        "content": content, "encoding": encoding})
    # A file that was removed from a local skill is removed from the repository too.
    for skill in {p.split("/")[1] for p in files if p.startswith("skills/")}:
        for path in sorted(repo):
            if path.startswith(f"skills/{skill}/") and path not in files:
                actions.append({"action": "delete", "file_path": path})
    if not actions:
        return {"ok": True, "merged": False, "text": "Nothing to publish: the repository has the same files."}
    branch = f"flow/publish-{type_}-{iid}-{time.strftime('%Y%m%d-%H%M%S')}"[:100]
    title = message.strip()[:200] or f"Publish {type_} {iid}"
    gl.commit(branch, title, actions)
    mr = gl.merge_request(branch, title, "Published from the Flow app.\n\n" + "\n".join(
        f"- {a['action']} `{a['file_path']}`" for a in actions))
    url = mr.get("web_url", "")
    try:
        merged = gl.merge(int(mr["iid"]))
    except MarketError as e:
        return {"ok": True, "merged": False, "mr_url": url,
                "text": f"The merge request is open, but GitLab did not merge it ({e}). Merge it in GitLab: {url}"}
    if merged.get("state") != "merged":
        return {"ok": True, "merged": False, "mr_url": url,
                "text": f"The merge request is open, but not merged ({merged.get('state')}). See {url}"}
    return {"ok": True, "merged": True, "mr_url": url, "changed": [a["file_path"] for a in actions],
            "text": f"Published {type_} {iid} to {gl.branch} ({len(actions)} files). {url}"}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    tp.utf8_stdio()
    try:
        if not argv or argv[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        cmd, rest = argv[0], argv[1:]
        if cmd == "config":
            out: dict = {"ok": True, **public_config()}
        elif cmd == "set-config":
            out = {"ok": True, **save_config(json.loads(sys.stdin.read() or "{}"))}
        elif cmd == "list":
            out = catalog()
        elif cmd == "install" and len(rest) >= 2:
            out = install(rest[0], rest[1], replace="--replace" in rest[2:])
        elif cmd == "publish" and len(rest) >= 2:
            msg = rest[rest.index("--message") + 1] if "--message" in rest[:-1] else ""
            out = publish(rest[0], rest[1], msg)
        else:
            raise MarketError(f"Unknown command: {' '.join(argv)[:100]}. See --help.")
    except (MarketError, tp.ToolError, ValueError) as e:
        out = {"ok": False, "error": str(e)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
