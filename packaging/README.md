# Packaging

## Build an RPM locally

```sh
sudo dnf install rpm-build python3-devel systemd-rpm-macros desktop-file-utils git-core curl tar gzip coreutils
packaging/build-rpm.sh              # builds dist/*.src.rpm and dist/*.noarch.rpm from HEAD
packaging/build-rpm.sh --worktree   # local release snapshot instead of HEAD
packaging/build-rpm.sh --srpm-only --outdir dist  # source RPM only (COPR)
```

Run from the repository root. `VERSION`, `l51cc/__init__.py` (`__version__`) and the spec
must agree. The default build uses `git archive HEAD` and rejects local changes to these
three files. `--worktree` takes current contents of selected tracked release paths plus
only the named 0.5.0 additions in `packaging/build-rpm.sh` (modules, tests and screenshots).
Review that list when adding files. Other untracked files, environment files, caches,
agent data, generated graphs and the vendor checkout are not swept into the snapshot.
Review local edits to included files before sharing an SRPM.

### Driver source

The script downloads the exact GitHub commit in the spec over HTTPS. For offline builds,
set `TUXEDO_DRIVERS_TARBALL` to a local `.tar.gz` instead. To generate one from an existing
Git checkout containing the pinned commit, without packaging any local driver changes:

```sh
rev=$(awk '/^%global tuxedo_commit / {print $3}' packaging/l51-control-center.spec)
git -C vendor-tuxedo-drivers archive --format=tar.gz --prefix="tuxedo-drivers-$rev/" "$rev" > "tuxedo-drivers-$rev.tar.gz" &&
  TUXEDO_DRIVERS_TARBALL="$PWD/tuxedo-drivers-$rev.tar.gz" packaging/build-rpm.sh --worktree
```

Both the script and RPM `%prep` verify the SHA-256 of the **uncompressed tar stream**.
A missing or mismatched local archive stops the build; there is no network fallback.
If upstream changes archive formatting, verify against the pinned Git commit before
considering a checksum update. Never substitute an arbitrary vendor directory or branch.

### Runtime and installation

The window needs GTK 4.18+ and libadwaita 1.7+ (`Adw.WrapBox`, `Adw.ToggleGroup`).
`switcheroo-control` supplies per-GPU launch environments, `nvidia-smi` provides NVIDIA
telemetry and process information on supported drivers, `mangohud` uses the optional
overlay presets, and `git-core` enables Git workspace operations. These are not hard
requirements. The system monitor reads Linux procfs and sysfs.

Install the selected binary RPM with `sudo dnf install ./dist/l51-control-center-0.5.0-1*.noarch.rpm`
when the glob matches only the intended build. Installation starts the driver service.

The package is `noarch`: it contains the Python app, the udev / tmpfiles / modules-load files, the pinned
[tuxedo-drivers](https://github.com/tuxedocomputers/tuxedo-drivers) source (GPL-2.0, bundled so installs work offline) and
`l51cc-drivers.service`. That service builds and signs the kernel modules for the running kernel at boot whenever they are
missing, so kernel updates need no manual step. It is also started right after installation.

If you installed with `install-drivers.sh` before, run `bash install-drivers.sh --uninstall` first.

With Secure Boot on, the akmods signing key must be enrolled once: `sudo kmodgenca -a && sudo mokutil --import
/etc/pki/akmods/certs/public_key.der`, then reboot and enrol it.

## Signed Fedora repository

Follow [COPR.md](COPR.md) to create the project and submit the tagged source RPM for COPR signing.
COPR credentials must stay outside the repository. The standalone GitHub RPMs do not have embedded GPG signatures.

## Arch and Debian 13

The `portable/` recipes build application-only packages from the verified upstream v0.5.0 release archive.
`0.5.0.patch` selects the Ayatana tray binding, adapts the GTK 4.18 stylesheet, and removes Fedora-specific repair prompts.
The packages do not ship kernel modules, privileged installers, udev rules or driver rebuild services.
GPU offload requires switcheroo-control and the relevant GPU drivers. Install updates manually from GitHub.

From the repository root with Podman (or set `CONTAINER_ENGINE=docker`):

```sh
mkdir -p dist
gh release download v0.5.0 -p l51-control-center-0.5.0.tar.gz -D dist
bash packaging/portable/build-in-container.sh debian
bash packaging/portable/build-in-container.sh arch
```

The scripts install dependencies, build packages, test native install, launchers, GTK startup and tray imports, and remove the
packages inside disposable containers. The host receives only the packages in `dist/`. Alternatively in `packaging/portable/`,
use `makepkg -s` as a non-root Arch user, or `sh build-deb.sh` with Debian's `dpkg`, `patch`, `curl` and `desktop-file-utils`.
Remove with `sudo pacman -R l51-control-center` or `sudo apt remove l51-control-center`.

Maintainers: manually dispatch `portable.yml` on main for v0.5.0 only. It verifies the existing source and RPM digests,
builds and tests both packages, then attests and uploads them with `SHA256SUMS` without replacing any release asset.
For another version update the recipes, patch and pinned digests before dispatching.

## Verify release downloads

Download `SHA256SUMS` and your package to an empty directory. With a current GitHub CLI:

```sh
gh attestation verify SHA256SUMS --repo manaphassan/L51-Control-Center --signer-workflow manaphassan/L51-Control-Center/.github/workflows/portable.yml --source-ref refs/heads/main
sha256sum --check --ignore-missing SHA256SUMS
```

Require both commands to pass and your filename to show `OK`. The two new downloads can also be checked directly by replacing
`SHA256SUMS` in the first command with the `.deb` or `.pkg.tar.zst` filename. These GitHub Sigstore attestations cover the
new builds and checksum manifest, not a native pacman, apt or RPM signing key. The original Fedora downloads are covered by
the manifest only. Do not disable package manager signature policies.

## Releasing

1. Bump `VERSION`, `__version__` in `l51cc/__init__.py` and `Version:` in `packaging/l51-control-center.spec`. Update the RPM `%changelog` and `CHANGELOG.md`. Include all new release files in the commit; HEAD builds never use untracked additions.
2. Push to `main`. The *Release* workflow tags `vX.Y.Z`, builds the RPMs and publishes the GitHub release with the changelog.
