# Packaging

## Build an RPM locally

```sh
sudo dnf install rpm-build python3-devel systemd-rpm-macros desktop-file-utils git-core curl
packaging/build-rpm.sh              # builds dist/*.src.rpm and dist/*.noarch.rpm from HEAD
packaging/build-rpm.sh --worktree   # include uncommitted files
sudo dnf install dist/l51-control-center-*.noarch.rpm
```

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

1. Bump `VERSION`, `Version:` in `packaging/l51-control-center.spec`, and add a section to `CHANGELOG.md`.
2. Push to `main`. The *Release* workflow tags `vX.Y.Z`, builds the RPMs and publishes the GitHub release with the changelog.
