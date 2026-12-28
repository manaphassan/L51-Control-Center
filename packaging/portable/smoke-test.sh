#!/bin/sh
# Run in an isolated test container after native package installation.
set -eu
cd /tmp
test "$(id -u)" != 0
test "$(l51cc --version)" = 'l51cc 0.5.0'
desktop-file-validate /usr/share/applications/io.github.manaphassan.L51ControlCenter.desktop /etc/xdg/autostart/l51cc-tray.desktop
test -f /usr/share/icons/hicolor/scalable/apps/l51cc.svg
test ! -e /usr/libexec/l51cc-build-drivers
test ! -e /usr/lib/systemd/system/l51cc-drivers.service
cd /usr/lib/l51-control-center
python3 -Es -c 'from l51cc import health, git_workspace; assert not any(c.fix in (health.FIX_INSTALLER, health.FIX_HUION) for c in health.run_checks())'
xvfb-run -a python3 -Es -c 'from l51cc import tray, git_workspace; assert tray.AppIndicator3.Indicator.new_with_path'
xvfb-run -a dbus-run-session -- python3 -Es - <<'PY'
from l51cc.ui.app import Adw, Gio, GLib, L51App, MainWindow
import sys
errors = []
def fail(*error):
    sys.__excepthook__(*error)
    errors.append(error)
sys.excepthook = fail
Adw.init()
app = L51App()
app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
window = MainWindow(app)
window.present()
loop = GLib.MainLoop()
GLib.timeout_add(800, loop.quit)
loop.run()
assert window.get_mapped() and window.stack.get_visible_child_name() == 'dashboard'
window.destroy()
assert not errors
print('Dashboard rendered, tray imported, launchers and version verified')
PY
