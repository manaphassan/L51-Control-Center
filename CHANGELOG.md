# Changelog

All notable changes to L51 Control Center. The format follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [Semantic Versioning](https://semver.org/).

## 0.3.0

### Added
- **Huion Keydial K20 support**: a **Huion** page that draws the K20 and lets you click any key to set a keyboard shortcut (with
  capture, or Ctrl / Alt / Shift held while the key is held), a mouse button, multimedia, an L51 action, a dial preset or a
  program; Huion's default layout in one click; a Health check for `huion-switcher` and tablet mode (one-click install); and a
  service (`l51cc dial`) that filters the dial's chatter into one step per click. Dial presets (zoom, scroll, sideways scroll,
  volume, keyboard backlight, brush size, undo / redo, custom keys) cycle when you press the dial, with adjustable sensitivity.
  New udev rule for reading the pad. Bluetooth: the keys and the dial press work with the same bindings (the Keydial's keyboard
  is held while the service runs so its keys do not type letters); dial rotation needs USB, where the K20 has a tablet mode.
- **Scenes**: Gaming, Work, Night and Stream (or your own) set keyboard lighting, fans and CPU power in one click, from the
  Dashboard, the tray, the Scenes page or `Fn+1` to `Fn+4`. `l51cc scene [name]`.
- **Boost** (`Fn+B`, `l51cc boost`): performance power and maximum fans; press again to restore exactly what you had.
- **Game auto-switch**: Steam / Lutris / Gamescope games switch to a scene and your settings return when the game closes.
  Quiet hours switch to a calm scene on a schedule.
- **Game mode** (`Fn+G`): turns the Windows key off.
- **Fan curves**: a draggable temperature-to-speed curve editor with Quiet / Balanced / Gaming presets (`l51cc fan curve`).
  Fans speed up at once and slow down gently, behind the existing 85 °C safety guard.
- **Throttle awareness**: the Dashboard says why performance is limited (power limit, firmware or thermal throttling), with live
  watts, session statistics and a notification on thermal throttling.
- **Key glow** effects (`reactive`, `reactive-pulse`) with a radial ripple in the live preview.
- **Health page** with one-click fixes, a welcome tour and `l51cc doctor` for bug reports.
- Animated thumbnails for every keyboard effect, a Light / Animation tab split, the app's own violet accent
  (switchable), tabular numbers, reduce-motion option and a tray icon with a status dot.
- Hotkeys: Fn+Alt+Space opens the app, Fn+` is play/pause, rows for Fn+F1 to F12, media / volume / scene / boost actions, and
  modifier-aware chords.
- MangoHud overlay preset.
- RPM packaging (`packaging/`, `.copr/`) and a self-installing driver rebuild service (`l51cc-drivers.service`).
- GitHub Actions: tests on every push, automatic releases when `VERSION` changes.

### Changed
- The window is a GTK4 + libadwaita app with a sidebar; the tray stays GTK3 (AppIndicator).
- `install-drivers.sh` installs the rebuild service, so nothing needs re-running after kernel updates.

## 0.2.0
- CPU power profiles (Quiet / Balanced / Performance, PL1 / PL2, turbo, energy preference).
- Modern window with dashboard, gauges, live keyboard preview; Fn+Space hotkey service.
- MIT licence.

## 0.1.0
- Keyboard backlight (brightness, colour, animations, music beat) and fan control with a thermal guard for the
  Level51 NH50_70RH, via tuxedo-drivers.
