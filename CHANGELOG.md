# Changelog

All notable changes to L51 Control Center. The format follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [Semantic Versioning](https://semver.org/).

## 0.5.0

### Added
- System Monitor with per-CPU usage, memory and swap history, searchable process readings, storage and battery status, and a compact window.
- GPU Manager with app discovery, per-app overrides, live readings and NVIDIA process memory. Preferences apply to launches from L51.
- Creative scene, Huion shortcuts for unassigned keys, and a searchable command palette (`Ctrl+K`).
- Settings (`Ctrl+,`) with appearance controls, About, and local backups. Restoring creates a recovery copy and preserves AI credentials.

### Changed
- Refined the dashboard, app and tray icons, responsive layouts, keyboard focus and accessible labels.
- Deferred secondary pages, removed duplicate fan reads and moved telemetry off the GTK thread.
- Source installs now copy the app into the user data directory. Rerun `bash install-app.sh` after updating; existing settings are retained.
- Fedora packages require GTK 4.18+ and libadwaita 1.7+. Builds verify the pinned driver archive and application version.

### Fixed
- Moving a source checkout after installing no longer breaks the desktop launcher or tray autostart.
- The GTK 3 tray can scan Git workspaces without importing GTK 4. Restarting the tray skips saved lighting and CPU defaults while a temporary scene snapshot exists.
- Config writes use private, uniquely named temporary files. Invalid configuration files are not silently replaced.

## 0.4.0

### Added
- **Metro design language**: flat, typography-driven UI with sharp 2–3 px corners, accent left-borders on
  cards, no gratuitous shadows or gradients. Sidebar organised into HARDWARE / INPUT / TOOLS section headers
  with accent selection bars.
- **Git workspace dashboard**: a configurable root path (`~/Projects` by default) scans for git repos and shows
  each as a Metro card tile with branch, commit count, uncommitted count, sync status, language badges and
  last commit time. Click any card to drill into a detail subpage.
- **Breadcrumb navigation**: project detail view shows `◀ Git › project-name` with clickable back; the
  window header subtitle reflects the current drill-in path.
- **Markdown README viewer**: README rendered via `python3-markdown` (tables, fenced_code, TOC) into styled
  HTML displayed in a WebKit WebView with a dark theme. Falls back to plain text if WebKit or markdown are
  not installed.
- **Obsidian-style knowledge graph**: a custom Canvas-based force simulation with center gravity, N-body
  repulsion, spring link forces, velocity damping and alpha cooling. Drag nodes to reheat; hover for radial
  glow and neighbor highlighting; scroll to zoom toward cursor; search to fly to a node; community legend
  with toggle visibility. Embedded inline (460 px) and as a fullscreen window.
- **Interactive sparklines**: reference gridlines at 25 / 50 / 75 %, flat fill, thicker data line (2.5 px),
  larger current-value dot (4 px) and a live value label overlaid on the graph.
- **Per-tile accent colours** on the dashboard: amber (temperature), blue (fans), purple (load), green
  (keyboard), gold (power), cyan (session).
- **Desktop-wide layout**: page clamp widened from 900 px to 1400 px (1800 px for the Git page), margins
  tightened, card grids 2–4 columns.

### Fixed
- Hotkey service permission denied: added udev `uaccess` rules for the AT Translated Set 2 keyboard, TUXEDO
  Keyboard and Intel HID events input devices. Users must be in the `input` group (the installer now handles
  this).

### Changed
- Gauge arcs thickened to 14 px with lighter-weight (Sans 28) display numbers.
- Accent colour shifted to a bolder, more saturated violet (`#6c3fff`).
- Decorative animations (bounce, shake, float) replaced with purposeful fade-in and opacity pulse.
- Status dots changed from circles to Metro square indicators (2 px radius).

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
