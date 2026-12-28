#!/bin/sh
# Build from the verified upstream archive without running package maintainer scripts.
set -eu
here=$(dirname "$(realpath "$0")")
version=0.5.0
name=l51-control-center
archive=$name-$version.tar.gz
if ! test -f "$archive"; then
    curl --proto '=https' -fsSL --retry 3 -o "$archive" "https://github.com/manaphassan/L51-Control-Center/releases/download/v$version/$archive"
fi
echo "eefd72595ce432d7c38c233f86f12c55e0a399035dcd7bd881f2d761a49ea855  $archive" | sha256sum -c -
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
root=$work/pkg
mkdir -p "$root/DEBIAN"
tar -xzf "$archive" -C "$work"
(
    cd "$work/$name-$version"
    patch --batch --fuzz=0 -p1 < "$here/$version.patch"
    sh "$here/stage.sh" "$root"
)
install -Dm644 "$root/usr/share/licenses/$name/LICENSE" "$root/usr/share/doc/$name/copyright"
rm "$root/usr/share/licenses/$name/LICENSE"
rmdir "$root/usr/share/licenses/$name" "$root/usr/share/licenses"
cat > "$root/DEBIAN/control" <<EOF
Package: $name
Version: $version-1
Section: utils
Priority: optional
Architecture: amd64
Maintainer: manaphassan <manaphassan@users.noreply.github.com>
Homepage: https://github.com/manaphassan/L51-Control-Center
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-4.0 (>= 4.18), gir1.2-adw-1 (>= 1.7), gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1
Recommends: git, libnotify-bin, pulseaudio-utils, switcheroo-control, udisks2
Suggests: python3-markdown, gir1.2-webkit-6.0, mangohud
Description: Level51 laptop control centre and system monitor
 GTK application, CLI and tray for hardware monitoring and GPU selection.
 Hardware controls require separately configured drivers and permissions.
EOF
echo '/etc/xdg/autostart/l51cc-tray.desktop' > "$root/DEBIAN/conffiles"
dpkg-deb --root-owner-group --build "$root" "${name}_${version}-1_amd64.deb"
