import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'packaging/publish-copr.sh'
PROJECT = 'alice/l51-control-center'
SRPM = 'l51-control-center-0.5.0-1.fc44.src.rpm'


@pytest.fixture
def publish(tmp_path):
    def stub(name, body):
        path = tmp_path / name
        path.write_text('#!/bin/bash\nset -eu\n' + body)
        path.chmod(0o755)

    stub('copr-cli', '''
        printf '%s\\n' "$@" > "$HOME/calls"
        if [[ $1 == build ]]; then cat "$3" >> "$HOME/calls"; fi
        exit "${RESULT:-0}"
    ''')
    stub('git', '''
        case "$1" in
            rev-parse) [[ $2 == --verify && $3 == 'refs/tags/v0.5.0^{commit}' ]]; echo release ;;
            clone) mkdir -p "${!#}/packaging"; cp "$HOME/builder" "${!#}/packaging/build-rpm.sh" ;;
            -C) case "$3" in
                rev-parse) echo "${HEAD_ID:-release}" ;;
                status) echo "${DIRTY:-}" ;;
                *) exit 1 ;;
            esac ;;
            *) exit 1 ;;
        esac
    ''')
    stub('builder', '''
        [[ $# == 3 && $1 == --srpm-only && $2 == --outdir ]]
        mkdir -p "$3"
        [[ ${OUTPUT:-} != missing ]] || exit 0
        echo fresh > "$3/$SRPM"
        if [[ ${OUTPUT:-} == extra ]]; then touch "$3/extra.src.rpm"; fi
    ''')
    stub('rpm', '''
        [[ ${!#} == */"$SRPM" ]]
        echo "${HEADER:-l51-control-center 0.5.0 1}"
    ''')

    def run(*args, **options):
        env = dict(PATH=f'{tmp_path}:{os.defpath}', HOME=str(tmp_path),
                   TMPDIR=str(tmp_path), SRPM=SRPM, **options)
        return subprocess.run(['bash', SCRIPT, *args], env=env, cwd=tmp_path)

    return run, tmp_path / 'calls'


def test_create_only(publish):
    run, calls = publish
    assert run('create', 'alice').returncode == 0
    assert calls.read_text().splitlines() == [
        'create', PROJECT, '--chroot', 'fedora-44-x86_64',
        '--chroot', 'fedora-45-x86_64', '--follow-fedora-branching', 'on',
    ]


def test_upload_exact_fresh_srpm_and_propagate_cli_failure(publish):
    run, calls = publish
    assert run('upload', 'alice', RESULT='7').returncode == 7
    action, project, path, content = calls.read_text().splitlines()
    assert (action, project, Path(path).name, content) == ('build', PROJECT, SRPM, 'fresh')
    assert not Path(path).exists()


@pytest.mark.parametrize('args', [(), ('upload',), ('create', '--help'), ('upload', 'a/b'),
                                 ('upload', 'alice', 'other.src.rpm'), ('modify', 'alice')])
def test_requires_explicit_action_and_owner(publish, args):
    run, calls = publish
    assert run(*args).returncode != 0
    assert not calls.exists()


@pytest.mark.parametrize('options', [
    dict(HEAD_ID='other'), dict(DIRTY='?? unexpected'), dict(OUTPUT='missing'),
    dict(OUTPUT='extra'), dict(HEADER='other 0.5.0 1'),
    dict(HEADER='l51-control-center 0.4.0 1'), dict(HEADER='l51-control-center 0.5.0 0'),
])
def test_no_upload_on_invalid_build(publish, options):
    run, calls = publish
    assert run('upload', 'alice', **options).returncode != 0
    assert not calls.exists()
