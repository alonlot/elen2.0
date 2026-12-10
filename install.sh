#!/usr/bin/env bash
# Install the Ticket Progress GNOME extension, app and MCP server for the current user.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
UUID="ticket-progress@alonlot.github.io"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$UUID"
MCP_DIR="$HOME/.local/share/ticket-progress"
MCP="$MCP_DIR/ticket_progress_mcp.py"
APP_ID="io.github.alonlot.TicketProgress"
APP_DIR="$MCP_DIR/app"

# --no-hook: do not add the gate hook to ~/.claude/settings.json
# --server-only: only the MCP server, the hook and the API service (for a Linux PC that you
#   use over SSH from Windows, with T3 Code or Orca; no GNOME needed)
# --no-api: do not add the API service for the tray app (systemd user unit)
HOOK=1 SERVER_ONLY=0 API=1
for arg in "$@"; do
  case "$arg" in
    --no-hook) HOOK=0 ;;
    --server-only) SERVER_ONLY=1 ;;
    --no-api) API=0 ;;
    *) echo "Unknown option: $arg (use --no-hook, --server-only, --no-api)" >&2; exit 2 ;;
  esac
done

say() { printf '\033[96m▸ %s\033[0m\n' "$*"; }

command -v python3 >/dev/null 2>&1 || { echo "python3 is needed (3.11 or later)" >&2; exit 1; }

if ((!SERVER_ONLY)); then
# The app needs GJS with GTK 4 and libadwaita (installed by default on Ubuntu 24.04 GNOME).
MISSING=()
for pkg in gjs gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-soup-3.0; do
  dpkg -s "$pkg" >/dev/null 2>&1 || MISSING+=("$pkg")
done
if ((${#MISSING[@]})); then
  say "Installing: ${MISSING[*]} (needs sudo)"
  sudo apt-get install -y "${MISSING[@]}"
fi

say "GNOME Shell extension in $EXT_DIR"
rm -rf "$EXT_DIR"
mkdir -p "$EXT_DIR"
cp -r "$REPO/gnome-extension/$UUID/." "$EXT_DIR/"
glib-compile-schemas "$EXT_DIR/schemas"

say "App in $APP_DIR"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR" "$HOME/.local/bin" "$HOME/.local/share/applications" \
  "$HOME/.local/share/icons/hicolor/scalable/apps"
cp -L "$REPO/app/src/"*.js "$REPO/app/src/"*.json "$APP_DIR/"
sed "s|@APPDIR@|$APP_DIR|g" "$REPO/app/ticket-progress" > "$HOME/.local/bin/ticket-progress"
chmod 755 "$HOME/.local/bin/ticket-progress"
sed "s|@BIN@|$HOME/.local/bin/ticket-progress|g" "$REPO/app/data/$APP_ID.desktop" \
  > "$HOME/.local/share/applications/$APP_ID.desktop"
cp "$REPO/app/data/$APP_ID.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/"
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true
fi  # not --server-only

say "MCP server in $MCP"
mkdir -p "$MCP_DIR"
install -m 755 "$REPO/mcp/ticket_progress_mcp.py" "$MCP"
install -m 644 "$REPO/mcp/default-flows.json" "$MCP_DIR/default-flows.json"

if command -v claude >/dev/null 2>&1; then
  say "Registering the MCP server with Claude Code (user scope)"
  claude mcp remove --scope user ticket-progress >/dev/null 2>&1 || true
  claude mcp add --scope user ticket-progress -- python3 "$MCP"
else
  say "Claude Code (claude) not found. Register the MCP server later with:"
  echo "    claude mcp add --scope user ticket-progress -- python3 $MCP"
fi

say "Default flows: adding the stages and flows that you do not have"
python3 "$MCP" add-defaults

if ((HOOK)); then
  say "Gate hook in ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json (remove: ./uninstall.sh)"
  python3 "$MCP" install-hook
else
  say "No gate hook (--no-hook). Add it later with: python3 $MCP install-hook"
fi

if ((API)) && command -v systemctl >/dev/null 2>&1; then
  UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  say "API service for the tray app (127.0.0.1:${TICKET_PROGRESS_PORT:-47120}) as systemd user unit ticket-progress-api"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/ticket-progress-api.service" <<UNIT
[Unit]
Description=Ticket Progress API for the tray app (127.0.0.1 only; the Windows app connects through SSH)

[Service]
ExecStart=/usr/bin/env python3 $MCP api --port ${TICKET_PROGRESS_PORT:-47120}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
  systemctl --user daemon-reload 2>/dev/null &&
    systemctl --user enable --now ticket-progress-api.service 2>/dev/null &&
    systemctl --user restart ticket-progress-api.service 2>/dev/null ||
    say "Could not start the user service now. Start it later: systemctl --user enable --now ticket-progress-api"
fi

if ((SERVER_ONLY)); then
  cat <<MSG

Ticket Progress server is installed (server only).
 - MCP server and hook: $MCP
 - API service for the tray app: 127.0.0.1:${TICKET_PROGRESS_PORT:-47120}  (token: python3 $MCP token)
 - In the Ticket Progress app on Windows, add this PC as an SSH host (see README.md, "Windows, SSH and Orca").
 - To keep the API service running when you are not logged in: sudo loginctl enable-linger "$(id -un)"
MSG
  exit 0
fi

gnome-extensions enable "$UUID" 2>/dev/null || true

cat <<MSG

Ticket Progress is installed.

Next steps:
 1. Log out and log in again (GNOME on Wayland loads new extensions only at login).
    Then run: gnome-extensions enable $UUID
 2. See the panel with a demo ticket:   python3 $MCP demo
    Remove it with the "Remove from panel" button.
    The app: "Ticket Progress" in the app grid, or: ticket-progress --ticket DEMO-42
 3. Make your flows: ticket-progress --flows   (or Ctrl+L in the app)
    Your flows are files in ${XDG_CONFIG_HOME:-$HOME/.config}/ticket-progress/flows/
    Share and install flows, stages and skills: ticket-progress --market   (or Ctrl+M)
    A marketplace server for your team: see marketplace/README.md
 4. Copy the do-ticket skill to your repo (this does not replace your own skill):
    cp -r $REPO/skills/do-ticket <your repo>/.claude/skills/
    Then in Claude Code: /do-ticket PROJ-123   or   /do-ticket PROJ-123 profile small-change
    To let Claude make flows: cp -r $REPO/skills/create-flow <your repo>/.claude/skills/
    Then: /create-flow a flow for bootloader fixes
    The skills of the default flows (lock the test, risk tier, grill the plan):
    cp -r $REPO/skills/{lock-test,risk-tier,grill-the-plan} <your repo>/.claude/skills/
    Risk rules: cp $REPO/skills/risk-tier/risk-tiers.example <your repo>/.claude/risk-tiers
    (change the paths, and protect the file with CODEOWNERS)
 5. The hooks: Claude asks you with its question tool in T3 Code or Orca, and your choice
    (or a reply in the chat) is the answer. While Claude waits for it, Claude Code refuses
    its edits and commands. See README.md.
    T3 Code with its own Claude home does not read ~/.claude: add the hook to the project:
    python3 $MCP install-hook <your repo>/.claude/settings.json
 6. To stop the permission prompt for each tool call, add this rule to the
    "permissions.allow" list in .claude/settings.json:  "mcp__ticket-progress"
 7. The tray app (Windows and Linux) reads the tickets from the API service on
    127.0.0.1:${TICKET_PROGRESS_PORT:-47120}. See README.md, "Windows, SSH and Orca".
MSG
