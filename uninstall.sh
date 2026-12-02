#!/usr/bin/env bash
# Remove the Ticket Progress extension and MCP server. The ticket state files stay
# in ${XDG_STATE_HOME:-$HOME/.local/state}/ticket-progress (delete them by hand if you want).
set -uo pipefail
UUID="ticket-progress@alonlot.github.io"
gnome-extensions disable "$UUID" 2>/dev/null || true
command -v claude >/dev/null 2>&1 && claude mcp remove --scope user ticket-progress 2>/dev/null
rm -rf "$HOME/.local/share/gnome-shell/extensions/$UUID" "$HOME/.local/share/ticket-progress"
echo "Ticket Progress is removed. Log out and log in again to unload the extension."
