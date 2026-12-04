#!/bin/bash
# Build, sign and install the Clevo drivers (tuxedo-drivers) for the Level51 NH50_70RH.
#
#   bash install-drivers.sh            # for the running kernel
#   bash install-drivers.sh 7.3.6-300.fc45.x86_64
#
# Run it again after every kernel update (until it is packaged as akmod/dkms).
# Builds as your user; only the install step uses sudo.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/vendor-tuxedo-drivers"
TUXEDO_REPO="https://github.com/tuxedocomputers/tuxedo-drivers.git"
TUXEDO_REV="07a681fc52c4ae0c90991247c1c1d8a62740eda4"   # 4.25.2, known to build on kernel 7.3
MODS=(
  src/tuxedo_compatibility_check/tuxedo_compatibility_check.ko
  src/clevo_acpi.ko
  src/clevo_wmi.ko
  src/tuxedo_keyboard.ko
  src/tuxedo_io/tuxedo_io.ko
)
PRIV_KEY=/etc/pki/akmods/private/private_key.priv
PUB_CERT=/etc/pki/akmods/certs/public_key.der

install_as_root() {
  local kver="$1"
  local sign_file="/usr/src/kernels/$kver/scripts/sign-file"
  local dest="/lib/modules/$kver/extra/l51cc"

  local need_sign=0
  if command -v mokutil >/dev/null && mokutil --sb-state 2>/dev/null | grep -q enabled; then
    need_sign=1
  fi

  if [ "$need_sign" = 1 ]; then
    [ -r "$PRIV_KEY" ] && [ -r "$PUB_CERT" ] || {
      echo "Secure Boot is on but the akmods signing key was not found." >&2
      echo "Create/enrol one with:  sudo kmodgenca -a && sudo mokutil --import $PUB_CERT" >&2
      exit 1
    }
    [ -x "$sign_file" ] || { echo "missing $sign_file (install kernel-devel-$kver)" >&2; exit 1; }
  fi

  install -d "$dest"
  for mod in "${MODS[@]}"; do
    install -m 644 "$SRC/$mod" "$dest/"
    if [ "$need_sign" = 1 ]; then
      "$sign_file" sha256 "$PRIV_KEY" "$PUB_CERT" "$dest/$(basename "$mod")"
    fi
  done
  depmod -a "$kver"

  install -m 644 "$HERE/system/90-l51cc.rules"      /etc/udev/rules.d/90-l51cc.rules
  install -m 644 "$HERE/system/l51cc-modules.conf"  /etc/modules-load.d/l51cc.conf
  install -m 644 "$HERE/system/l51cc-tmpfiles.conf" /etc/tmpfiles.d/l51cc.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/l51cc.conf || echo "warning: systemd-tmpfiles failed" >&2

  if [ "$kver" = "$(uname -r)" ]; then
    # Order matters: compatibility check first, then the keyboard core, then the Clevo interfaces.
    for m in tuxedo_compatibility_check tuxedo_keyboard clevo_acpi clevo_wmi tuxedo_io; do
      modprobe "$m" || echo "warning: modprobe $m failed (see dmesg)" >&2
    done
    udevadm control --reload
    udevadm trigger --subsystem-match=leds --subsystem-match=tuxedo_io --action=add
    echo "--- dmesg (tuxedo/clevo) ---"
    dmesg | grep -i -E 'tuxedo|clevo' | tail -n 15 || true
  fi
}

if [ "${1:-}" = "--as-root" ]; then
  install_as_root "$2"
  exit 0
fi

KVER="${1:-$(uname -r)}"
[ -d "/lib/modules/$KVER/build" ] || { echo "kernel headers for $KVER not found (dnf install kernel-devel-$KVER)" >&2; exit 1; }

if [ ! -f "$SRC/Makefile" ]; then
  echo "==> Fetching tuxedo-drivers ($TUXEDO_REV)"
  mkdir -p "$SRC"
  git -C "$SRC" init -q
  git -C "$SRC" fetch -q --depth 1 "$TUXEDO_REPO" "$TUXEDO_REV"
  git -C "$SRC" checkout -q FETCH_HEAD
fi

echo "==> Building tuxedo-drivers for $KVER"
# The vendor Makefile uses M=$(PWD), so it must run from inside the source dir.
cd "$SRC"
if [ "$(cat .built-for 2>/dev/null || true)" != "$KVER" ]; then
  make clean KDIR="/lib/modules/$KVER/build" >/dev/null 2>&1 || true
fi
make -j"$(nproc)" KDIR="/lib/modules/$KVER/build" >/dev/null
echo "$KVER" > .built-for
cd "$HERE"
for mod in "${MODS[@]}"; do [ -f "$SRC/$mod" ] || { echo "build failed: $mod missing" >&2; exit 1; }; done

echo "==> Installing (sudo password needed)"
exec sudo bash "$HERE/install-drivers.sh" --as-root "$KVER"
