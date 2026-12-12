#!/usr/bin/env bash
# Remove the Flow extension, app and MCP server. The ticket state files stay
# in ${XDG_STATE_HOME:-$HOME/.local/state}/ticket-progress and your flow profiles stay in
# ${XDG_CONFIG_HOME:-$HOME/.config}/ticket-progress/ (the flows/ folder, and marketplace.json with the GitLab settings and token).
# Skills from the marketplace stay in ~/.claude/skills. Delete them by hand if you want.
set -uo pipefail
UUID="ticket-progress@alonlot.github.io"
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now ticket-progress-api.service 2>/dev/null
  rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/ticket-progress-api.service"
  systemctl --user daemon-reload 2>/dev/null
fi
gnome-extensions disable "$UUID" 2>/dev/null || true
if command -v claude >/dev/null 2>&1; then
  for old in ticket-progress flow; do claude mcp remove --scope user "$old" >/dev/null 2>&1 || true; done
fi
[[ -f "$HOME/.local/share/ticket-progress/ticket_progress_mcp.py" ]] &&
  python3 "$HOME/.local/share/ticket-progress/ticket_progress_mcp.py" remove-hook
APP_ID="io.github.alonlot.TicketProgress"
rm -rf "$HOME/.local/share/gnome-shell/extensions/$UUID" "$HOME/.local/share/ticket-progress"
rm -f "$HOME/.local/bin/flow" "$HOME/.local/bin/ticket-progress" "$HOME/.local/share/applications/$APP_ID.desktop" \
  "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg"
echo "Flow is removed. Log out and log in again to unload the extension."
