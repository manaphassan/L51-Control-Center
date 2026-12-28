#!/bin/bash
# Build the RPM (or only the source RPM) from this repository.
#
#   packaging/build-rpm.sh [--srpm-only] [--worktree] [--no-deps] [--outdir DIR]
#
#   --srpm-only   build just the .src.rpm (what COPR needs)
#   --worktree    use local release files and explicitly listed additions instead of HEAD
#   TUXEDO_DRIVERS_TARBALL may point to a local copy of the pinned archive.
#   --no-deps     skip the BuildRequires check (local experiments)

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

OUT=dist
MODE=-ba
WORKTREE=0
read -r -a RPMOPTS <<< "${RPMBUILD_EXTRA:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --srpm-only) MODE=-bs ;;
    --worktree)  WORKTREE=1 ;;
    --no-deps)   RPMOPTS+=(--nodeps) ;;
    --outdir)    OUT="$2"; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

SPEC=packaging/l51-control-center.spec
VERSION="$(cat VERSION)"
SPEC_VERSION="$(awk '/^Version:/ {print $2}' "$SPEC")"
PY_VERSION="$(sed -nE "s/^__version__[[:space:]]*=[[:space:]]*['\"]([0-9.]+)['\"][[:space:]]*$/\1/p" l51cc/__init__.py)"
if [[ ! $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || $SPEC_VERSION != "$VERSION" || $PY_VERSION != "$VERSION" ]]; then
  echo "Version mismatch: VERSION=$VERSION, $SPEC=$SPEC_VERSION, l51cc/__init__.py=$PY_VERSION" >&2
  exit 1
fi
if [[ $WORKTREE == 0 ]] && ! git diff --quiet HEAD -- VERSION l51cc/__init__.py "$SPEC"; then
  echo 'Release metadata differs from HEAD; use --worktree for local changes.' >&2
  exit 1
fi
TD_COMMIT="$(awk '$2 == "tuxedo_commit" {print $3}' "$SPEC")"
TD_SHA256="$(awk '$2 == "tuxedo_tar_sha256" {print $3}' "$SPEC")"
[[ $TD_COMMIT =~ ^[0-9a-f]{40}$ && $TD_SHA256 =~ ^[0-9a-f]{64}$ ]] || { echo 'Invalid driver pin' >&2; exit 1; }

TOP="$(mktemp -d)"
trap 'rm -rf "$TOP"' EXIT
mkdir -p "$TOP"/{SOURCES,SPECS,SRPMS,RPMS,BUILD,BUILDROOT} "$OUT"
OUT="$(cd "$OUT" && pwd)"

TARBALL="$TOP/SOURCES/l51-control-center-${VERSION}.tar.gz"
if [ "$WORKTREE" = 1 ]; then
  # Never sweep untracked directories into an SRPM. Review additions by exact name.
  additions=(
    l51cc/{device_health,git_workspace,gpu,monitor}.py l51cc/ui/{gpu_page,monitor_page,palette,settings_page}.py
    tests/test_{creative,device_health,git_activity,gpu,install_app,monitor,sampling}.py
    docs/screenshots/{command-palette,gpu,monitor-compact,monitor,settings}.png
  )
  git ls-files -z --cached -- LICENSE VERSION README.md CHANGELOG.md CONTRIBUTING.md \
    install-app.sh install-drivers.sh scripts/l51-ai-setup system/{70-l51cc-input,90-l51cc}.rules \
    system/l51cc-{build-drivers.sh,drivers.service,modules.conf,tmpfiles.conf} \
    "$SPEC" packaging/{90-l51cc.preset,build-rpm.sh,README.md} \
    ':(glob)l51cc/*.py' ':(glob)l51cc/ui/*.py' ':(glob)l51cc/ui/*.css' \
    ':(glob)l51cc/ui/icons/*.svg' l51cc/ui/graph_viewer.html ':(glob)tests/test_*.py' \
    ':(glob)docs/*.md' ':(glob)docs/screenshots/*.png' > "$TOP/files"
  for file in "${additions[@]}"; do
    [[ -f $file && ! -L $file ]] || { echo "Missing or invalid release file: $file" >&2; exit 1; }
    printf '%s\0' "$file" >> "$TOP/files"
  done
  sort -zu -o "$TOP/files" "$TOP/files"
  tar --no-recursion --null -T "$TOP/files" --transform "s,^,l51-control-center-${VERSION}/," -czf "$TARBALL"
else
  git archive --format=tar.gz --prefix="l51-control-center-${VERSION}/" -o "$TARBALL" HEAD
fi
DRIVER="$TOP/SOURCES/tuxedo-drivers-${TD_COMMIT}.tar.gz"
if [[ -v TUXEDO_DRIVERS_TARBALL ]]; then
  [[ -f $TUXEDO_DRIVERS_TARBALL ]] || { echo 'Invalid TUXEDO_DRIVERS_TARBALL' >&2; exit 1; }
  cp -- "$TUXEDO_DRIVERS_TARBALL" "$DRIVER"
else
  curl -q --proto '=https' -fsSL --retry 3 -o "$DRIVER" \
    "https://github.com/tuxedocomputers/tuxedo-drivers/archive/${TD_COMMIT}.tar.gz"
fi
gzip -dc "$DRIVER" | sha256sum | grep -qx "$TD_SHA256  -" || {
  echo 'Pinned tuxedo-drivers archive failed verification' >&2
  exit 1
}
cp "$SPEC" "$TOP/SPECS/"

rpmbuild --define "_topdir $TOP" "${RPMOPTS[@]}" "$MODE" "$TOP/SPECS/l51-control-center.spec"

cp "$TOP"/SRPMS/*.src.rpm "$OUT"/
if [ "$MODE" = -ba ]; then cp "$TOP"/RPMS/*/*.rpm "$OUT"/; fi
ls -l "$OUT"
