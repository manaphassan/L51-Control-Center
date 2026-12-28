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

## Publish on COPR (maintainer, one time)

1. Create a project at <https://copr.fedorainfracloud.org/> named `l51-control-center`, with the `fedora-latest` (and
   `fedora-rawhide`) `x86_64` chroots.
2. Packages -> New package -> **SCM**:
   - Clone URL: `https://github.com/manaphassan/L51-Control-Center.git`
   - Committish: `main`
   - Build SRPM using: **make_srpm** (the repository ships `.copr/Makefile`)
   - Spec file / subdirectory: leave empty
3. Settings -> Integrations: copy the webhook URL into the GitHub repository (Settings -> Webhooks, JSON) to rebuild on every push.
4. Users install with:
   ```sh
   sudo dnf copr enable manaphassan/l51-control-center
   sudo dnf install l51-control-center
   ```

## Releasing

1. Bump `VERSION`, `__version__` in `l51cc/__init__.py` and `Version:` in `packaging/l51-control-center.spec`. Update the RPM `%changelog` and `CHANGELOG.md`. Include all new release files in the commit; HEAD builds never use untracked additions.
2. Push to `main`. The *Release* workflow tags `vX.Y.Z`, builds the RPMs and publishes the GitHub release with the changelog.
