#!/usr/bin/env bash
# Install the Ticket Progress GNOME extension and its MCP server for the current user.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
UUID="ticket-progress@alonlot.github.io"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$UUID"
MCP_DIR="$HOME/.local/share/ticket-progress"
MCP="$MCP_DIR/ticket_progress_mcp.py"

say() { printf '\033[96m▸ %s\033[0m\n' "$*"; }

say "GNOME Shell extension in $EXT_DIR"
rm -rf "$EXT_DIR"
mkdir -p "$EXT_DIR"
cp -r "$REPO/gnome-extension/$UUID/." "$EXT_DIR/"
glib-compile-schemas "$EXT_DIR/schemas"

say "MCP server in $MCP"
mkdir -p "$MCP_DIR"
install -m 755 "$REPO/mcp/ticket_progress_mcp.py" "$MCP"

if command -v claude >/dev/null 2>&1; then
  say "Registering the MCP server with Claude Code (user scope)"
  claude mcp remove --scope user ticket-progress >/dev/null 2>&1 || true
  claude mcp add --scope user ticket-progress -- python3 "$MCP"
else
  say "Claude Code (claude) not found. Register the MCP server later with:"
  echo "    claude mcp add --scope user ticket-progress -- python3 $MCP"
fi

gnome-extensions enable "$UUID" 2>/dev/null || true

cat <<MSG

Ticket Progress is installed.

Next steps:
 1. Log out and log in again (GNOME on Wayland loads new extensions only at login).
    Then run: gnome-extensions enable $UUID
 2. See the panel with a demo ticket:   python3 $MCP demo
    Remove it with the "Remove from panel" button.
 3. Add the text in docs/do-ticket-progress.md to your do-ticket skill,
    so that Claude knows when to call the tools.
 4. To stop the permission prompt for each tool call, add this rule to the
    "permissions.allow" list in .claude/settings.json:  "mcp__ticket-progress"
MSG
