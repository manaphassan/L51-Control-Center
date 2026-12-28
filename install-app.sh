#!/bin/bash
# Install the l51cc command, app icon, launcher and tray autostart for the current user.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_ID="io.github.manaphassan.L51ControlCenter"

mkdir -p "$BIN" "$AUTOSTART" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"

APP="$DATA/l51cc/app"
EXEC=$(python3 -I - "$HERE/l51cc" "$APP" "$BIN/l51cc" <<'PY'
from pathlib import Path
import shutil
import sys
import tempfile

source, app, wrapper = map(Path, sys.argv[1:])
marker = '.installed-by-l51cc'
if app.is_symlink() or (app.exists() and not (app / marker).is_file()):
    sys.exit(f'Refusing to replace unmanaged path: {app}')

# Stage on the same filesystem. Only the marked app, never its parent, is retired.
app.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=app.parent) as tmp:
    new = Path(tmp) / 'new'
    old = Path(tmp) / 'old'
    shutil.copytree(source, new / 'l51cc', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for required in ('__init__.py', '__main__.py', 'cli.py', 'ui/icons/l51cc.svg'):
        if not (new / 'l51cc' / required).is_file():
            sys.exit(f'Incomplete package: missing l51cc/{required}')
    # Keep the Health page's driver repair available after a checkout move.
    shutil.copy2(source.parent / 'install-drivers.sh', new)
    shutil.copytree(source.parent / 'system', new / 'system')
    (new / marker).touch()
    if app.exists():
        app.rename(old)
    try:
        new.rename(app)
    except OSError:
        if old.exists():
            old.rename(app)
        raise

# Exec quoting is decoded after desktop-entry string escapes.
path = ''.join('\\' + c if c in '\\"$`' else c for c in str(wrapper))
print('"' + path.replace('\\', '\\\\').replace('%', '%%') + '"')
PY
)

{
    echo '#!/bin/bash'
    printf 'cd -- %q || exit 1\n' "$APP"
    echo 'unset PYTHONPATH PYTHONSAFEPATH'
    echo 'exec python3 -m l51cc "$@"'
} > "$BIN/l51cc"
chmod +x "$BIN/l51cc"

cp "$APP/l51cc/ui/icons/l51cc.svg" "$DATA/icons/hicolor/scalable/apps/l51cc.svg"
gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true

# Launcher entry (the window). The file name must match the application id for Wayland icons.
cat > "$DATA/applications/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=L51 Control Center
Comment=Keyboard lighting, fans, CPU power, GPU and system monitor for the Level51 NH50_70RH
Exec=$EXEC window
Icon=l51cc
Terminal=false
Categories=Settings;HardwareSettings;
Keywords=keyboard;rgb;fan;power;level51;clevo;huion;keydial;tablet;gpu;monitor;
StartupNotify=true
EOF

# Tray: hidden from menus, started at login.
cat > "$AUTOSTART/l51cc-tray.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=L51 Control Center (tray)
Exec=$EXEC tray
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
