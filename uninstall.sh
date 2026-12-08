#!/usr/bin/env bash
# Remove the Ticket Progress extension, app and MCP server. The ticket state files stay
# in ${XDG_STATE_HOME:-$HOME/.local/state}/ticket-progress and your flow profiles stay in
# ${XDG_CONFIG_HOME:-$HOME/.config}/ticket-progress/ (the flows/ folder, marketplace.json with the server address and your name).
# Skills from the marketplace stay in ~/.claude/skills. Delete them by hand if you want.
set -uo pipefail
UUID="ticket-progress@alonlot.github.io"
gnome-extensions disable "$UUID" 2>/dev/null || true
command -v claude >/dev/null 2>&1 && claude mcp remove --scope user ticket-progress 2>/dev/null
[[ -f "$HOME/.local/share/ticket-progress/ticket_progress_mcp.py" ]] &&
  python3 "$HOME/.local/share/ticket-progress/ticket_progress_mcp.py" remove-hook
APP_ID="io.github.alonlot.TicketProgress"
rm -rf "$HOME/.local/share/gnome-shell/extensions/$UUID" "$HOME/.local/share/ticket-progress"
rm -f "$HOME/.local/bin/ticket-progress" "$HOME/.local/share/applications/$APP_ID.desktop" \
  "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg"
echo "Ticket Progress is removed. Log out and log in again to unload the extension."
