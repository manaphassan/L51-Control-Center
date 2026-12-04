# COPR "make_srpm" hook: `make -f .copr/Makefile srpm outdir=... spec=...`
srpm:
	dnf -y install git-core tar gzip curl rpm-build || true
	git config --global --add safe.directory "$(CURDIR)" || true
	./packaging/build-rpm.sh --srpm-only --outdir "$(outdir)"
