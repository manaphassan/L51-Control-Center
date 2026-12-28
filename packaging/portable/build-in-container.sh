#!/bin/bash
# Build and exercise the native packages without installing anything on the host.
set -euo pipefail
cd "$(dirname "$0")/../.."
engine=${CONTAINER_ENGINE:-podman}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp packaging/portable/{PKGBUILD,*.sh,0.5.0.patch} "$work/"
cp dist/l51-control-center-0.5.0.tar.gz "$work/"
case ${1:-} in
    debian) image=docker.io/library/debian:trixie-slim; output=l51-control-center_0.5.0-1_amd64.deb ;;
    arch) image=docker.io/library/archlinux:base-devel; output=l51-control-center-0.5.0-1-x86_64.pkg.tar.zst ;;
    *) echo 'Usage: build-in-container.sh arch|debian' >&2; exit 2 ;;
esac
"$engine" run --rm -v "$work:/build:Z" -w /build -e GTK_A11Y=none -e GSK_RENDERER=cairo \
    "$image" bash test-native.sh "$1"
cp "$work/$output" dist/
