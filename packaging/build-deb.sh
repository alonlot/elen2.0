#!/usr/bin/env bash
# Build dist/flow_<version>_all.deb: the GTK app, the panel (GNOME Shell extension), the MCP
# server, the tray app and the skills, for all users. Each user then runs flow-setup.
#   packaging/build-deb.sh [VERSION]       (default: the VERSION file)
# Needs dpkg-deb and glib-compile-schemas (Debian and Ubuntu have them).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-$(tr -d '[:space:]' < "$REPO/VERSION")}"
UUID="ticket-progress@alonlot.github.io"
APP_ID="io.github.alonlot.TicketProgress"
OUT="$REPO/dist"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
SHARE="$ROOT/usr/share/flow"

install -d "$SHARE/mcp" "$SHARE/app" "$SHARE/tray" "$ROOT/usr/bin" "$ROOT/usr/share/applications" \
  "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/lib/systemd/user" "$ROOT/usr/share/doc/flow" \
  "$ROOT/usr/share/gnome-shell/extensions" "$ROOT/DEBIAN"

install -m 644 "$REPO"/mcp/{ticket_progress_mcp.py,flow_market.py,default-flows.json} "$SHARE/mcp/"
install -m 644 "$REPO"/app/src/*.js "$REPO"/app/src/*.json "$SHARE/app/"
install -m 644 "$REPO"/tray/{ticket_progress_tray.py,tray_core.py,tray_ui.py,flows_ui.py} "$SHARE/tray/"
cp -r "$REPO/skills" "$SHARE/skills"
find "$SHARE/skills" -name '__pycache__' -prune -exec rm -rf {} +

sed "s|@APPDIR@|/usr/share/flow/app|g" "$REPO/app/flow" > "$ROOT/usr/bin/flow"
printf '#!/bin/sh\n# The Flow tray app (needs PySide6: pip install --user PySide6-Essentials).\nexec python3 /usr/share/flow/tray/ticket_progress_tray.py "$@"\n' \
  > "$ROOT/usr/bin/flow-tray"
install -m 755 "$REPO/packaging/deb/flow-setup" "$ROOT/usr/bin/flow-setup"
chmod 755 "$ROOT/usr/bin/flow" "$ROOT/usr/bin/flow-tray"
sed "s|@BIN@|/usr/bin/flow|g" "$REPO/app/data/$APP_ID.desktop" > "$ROOT/usr/share/applications/$APP_ID.desktop"
install -m 644 "$REPO/app/data/$APP_ID.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/"
install -m 644 "$REPO/packaging/deb/flow-api.service" "$ROOT/usr/lib/systemd/user/"

cp -r "$REPO/gnome-extension/$UUID" "$ROOT/usr/share/gnome-shell/extensions/$UUID"
glib-compile-schemas "$ROOT/usr/share/gnome-shell/extensions/$UUID/schemas"

install -m 644 "$REPO/README.md" "$ROOT/usr/share/doc/flow/README.md"
printf 'Flow\nSource: https://github.com/alonlot/elen2.0\n' > "$ROOT/usr/share/doc/flow/copyright"

chmod 755 "$ROOT"
find "$ROOT/usr" -type d -exec chmod 755 {} +
find "$ROOT/usr/share" -type f ! -perm -u+x -exec chmod 644 {} +  # skill scripts keep their exec bit
find "$ROOT/usr/share" -type f -perm -u+x -exec chmod 755 {} +
SIZE="$(du -sk "$ROOT/usr" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: flow
Version: $VERSION
Architecture: all
Maintainer: Flow maintainers <noreply@example.invalid>
Installed-Size: $SIZE
Depends: python3 (>= 3.11), gjs, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: gnome-shell, git
Suggests: python3-pyside6.qtwidgets
Section: devel
Priority: optional
Homepage: https://github.com/alonlot/elen2.0
Description: Progress and flows of Claude Code do-flow runs
 Flow shows the progress of Claude Code /do-flow runs in the GNOME top panel and in an
 app, with an MCP server that Claude Code calls, a gate hook, a flow editor and a
 marketplace in a GitLab repository. After the install, each user runs flow-setup.
CONTROL
cat > "$ROOT/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  echo "Flow is installed. Each user runs this one time (as the user, not with sudo): flow-setup"
fi
POST
cat > "$ROOT/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if [ "$1" = remove ]; then
  echo "Flow: if a user ran flow-setup, that user must run 'flow-setup --remove' first, or remove the"
  echo "MCP server 'flow' (claude mcp remove --scope user flow) and the hook in ~/.claude/settings.json."
fi
PRERM
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm"

mkdir -p "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$OUT/flow_${VERSION}_all.deb" >/dev/null
echo "$OUT/flow_${VERSION}_all.deb"
