import os
from pathlib import Path
import shutil
import subprocess

import pytest

from l51cc import __version__

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sandbox(tmp_path):
    checkout = tmp_path / 'source tree'
    checkout.mkdir()
    shutil.copy(ROOT / 'install-app.sh', checkout)
    shutil.copy(ROOT / 'install-drivers.sh', checkout)
    shutil.copytree(ROOT / 'system', checkout / 'system')
    shutil.copytree(ROOT / 'l51cc', checkout / 'l51cc', ignore=shutil.ignore_patterns('__pycache__'))
    home = tmp_path / 'home $USER \'"`true` %f \\test'
    env = {
        'PATH': os.defpath,
        'HOME': str(home),
        'XDG_CONFIG_HOME': str(tmp_path / 'config'),
        'XDG_DATA_HOME': str(tmp_path / "data $(true) ' $HOME"),
        'XDG_CACHE_HOME': str(tmp_path / 'cache'),
    }
    return checkout, env, home / '.local/bin/l51cc'


def install(checkout, env, *, check=True):
    return subprocess.run(['bash', 'install-app.sh'], cwd=checkout, env=env, check=check)


def version(wrapper, cwd, env):
    return subprocess.check_output([wrapper, '--version'], cwd=cwd, env=env, text=True).strip()


def test_launcher_survives_move_and_ignores_launch_directory(sandbox, tmp_path):
    checkout, env, wrapper = sandbox
    install(checkout, env)
    checkout.rename(tmp_path / 'moved')
    (tmp_path / 'l51cc.py').write_text('raise SystemExit("wrong module")')
    assert version(wrapper, tmp_path, dict(env, PYTHONPATH=str(tmp_path))) == f'l51cc {__version__}'
    assert str(checkout) not in wrapper.read_text()
    app = Path(env['XDG_DATA_HOME']) / 'l51cc/app'
    assert (app / 'install-drivers.sh').is_file()
    assert (app / 'system/l51cc-build-drivers.sh').is_file()


def test_upgrade_replaces_only_installed_code(sandbox, tmp_path):
    checkout, env, wrapper = sandbox
    base = Path(env['XDG_DATA_HOME']) / 'l51cc'
    base.mkdir(parents=True)
    notes = base / 'notes'
    notes.write_text('keep')
    obsolete = checkout / 'l51cc/obsolete.py'
    obsolete.touch()
    install(checkout, env)
    assert (base / 'app/l51cc/obsolete.py').is_file()
    obsolete.unlink()
    for release in ('test1', 'test2'):
        (checkout / 'l51cc/__init__.py').write_text(f'__version__ = "{release}"\n')
        install(checkout, env)
        assert version(wrapper, tmp_path, env) == f'l51cc {release}'
        assert not (base / 'app/l51cc/obsolete.py').exists()
        assert notes.read_text() == 'keep'


def test_incomplete_upgrade_keeps_working_install(sandbox, tmp_path):
    checkout, env, wrapper = sandbox
    del env['XDG_DATA_HOME']
    install(checkout, env)
    (checkout / 'l51cc/__main__.py').unlink()
    assert install(checkout, env, check=False).returncode != 0
    assert version(wrapper, tmp_path, env) == f'l51cc {__version__}'


def test_refuses_unmanaged_app_directory(sandbox):
    checkout, env, _ = sandbox
    app = Path(env['XDG_DATA_HOME']) / 'l51cc/app'
    app.mkdir(parents=True)
    (app / 'notes').write_text('keep')
    assert install(checkout, env, check=False).returncode != 0
    assert (app / 'notes').read_text() == 'keep'


def test_desktop_entries(sandbox):
    checkout, env, wrapper = sandbox
    install(checkout, env)
    data = Path(env['XDG_DATA_HOME'])
    launcher = data / 'applications/io.github.manaphassan.L51ControlCenter.desktop'
    tray = Path(env['XDG_CONFIG_HOME']) / 'autostart/l51cc-tray.desktop'
    for entry, mode in ((launcher, 'window'), (tray, 'tray')):
        text = entry.read_text()
        assert 'Icon=l51cc\n' in text
        command = next(line[5:] for line in text.splitlines() if line.startswith('Exec='))
        # Desktop string unescaping precedes Exec quoting and field-code expansion.
        command = command.replace('\\\\', '\\')
        home = wrapper.parents[2]
        escaped = r'''home \$USER '\"\`true\` %%f \\test'''
        assert command == f'"{home.parent}/{escaped}/.local/bin/l51cc" {mode}'
    assert 'gpu;' in launcher.read_text() and 'monitor;' in launcher.read_text()
    assert (data / 'icons/hicolor/scalable/apps/l51cc.svg').is_file()
