"""Tests for config persistence (load_config / save_config)."""

from __future__ import annotations

import json
import os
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
