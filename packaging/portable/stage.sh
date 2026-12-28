#!/bin/sh
# Called from the unpacked, patched source tree. Stage only application files.
set -eu
: "${1:?supply a package staging root}"
root=$(realpath -e "$1")
[ "$root" != / ] || exit 2
site=/usr/lib/l51-control-center
for file in l51cc/*.py l51cc/ui/*.py l51cc/ui/*.css l51cc/ui/graph_viewer.html l51cc/ui/icons/*.svg; do
    install -Dm644 "$file" "$root$site/$file"
done
install -Dm644 LICENSE "$root/usr/share/licenses/l51-control-center/LICENSE"
install -Dm644 l51cc/ui/icons/l51cc.svg "$root/usr/share/icons/hicolor/scalable/apps/l51cc.svg"
install -d "$root/usr/bin" "$root/usr/share/applications" "$root/etc/xdg/autostart"
cat > "$root/usr/bin/l51cc" <<'EOF'
#!/bin/sh
cd /usr/lib/l51-control-center || exit 1
exec /usr/bin/python3 -Es -m l51cc "$@"
EOF
chmod 755 "$root/usr/bin/l51cc"
cat > "$root/usr/share/applications/io.github.manaphassan.L51ControlCenter.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=L51 Control Center
Comment=Manage Level51 hardware, choose per-app GPUs and monitor resources
Exec=/usr/bin/l51cc window
Icon=l51cc
Terminal=false
Categories=Settings;HardwareSettings;
Keywords=level51;clevo;huion;keyboard;gpu;fan;monitor;
StartupNotify=true
EOF
cat > "$root/etc/xdg/autostart/l51cc-tray.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=L51 Control Center (tray)
Exec=/usr/bin/l51cc tray
Icon=l51cc
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF
desktop-file-validate "$root/usr/share/applications/io.github.manaphassan.L51ControlCenter.desktop" "$root/etc/xdg/autostart/l51cc-tray.desktop"
