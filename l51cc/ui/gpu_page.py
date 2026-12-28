"""Application GPU selection and live graphics activity."""

import subprocess
import threading
import time
from collections import deque

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .. import control, gpu
from .helpers import _label
from .widgets import Sparkline

MODES = ('system', 'integrated', 'discrete')
LABELS = ['System', 'Integrated', 'Discrete']


def installed_apps():
    return [app for app in Gio.AppInfo.get_all() if app.should_show() and app.get_id()
            and app.get_commandline() and hasattr(app, 'get_filename') and app.get_filename()]


class DeviceCard(Gtk.Box):
    def __init__(self, role):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=242)
        self.add_css_class('card')
        self.add_css_class('stat-card')
        self.history = deque(maxlen=60)
        self.heading = _label(role.upper(), 'card-title')
        self.name = _label('Detecting…', 'title-3')
        self.name.set_ellipsize(Pango.EllipsizeMode.END)
        self.name.set_max_width_chars(22)
        self.reading = _label('', ['numeric', 'sub'], wrap=True)
        self.chart = Sparkline(lo=0, height=28)
        for widget in (self.heading, self.name, self.reading, self.chart):
            self.append(widget)

    def display(self, name, detail, value, limit=None):
        self.name.set_text(name)
        self.name.set_tooltip_text(name)
        self.reading.set_text(detail)
        self.chart.set_visible(value is not None)
        if value is not None:
            self.history.append(value)
            self.chart.hi = limit
            self.chart.set_data(self.history)


class AppRow(Gtk.ListBoxRow):
    def __init__(self, app, mode, save, launch):
        super().__init__(activatable=False, selectable=False)
        self.app = app
        name = app.get_display_name()
        self.key = app.get_id()
        self.hint = gpu.gpu_hint(self.key, app.get_categories(), app.get_boolean('PrefersNonDefaultGPU')
                                 or app.get_boolean('X-KDE-RunOnDiscreteGpu'))
        self.search_text = f'{name} {self.key} {self.hint}'.casefold()
        layout = Adw.WrapBox(child_spacing=12, line_spacing=8)
        self.set_child(layout)
        identity = Gtk.Box(spacing=12, hexpand=True)
        icon = app.get_icon()
        image = Gtk.Image.new_from_gicon(icon) if icon else Gtk.Image.new_from_icon_name('application-x-executable')
        image.set_pixel_size(32)
        identity.append(image)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        text.set_tooltip_text(self.key)
        for label in (_label(name, 'heading'), _label(self.hint or self.key, 'sub')):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(32)
            text.append(label)
        identity.append(text)
        layout.append(identity)
        actions = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        self.choice = Gtk.DropDown.new_from_strings(['Use global'] + LABELS)
        self.choice.update_property([Gtk.AccessibleProperty.LABEL], [f'GPU preference for {name}'])
        self.choice.set_selected(MODES.index(mode) + 1 if mode in MODES else 0)
        self.choice.connect('notify::selected', save, self.key)
        actions.append(self.choice)
        button = Gtk.Button(icon_name='media-playback-start-symbolic', tooltip_text=f'Launch {name}')
        button.update_property([Gtk.AccessibleProperty.LABEL], [f'Launch {name}'])
        button.connect('clicked', lambda *_: launch(app))
        actions.append(button)
        layout.append(actions)


