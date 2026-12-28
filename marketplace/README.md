# Ticket Progress marketplace server

A server where people share **flows** (flow profiles with their stages), **stages** and
**Claude Code skills**. The Ticket Progress app is the client: the "Marketplace" tab of the
Flows window (`ticket-progress --market`, or Ctrl+M).

- One Python file, standard library only. Storage is one SQLite file.
- No passwords and no tokens. A user is only a name. The first upload with a name makes the
  user. An item belongs to the name that uploaded it first. Only that name can upload new
  versions of it or remove it.
- Each upload is a new version. A version does not change after the upload.
- A stage or a flow that names a skill on the same marketplace pins that skill version
  (name, version, SHA-256) at upload time. The app installs the pinned version.

This folder does not use code from the rest of the repo. You can copy it to a server alone.

## Start

```bash
python3 marketplace_server.py serve                      # http://127.0.0.1:8787, this computer only
python3 marketplace_server.py serve --host 0.0.0.0       # all network interfaces
```

In the app: Marketplace tab, Account, set the address and your name.

Options of `serve`:

| Option | Default | |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Address to listen on. |
| `--port` | `8787` | |
| `--cert`, `--key` | | PEM files. With them, the server uses HTTPS. |
| `--name` | `Ticket Progress marketplace` | The name that the app shows. |
| `--db` | `$MARKETPLACE_DB` or `~/.local/share/ticket-progress-marketplace/marketplace.db` | Put it before the command: `--db x.db serve`. |

**There is no security for users.** All people who can reach the server can upload, with
any name, also the name of another person. So they can add a new version to an item of
another person. Run the server only on a network that you trust (a team LAN or VPN), not on
the internet. The server prints a warning when it listens on the network.

## Admin commands

They change the database directly. The server can run at the same time.

```bash
python3 marketplace_server.py user-disable alice      # the name cannot upload or remove (its items stay)
python3 marketplace_server.py user-enable alice
python3 marketplace_server.py users
python3 marketplace_server.py items                   # also the hidden items
python3 marketplace_server.py remove skill grill-me   # hides it; pinned versions stay downloadable
python3 marketplace_server.py purge skill grill-me    # deletes it and all its versions
```

Use `purge` for an item with bad content. `remove` (and the owner's "Remove" in the app)
only hides an item, so that the flows that pin one of its versions still install.

## Docker

```bash
docker build -t ticket-progress-marketplace marketplace/
docker run -d -p 8787:8787 -v tpm-data:/data ticket-progress-marketplace
docker exec <container> python3 marketplace_server.py users
```

The Dockerfile was not built in the test environment (Docker Hub refused the image pull).

## API

JSON over HTTP. All paths start with `/api/v1`. The user name goes in the header
`X-User: <name>` (a-z, 0-9 and `-`). `<type>` is `flow`, `stage` or `skill`.

| Method and path | Name | |
| --- | --- | --- |
| `GET /info` | | Server name, version, counts, limits. |
| `GET /me` | yes | Your name and your items (also the hidden items). |
| `GET /items?type=&q=&owner=&sort=popular\|new\|name&limit=&offset=` | | Search. |
| `GET /items/<type>/<name>` | | The item, its versions, the latest version with its content. |
| `GET /items/<type>/<name>/versions/<n>[?download=1]` | | One version. `download=1` counts an install. |
| `PUT /items/<type>/<name>[?dry_run=1]` `{content, notes}` | yes | A new version. `dry_run=1` checks it and saves nothing. |
| `DELETE /items/<type>/<name>` | yes | Hides your item. |

A version has `content_json` (the exact JSON text of the content) and `sha256` (over that
text). Content:

```text
skill   {"files": [{"path": "SKILL.md", "text": "..."}, {"path": "img/a.png", "base64": "..."}]}
stage   {"stage": {"name", "icon", "description", "skill", "gate", "instructions", "outputs"?}}
flow    {"profile": {"name", "description", "routes"?}, "stages": [{"id", "name", "icon", "description", "skill", "gate", "instructions", "outputs"?}]}
```

## What the server checks

- Names: 1 to 64 characters, `a-z`, `0-9` and `-`.
- Skills: a `SKILL.md` at the top, whose front matter has `name` (the same as the item name)
  and `description`. A maximum of 50 files, 512 KB for each file, 2 MB in total. File paths
  are relative, with letters, digits, `.`, `_` and `-` only. Hidden files and `..` are refused.
- Stages and flows: the same limits as the app (name 80, description 300, instructions 8000
  characters, 30 stages). The local fields `skill_path` and `source` are not stored, because
  they have home folder paths.
- Rate limit: 60 uploads and removes for each client address in 10 minutes.

## What it does not do

- **It does not check that a skill is safe.** A skill and the instructions of a stage tell
  Claude what to do, with the permissions of the person who runs Claude. A bad upload can
  tell Claude to send files to the network or to delete data. The app shows the full content
  before the install and says so. The only protection is who can reach the server, and
  `purge` for bad items.
- **It does not check who a user is.** A name is not a password. `user-disable` stops a name,
  but the same person can use another name.
- The SHA-256 shows that a version did not change after the upload. It does not protect
  against a bad server: the server sends the content and its SHA-256 together.
- There are no reviews, signatures or stars.
- A database from the version with tokens still works. The old tokens are ignored.
- The rate limits are in memory. They start again when the server restarts.
- No backup. Copy the SQLite file (it uses WAL: copy it with `sqlite3 marketplace.db ".backup x.db"`).

## Tests

```bash
python3 -m unittest discover -s marketplace -v
```

17 tests. They start a real server on a free port. They test the user names, the uploads of
all types, the pins, dry run, the owner rules, hide and purge, search, the content checks
(path traversal, sizes, bad JSON, too large bodies), the rate limit, a database from the
version with tokens, the admin commands and HTTPS (if `openssl` is installed).
