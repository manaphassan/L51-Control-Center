# L51 Control Center

Tray app + CLI for the **Level51 NH50_70RH** (Clevo NH50/NH70) laptop on Linux:

* keyboard backlight: brightness, colour, animations and **music-reactive lighting**
* fan speed with a thermal safety guard
* CPU power: Quiet / Balanced / Performance profiles, power limits (PL1/PL2), turbo and energy preference
* **hotkeys**: Fn+Space opens the app, and every Fn chord / special key can be bound to an action
* a modern GTK4 + libadwaita window with a live dashboard, plus a tray icon for quick actions

It talks to the Clevo firmware through the [tuxedo-drivers](https://github.com/tuxedocomputers/tuxedo-drivers)
kernel modules (`clevo_acpi`, `clevo_wmi`, `tuxedo_keyboard`, `tuxedo_io`). Tested on Fedora 45 / KDE Plasma
(Wayland), kernel 7.3, Secure Boot enabled. Other Clevo-based laptops that expose `CLV0001` over ACPI
will probably work too, but only this model has been tested.

> Fan control writes to the laptop's embedded controller. Read **Fan safety** below and use at your own risk.

## Setup

```sh
bash install-drivers.sh   # fetches + builds tuxedo-drivers, signs with your akmods MOK key, installs udev/tmpfiles rules, loads modules (sudo)
bash install-app.sh       # installs ~/.local/bin/l51cc, app icon, launcher and tray autostart
l51cc window              # or open "L51 Control Center" from the app launcher
l51cc tray &
```

Requirements: `kernel-devel` for the running kernel, `python3-gobject`, `gtk4`, `libadwaita`, `libappindicator-gtk3`
(tray), `pulseaudio-utils` (`parec`, for the music effects). With Secure Boot on, the akmods key (`kmodgenca`) must already be enrolled.

Re-run `bash install-drivers.sh` after every kernel update.

## Window and tray

`l51cc window` opens the control center (sidebar: Dashboard, Keyboard, Fans, Power, Hotkeys; shortcuts `Alt+1..5`):

* **Dashboard**: live CPU temperature, fan speed and CPU load with history charts, a live keyboard preview and quick power profiles.
* **Keyboard**: live preview that mirrors the real LEDs, brightness / hue / saturation sliders, colour presets, animation chips and speed or beat sensitivity.
* **Fans**: gauges for both fans and the CPU, Auto / Manual toggle, speed slider and presets.
* **Power**: profile tiles plus PL1, PL2, turbo and energy-preference controls.
* **Hotkeys**: bind keys to actions, with "Add shortcut…" to capture a new key.

The tray icon (`l51cc tray`) shows CPU temperature and fan speeds and offers quick actions: keyboard on/off, CPU power
profile, fan preset. Middle-click opens the window. CPU power settings are saved and re-applied by the tray at login.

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
| Fn + Space | Open L51 Control Center |
| Backlight toggle key | Keyboard light on / off |
| Backlight brighter / dimmer keys | Keyboard brighter / dimmer |
| Backlight mode key | Next keyboard animation |
| Touchpad toggle, airplane mode | Unchanged (handled by the desktop) |

Change them on the **Hotkeys** page or from the shell:

```sh
l51cc keys --list                          # current bindings
l51cc keys --actions                       # available actions
l51cc keys --bind fn+KEY_F5 power_next     # Fn+F5 cycles CPU power profiles
l51cc keys --bind fn+KEY_SPACE open_keyboard
l51cc keys --unbind fn+KEY_F5              # pass the key through again
l51cc keys --listen                        # print raw key events to find a key's name
```

Actions include opening any page, keyboard light on/off / brighter / dimmer / next animation / next colour / music on/off,
fan automatic / maximum / toggle, CPU profile (quiet, balanced, performance, next) and turbo on/off. Results appear in
Plasma's on-screen display. Turn the service off with the **Enable hotkeys** switch or `pkill -f "l51cc keys"`.

## Commands

```sh
l51cc status
l51cc kbd                      # show current settings
l51cc kbd off | max | 128 | 50%
l51cc kbd --color red          # name or RRGGBB (back to a static colour)
l51cc kbd --effect rainbow --speed 60
l51cc kbd --effect music --speed 60    # --speed is the beat sensitivity for music effects
l51cc kbd --effect none
l51cc fan auto                 # firmware fan curve (default)
l51cc fan 60                   # pin fans to 60 % (30..100)
l51cc power                    # show CPU power state
l51cc power quiet              # quiet | balanced | performance
l51cc power --pl1 30 --pl2 45 --turbo off --epp balance_power
l51cc window [--page keyboard] # open the window
l51cc tray
```

Effects: `breathing`, `rainbow`, `rainbow-breathing`, `blink`, `random`, `music` (colour shifts on every beat),
`music-pulse` (your colour pulses on every beat), `none`.

## Keyboard effects

The firmware only offers one RGB colour plus brightness, so animations run in a small background process
(`l51cc anim`, 15-30 updates/s; each LED write is a ~12 ms ACPI call). It stops as soon as you pick a static colour.
The last keyboard settings are saved in `~/.config/l51cc/config.json` and re-applied at login.

**Music effects** capture the monitor of your default audio output with `parec` (8 kHz mono), filter the bass, and
flash on kicks using an adaptive threshold with automatic gain, in pure Python (~0.3 % CPU, no numpy). Nothing is
recorded or stored, and the microphone is not used.

## CPU power

Uses Intel RAPL power limits (`/sys/class/powercap/intel-rapl:0`), `intel_pstate/no_turbo` and the cpufreq energy
preference. These are root-only in sysfs, so `install-drivers.sh` installs `system/l51cc-tmpfiles.conf` which gives the
`wheel` group write access at boot. Limits reset to firmware defaults on reboot; the tray restores your last choice at login.

| Profile | PL1 | PL2 | Turbo | Energy preference |
|---|---|---|---|---|
| Quiet | 25 W | 35 W | off | balance_power |
| Balanced | 35 W | 55 W | on | balance_performance |
| Performance | 45 W | 78 W | on | performance |

## Fan safety

* Fans always start in **auto**; manual speeds are never restored at login.
* A background guard (`l51cc guard`) runs while fans are manual. It returns them to auto
  at 85 °C, and on logout / SIGTERM.
* Minimum manual speed is 30 % (the EC would otherwise stop the fans).
* Recovery if anything misbehaves: `l51cc fan auto`.
* If the guard process is killed with `SIGKILL`, fans stay where they were until you run `l51cc fan auto`.

## Layout

* `l51cc/hw.py` - sysfs LED access and `/dev/tuxedo_io` ioctls
* `l51cc/power.py` - RAPL / turbo / energy preference and CPU telemetry
* `l51cc/hotkeys.py`, `l51cc/actions.py`, `l51cc/keynames.py` - hotkey service, bindable actions, key names
* `tests/test_hotkeys.py` - hotkey logic tests (`python3 tests/test_hotkeys.py`)
* `l51cc/control.py` - saved settings, keyboard state, fan state, guard
* `l51cc/effects.py`, `l51cc/music.py` - animations and beat detection
* `l51cc/ui/` - GTK4 + libadwaita window (`app.py`), custom widgets, stylesheet and icons
* `l51cc/tray.py`, `l51cc/cli.py` - tray and command line
* `system/` - udev rules and module autoload
* `vendor-tuxedo-drivers/` - created by `install-drivers.sh` (pinned upstream checkout, not part of this repo)

## License

No license has been chosen yet. tuxedo-drivers is GPL-2.0 and is downloaded separately, not redistributed here.
