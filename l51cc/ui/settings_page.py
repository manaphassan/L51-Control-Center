"""Appearance, private recovery points and application information."""

from pathlib import Path

from gi.repository import Adw, Gtk

from .. import __version__, control
from .onboarding import present_onboarding

SCHEMES = {'system': Adw.ColorScheme.DEFAULT, 'light': Adw.ColorScheme.FORCE_LIGHT,
           'dark': Adw.ColorScheme.FORCE_DARK}
PROJECT = 'https://github.com/manaphassan/L51-Control-Center'


def apply_scheme(name: str) -> None:
    Adw.StyleManager.get_default().set_color_scheme(SCHEMES.get(name, Adw.ColorScheme.DEFAULT))


class SettingsPage(Gtk.Box):
    def __init__(self, toast, apply_motion, apply_brand):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.toast = toast
        self._loading = False
        cfg = control.load_config()
        app = Adw.PreferencesGroup()
        about = Adw.ActionRow(title='L51 Control Center', subtitle=f'Version {__version__}', activatable=True)
        logo = Path(__file__).parent / 'icons/l51cc.svg'
        about.add_prefix(Gtk.Image(file=str(logo), pixel_size=48))
        about.set_tooltip_text('About L51 Control Center')
        about.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
        about.connect('activated', self._about)
        app.add(about)
        self.append(app)

        appearance = Adw.PreferencesGroup(title='Appearance')
        self.scheme = Adw.ComboRow(title='Colour scheme', model=Gtk.StringList.new(['System', 'Light', 'Dark']))
        name = control.color_scheme(cfg)
        self.scheme.set_selected(list(SCHEMES).index(name) if name in SCHEMES else 0)
        self.scheme.connect('notify::selected', self._scheme_changed)
        appearance.add(self.scheme)
        for key, title, apply in [('ui_reduce_motion', 'Reduce motion', apply_motion),
                                  ('ui_system_accent', 'Use system accent colour', lambda on: apply_brand(not on))]:
            row = Adw.SwitchRow(title=title, active=bool(cfg.get(key)))
            row.connect('notify::active', self._switch, key, apply)
            appearance.add(row)
        self.append(appearance)

        recovery = Adw.PreferencesGroup(title='Local backups', description=(
            'Save your settings on this computer, including scenes, shortcuts and GPU preferences. '
            'AI settings and provider keys are excluded.'))
        self.backups = Adw.ComboRow(title='Recovery point')
        recovery.add(self.backups)
        self.append(recovery)
        actions = Adw.WrapBox(child_spacing=8, line_spacing=6)
        create = Gtk.Button(label='Create backup')
        create.add_css_class('suggested-action')
        create.connect('clicked', self._create)
        actions.append(create)
        self.restore = Gtk.Button(label='Restore…')
        self.restore.connect('clicked', self._confirm)
        actions.append(self.restore)
        self.append(actions)
        self._refresh()
        tour = Gtk.Button(label='Replay welcome tour', halign=Gtk.Align.START)
        tour.add_css_class('flat')
        tour.connect('clicked', lambda *_: present_onboarding(self.get_root(), lambda: None))
        self.append(tour)

    def _scheme_changed(self, row, _param):
        if self._loading:
            return
        name = list(SCHEMES)[row.get_selected()]
        try:
            control.save_config(ui_color_scheme=name)
        except (ValueError, OSError) as exc:
            self._loading = True
            previous = control.color_scheme(control.load_config())
            row.set_selected(list(SCHEMES).index(previous) if previous in SCHEMES else 0)
            self._loading = False
            self.toast(f'Could not save appearance: {exc}')
            return
        apply_scheme(name)

    def _switch(self, row, _param, key, apply):
        if self._loading:
            return
        on = row.get_active()
        try:
            control.save_config(**{key: on})
        except (ValueError, OSError) as exc:
            self._loading = True
            row.set_active(not on)
            self._loading = False
            self.toast(f'Could not save preference: {exc}')
            return
        apply(on)

    def _refresh(self):
        self.paths = control.list_backups()
        labels = [f'{path.name[4:14]}  {path.name[15:23].replace("-", ":")}' for path in self.paths]
        self.backups.set_model(Gtk.StringList.new(labels or ['None yet']))
        self.backups.set_selected(0)
        self.backups.set_sensitive(bool(labels))
        self.restore.set_sensitive(bool(labels))

    def _create(self, *_):
        try:
            control.backup_config()
        except (ValueError, OSError) as exc:
            self.toast(f'Backup failed: {exc}')
            return
        self._refresh()
        self.toast('Backup created')

    def _confirm(self, *_):
        path = self.paths[self.backups.get_selected()]
        dialog = Adw.AlertDialog(heading='Restore saved settings?', body=(
            'Your current settings will be backed up first. This replaces preferences, scenes and shortcuts, '
            'including commands assigned to Huion keys. Only restore your own trusted backups. '
            'AI settings stay unchanged. The window will close; reopen it to reload settings.'))
        dialog.add_response('cancel', 'Cancel')
        dialog.add_response('restore', 'Restore and close')
        dialog.set_response_appearance('restore', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect('response', self._restore, path)
        dialog.present(self.get_root())

    def _restore(self, _dialog, response, path):
        if response != 'restore':
            return
        try:
            control.restore_config(path)
        except (ValueError, OSError) as exc:
            self.toast(f'Restore failed: {exc}')
            self._refresh()
            return
        self.get_root().close()

    def _about(self, *_):
        about = Adw.AboutDialog(application_name='L51 Control Center', application_icon='l51cc',
                                developer_name='manaphassan', version=__version__, website=PROJECT,
                                issue_url=PROJECT + '/issues', license_type=Gtk.License.MIT_X11,
                                comments='Hardware controls, GPU preferences and live monitoring for Level51 laptops.')
        about.present(self.get_root())
