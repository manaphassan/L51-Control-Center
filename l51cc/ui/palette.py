"""Keyboard-first navigation and app launching inside Control Center."""

from functools import partial

from gi.repository import Adw, Gdk, Gtk

from .. import control, gpu, scenes
from .gpu_page import installed_apps


class CommandPalette(Adw.Dialog):
    def __init__(self, window, pages):
        super().__init__(title='Command palette', content_width=540, content_height=440)
        view = Adw.ToolbarView()
        view.add_css_class('l51-content')
        self.set_child(view)
        view.add_top_bar(Adw.HeaderBar())
        self.search = Gtk.SearchEntry(placeholder_text='Find a page, scene or application…')
        self.search.set_margin_start(14)
        self.search.set_margin_end(14)
        self.search.set_margin_bottom(10)
        view.add_top_bar(self.search)
        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.results.add_css_class('navigation-sidebar')
        self.results.set_placeholder(Gtk.Label(label='No matching commands', margin_top=24))
        self.scroll = Gtk.ScrolledWindow(child=self.results, hscrollbar_policy=Gtk.PolicyType.NEVER)
        view.set_content(self.scroll)
        hint = Gtk.Label(label='↑ ↓  Select     Enter  Run     Esc  Close', margin_top=8, margin_bottom=10)
        hint.add_css_class('sub')
        view.add_bottom_bar(hint)
        self.commands = []
        for page, title, icon in pages:
            self._add(f'Open {title}', icon, partial(window.go_to, page))
        self._add('Open compact monitor', 'l51-wave-symbolic', window.monitor_page.open_compact)
        self._add('Scan GPU apps', 'view-refresh-symbolic', window.scan_gpu_apps)
        for key, scene in scenes.load_scenes().items():
            self._add(f'Apply scene · {scene.get("title", key)}', scene.get('icon', 'l51-star-symbolic'),
                      partial(window.apply_scene, key), scene.get('subtitle', ''))
        cfg = control.load_config()
        for app in sorted(installed_apps(), key=lambda a: a.get_display_name().casefold()):
            mode = gpu.preference(cfg, app.get_id())
            self._add(f'Launch {app.get_display_name()}', 'media-playback-start-symbolic',
                      partial(window.gpu_page.launch_app, app), f'{mode.title()} GPU · {app.get_id()}')
        self.results.connect('row-activated', lambda _, row: self._run(row))
        self.search.connect('changed', self._filter)
        self.search.connect('activate', lambda *_: self._run(self.results.get_selected_row()))
        self.search.connect('stop-search', lambda *_: self.close())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._move)
        self.search.add_controller(keys)
        self.set_focus(self.search)
        self._filter()

    def _add(self, title, icon, callback, detail=''):
        row = Adw.ActionRow(title=title, subtitle=detail, use_markup=False, activatable=True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        row.command = callback
        row.keywords = f'{title} {detail}'.casefold()
        self.commands.append(row)
        self.results.append(row)

    def _filter(self, *_):
        words = self.search.get_text().casefold().split()
        self.matches = []
        for row in self.commands:
            match = all(word in row.keywords for word in words)
            row.set_visible(match)
            if match:
                self.matches.append(row)
        self.scroll.get_vadjustment().set_value(0)
        self.results.select_row(self.matches[0] if self.matches else None)

    def _move(self, _controller, key, _code, _state):
        if key not in (Gdk.KEY_Up, Gdk.KEY_Down) or not self.matches:
            return False
        current = self.results.get_selected_row()
        step = 1 if key == Gdk.KEY_Down else -1
        index = self.matches.index(current) if current in self.matches else 0
        row = self.matches[(index + step) % len(self.matches)]
        self.results.select_row(row)
        row.grab_focus()
        self.search.grab_focus()
        self.search.set_position(-1)
        return True

    def _run(self, row):
        if row is not None and row in self.matches:
            self.close()
            row.command()
