#!/bin/bash
# Build the RPM (or only the source RPM) from this repository.
#
#   packaging/build-rpm.sh [--srpm-only] [--worktree] [--no-deps] [--outdir DIR]
#
#   --srpm-only   build just the .src.rpm (what COPR needs)
#   --worktree    package the working tree (including uncommitted files) instead of HEAD
#   --no-deps     skip the BuildRequires check (local experiments)

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

OUT=dist
MODE=-ba
WORKTREE=0
RPMOPTS=(${RPMBUILD_EXTRA:-})      # e.g. RPMBUILD_EXTRA="--define 'x y'" for local experiments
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
VERSION="$(tr -d '[:space:]' < VERSION)"
TD_COMMIT="$(awk '/^%global tuxedo_commit/ {print $3}' "$SPEC")"
grep -q "^Version:[[:space:]]*${VERSION}$" "$SPEC" || { echo "Version in $SPEC does not match VERSION ($VERSION)" >&2; exit 1; }

TOP="$(mktemp -d)"
trap 'rm -rf "$TOP"' EXIT
mkdir -p "$TOP"/{SOURCES,SPECS,SRPMS,RPMS,BUILD,BUILDROOT} "$OUT"
OUT="$(cd "$OUT" && pwd)"

TARBALL="$TOP/SOURCES/l51-control-center-${VERSION}.tar.gz"
if [ "$WORKTREE" = 1 ]; then
  git ls-files -z -c -o --exclude-standard | tar --null -T - --transform "s,^,l51-control-center-${VERSION}/," -czf "$TARBALL"
else
  git archive --format=tar.gz --prefix="l51-control-center-${VERSION}/" -o "$TARBALL" HEAD
fi
curl -fsSL --retry 3 -o "$TOP/SOURCES/tuxedo-drivers-${TD_COMMIT}.tar.gz" \
  "https://github.com/tuxedocomputers/tuxedo-drivers/archive/${TD_COMMIT}.tar.gz"
cp "$SPEC" "$TOP/SPECS/"

rpmbuild --define "_topdir $TOP" "${RPMOPTS[@]}" "$MODE" "$TOP/SPECS/l51-control-center.spec"

cp "$TOP"/SRPMS/*.src.rpm "$OUT"/
if [ "$MODE" = -ba ]; then cp "$TOP"/RPMS/*/*.rpm "$OUT"/; fi
ls -l "$OUT"
