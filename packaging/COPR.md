# Fedora COPR: publish l51-control-center 0.5.0

These are maintainer instructions, not an announcement of a live repository.
Run from the repository root. No credentials are needed for the local checks:

```sh
sudo dnf install copr-cli git rpm-build curl gzip
copr-cli create --help
copr-cli build --help
git rev-parse --verify 'refs/tags/v0.5.0^{commit}'
```

Check the local tag against the trusted release commit. The helper uses that
local tag, not a remote branch. To rehearse without COPR, run
`python3 -B -m pytest -p no:cacheprovider -q tests/test_copr.py` with pytest installed.

## After you have credentials

Sign in with your Fedora account and save the configuration from
<https://copr.fedorainfracloud.org/api/> in `~/.config/copr` (mode `0600`).
Run the helper as that user, **not** with sudo. Only `copr-cli` needs the config.
Never put its contents in the repository, command line or logs.

Replace `OWNER` with your Fedora username. Both commands below write to COPR.
Check that both chroots are available before creating the project. **Create once**;
if it already exists, inspect its targets and package signing settings instead.

```sh
packaging/publish-copr.sh create OWNER
```

This runs exactly:

```sh
copr-cli create OWNER/l51-control-center --chroot fedora-44-x86_64 \
  --chroot fedora-45-x86_64 --follow-fedora-branching on
```

Do not run both forms. Following Fedora branching applies to Rawhide forks;
this project doesn't request Rawhide, so check future releases manually.

**Submit the release** only after confirming the project and its signing settings:

```sh
packaging/publish-copr.sh upload OWNER
```

The helper clones `v0.5.0` locally into a temporary directory, checks the commit
and clean status, then runs the tagged `packaging/build-rpm.sh --srpm-only`
with a fresh `--outdir`. The builder downloads and checks the pinned driver
archive, or checks a local `TUXEDO_DRIVERS_TARBALL` (use an absolute path).
The helper checks the sole `.src.rpm` header for name, version and source type,
then runs `copr-cli build OWNER/l51-control-center /absolute/path/to/file.src.rpm`
with that file. It doesn't use `dist/`, SCM or `.copr/Makefile`. Temporary files
are removed on exit. Check the build ID and results for **both** chroots in COPR;
if interrupted, check there before resubmitting.

## Verify before installing

COPR manages the project's GPG key and signs the built RPMs. This is not a
Fedora distribution signature or a signature on the Git tag. No local private
signing key is needed. After both builds succeed and repository metadata is
available, confirm the owner and obtain the full project key fingerprint via
an independently trusted maintainer channel. On Fedora 44 or 45 x86_64:

```sh
sudo dnf copr enable OWNER/l51-control-center
sudo dnf install l51-control-center
```

Keep package signature checking (`gpgcheck=1`) enabled. Check the package
version and source repo in the transaction and compare the full GPG fingerprint
at key import before accepting. Stop on any mismatch or signature error.
For a downloaded binary RPM, after the verified key is imported, run
`rpmkeys --checksig --verbose /path/to/package.noarch.rpm` and require a valid
signature from that key, not just passing digests.

References: [COPR user guide](https://github.com/fedora-copr/copr/blob/main/doc/user_documentation.rst)
and [upstream CLI argument definitions](https://github.com/fedora-copr/copr/blob/main/cli/copr_cli/main.py).
