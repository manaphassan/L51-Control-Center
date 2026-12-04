#!/bin/bash
# Install the l51cc command, app icon, launcher and tray autostart for the current user.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_ID="io.github.manaphassan.L51ControlCenter"

mkdir -p "$BIN" "$AUTOSTART" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"

cat > "$BIN/l51cc" <<EOF
#!/bin/sh
PYTHONPATH="$HERE\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m l51cc "\$@"
EOF
chmod +x "$BIN/l51cc"

cp "$HERE/l51cc/ui/icons/l51cc.svg" "$DATA/icons/hicolor/scalable/apps/l51cc.svg"
gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true

# Launcher entry (the window). The file name must match the application id for Wayland icons.
cat > "$DATA/applications/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=L51 Control Center
Comment=Keyboard lighting, fans and CPU power for the Level51 NH50_70RH
Exec=$BIN/l51cc window
Icon=l51cc
Terminal=false
Categories=System;Settings;HardwareSettings;
Keywords=keyboard;rgb;fan;power;level51;clevo;huion;keydial;tablet;
StartupNotify=true
EOF

# Tray: hidden from menus, started at login.
cat > "$AUTOSTART/l51cc-tray.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=L51 Control Center (tray)
Exec=$BIN/l51cc tray
Icon=l51cc
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF

# remove entries from the first version
rm -f "$AUTOSTART/l51cc.desktop" "$DATA/applications/l51cc.desktop"
update-desktop-database "$DATA/applications" 2>/dev/null || true

echo "Installed: $BIN/l51cc (make sure $BIN is in PATH)"
echo "Open it from the app launcher, or run:  l51cc window"
echo "The tray starts at next login; start it now with:  l51cc tray &"
