# Ticket Progress marketplace server

A server where people share **flows** (flow profiles with their stages), **stages** and
**Claude Code skills**. The Ticket Progress app is the client: the "Marketplace" tab of the
Flows window (`ticket-progress --market`, or Ctrl+M).

- One Python file, standard library only. Storage is one SQLite file.
- Accounts with tokens. Only the owner of a name can upload new versions of it.
- Each upload is a new version. A version does not change after the upload.
- A stage or a flow that names a skill on the same marketplace pins that skill version
  (name, version, SHA-256) at upload time. The app installs the pinned version.

This folder does not use code from the rest of the repo. You can copy it to a server alone.

## Start

```bash
python3 marketplace_server.py serve                      # http://127.0.0.1:8787, this computer only
python3 marketplace_server.py serve --host 0.0.0.0       # all network interfaces
```

In the app: Marketplace tab, Account, set the address, then "Make account".

Options of `serve`:

| Option | Default | |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Address to listen on. |
| `--port` | `8787` | |
| `--registration` | `open` | `open`: anyone who can reach the server can make an account. `invite`: an invite code is necessary. `closed`: only the admin makes accounts. Also `$MARKETPLACE_REGISTRATION`. |
| `--invite-code-file` | | A file with the invite code. Or set `$MARKETPLACE_INVITE_CODE`. |
| `--cert`, `--key` | | PEM files. With them, the server uses HTTPS. |
| `--name` | `Ticket Progress marketplace` | The name that the app shows. |
| `--db` | `$MARKETPLACE_DB` or `~/.local/share/ticket-progress-marketplace/marketplace.db` | Put it before the command: `--db x.db serve`. |

For a team server, use `--registration invite` (or `closed`) and HTTPS. The server prints
a warning when it listens on the network with open registration or without TLS.

## Admin commands

They change the database directly. The server can run at the same time.

```bash
python3 marketplace_server.py user-add alice          # makes the account, prints its token one time
python3 marketplace_server.py user-token alice        # a new token; the old token stops working
python3 marketplace_server.py user-disable alice      # stops the account (its items stay)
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
docker run -d -p 8787:8787 -v tpm-data:/data \
  -e MARKETPLACE_REGISTRATION=invite -e MARKETPLACE_INVITE_CODE=<code> ticket-progress-marketplace
docker exec <container> python3 marketplace_server.py user-add alice
```

The Dockerfile was not built in the test environment (Docker Hub refused the image pull).

## API

JSON over HTTP. All paths start with `/api/v1`. A token goes in the header
`Authorization: Bearer <token>`. `<type>` is `flow`, `stage` or `skill`.

| Method and path | Token | |
| --- | --- | --- |
| `GET /info` | | Server name, version, registration mode, counts, limits. |
| `POST /register` `{name, invite_code}` | | Makes an account. The answer has the token, one time. |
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
stage   {"stage": {"name", "icon", "description", "skill", "gate", "instructions"}}
flow    {"profile": {"name", "description"}, "stages": [{"id", "name", "icon", "description", "skill", "gate", "instructions"}]}
```

## What the server checks

- Names: 1 to 64 characters, `a-z`, `0-9` and `-`.
- Skills: a `SKILL.md` at the top, whose front matter has `name` (the same as the item name)
  and `description`. A maximum of 50 files, 512 KB for each file, 2 MB in total. File paths
  are relative, with letters, digits, `.`, `_` and `-` only. Hidden files and `..` are refused.
- Stages and flows: the same limits as the app (name 80, description 300, instructions 8000
  characters, 30 stages). The local fields `skill_path` and `source` are not stored, because
  they have home folder paths.
- Rate limits: 10 accounts for each client address in an hour, 60 uploads and removes for
  each account in 10 minutes.
- Only the SHA-256 of a token is in the database.

## What it does not do

- **It does not check that a skill is safe.** A skill and the instructions of a stage tell
  Claude what to do, with the permissions of the person who runs Claude. A bad upload can
  tell Claude to send files to the network or to delete data. The app shows the full content
  before the install and says so. The real protection is who can upload: use `invite` or
  `closed` registration, and `purge` bad items.
- The SHA-256 shows that a version did not change after the upload. It does not protect
  against a bad server: the server sends the content and its SHA-256 together.
- There are no reviews, signatures or stars.
- The rate limits are in memory. They start again when the server restarts.
- No backup. Copy the SQLite file (it uses WAL: copy it with `sqlite3 marketplace.db ".backup x.db"`).

## Tests

```bash
python3 -m unittest discover -s marketplace -v
```

17 tests. They start a real server on a free port. They test the accounts, the uploads of all
types, the pins, dry run, the owner rules, hide and purge, search, the content checks (path
traversal, sizes, bad JSON, too large bodies), invite and closed registration, the admin
commands and HTTPS (if `openssl` is installed).
