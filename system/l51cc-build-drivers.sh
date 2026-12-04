#!/bin/bash
# Build, sign and install the Clevo kernel modules (tuxedo-drivers) for one kernel.
# Runs as root. Installed to /usr/libexec (RPM) or /usr/local/libexec (install-drivers.sh) as
# l51cc-build-drivers and run at boot by l51cc-drivers.service, so drivers are rebuilt automatically after kernel updates.
#
#   l51cc-build-drivers [--if-missing] [KERNEL_VERSION]
#
#   --if-missing   do nothing when the modules are already installed for that kernel

set -euo pipefail

# Packaged installs keep the pinned driver source in /usr/share; install-drivers.sh uses /usr/local/share.
SRC="${L51CC_SRC:-}"
if [ -z "$SRC" ]; then
  for d in /usr/share/l51cc/tuxedo-drivers /usr/local/share/l51cc/tuxedo-drivers; do
    [ -f "$d/Makefile" ] && { SRC="$d"; break; }
  done
fi
SRC="${SRC:-/usr/share/l51cc/tuxedo-drivers}"
MODS=(
  src/tuxedo_compatibility_check/tuxedo_compatibility_check.ko
  src/clevo_acpi.ko
  src/clevo_wmi.ko
  src/tuxedo_keyboard.ko
  src/tuxedo_io/tuxedo_io.ko
)
PRIV_KEY=/etc/pki/akmods/private/private_key.priv
PUB_CERT=/etc/pki/akmods/certs/public_key.der

IF_MISSING=0
if [ "${1:-}" = "--if-missing" ]; then IF_MISSING=1; shift; fi
KVER="${1:-$(uname -r)}"
DEST="/lib/modules/$KVER/extra/l51cc"

log() { echo "l51cc-build-drivers: $*"; }

all_installed() {
  for mod in "${MODS[@]}"; do [ -f "$DEST/$(basename "$mod")" ] || return 1; done
}

if [ "$IF_MISSING" = 1 ] && all_installed; then
  exit 0   # nothing to do (the normal case at every boot)
fi

[ -f "$SRC/Makefile" ] || { log "driver source not found in $SRC; re-run install-drivers.sh"; exit 1; }

if [ ! -d "/lib/modules/$KVER/build" ]; then
  if command -v dnf >/dev/null; then
    log "kernel headers for $KVER missing, trying: dnf install kernel-devel-$KVER"
    timeout 900 dnf -y install "kernel-devel-$KVER" || true
  fi
  [ -d "/lib/modules/$KVER/build" ] || { log "no kernel headers for $KVER (install kernel-devel-$KVER)"; exit 1; }
fi

need_sign=0
if command -v mokutil >/dev/null && mokutil --sb-state 2>/dev/null | grep -q enabled; then
  need_sign=1
fi
sign_file="/usr/src/kernels/$KVER/scripts/sign-file"
if [ "$need_sign" = 1 ]; then
  [ -r "$PRIV_KEY" ] && [ -r "$PUB_CERT" ] || {
    log "Secure Boot is on but the akmods signing key is missing."
    log "Create/enrol one with: kmodgenca -a && mokutil --import $PUB_CERT"
    exit 1
  }
  [ -x "$sign_file" ] || { log "missing $sign_file (install kernel-devel-$KVER)"; exit 1; }
fi

WORK="$(mktemp -d /var/tmp/l51cc-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
cp -a "$SRC"/. "$WORK"/
log "building tuxedo-drivers for $KVER"
# The vendor Makefile uses M=$(PWD), so it must run from inside the source directory.
(cd "$WORK" && make -j"$(nproc)" KDIR="/lib/modules/$KVER/build" >"$WORK/build.log" 2>&1) || {
  tail -n 30 "$WORK/build.log" >&2
  log "build failed"
  exit 1
}
for mod in "${MODS[@]}"; do [ -f "$WORK/$mod" ] || { log "build produced no $mod"; exit 1; }; done

install -d "$DEST"
for mod in "${MODS[@]}"; do
  install -m 644 "$WORK/$mod" "$DEST/"
  if [ "$need_sign" = 1 ]; then
    "$sign_file" sha256 "$PRIV_KEY" "$PUB_CERT" "$DEST/$(basename "$mod")"
  fi
done
depmod -a "$KVER"
log "installed modules for $KVER"

if [ "$KVER" = "$(uname -r)" ]; then
  # Order matters: compatibility check first, then the keyboard core, then the Clevo interfaces.
  for m in tuxedo_compatibility_check tuxedo_keyboard clevo_acpi clevo_wmi tuxedo_io; do
    modprobe "$m" || log "warning: modprobe $m failed (see dmesg)"
  done
  udevadm trigger --subsystem-match=leds --subsystem-match=tuxedo_io --action=add || true
  log "modules loaded"
fi
