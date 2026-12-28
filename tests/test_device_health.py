import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from l51cc import device_health as health


@pytest.fixture
def sysfs(monkeypatch):
    files = {}

    def read(path):
        if str(path) not in files:
            raise FileNotFoundError(path)
        return f'{files[str(path)]}\n'

    def glob(root, pattern):
        paths = {p for key in files for p in (Path(key), *Path(key).parents)}
        return [p for p in paths if p.match(str(root / pattern))]

    monkeypatch.setattr(Path, 'read_text', read)
    monkeypatch.setattr(Path, 'glob', glob)
    return files


def test_cached_nvme_call(monkeypatch):
    bus = Mock()
    gio = Mock()
    gio.bus_get_sync.return_value = bus
    repo = SimpleNamespace(Gio=gio, GLib=SimpleNamespace(Error=OSError))
    monkeypatch.setitem(sys.modules, 'gi.repository', repo)
    bus.call_sync.return_value.unpack.return_value = ({'/drives/ssd': {
        'org.freedesktop.UDisks2.Drive': {'Model': 'SSD', 'Size': 512_000_000_000},
        'org.freedesktop.UDisks2.NVMe.Controller': {
            'SmartUpdated': 123, 'SmartTemperature': 315,
            'SmartCriticalWarning': ['spare', 'read-only'],
        },
    }},)
    assert health.storage_details() == [('SSD', '512 GB · 42 °C · SMART warning: spare, read-only')]
    bus.call_sync.assert_called_once_with(
        'org.freedesktop.UDisks2', '/org/freedesktop/UDisks2',
        'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects', None, None,
        gio.DBusCallFlags.NONE, 2000, None)


def test_ata_and_uncached_nvme(monkeypatch):
    objects = {
        '/block': {},
        '/drives/a': {'org.freedesktop.UDisks2.Drive': {'Model': 'Disk'},
                      'org.freedesktop.UDisks2.Drive.Ata': {
                          'SmartUpdated': 1, 'SmartTemperature': 303.15,
                          'SmartFailing': True, 'SmartNumBadSectors': 3}},
        '/drives/b': {'org.freedesktop.UDisks2.Drive': {'Size': 1_000_000_000_000},
                      'org.freedesktop.UDisks2.NVMe.Controller': {
                          'SmartUpdated': 0, 'SmartCriticalWarning': [], 'SmartTemperature': 0}},
    }
    monkeypatch.setattr(health, '_managed_objects', lambda: objects)
    assert health.storage_details() == [('Disk', '30 °C · SMART warning: failing, 3 bad sectors'),
                                        ('b', '1 TB')]


def test_no_gio_or_sensors_then_nvme_fallback(monkeypatch, sysfs):
    monkeypatch.setitem(sys.modules, 'gi.repository', None)
    assert health.storage_details() == []
    root = '/sys/class/nvme/nvme0/'
    sysfs.update({root + 'model': 'Fast SSD', root + 'hwmon2/temp1_input': 39850,
                  root + 'nvme0n1/size': 1_000_000_000})
    assert health.storage_details() == [('Fast SSD', '512 GB · 40 °C')]


def test_no_system_batteries(sysfs):
    assert health.battery_details() == []
    root = '/sys/class/power_supply/'
    sysfs.update({root + 'AC/type': 'Mains', root + 'BAT0/type': 'Battery',
                  root + 'BAT0/present': 0, root + 'mouse/type': 'Battery',
                  root + 'mouse/scope': 'Device'})
    assert health.battery_details() == []


def test_battery_units_and_missing_fields(sysfs):
    for name, attrs in {
        'BAT0': dict(status='Charging', present=1, capacity=0, energy_full=40,
                     energy_full_design=50, cycle_count=123),
        'BAT1': dict(status='Discharging', charge_now=9, charge_full=18,
                     charge_full_design=20, power_now=8_500_000),
        'BAT2': dict(capacity='?', energy_full=10, energy_full_design=0),
    }.items():
        sysfs.update({f'/sys/class/power_supply/{name}/{key}': value
                      for key, value in dict(type='Battery', **attrs).items()})
    assert health.battery_details() == [
        ('BAT0', 'Charging · 0% · 80% health · 123 cycles'),
        ('BAT1', 'Discharging · 50% · 90% health · 8.5 W'),
        ('BAT2', 'Unknown'),
    ]
