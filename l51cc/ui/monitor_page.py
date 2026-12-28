"""Read-only system monitor and compact companion, driven by the main sampler."""

import threading
import time
from collections import deque

from gi.repository import Adw, GLib, Gtk, Pango

from .. import device_health, monitor
from .helpers import _label
from .widgets import Sparkline


class Overview(Gtk.Box):
    """The same four trend lines in the full page and in the companion."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class('card')
        self.add_css_class('stat-card')
        self.lines = {}
        for title in ('CPU', 'GPU', 'RAM', 'Swap'):
            line = Gtk.Box(spacing=10)
            label = _label(title, 'heading')
            label.set_width_chars(5)
            chart = Sparkline(lo=0, hi=100, height=24)
            value = _label('—', 'numeric', xalign=1)
            value.set_width_chars(17)
            for widget in (label, chart, value):
                line.append(widget)
            self.lines[title] = (line, chart, value)
            self.append(line)

    def update(self, sample, history):
        def show(title, text, limit=100):
            line, chart, value = self.lines[title]
            line.set_visible(bool(text))
            if text:
                value.set_text(text)
                chart.hi = limit
                chart.set_data(history[title])

        def load(percent, temp):
            if percent is None:
                return ''
            return f'{percent:.0f}%' + (f' · {temp:.0f} °C' if temp is not None else '')

        show('CPU', load(sample.load, sample.temp))
        show('GPU', load(sample.gpu_util, sample.gpu_temp))
        for name, used, total in [('RAM', sample.ram_used_gb, sample.ram_total_gb),
                                  ('Swap', sample.swap_used_gb, sample.swap_total_gb)]:
            show(name, f'{used:.1f} / {total:.1f} GiB' if total and used is not None else '', total)


class MonitorPage(Gtk.Box):
    def __init__(self, history):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.history = dict(history, Swap=deque(maxlen=history['CPU'].maxlen))
        self.sample = None
        self.compact = None
        self.pending = False
        self.next_read = self.next_devices = 0
        self.activity = monitor.Activity()
        self.processes = []
        self.bars = {}
        header = Adw.WrapBox(child_spacing=12, line_spacing=6)
        title = _label('Performance history', 'title-3')
        title.set_hexpand(True)
        title.set_tooltip_text(f'Last {self.history["CPU"].maxlen} samples · about one per second')
        header.append(title)
        button = Gtk.Button(label='Compact window')
        button.connect('clicked', self.open_compact)
        header.append(button)
        self.append(header)
        self.overview = Overview()
        self.append(self.overview)
        self.cpu_title = _label('Logical CPUs', 'heading')
        self.append(self.cpu_title)
        self.cores = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                 min_children_per_line=1, max_children_per_line=4, column_spacing=12, row_spacing=4)
        self.append(self.cores)
        self.devices = Adw.PreferencesGroup(title='Storage and power', visible=False)
        self.adapter = Adw.ActionRow(title='AC adapter', visible=False)
        self.devices.add(self.adapter)
        self.device_rows = []
        self.append(self.devices)
        self.process_title = _label('Processes', 'title-3')
        self.append(self.process_title)
        filters = Adw.WrapBox(child_spacing=8, line_spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text='Filter by name or PID', hexpand=True)
        self.order = Gtk.DropDown.new_from_strings(['Highest CPU', 'Highest RAM'])
        self.order.update_property([Gtk.AccessibleProperty.LABEL], ['Sort processes'])
        self.search.connect('search-changed', self._render_processes)
        self.order.connect('notify::selected', self._render_processes)
        filters.append(self.search)
        filters.append(self.order)
        self.append(filters)
        self.table = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.table.add_css_class('card')
        self.table.add_css_class('stat-card')
        self.cells = []
        for i in range(11):
            row = []
            for col, text in enumerate(('Process', 'PID', 'CPU', 'RSS')):
                cell = _label(text if not i else '', 'heading' if not i else 'numeric', xalign=0 if not col else 1)
                if not col:
                    cell.set_ellipsize(Pango.EllipsizeMode.END)
                    cell.set_hexpand(True)
                self.table.attach(cell, col, i, 1, 1)
                row.append(cell)
            if i:
                self.cells.append(row)
        self.append(self.table)
        self.append(_label('Top 10 matches · 100% CPU = one logical CPU. RSS includes shared memory.', 'sub', wrap=True))
        self.connect('map', self._open)

    def _open(self, *_):
        self.activity = monitor.Activity()
        self.next_read = self.next_devices = 0
        if self.sample:
            self.overview.update(self.sample, self.history)
        self._poll()

    def update(self, sample):
        self.sample = sample
        if sample.swap_used_gb is not None:
            self.history['Swap'].append(sample.swap_used_gb)
        if self.compact and self.compact.get_visible():
            self.mini.update(sample, self.history)
        if self.get_mapped():
            self.overview.update(sample, self.history)
            self.adapter.set_visible(sample.ac_online is not None)
            self.adapter.set_subtitle('Connected' if sample.ac_online else 'Disconnected')
            self.devices.set_visible(bool(self.device_rows) or self.adapter.get_visible())
            self._poll()

    def _poll(self):
        now = time.monotonic()
        if self.pending or now < self.next_read:
            return
        self.pending = True
        self.next_read = now + 2
        devices = now >= self.next_devices
        if devices:
            self.next_devices = now + 30
        threading.Thread(target=self._read, args=(self.activity, devices), daemon=True).start()

    def _read(self, activity, devices):
        cores, processes, details = {}, [], None
        try:
            cores, processes = activity.read()
            if devices:
                details = device_health.storage_details() + device_health.battery_details()
        finally:
            GLib.idle_add(self._display, activity, cores, processes, details)

    def _display(self, activity, cores, processes, details):
        self.pending = False
        if not self.get_mapped() or activity is not self.activity:
            return
        if cores.keys() != self.bars.keys():
            while child := self.cores.get_first_child():
                self.cores.remove(child)
            self.bars.clear()
            for index in sorted(cores):
                bar = Gtk.ProgressBar(show_text=True, width_request=120)
                self.cores.append(bar)
                self.bars[index] = bar
        self.cpu_title.set_text(f'Logical CPUs · {len(cores)}' if cores else 'CPU readings unavailable')
        for index, load in cores.items():
            bar = self.bars[index]
            bar.set_fraction((load or 0) / 100)
            bar.set_text(f'CPU {index}   ·   {load:.0f}%' if load is not None else f'CPU {index}   ·   —')
        if details is not None:
            for row in self.device_rows:
                self.devices.remove(row)
            self.device_rows.clear()
            self.devices.set_visible(bool(details) or self.adapter.get_visible())
            for name, detail in details:
                row = Adw.ActionRow(title=name, subtitle=detail, use_markup=False)
                self.devices.add(row)
                self.device_rows.append(row)
        self.processes = processes
        self._render_processes()

    def _render_processes(self, *_):
        query = self.search.get_text().strip().casefold()
        matches = [p for p in self.processes if query in p.name.casefold() or query in str(p.pid)]
        if self.order.get_selected():
            matches.sort(key=lambda p: p.rss_mib, reverse=True)
        else:
            matches.sort(key=lambda p: (p.cpu if p.cpu is not None else -1, p.rss_mib), reverse=True)
        self.process_title.set_text(f'Processes · {len(matches)}' if matches else 'No matching processes')
        self.table.set_visible(bool(matches))
        for index, cells in enumerate(self.cells):
            for cell in cells:
                cell.set_visible(index < len(matches))
            if index < len(matches):
                p = matches[index]
                cpu = f'{p.cpu:.1f}%' if p.cpu is not None else '—'
                for cell, text in zip(cells, (p.name, str(p.pid), cpu, f'{p.rss_mib:.0f} MiB')):
                    cell.set_text(text)
                cells[0].set_tooltip_text(p.name)

    def _expand(self, *_):
        self.compact.close()
        window = self.get_root()
        window.go_to('monitor')
        window.present()

    def open_compact(self, *_):
        if self.compact is None:
            self.compact = Adw.Window(title='L51 Monitor', transient_for=self.get_root(), destroy_with_parent=True,
                                      hide_on_close=True, default_width=350, resizable=False)
            view = Adw.ToolbarView()
            view.add_css_class('l51-content')
            bar = Adw.HeaderBar()
            expand = Gtk.Button(icon_name='view-fullscreen-symbolic', tooltip_text='Return to System Monitor')
            expand.connect('clicked', self._expand)
            bar.pack_end(expand)
            bar.set_title_widget(Adw.WindowTitle(title='L51 Monitor'))
            view.add_top_bar(bar)
            self.mini = Overview()
            view.set_content(self.mini)
            self.compact.set_content(view)
        if self.sample:
            self.mini.update(self.sample, self.history)
        self.compact.present()
