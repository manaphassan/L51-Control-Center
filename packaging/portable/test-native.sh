#!/bin/bash
# Only run inside build-in-container.sh's disposable container.
set -euo pipefail
[[ $PWD == /build && -f /.dockerenv || $PWD == /build && -f /run/.containerenv ]] || exit 2
case $1 in
    debian)
        export DEBIAN_FRONTEND=noninteractive
        apt-get -qq update
        apt-get -y --no-install-recommends install desktop-file-utils patch xvfb xauth dbus-daemon
        sh build-deb.sh
        apt-get -y --no-install-recommends install ./*.deb
        useradd -m tester
        runuser -u tester -- sh -s < smoke-test.sh
        apt-get purge -y l51-control-center
        ;;
    arch)
        pacman -Syu --noconfirm --needed python python-gobject python-cairo gtk3 gtk4 libadwaita \
            libayatana-appindicator desktop-file-utils xorg-server-xvfb xorg-xauth dbus
        useradd -m builder
        cp -r /build /home/builder/build
        chown -R builder:builder /home/builder/build
        runuser -u builder -- makepkg -D /home/builder/build --noconfirm
        cp /home/builder/build/*.pkg.tar.zst /build/
        pacman -U --noconfirm ./*.pkg.tar.zst
        runuser -u builder -- sh -s < smoke-test.sh
        pacman -R --noconfirm l51-control-center
        ;;
    *) exit 2 ;;
esac
test ! -e /usr/bin/l51cc
test ! -e /usr/lib/l51-control-center
test ! -e /etc/xdg/autostart/l51cc-tray.desktop
echo 'Package removal verified'
