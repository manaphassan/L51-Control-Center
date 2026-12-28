"""Tests for config persistence (load_config / save_config)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import pytest

from l51cc import control


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path):
    """Redirect _CONFIG_DIR and _CONFIG_FILE to a temp directory for every test."""
    config_dir = str(tmp_path / "l51cc")
    config_file = os.path.join(config_dir, "config.json")
    with mock.patch.object(control, "_CONFIG_DIR", config_dir), \
         mock.patch.object(control, "_CONFIG_FILE", config_file):
        yield


def test_save_and_load_roundtrip():
    """save_config writes data that load_config reads back correctly."""
    control.save_config(kbd_brightness=42, kbd_color=[255, 0, 0])
    cfg = control.load_config()
    assert cfg["kbd_brightness"] == 42
    assert cfg["kbd_color"] == [255, 0, 0]


def test_save_merges_updates():
    """Successive save_config calls merge rather than overwrite."""
    control.save_config(a=1)
    control.save_config(b=2)
    cfg = control.load_config()
    assert cfg == {"a": 1, "b": 2}


def test_corrupted_file_falls_back_to_empty(tmp_path):
    """A corrupted config file returns {} instead of raising."""
    os.makedirs(control._CONFIG_DIR, exist_ok=True)
    with open(control._CONFIG_FILE, "w") as f:
        f.write("{truncated garbage!!")
    assert control.load_config() == {}


def test_missing_file_falls_back_to_empty():
    """A missing config file returns {} instead of raising."""
    assert control.load_config() == {}


def test_atomic_write_no_tmp_left():
    """After save_config the .tmp staging file must not exist."""
    control.save_config(x=1)
    tmp = control._CONFIG_FILE + ".tmp"
    assert not os.path.exists(tmp), f"temp file was not cleaned up: {tmp}"
    # The real file must exist and be valid JSON.
    assert control.load_config() == {"x": 1}


def test_private_backup_restores_settings_and_preserves_current_credentials():
    control.save_config(ai={'key': 'never-copy', 'color_scheme': 'dark'}, gpu_default='discrete',
                        scenes={'work': {'title': 'Desk'}}, pad_buttons={'0': 'keys:b'})
    snapshot = control.backup_config()
    assert snapshot.stat().st_mode & 0o777 == 0o600
    assert 'never-copy' not in snapshot.read_text()
    control.save_config(ai={'key': 'current'}, gpu_default='integrated', ui_reduce_motion=True)
    undo = control.restore_config(snapshot)
    restored = control.load_config()
    assert restored['ai'] == {'key': 'current'}
    assert restored['ui_color_scheme'] == 'dark'
    assert restored['gpu_default'] == 'discrete' and 'ui_reduce_motion' not in restored
    assert control.list_backups() == [undo, snapshot]
    control.restore_config(undo)
    assert control.load_config()['gpu_default'] == 'integrated'
    assert Path(control._CONFIG_FILE).stat().st_mode & 0o777 == 0o600


def test_rejects_invalid_or_foreign_backups(tmp_path):
    control.save_config(ui_reduce_motion=True)
    path = control.backup_config()
    foreign = tmp_path / path.name
    foreign.write_bytes(path.read_bytes())
    with pytest.raises(ValueError):
        control.restore_config(foreign)
    for bad in ('{', '[]', '{"version": 999}', '{"format": 1, "settings": {"ai": {}}}'):
        path.write_text(bad)
        with pytest.raises(ValueError):
            control.restore_config(path)
    path.unlink()
    path.symlink_to(foreign)
    with pytest.raises((ValueError, OSError)):
        control.restore_config(path)
    assert control.load_config() == {'ui_reduce_motion': True}


def test_invalid_live_config_cannot_be_silently_overwritten():
    control.save_config(x=1)
    path = Path(control._CONFIG_FILE)
    path.write_text('[]')
    assert control.load_config() == {}
    with pytest.raises(ValueError):
        control.backup_config()
    assert path.read_text() == '[]'
