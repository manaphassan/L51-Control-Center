#!/bin/bash
# Install the l51cc command and tray autostart for the current user.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

mkdir -p "$BIN" "$AUTOSTART" "$APPS"

cat > "$BIN/l51cc" <<EOF
#!/bin/sh
PYTHONPATH="$HERE\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m l51cc "\$@"
EOF
chmod +x "$BIN/l51cc"

cat > "$APPS/l51cc.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Level51 Control Center
Comment=Keyboard backlight and fan control for the Level51 NH50_70RH
Exec=$BIN/l51cc tray
Icon=computer-laptop
Categories=System;Settings;HardwareSettings;
EOF
cp "$APPS/l51cc.desktop" "$AUTOSTART/l51cc.desktop"

echo "Installed: $BIN/l51cc (make sure $BIN is in PATH)"
echo "Tray autostarts on next login; start it now with:  l51cc tray &"
