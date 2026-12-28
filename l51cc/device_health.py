"""Read-only device summaries for the background worker."""

from pathlib import Path

_UDISKS = 'org.freedesktop.UDisks2'


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ''


def _number(path: Path) -> int | None:
    try:
        return int(_read(path))
    except ValueError:
        return None


def _managed_objects() -> dict:
    try:
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        return {}
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        return bus.call_sync(
            _UDISKS, '/org/freedesktop/UDisks2',
            'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects', None, None,
            Gio.DBusCallFlags.NONE, 2000, None).unpack()[0]
    except GLib.Error:
        return {}


def _size(size: int) -> str:
    if size >= 10**12:
        return f'{size / 10**12:.3g} TB'
    return f'{size / 10**9:.3g} GB'


def _nvme_details() -> list[tuple[str, str]]:
    rows = []
    for drive in sorted(Path('/sys/class/nvme').glob('nvme*')):
        temp = next((_number(p) for p in drive.glob('hwmon*/temp1_input')), None)
        size = sum(_number(p) or 0 for p in drive.glob(f'{drive.name}n*/size')) * 512
        parts = [_size(size)] if size else []
        if temp is not None:
            parts.append(f'{temp / 1000:.0f} °C')
        if parts:
            rows.append((_read(drive / 'model') or drive.name, ' · '.join(parts)))
    return rows


def storage_details() -> list[tuple[str, str]]:
    """Return drive names and cached details without requesting a SMART refresh."""
    rows = []
    for path, interfaces in sorted(_managed_objects().items()):
        drive = interfaces.get(_UDISKS + '.Drive')
        if drive is None:
            continue
        name = drive.get('Model', '').strip() or Path(path).name
        parts = [_size(drive['Size'])] if drive.get('Size') else []
        smart = interfaces.get(_UDISKS + '.NVMe.Controller') or interfaces.get(_UDISKS + '.Drive.Ata', {})
        if smart.get('SmartUpdated'):
            if kelvin := smart.get('SmartTemperature'):
                parts.append(f'{kelvin - 273.15:.0f} °C')
            warnings = list(smart.get('SmartCriticalWarning', []))
            if smart.get('SmartFailing'):
                warnings.append('failing')
            bad = smart.get('SmartNumBadSectors', 0)
            if bad > 0:
                warnings.append(f'{bad} bad sectors')
            parts.append('SMART warning: ' + ', '.join(warnings) if warnings else 'SMART OK')
        rows.append((name, ' · '.join(parts) or 'Unknown'))
    return rows or _nvme_details()


def battery_details() -> list[tuple[str, str]]:
    """Return present system batteries, excluding peripheral batteries."""
    rows = []
    for bat in sorted(Path('/sys/class/power_supply').glob('*')):
        if (_read(bat / 'type') != 'Battery' or _read(bat / 'scope') == 'Device'
                or _read(bat / 'present') == '0'):
            continue
        parts = [_read(bat / 'status') or 'Unknown']
        capacity = _number(bat / 'capacity')
        health = None
        for unit in ('energy', 'charge'):
            full = _number(bat / f'{unit}_full')
            if not full or full < 0:
                continue
            if capacity is None:
                now = _number(bat / f'{unit}_now')
                if now is not None:
                    capacity = round(100 * now / full)
            design = _number(bat / f'{unit}_full_design')
            if design and design > 0:
                health = round(100 * full / design)
                break
        if capacity is not None and 0 <= capacity <= 100:
            parts.append(f'{capacity}%')
        if health is not None:
            parts.append(f'{health}% health')
        cycles = _number(bat / 'cycle_count')
        if cycles is not None and cycles >= 0:
            parts.append(f'{cycles} cycles')
        elif (power := _number(bat / 'power_now')) is not None:
            parts.append(f'{abs(power) / 1_000_000:.1f} W')
        rows.append((bat.name, ' · '.join(parts)))
    return rows
