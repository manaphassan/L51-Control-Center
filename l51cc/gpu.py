"""GPU preferences for launches from Control Center, never session-wide exports."""


from pathlib import Path
from typing import NamedTuple


def gpu_hint(app_id: str, categories: str | None, prefers_gpu: bool) -> str:
    """Desktop metadata suggests candidates, not verified runtime acceleration."""
    if prefers_gpu:
        return 'Requests a dedicated GPU'
    if app_id.casefold() == 'dev.zed.zed.desktop':
        return 'Zed uses Vulkan'
    tags = set((categories or '').split(';'))
    for tag in ('3DGraphics', 'VideoEditing', 'Game', 'CAD', 'WebBrowser', 'Video', 'Graphics'):
        if tag in tags:
            return f'Possible GPU use · {tag} category'
    return ''


def preference(cfg: dict, app_id: str) -> str:
    default = 'discrete' if cfg.get('creative_mode') else cfg.get('gpu_default', 'system')
    return cfg.get('gpu_apps', {}).get(app_id, default)


def devices() -> list[dict]:
    from gi.repository import Gio, GLib

    service = 'net.hadess.SwitcherooControl'
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    reply = bus.call_sync(service, '/net/hadess/SwitcherooControl',
                          'org.freedesktop.DBus.Properties', 'Get',
                          GLib.Variant('(ss)', (service, 'GPUs')), None,
                          Gio.DBusCallFlags.NONE, 1500, None)
    return reply.unpack()[0]


def role(card: dict) -> str:
    return 'discrete' if card.get('Discrete', not card.get('Default')) else 'integrated'


def environment(cards: list[dict], mode: str) -> dict | None:
    if mode == 'system':
        return {}
    for card in cards:
        pairs = card.get('Environment', [])
        if mode == role(card) and pairs and len(pairs) % 2 == 0:
            return dict(zip(pairs[::2], pairs[1::2]))
    return None


def launch(app, mode: str, context) -> None:
    from gi.repository import GLib

    if mode != 'system':
        cards = devices()
        env = environment(cards, mode)
        if not env:
            raise ValueError('Selected GPU unavailable. Check switcheroo-control or use System.')
        for card in cards:
            for key in card.get('Environment', [])[::2]:
                context.unsetenv(key)
        for key, value in env.items():
            context.setenv(key, value)
        # D-Bus activation would bypass the child environment. Keep Exec field
        # expansion and quoting in GIO without modifying the installed shortcut.
        entry = GLib.KeyFile.new()
        entry.load_from_file(app.get_filename(), GLib.KeyFileFlags.NONE)
        entry.set_boolean('Desktop Entry', 'DBusActivatable', False)
        app = type(app).new_from_keyfile(entry)
    if not app or not app.launch([], context):
        raise ValueError('Could not launch this application.')


def intel_clock(root: Path = Path('/sys/class/drm')) -> tuple[int, int] | None:
    for path in root.glob('card*/gt/gt0/rps_act_freq_mhz'):
        try:
            return int(path.read_text()), int(path.with_name('rps_max_freq_mhz').read_text())
        except (OSError, ValueError):
            continue
    return None


class Process(NamedTuple):
    pid: int
    name: str
    memory_mb: int | None


def processes(output: str) -> list[Process]:
    """Read nvidia-smi pmon -s m, whose optional columns vary by driver."""
    result = []
    columns = []
    for line in output.splitlines():
        if line.lstrip().startswith('#'):
            header = line.lstrip(' #').split()
            if 'pid' in header and 'command' in header:
                columns = header
        elif columns:
            row = dict(zip(columns, line.strip().split(maxsplit=len(columns) - 1)))
            if row.get('pid', '').isdigit() and row.get('command'):
                fb = row.get('fb', '-')
                result.append(Process(int(row['pid']), row['command'], int(fb) if fb.isdigit() else None))
    return result
