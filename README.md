# L51 Control Center

[![CI](https://github.com/manaphassan/L51-Control-Center/actions/workflows/ci.yml/badge.svg)](https://github.com/manaphassan/L51-Control-Center/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/manaphassan/L51-Control-Center)](https://github.com/manaphassan/L51-Control-Center/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Tray app, window and command line for the **Level51 NH50_70RH** (Clevo NH50/NH70) laptop on Linux, plus a full setup
window for the **Huion Keydial mini K20**.

![Dashboard](docs/screenshots/dashboard.png)

**The laptop**

* **scenes**: Gaming / Work / Night / Stream / Creative (or your own) switch lighting, fans and CPU power in one click
* **Boost** (Fn+B): performance power and maximum fans, press again to undo
* **game auto-switch**: detects Steam / Lutris / Gamescope games, applies a scene, restores your settings when the game closes
* keyboard backlight: brightness, colour, animations, **key-press glow** and **music-reactive lighting**
* fans: auto, fixed speed or a **draggable temperature curve**, all behind a thermal safety guard
* **throttle awareness**: the dashboard says *why* performance is limited (power limit, thermal, firmware)
* CPU power: Quiet / Balanced / Performance profiles, power limits (PL1/PL2), turbo and energy preference
* **hotkeys**: Fn+Alt+Space opens the app, and every Fn chord (Fn+F1..F12, Fn+`, ...) or special key can be bound to an action
* **automatic driver rebuilds**: a systemd service rebuilds and signs the kernel modules after every kernel update
* a modern GTK4 + libadwaita window with a live dashboard, plus a tray icon for quick actions

**The Huion Keydial mini K20** ([guide](docs/huion-keydial.md))

* the device **drawn on screen**: click any of the 18 keys to give it a shortcut, a mouse button, a media key, an app action or a program
* a **dial that actually works**: its raw signal chatters, so it is filtered into one clean step per click, with presets
  (scroll, zoom, volume, brush size, undo / redo ...) that **pressing the dial** cycles through
* works under Wayland and X11 with no Huion driver; over USB it leaves Plasma and your apps untouched, and **Bluetooth** gets the keys and the dial press (not the rotation)

## Hardware

| Device | Support | Notes |
|---|---|---|
| Level51 NH50_70RH (Clevo NH50/NH70) | full | Tested on Fedora 45, KDE Plasma (Wayland), kernel 7.3, Secure Boot on. Other Clevo laptops exposing `CLV0001` over ACPI will probably work, untested. |
| Huion Keydial mini K20 | USB: full. Bluetooth: keys and dial press | Keys, dial, dial presets over USB (needs `huion-switcher` and the kernel's K20 program). Over Bluetooth the dial cannot rotate usefully, see the [guide](docs/huion-keydial.md#bluetooth). Tested with firmware `HUION_T21h_220610`. |
| Huion Kamvas / Inspiroy pens | not managed | They work through the kernel and Plasma's Drawing Tablet page. This app does not manage them. |

The laptop side talks to the Clevo firmware through the [tuxedo-drivers](https://github.com/tuxedocomputers/tuxedo-drivers)
kernel modules (`clevo_acpi`, `clevo_wmi`, `tuxedo_keyboard`, `tuxedo_io`), which it builds and signs for you.

> Fan control writes to the laptop's embedded controller. Read **Fan safety** below and use at your own risk.

## Screenshots

![Command palette with Creative selected](docs/screenshots/command-palette.png)

![Settings and local backups](docs/screenshots/settings.png)

| | |
|---|---|
| ![System Monitor](docs/screenshots/monitor.png) | ![Compact monitor](docs/screenshots/monitor-compact.png) |
| ![Scenes](docs/screenshots/scenes.png) | ![Keyboard](docs/screenshots/keyboard.png) |
| ![Fans](docs/screenshots/fans.png) | ![Hotkeys](docs/screenshots/hotkeys.png) |
| ![Git workspace](docs/screenshots/git.png) | ![Health](docs/screenshots/health.png) |
| ![Huion Keydial](docs/screenshots/huion.png) | ![GPU Manager](docs/screenshots/gpu.png) |

## Install

### Fedora 45: RPM

COPR publishing is pending. Do not enable an unverified repository. Download the `.noarch.rpm` from the [latest release](https://github.com/manaphassan/L51-Control-Center/releases/latest)
and `sudo dnf install ./l51-control-center-*.noarch.rpm`. The package installs the app, the permissions and
`l51cc-drivers.service`, which builds and signs the kernel drivers right after installation and again after every kernel update.
Log out and in (or run `l51cc tray &`) to get the tray icon. See [packaging/README.md](packaging/README.md).

### Arch Linux and Debian 13 (x86-64)

Download the package matching your distribution from [v0.5.0](https://github.com/manaphassan/L51-Control-Center/releases/tag/v0.5.0).
[Verify the downloads](packaging/README.md#verify-release-downloads), then run **one** of these commands:

```sh
sudo pacman -U ./l51-control-center-0.5.0-1-x86_64.pkg.tar.zst  # Arch Linux
sudo apt install ./l51-control-center_0.5.0-1_amd64.deb         # Debian 13
```

These are standalone app packages, not AUR or APT repositories. They include the CLI, desktop launcher and tray autostart.
They do **not** install kernel modules or grant input, power or fan access. Monitoring works independently of the Clevo drivers.
For hardware controls, configure compatible TUXEDO drivers and device permissions separately, then check `l51cc doctor`.
Do not use the Fedora driver installer on these distributions. Close existing L51 sessions before upgrading.

### From a git checkout (Fedora)

```sh
bash install-drivers.sh   # builds + signs the drivers, installs permissions and the auto-rebuild service (asks for your password)
bash install-app.sh       # installs ~/.local/bin/l51cc, app icon, launcher and tray autostart
l51cc window              # or open "L51 Control Center" from the app launcher
l51cc tray &
```

The per-user installer copies the app to `~/.local/share/l51cc/app/` (or `$XDG_DATA_HOME/l51cc/app/`). Moving the checkout is safe.
To upgrade, close the app, rerun `bash install-app.sh` without sudo, check `~/.local/bin/l51cc --version`, and restart the tray and
Keydial service or sign out and back in. The installer leaves settings and backups alone. For development, use `python3 -m l51cc window`
from the checkout instead of the installed copy. Avoid mixing a per-user launcher with the RPM: the user desktop entry takes priority.

Requirements: `kernel-devel` for the running kernel, `python3-gobject`, `python3-cairo`, GTK 4.18+, libadwaita 1.7+,
`libappindicator-gtk3` (tray), `pulseaudio-utils` (`parec`, for the music effects). With Secure Boot on, the akmods key
(`kmodgenca`) must already be enrolled. Optional: `huion-switcher` for the Keydial (the Health page installs it for you).

There is nothing to re-run after kernel updates: `l51cc-drivers.service` checks at every boot whether the modules exist for the
running kernel and, if not, builds and signs them (installing `kernel-devel-<version>` first when needed; Fedora's
`kernel-devel-matched` normally already did). The tray notices when they appear and restarts itself.
`bash install-drivers.sh --uninstall` removes the driver setup, not the app or your settings.

### Something not working?

Run `l51cc doctor` and open the **Health** page: they list every check with a one-click fix. Please paste the `l51cc doctor`
output into bug reports.

## Window and tray

`l51cc window` opens the control center. `Alt+1..9` still opens Dashboard, Scenes, Keyboard, Fans, Power, Hotkeys, Huion, AI and Git respectively, independent of sidebar grouping.

* **GPU** (`l51cc window --page gpu`): choose a global default for launches from this page, search for an app and choose
  **Use global**, **System** (normal launcher behavior), **Integrated** (power saving) or **Discrete** (performance).
  For Zed, fully quit the editor, search for **Zed**, choose **Discrete** on its row, then press ▶. Preferences persist; external shortcuts and running
  apps are unchanged. Explicit GPU selection requires `switcheroo-control`; sandboxed apps or apps choosing their own device may ignore it.
  **Scan apps** refreshes installed desktop entries and filters for likely GPU users based on GPU requests, known apps and categories.
  It does not launch apps or change preferences. Choose **All apps** to remove the filter, or **Configured** to see saved overrides.
  Device cards show the system default, Intel clock speed and NVIDIA load, temperature and VRAM where available. Expand
  **NVIDIA processes** for live process IDs and memory use (`nvidia-smi` required). Preferences are not proof of GPU activity.

* **System Monitor** (`l51cc window --page monitor`): CPU and GPU load, RAM and swap history (last 120 samples, about two minutes),
  logical CPU activity, storage and power. Filter processes by name or PID and rank the top ten matches by CPU or resident memory.
  CPU usage is per logical CPU, so a multithreaded process can exceed 100%. Shared pages may count toward more than one process's RSS.
  Choose **Compact window** or search for `compact` in the command palette for a floating view. The charts share the dashboard sampler;
  no process history is written to disk. Close the compact window or use its expand button to return to the full monitor.
  While the page is visible, process and core readings update about every two seconds. Every 30 seconds L51 checks cached UDisks SMART
  data (NVMe sysfs fallback) and any system batteries. Temperature, warnings, charge status, estimated full/design capacity and cycles
  appear only when available. L51 does not start drive tests, request administrator access or change battery settings.
* **Dashboard**: check performance limits, switch CPU profiles and scenes, or toggle Boost and Game mode. Live cards show CPU temperature,
  GPU, memory, CPU load, fans and power. Cards with arrows open their controls. Keyboard lighting and session statistics sit below the metrics.
* **Scenes**: apply, rename, delete or *Save current as scene…*; game auto-switch, quiet hours, MangoHud overlay preset.
* **Keyboard**: live preview that mirrors the real LEDs (with radial key ripples), *Light* tab (brightness / hue / saturation /
  presets) and *Animation* tab with animated thumbnails of every effect.
* **Fans**: gauges for both fans and the CPU, Auto / Manual / **Curve** modes, speed slider, presets, and a draggable curve editor.
* **Power**: profile tiles plus PL1, PL2, turbo and energy-preference controls.
* **Hotkeys**: bind keys to actions, with "Add shortcut…" to capture a new key.
* **Huion**: the Keydial K20 drawn on screen; click a key to set a shortcut, mouse button, action or program, and choose dial presets (see below).
* **Health**: green/amber/red checks for drivers, permissions, services and the tray, each with a one-click fix. When a Huion
  Keydial K20 is plugged in it also checks that `huion-switcher` is installed and the device is in tablet mode (pad buttons and
  dial), and offers to install it.

**Command palette:** press `Ctrl+K` in the window or click the search icon. Type a page, scene or app name, use ↑/↓ to choose,
then Enter to run or Esc to cancel. Try `Creative`, `Scan GPU apps` or `Launch Zed`. App launches use the GPU page's effective preference.

**Settings** (`Ctrl+,` or the gear button) contains the colour scheme, reduced motion, system accent, welcome tour and local backups.
Select the version row for About, licence and issue reporting. The existing colour scheme is carried over from the old AI page.
Use **Create backup** before upgrading. Choose a recovery point and **Restore…** to replace saved settings and close the window.
A new recovery point is made first. Reopen the app and restart the tray to reload preferences. Backups are local JSON files in
`~/.config/l51cc/backups/` (or `$XDG_CONFIG_HOME/l51cc/backups/`), not encrypted. They exclude AI settings, including API keys,
but can include workspace paths and Huion commands. Keep them private and restore only your own trusted snapshots.
When *Reduce motion* is off, animations follow your desktop setting. Hotkeys, Huion, AI, Git and Health load on first use.
The window samples sensors in the background while visible; keyboard preview updates run only on Dashboard and Keyboard.

The tray icon (`l51cc tray`) shows CPU temperature and status and offers: scenes, Boost, Game mode, keyboard light, CPU power,
fan mode (auto, curves, fixed speeds). Its icon gets a coloured dot: red when hot/throttling, amber in Boost, green during a game.
Middle-click opens the window. The tray also runs the automation below.

## Scenes, Boost, game mode and automation

* **Scene** = keyboard (effect, colour, brightness, speed) + fans (auto / manual / curve) + CPU power (profile or custom limits).
  Built-ins: Gaming (key glow, gaming curve, Performance), Work (white, auto fans, Balanced), Night (lights off, quiet curve,
  Quiet), Stream (music lighting, balanced curve, Balanced) and Creative. `l51cc scene` lists them, `l51cc scene gaming` applies one.
* **Creative** (`l51cc scene creative`): warm white keys, automatic fans and Performance CPU power. Selecting it manually also
  sets Discrete as the default for new L51 launches. Per-app choices still win, including System. Fully quit an app before relaunching it.
  On the Huion K20, unassigned keys 1–4 get undo, redo, smaller brush and larger brush; 17–18 get pan (Space) and save.
  Saved bindings, including disabled buttons, and the dial preset are untouched. The workspace defaults persist until you manually
  select another scene. Temporary game/quiet-hour automation changes hardware only. Restart an already-running tray and Keydial
  service after upgrading to pick up the new scene and bindings.
* **Boost** (`Fn+B`, `l51cc boost on|off`): Performance profile + fans at 100 %. It remembers what you had and restores it.
* **Game mode** (`Fn+G`): turns the Windows key off. While it is on, the hotkey service keeps the keyboard grabbed and re-injects
  every key except Meta. Keyboard LEDs (Caps Lock) cannot be updated during game mode because the device is read-only for your user.
* **Game auto-switch**: every 3 s the tray looks for a Steam (`steamapps/common/...`), Lutris or Gamescope process. A game that
  stays up for two polls applies the chosen scene; three polls after it closes your previous settings are restored.
  Boost always wins. Nothing is written to your saved settings, so a reboot returns you to your own setup.
* **Quiet hours**: optionally switch to a scene (default Night) between two times; restored afterwards. A running game wins.
* **Throttle alerts**: a notification when the CPU is thermally throttling (at most every 5 minutes).

Fan curves (`l51cc fan curve [quiet|balanced|gaming]`) run in the same guard process as manual speeds: fans speed up at once when
it gets hot and slow down at most 5 % per 2 s, never below 30 %. At 85 °C a curve runs the fans at 100 % (a fixed speed
hands control back to the firmware's Auto instead).

## Hotkeys

The firmware never tells the OS about Fn: pressing Fn only produces a bare scancode (`0x6f`), so **Fn+Space reaches the
system as a plain Space**. The hotkey service (`l51cc keys`, started by the tray) watches for that scancode and, only while
Fn is held, grabs the keyboard and re-injects every key you did not bind through a virtual keyboard (uinput), so nothing
else changes and no stray Space is typed. If the service dies the kernel drops the grab and the keyboard keeps working;
a lost Fn release is also cleared after 8 s.

The laptop's dedicated backlight keys come from a separate "TUXEDO Keyboard" device that only carries special keys. The
service owns that device so these keys run the L51 actions instead of KDE's.

| Key | Default action |
|---|---|
| Fn + Alt + Space | Open L51 Control Center |
| Fn + B | Boost on / off |
| Fn + G | Game mode on / off |
| Fn + 1 / 2 / 3 / 4 | Scene: Gaming / Work / Night / Stream |
| Fn + ` (the key with the play/pause legend) | Media: play / pause |
| Fn + F1 … F12 | Listed on the Hotkeys page, unbound by default (keys pass through) |
| Backlight toggle key | Keyboard light on / off |
| Backlight brighter / dimmer keys | Keyboard brighter / dimmer |
| Backlight mode key | Next keyboard animation |
| Touchpad toggle, airplane mode | Unchanged (handled by the desktop) |

Hold **Fn first**, then add Alt / Ctrl / Shift, then press the key. While Fn is down, modifiers are held back and only
replayed if the chord is not one of yours, so Fn+Alt+Space never shows the application a lone Alt (which would open
KRunner). Plain Fn+Space is untouched and still types a space.

Change them on the **Hotkeys** page or from the shell:

```sh
l51cc keys --list                          # current bindings
l51cc keys --actions                       # available actions
l51cc keys --bind fn+KEY_F5 power_next     # Fn+F5 cycles CPU power profiles
l51cc keys --bind fn+ctrl+alt+KEY_K open_keyboard   # modifiers in the order ctrl, alt, shift, meta
l51cc keys --unbind fn+KEY_F5              # pass the key through again
l51cc keys --listen                        # print raw key events to find a key's name
```

Actions include opening any page, media play/pause / next / previous, volume and mute, keyboard light on/off / brighter /
dimmer / next animation / next colour / music on/off, fan automatic / maximum / toggle, CPU profile (quiet, balanced,
performance, next) and turbo on/off. Results appear in
Plasma's on-screen display. Turn the service off with the **Enable hotkeys** switch or `pkill -f "l51cc keys"`.

## Huion Keydial mini K20

Full guide: **[docs/huion-keydial.md](docs/huion-keydial.md)**. In short:

1. Health page -> *Huion tablet mode* -> **Fix** (installs `huion-switcher`), then **unplug and replug** the K20. In its default
   *keyboard mode* the keys type letters and the dial is unreliable; the switcher puts it into *tablet mode*.
2. Open the **Huion** page. Click a key to set it: keyboard shortcut (with capture; Ctrl / Alt / Shift alone are held while the key
   is held), mouse button, multimedia, any L51 action, a dial preset or a program. *Huion's default layout* fills all 18 keys in one click.
3. Turn the dial. **Press it** to switch preset: zoom -> scroll -> brush size by default, with volume, sideways scroll, keyboard
   backlight, undo / redo and custom shortcuts available.

The same is available from the shell (`l51cc dial --help`, e.g. `l51cc dial --button 4 keys:ctrl+z`). A key should be mapped here
*or* in Plasma's Drawing Tablet page, not both.

**Over Bluetooth** the K20 cannot use tablet mode, so the keys and the dial press work with the same bindings, but the dial's
rotation does not (its signal is unusable in that mode). Use the USB cable when you need the dial; details in the
[guide](docs/huion-keydial.md#bluetooth).

## Commands

```sh
l51cc status
l51cc doctor                   # diagnostic report for bug reports
l51cc --version
l51cc kbd                      # show current settings
l51cc kbd off | max | 128 | 50%
l51cc kbd --color red          # name or RRGGBB (back to a static colour)
l51cc kbd --effect rainbow --speed 60
l51cc kbd --effect music --speed 60    # --speed is the beat sensitivity for music effects
l51cc kbd --effect none
l51cc fan auto                 # firmware fan curve (default)
l51cc fan 60                   # pin fans to 60 % (30..100)
l51cc fan curve gaming         # fans follow a temperature curve (quiet | balanced | gaming | your saved curve)
l51cc scene [name]             # list scenes / apply one
l51cc boost [on|off|status]
l51cc power                    # show CPU power state
l51cc power quiet              # quiet | balanced | performance
l51cc power --pl1 30 --pl2 45 --turbo off --epp balance_power
l51cc dial --status            # Huion Keydial K20: settings and key bindings (l51cc dial --help)
l51cc keys --list              # hotkey bindings
l51cc window [--page keyboard] # open the window (pages: dashboard monitor scenes keyboard fans power hotkeys huion health gpu settings)
l51cc tray
```

Effects: `breathing`, `rainbow`, `rainbow-breathing`, `blink`, `random`, `music` (colour shifts on every beat),
`music-pulse` (your colour pulses on every beat), `reactive` (the keyboard glows on every key press, colour by key
position), `reactive-pulse` (the same in your colour), `none`.

## Keyboard effects

The firmware only offers one RGB colour plus brightness, so animations run in a small background process
(`l51cc anim`, 15-30 updates/s; each LED write is a ~12 ms ACPI call). It stops as soon as you pick a static colour.
The last keyboard settings are saved in `~/.config/l51cc/config.json` and re-applied at login.

**Music effects** capture the monitor of your default audio output with `parec` (8 kHz mono), filter the bass, and
flash on kicks using an adaptive threshold with automatic gain, in pure Python (~0.3 % CPU, no numpy). Nothing is
recorded or stored, and the microphone is not used.

**Key glow** (`reactive`, `reactive-pulse`): the backlight is a single zone, so the hardware can only glow as a whole.
Each key press makes the whole keyboard flash and fade (`--speed` is the fade speed; `reactive` also picks the colour from
where the key is, red on the left through to magenta on the right). The window's live preview draws the true radial
ripple expanding from the pressed key. Only each key's position on the keyboard is used and kept for about 1.5 s in the
runtime directory, never which key it was or any text.

## CPU power

Uses Intel RAPL power limits (`/sys/class/powercap/intel-rapl:0`), `intel_pstate/no_turbo` and the cpufreq energy
preference, plus the package energy counter for the live watt readout. These are root-only in sysfs, so `install-drivers.sh`
installs `system/l51cc-tmpfiles.conf` which gives the `wheel` group access at boot. Limits reset to firmware defaults on reboot; the tray restores your last choice at login.

| Profile | PL1 | PL2 | Turbo | Energy preference |
|---|---|---|---|---|
| Quiet | 25 W | 35 W | off | balance_power |
| Balanced | 35 W | 55 W | on | balance_performance |
| Performance | 45 W | 78 W | on | performance |

## Fan safety

* Fans always start in **auto**; manual speeds are never restored at login.
* A background guard (`l51cc guard`) runs while fans are manual or on a curve. At 85 °C it returns manual fans to auto
  (a curve goes to 100 %), and on logout / SIGTERM it returns everything to auto.
* Minimum manual speed is 30 % (the EC would otherwise stop the fans).
* Recovery if anything misbehaves: `l51cc fan auto`.
* If the guard process is killed with `SIGKILL`, fans stay where they were until you run `l51cc fan auto`.

## Privacy and permissions

* Settings are stored in `~/.config/l51cc/config.json`. Treat this file as private: it can contain AI credentials. AI provider tests,
  configured service checks, Git operations and installer downloads may use the network. Monitoring does not upload your readings.
* The music effects read the *monitor* of your audio output (never the microphone) and keep nothing.
* Key glow stores only each key's position on the keyboard for about 1.5 s, never which key or any text.
* The hotkey service reads the laptop's keyboard (it grabs it only while Fn is held, or in game mode). The Keydial service reads
  only the K20's pad. Neither stores what you type.
* The packaged rules give the `wheel` group / your session user access to the fan interface, the keyboard backlight, the CPU power
  limits, `/dev/uinput` and the K20 (pad over USB, keyboard and dial interface over Bluetooth), and nothing else. Fan control writes to the embedded controller, see **Fan safety**.
* A key bound to *Run a program* runs that command as you; the config file is in your home directory, so treat it as you would
  a shell profile.

## Uninstall

```sh
sudo dnf remove l51-control-center        # RPM install
bash install-drivers.sh --uninstall       # git checkout: removes the drivers, rules and rebuild service
# Per-user install only, default XDG paths:
rm -f ~/.local/bin/l51cc ~/.config/autostart/l51cc-tray.desktop
rm -f ~/.local/share/applications/io.github.manaphassan.L51ControlCenter.desktop ~/.local/share/icons/hicolor/scalable/apps/l51cc.svg
rm -rf ~/.local/share/l51cc/app            # installed copy; settings and backups retained
```

## Contributing and support

* Bug? Run `l51cc doctor` and open an issue with its output (the template asks for it). For the Keydial add `l51cc dial --status`.
* Another Clevo laptop or Huion device that almost works is a welcome report; include `l51cc doctor`.
* Developers: see [CONTRIBUTING.md](CONTRIBUTING.md). The tests need no hardware: `python3 tests/test_core.py`.
* Releases and packaging: [packaging/README.md](packaging/README.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## Project layout

* `l51cc/hw.py` - sysfs LED access and `/dev/tuxedo_io` ioctls
* `l51cc/power.py` - RAPL / turbo / energy preference and CPU telemetry
* `l51cc/control.py` - saved settings, keyboard state, fan state, guard
* `l51cc/effects.py`, `l51cc/music.py`, `l51cc/keypos.py` - animations, beat detection, key positions for the glow effect
* `l51cc/scenes.py`, `l51cc/automation.py`, `l51cc/gamedetect.py`, `l51cc/telemetry.py`, `l51cc/curves.py` - scenes and snapshots,
  background automation, game detection, throttle / power telemetry, fan-curve maths
* `l51cc/hotkeys.py`, `l51cc/actions.py`, `l51cc/keynames.py` - hotkey service, bindable actions, key names
* `l51cc/dial.py` - Huion Keydial K20 service: dial filter, presets, key bindings
* `l51cc/health.py` - system health checks
* `l51cc/ui/` - GTK4 + libadwaita window (`app.py`), pages (scenes, health, Huion, onboarding), widgets (gauges, curve editor,
  animated effect tiles), stylesheet (`style.css`, `brand.css`) and icons
* `l51cc/tray.py`, `l51cc/cli.py` - tray and command line
* `system/` - udev rules, tmpfiles, module autoload, `l51cc-build-drivers.sh` and `l51cc-drivers.service`
* `packaging/`, `.copr/`, `.github/` - RPM spec and build script, COPR hook, CI and release workflows
* `tests/` - `test_hotkeys.py`, `test_effects.py`, `test_core.py` (no hardware needed)
* `docs/` - the Keydial guide and screenshots
* `vendor-tuxedo-drivers/` - created by `install-drivers.sh` (pinned upstream checkout, not part of this repo)

## License

MIT, see [LICENSE](LICENSE). The RPM bundles the pinned [tuxedo-drivers](https://github.com/tuxedocomputers/tuxedo-drivers) source,
which is GPL-2.0 and keeps its own license; `install-drivers.sh` downloads the same revision instead.
