#!/bin/bash
# Install the Clevo drivers, permissions and automatic rebuild for the Level51 NH50_70RH.
#
#   bash install-drivers.sh                 # asks for your password (sudo, or a graphical prompt)
#   bash install-drivers.sh --uninstall
#   L51CC_ELEVATE=pkexec bash install-drivers.sh    # force the graphical prompt (no terminal needed)
#
# After this, a systemd service rebuilds and signs the drivers by itself at boot whenever a new
# kernel has been installed, so there is nothing to re-run after kernel updates.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/vendor-tuxedo-drivers"
TUXEDO_REPO="https://github.com/tuxedocomputers/tuxedo-drivers.git"
TUXEDO_REV="07a681fc52c4ae0c90991247c1c1d8a62740eda4"   # 4.25.2, known to build on kernel 7.3

LIBEXEC=/usr/local/libexec/l51cc-build-drivers
SHARE=/usr/local/share/l51cc/tuxedo-drivers
UNIT=/etc/systemd/system/l51cc-drivers.service

install_as_root() {
  install -d /usr/local/libexec "$SHARE"
  install -m 755 "$HERE/system/l51cc-build-drivers.sh" "$LIBEXEC"

  # clean copy of the pinned source (no git metadata, no build products)
  rm -rf "$SHARE"
  mkdir -p "$SHARE"
  (cd "$SRC" && tar --exclude=.git --exclude='*.o' --exclude='*.ko' --exclude='*.cmd' --exclude='.built-for' \
       --exclude='*.mod' --exclude='*.mod.c' --exclude=modules.order --exclude=Module.symvers -cf - .) | tar -xf - -C "$SHARE"

  install -m 644 "$HERE/system/90-l51cc.rules"       /etc/udev/rules.d/90-l51cc.rules
  install -m 644 "$HERE/system/70-l51cc-input.rules" /etc/udev/rules.d/70-l51cc-input.rules
  install -m 644 "$HERE/system/l51cc-modules.conf"   /etc/modules-load.d/l51cc.conf
  install -m 644 "$HERE/system/l51cc-tmpfiles.conf"  /etc/tmpfiles.d/l51cc.conf
  install -m 644 "$HERE/system/l51cc-drivers.service" "$UNIT"
  command -v restorecon >/dev/null && restorecon -R "$LIBEXEC" "$SHARE" "$UNIT" /etc/udev/rules.d/90-l51cc.rules /etc/udev/rules.d/70-l51cc-input.rules \
      /etc/modules-load.d/l51cc.conf /etc/tmpfiles.d/l51cc.conf 2>/dev/null || true

  systemd-tmpfiles --create /etc/tmpfiles.d/l51cc.conf || echo "warning: systemd-tmpfiles failed" >&2
  udevadm control --reload
  systemctl daemon-reload
  systemctl enable l51cc-drivers.service

  # build + sign + load for the running kernel now (also pulls in kernel-devel if it is missing)
  "$LIBEXEC" "$(uname -r)"
  udevadm trigger --subsystem-match=leds --subsystem-match=tuxedo_io --action=add || true
  echo "--- dmesg (tuxedo/clevo) ---"
  dmesg | grep -i -E 'tuxedo|clevo' | tail -n 8 || true
  echo "Done. Drivers will rebuild automatically after kernel updates (l51cc-drivers.service)."
}

uninstall_as_root() {
  systemctl disable --now l51cc-drivers.service 2>/dev/null || true
  rm -f "$UNIT" "$LIBEXEC" /etc/udev/rules.d/90-l51cc.rules /etc/udev/rules.d/70-l51cc-input.rules /etc/modules-load.d/l51cc.conf /etc/tmpfiles.d/l51cc.conf
  rm -rf /usr/local/share/l51cc /lib/modules/*/extra/l51cc
  depmod -a || true
  systemctl daemon-reload
  udevadm control --reload
  echo "Removed. Loaded modules stay until reboot (or: modprobe -r tuxedo_io tuxedo_keyboard clevo_acpi clevo_wmi)."
}

case "${1:-}" in
  --as-root)   install_as_root; exit 0 ;;
  --uninstall-as-root) uninstall_as_root; exit 0 ;;
esac

# ---- user part: fetch the pinned source, then elevate ----------------------
elevate() {
  if [ "${L51CC_ELEVATE:-}" != pkexec ] && [ -t 0 ] && command -v sudo >/dev/null; then
    sudo bash "$HERE/install-drivers.sh" "$@"
  elif command -v pkexec >/dev/null; then
    pkexec /usr/bin/bash "$HERE/install-drivers.sh" "$@"   # graphical password prompt
  else
    echo "need sudo or pkexec to continue" >&2; exit 1
  fi
}

if [ "${1:-}" = "--uninstall" ]; then
  elevate --uninstall-as-root
  exit 0
fi

KVER="$(uname -r)"
[ -d "/lib/modules/$KVER/build" ] || echo "note: kernel headers for $KVER are missing; the installer will try to install kernel-devel-$KVER"

if [ ! -f "$SRC/Makefile" ]; then
  echo "==> Fetching tuxedo-drivers ($TUXEDO_REV)"
  mkdir -p "$SRC"
  git -C "$SRC" init -q
  git -C "$SRC" fetch -q --depth 1 "$TUXEDO_REPO" "$TUXEDO_REV"
  git -C "$SRC" checkout -q FETCH_HEAD
fi

( cd "$SRC" && make clean KDIR="/lib/modules/$KVER/build" >/dev/null 2>&1 || true )   # drop old build products

echo "==> Installing drivers, permissions and the auto-rebuild service (password needed)"
elevate --as-root
