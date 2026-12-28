#!/bin/bash
set -euo pipefail

if [[ $# != 2 || ! $2 =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ || ( $1 != create && $1 != upload ) ]]; then
    echo 'Usage: packaging/publish-copr.sh {create|upload} OWNER' >&2
    exit 2
fi
command -v copr-cli >/dev/null || { echo 'Install copr-cli with dnf first.' >&2; exit 1; }
project="$2/l51-control-center"
if [[ $1 == create ]]; then
    exec copr-cli create "$project" --chroot fedora-44-x86_64 \
        --chroot fedora-45-x86_64 --follow-fedora-branching on
fi

cd "$(dirname "${BASH_SOURCE[0]}")/.."
release=$(git rev-parse --verify 'refs/tags/v0.5.0^{commit}')
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
# The publisher need not exist at the release tag. Never build the caller's tree.
src="$tmp/source"
git clone --local --single-branch --branch v0.5.0 . "$src"
head=$(git -C "$src" rev-parse HEAD)
changes=$(git -C "$src" status --porcelain --untracked-files=all)
if [[ $head != "$release" || -n $changes ]]; then
    echo 'Expected a clean checkout of v0.5.0.' >&2
    exit 1
fi
unset RPMBUILD_EXTRA
"$src/packaging/build-rpm.sh" --srpm-only --outdir "$tmp/out"
shopt -s nullglob
files=("$tmp/out/"*.src.rpm)
if [[ ${#files[@]} != 1 || ! -f ${files[0]} || -L ${files[0]} ]]; then
    echo 'Expected exactly one source RPM.' >&2
    exit 1
fi
srpm=${files[0]}
header=$(rpm -qp --qf '%{NAME} %{VERSION} %{SOURCEPACKAGE}' "$srpm")
if [[ $header != 'l51-control-center 0.5.0 1' ]]; then
    echo 'Expected the l51-control-center 0.5.0 source RPM.' >&2
    exit 1
fi
copr-cli build "$project" "$srpm"
