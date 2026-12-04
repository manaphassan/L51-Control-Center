# L51 Control Center

Tray app + CLI for the **Level51 NH50_70RH** (Clevo NH50/NH70) laptop on Linux:

* keyboard backlight: brightness, colour, animations and **music-reactive lighting**
* fan speed with a thermal safety guard

It talks to the Clevo firmware through the [tuxedo-drivers](https://github.com/tuxedocomputers/tuxedo-drivers)
kernel modules (`clevo_acpi`, `clevo_wmi`, `tuxedo_keyboard`, `tuxedo_io`). Tested on Fedora 45 / KDE Plasma
(Wayland), kernel 7.3, Secure Boot enabled. Other Clevo-based laptops that expose `CLV0001` over ACPI
will probably work too, but only this model has been tested.

> Fan control writes to the laptop's embedded controller. Read **Fan safety** below and use at your own risk.

## Setup

```sh
bash install-drivers.sh   # fetches + builds tuxedo-drivers, signs with your akmods MOK key, installs udev rules, loads modules (sudo)
bash install-app.sh       # installs ~/.local/bin/l51cc + tray autostart
l51cc status
l51cc tray &
```

Requirements: `kernel-devel` for the running kernel, `python3-gobject`, `libappindicator-gtk3`, `pulseaudio-utils`
(`parec`, for the music effects). With Secure Boot on, the akmods key (`kmodgenca`) must already be enrolled.

Re-run `bash install-drivers.sh` after every kernel update.

## Tray and window

The tray icon shows CPU temperature and fan speeds. Middle-click (or **Open Control Center…**) opens a window with sliders:
brightness, colour (hue + saturation), animation + speed/sensitivity, and fan speed.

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

## Fan safety

* Fans always start in **auto**; manual speeds are never restored at login.
* A background guard (`l51cc guard`) runs while fans are manual. It returns them to auto
  at 85 °C, and on logout / SIGTERM.
* Minimum manual speed is 30 % (the EC would otherwise stop the fans).
* Recovery if anything misbehaves: `l51cc fan auto`.
* If the guard process is killed with `SIGKILL`, fans stay where they were until you run `l51cc fan auto`.

## Layout

* `l51cc/hw.py` - sysfs LED access and `/dev/tuxedo_io` ioctls
* `l51cc/control.py` - saved settings, keyboard state, fan state, guard
* `l51cc/effects.py`, `l51cc/music.py` - animations and beat detection
* `l51cc/window.py`, `l51cc/tray.py`, `l51cc/cli.py` - front-ends
* `system/` - udev rules and module autoload
* `vendor-tuxedo-drivers/` - created by `install-drivers.sh` (pinned upstream checkout, not part of this repo)

## License

No license has been chosen yet. tuxedo-drivers is GPL-2.0 and is downloaded separately, not redistributed here.