class GpuPage(Gtk.Box):
    def __init__(self, toast):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.toast = toast
        self.next_poll = 0
        self.devices = {}
        self.rows = []
        self.loading = False
        cards = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, valign=Gtk.Align.START,
                            vexpand=False, min_children_per_line=1, max_children_per_line=2, column_spacing=8, row_spacing=8)
        self.integrated = DeviceCard('Integrated')
        self.discrete = DeviceCard('Discrete')
        cards.append(self.integrated)
        cards.append(self.discrete)
        self.append(cards)
        self.running = Adw.ExpanderRow(title='NVIDIA processes', subtitle='Checking…', use_markup=False)
        self.running.set_subtitle_lines(1)
        self.process_rows = []
        group = Adw.PreferencesGroup()
        group.add(self.running)
        self.default = Adw.ComboRow(title='Global default', model=Gtk.StringList.new(LABELS),
                                    subtitle='Only for launches here. Quit open apps before relaunching.')
        self.default.connect('notify::selected', self._save, None)
        group.add(self.default)
        self.append(group)

        header = Gtk.Box(spacing=8)
        self.count = _label('Applications', 'title-3')
        self.count.set_hexpand(True)
        header.append(self.count)
        self.scan = Gtk.Button(label='Scan apps', tooltip_text='Refresh desktop entries and show likely GPU apps')
        self.scan.connect('clicked', self.scan_apps)
        header.append(self.scan)
        self.append(header)
        filters = Adw.WrapBox(child_spacing=8, line_spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text='Search applications', hexpand=True)
        self.search.connect('search-changed', self._filter)
        filters.append(self.search)
        self.scope = Gtk.DropDown.new_from_strings(['All apps', 'Likely GPU apps', 'Configured'])
        self.scope.update_property([Gtk.AccessibleProperty.LABEL], ['Filter applications'])
        self.scope.connect('notify::selected', self._filter)
        filters.append(self.scope)
        self.append(filters)
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.listbox.add_css_class('boxed-list')
        self.listbox.add_css_class('gpu-apps')
        self.append(self.listbox)
        self.empty = _label('No matching apps. Try All apps or clear your search.', 'sub', wrap=True)
        self.append(self.empty)
        self.connect('map', self._open)

    def _open(self, *_):
        self._refresh()
        self.next_poll = 0
        threading.Thread(target=self._detect, daemon=True).start()

    def _detect(self):
        try:
            cards = gpu.devices()
        except GLib.Error:
            cards = []
        GLib.idle_add(self._show_devices, cards)

    def _show_devices(self, cards):
        self.devices = {}
        for card in cards:
            self.devices.setdefault(gpu.role(card), card)
        for role, widget in [('integrated', self.integrated), ('discrete', self.discrete)]:
            card = self.devices.get(role, {})
            widget.heading.set_text(role.upper() + ('  ·  SYSTEM DEFAULT' if card.get('Default') else ''))
            widget.display(card.get('Name', 'Not detected'), 'Waiting for data' if card else 'Check switcheroo-control', None)

    def scan_apps(self, *_):
        self.search.set_text('')
        self.scope.set_selected(1)
        self._refresh()
        self.toast(f'Found {sum(bool(row.hint) for row in self.rows)} likely GPU apps. Estimates only.')

    def _show_default(self, cfg):
        self.loading = True
        self.creative = bool(cfg.get('creative_mode'))
        default = 'discrete' if self.creative else cfg.get('gpu_default')
        self.default.set_selected(MODES.index(default) if default in MODES else 0)
        self.default.set_sensitive(not self.creative)
        self.default.set_subtitle('Creative mode · App overrides still apply. Choose another scene to restore your default.'
                                  if self.creative else 'Only for launches here. Quit open apps before relaunching.')
        self.loading = False

    def _refresh(self):
        cfg = control.load_config()
        self._show_default(cfg)
        for row in self.rows:
            self.listbox.remove(row)
        self.rows = []
        saved = cfg.get('gpu_apps', {})
        for app in sorted(installed_apps(), key=lambda a: (a.get_id() not in saved, a.get_display_name().casefold())):
            row = AppRow(app, saved.get(app.get_id()), self._save, self.launch_app)
            self.rows.append(row)
            self.listbox.append(row)
        self._filter()

    def _filter(self, *_):
        query = self.search.get_text().strip().casefold()
        scope = self.scope.get_selected()
        count = 0
        for row in self.rows:
            visible = query in row.search_text and (scope == 0 or (scope == 1 and bool(row.hint))
                                                     or (scope == 2 and row.choice.get_selected() != 0))
            row.set_visible(visible)
            count += visible
        self.count.set_text(f'Applications · {count}')
        self.empty.set_visible(count == 0)
        self.listbox.set_visible(count > 0)

    def _save(self, choice, _param, key):
        if self.loading:
            return
        index = choice.get_selected()
        cfg = control.load_config()
        apps = cfg.get('gpu_apps', {})
        previous = apps.get(key) if key else cfg.get('gpu_default')
        try:
            if key is None:
                control.save_config(gpu_default=MODES[index])
            else:
                if index:
                    apps[key] = MODES[index - 1]
                else:
                    apps.pop(key, None)
                control.save_config(gpu_apps=apps)
                self._filter()
        except OSError as exc:
            self.loading = True
            choice.set_selected(MODES.index(previous) + int(key is not None) if previous in MODES else 0)
            self.loading = False
            self.toast(f'Could not save GPU preference: {exc}')

    def launch_app(self, app):
        try:
            mode = gpu.preference(control.load_config(), app.get_id())
            gpu.launch(app, mode, self.get_display().get_app_launch_context())
        except (GLib.Error, ValueError, OSError) as exc:
            self.toast(f'Launch failed: {exc}')

    def update(self, sample, cfg):
        if bool(cfg.get('creative_mode')) != self.creative:
            self._show_default(cfg)
        integrated = self.devices.get('integrated', {}).get('Name', '')
        if integrated:
            clock = gpu.intel_clock() if 'intel' in integrated.lower() else None
            current, maximum = clock or (None, None)
            detail = f'{current} / {maximum} MHz · GPU clock' if clock else 'Clock unavailable'
            self.integrated.display(integrated, detail, current, maximum)
        discrete = self.devices.get('discrete', {}).get('Name', '')
        if sample.gpu_name and ('nvidia' in sample.gpu_name.lower() or sample.gpu_name == discrete):
            parts = []
            if sample.gpu_util is not None:
                parts.append(f'{sample.gpu_util}% load')
            if sample.gpu_temp is not None:
                parts.append(f'{sample.gpu_temp} °C')
            if sample.gpu_mem_used_mb is not None:
                parts.append(f'{sample.gpu_mem_used_mb}/{sample.gpu_mem_total_mb} MiB')
            self.discrete.display(sample.gpu_name, ' · '.join(parts) or 'Telemetry unavailable', sample.gpu_util, 100)
        elif discrete:
            self.discrete.display(discrete, 'Telemetry unavailable', None)
        if time.monotonic() >= self.next_poll:
            self.next_poll = time.monotonic() + 5
            threading.Thread(target=self._poll, daemon=True).start()

    def _poll(self):
        try:
            result = subprocess.run(['nvidia-smi', 'pmon', '-s', 'm', '-c', '1'], capture_output=True,
                                    text=True, timeout=3, check=True)
            processes = gpu.processes(result.stdout)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            processes = None
        GLib.idle_add(self._show_processes, processes)

    def _show_processes(self, processes):
        for row in self.process_rows:
            self.running.remove(row)
        self.process_rows.clear()
        self.running.set_enable_expansion(bool(processes))
        if not processes:
            self.running.set_subtitle('No active processes' if processes == [] else 'Monitoring unavailable')
            return
        self.running.set_subtitle(', '.join(p.name for p in processes))
        for process in processes:
            memory = f'{process.memory_mb} MiB' if process.memory_mb is not None else 'VRAM unavailable'
            row = Adw.ActionRow(title=process.name, subtitle=f'PID {process.pid}', use_markup=False)
            row.add_suffix(_label(memory, 'numeric'))
            self.running.add_row(row)
            self.process_rows.append(row)
